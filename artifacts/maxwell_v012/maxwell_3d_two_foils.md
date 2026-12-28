# Maxwell 3D 双层平行铜箔（反向电流）活仿真 — `maxwell_3d_two_foils`

- **日期（UTC）**：2026-12-28（本地运行 11:58–12:00 +08:00）
- **状态**：`VERIFIED_LIVE`（真实求解完成且全部*适用*后验检查通过；≤10 kHz 直流尺度检查本次不适用，见下）
- **硬件状态**：`NOT_RELEASED`（研究基准算例，不是 PCB 绕组/变压器/热/绝缘模型）
- **源数据层级**：`L3_MAXWELL_3D_LIVE`
- **紧凑数据**：`artifacts/maxwell_v012/maxwell_3d_two_foils.json`（含全部原始量、报告名、日志尾部、删除文件大小与 SHA-256）

## 1. 实际运行内容

| 项目 | 实测值 |
|---|---|
| 求解器 | Ansys Maxwell 3D，`solution_type="EddyCurrent"` 创建，运行期 `solution_type` 返回 **`AC Magnetic`**（AEDT 2026 R1 同一涡流求解器） |
| 接口 | PyAEDT `ansys.aedt.core` 1.9.0，非图形会话 `non_graphical=True, new_desktop=True`，AEDT `2026.1` |
| 设计 | `EC_TwoFoil`（Python 进程 PID 25192；AEDT 进程 PID 12408，已在 `finally` 中释放并确认退出） |
| 求解 | `analyze(setup="Setup_EC", cores=4)` 返回 `True`；`setup.is_solved=True`；求解耗时 **97.53 s**；AEDT 消息 `Verify conduction path: Conduction path validate success` + `Normal completion of simulation on server: Local Machine` |
| 失败/异常 | 无（全程无非致命异常；无 `[error]` 消息） |

## 2. 几何、材料与激励约定

| 对象 | 尺寸 mm (x, y, z) | 位置 z | 电流方向 |
|---|---|---|---|
| `cu_foil_1` | 20 × 5 × 0.5 | 0 → 0.5 mm | `+x` |
| 绝缘间隔（真空） | 0.2 mm | 0.5 → 0.7 mm | — |
| `cu_foil_2` | 20 × 5 × 0.5 | 0.7 → 1.2 mm | `−x` |
| `Region`（真空域） | 20 × 17 × 13.2 | x∈[0,20], y∈[−6,11], z∈[−6,7.2] mm | ±X 方向 0 偏置 |

- **材料**：自定义 `copper_58e6`，`conductivity = 58e6 S/m`（实测回读 `58000000.0 S/m`）。
- **激励**：每片铜箔两端面（x=0 与 x=20 mm，均位于 Region 边界平面）各加 `Current` 端子（`IsSolid=True`，`amplitude="1A"`，`phase="0deg"`）：
  - `cu_foil_1`（`+x`）：x=0 面 `Point out of terminal=False`（流入，I_in），x=20 面 `=True`（流出，I_out）。
  - `cu_foil_2`（`−x`，反向电流）：x=20 面 `Point out of terminal=False`（流入），x=0 面 `=True`（流出）。
  - 实测面编号（`centroids_mm` 见 JSON `excitation.terminals`）：foil1 入口面 10 / 出口面 12；foil2 入口面 40 / 出口面 38。
- **1 A 是峰值相量**（Maxwell AC Magnetic 约定）；总损耗为时间平均值，故 `R_ac = 2·P/I_peak²`。Model A 的 1 kHz 点与解析 R_dc 吻合到 +0.10%，验证了该约定。
- **涡流设置**：`eddy_effects_on(["cu_foil_1","cu_foil_2"], enable_eddy_effects=True, enable_displacement_current=False)`。
- **求解设置**：`Setup_EC`：`Frequency="400kHz"`（自适应网格频率）；`MaximumPasses=12`、`MinimumPasses=1`、`PercentError=1.0`、`PercentRefinement=25`、`UseHighOrderShapeFunc=False`；离散扫频为 `SinglePoints` 100 kHz（共 2 个频点：400 kHz 为 `LastAdaptive`，100 kHz 为扫频子区间）。扫频 `save_all_fields=False`。
- **网格操作**：`skin_depth_mesh`：`skin_depth="0.105mm"`、`triangulation_max_length="1mm"`、`layers_number="2"`，作用于两片铜箔。

## 3. 原始损耗与 AC 电阻结果

原始权威数据来自求解器自写 `*.sd` 文件 `EC_TwoFoil.results/DV48_SOL11_PD0_V0.sd` 中的 `SL(<W>)`（时间平均、SI 瓦特）。PyAEDT `get_solution_data` 返回的是同一数值但按报告默认显示单位 **mW**（0.2616395201 / 0.5769535579），两者比值 0.001 完全一致（见 JSON `raw_extraction.pyaedt_vs_raw_unit_crosscheck`）。

- 直流参考：每片 `R_dc = L/(σ·w·t) = 0.137931 mΩ`；两片合计 `0.275862 mΩ`。
- 两片相同且 `|I|=1 A` 相等/反向，报告量只有两片合计 `SolidLoss`；假设两片损耗相等，则每片 `R_ac,foil = R_ac,total / 2`。

| 频率 | 原始 SolidLoss 合计 (W) | R_ac 合计 (mΩ) | R_ac 每片 (mΩ) | R_ac/R_dc 每片 | 单面场 Dowell m=1 `Re[z coth z]` | 相对单面场偏差 | 孤立板双面场 `Re[(z/2)coth(z/2)]` | 相对双面场偏差 |
|---|---|---|---|---|---|---|---|---|
| 100 kHz | 2.616395201e-4 | 0.523279 | 0.261640 | **1.8969** | 2.3552 | **−19.46%** | 1.1689 | +62.27% |
| 400 kHz | 5.769535579e-4 | 1.153907 | 0.576954 | **4.1829** | 4.7844 | **−12.57%** | 2.3552 | +77.60% |

（δ(100 kHz)=0.2090 mm，t/δ=2.393；δ(400 kHz)=0.1045 mm，t/δ=4.785；`z=(1+j)·t/δ`。）

### 边界与解析对照分析

- **磁场边界**：两片铜箔通以等值反向电流后，磁场主要被约束在两箔之间的 0.2 mm 间隙内（间隙磁场 ≈ K = I/w），两箔外侧场近似为零。因此每片铜箔近似处于 **单面场**（一面 H≈0、另一面 H≈K）而非孤立导体的对称双面场（H=±K/2）。对应的一维参考是 Dowell 单层（m=1）公式 `F_R = Re[z·coth(z)]`，高频极限 `t/δ`；孤立板公式 `Re[(z/2)coth(z/2)]` 的高频极限只有 `t/(2δ)`，仅作对照列出，**不作为本模型的主参考**。
- **实测趋势**：每片 `R_ac/R_dc` 从 1.897（100 kHz）升至 4.183（400 kHz），明确处于趋肤/邻近效应显著区；相对单面场 Dowell 解析分别低 19.5% 与 12.6%（在 20% 后验容差内），而相对孤立板解析高 62% / 78%。这支持“反向电流 → 间隙场主导 → 邻近效应使每片损耗远高于孤立铜箔”的物理判断。
- **偏差来源（未单独量化）**：0.2 mm 间隙并非无限薄且与 400 kHz 趋肤深度（0.1045 mm）同量级，外侧场并非严格为零（部分场泄漏到外表面，使结果介于单面场与双面场之间）；有限宽度 5 mm（w/t=10，边缘电流集中）与 20 mm 有限长度/端面馈电也带来三维附加损耗。因此 −19.5%/−12.6% 的偏差是预期的几何/边界偏差，不应把 Dowell 1-D 当作精确值。

## 4. 网格、收敛与日志

| 项目 | 值 |
|---|---|
| 最终网格（`export_mesh_stats`） | 总单元 **53966**；`cu_foil_1` 15013 tets，`cu_foil_2` 15070 tets，`Region` 23883 tets |
| 自适应迭代（`*.profile` 实测） | Pass 1→5 四面体数：21795 → 27344 → 34299 → 43024 → 53966 |
| 收敛判据 | 无 `Adaptive Passes did not converge` 警告；profile 脚注 `Adaptive Passes converged`；`PercentError=1.0` |
| 索引型 `*.sd` 损耗表（`DV48_SOL10_PD0_V0.sd`，首列 1..N 是解/迭代索引而非频率，原值记录于 JSON `indexed_loss_table_entries`） | 6.09954e-4 → 5.89850e-4 → 5.80215e-4 → 5.78202e-4 W（单调下降：−3.3%、−1.6%、−0.35%），第 5 行 2.61640e-4 W 等于 100 kHz 扫频解；最终 400 kHz 解 **5.76954e-4 W**，与最后一个 400 kHz 量级索引值（5.78202e-4 W）相差 −0.22%，收敛趋势一致。索引行与 adaptive pass 的一一对应关系未由官方文档确认，仅按原始值记录 |
| 可用报告量（AC Magnetic 与 EddyCurrent 类别均返回） | `CoreLoss`, `SolidLoss`, `StrandedLoss`, `StrandedLossAC`, `StrandedLossR`；**无 `OhmicLoss`**（`get_solution_data("OhmicLoss")` 返回不可用） |
| 日志尾部 | 见 JSON `solve.log_tail` 与 `solve.aedt_messages` |

## 5. 后验检查

| 检查 | 结果 |
|---|---|
| `solve_completed` | 通过（`analyze=True`，`is_solved=True`） |
| `normal_completion_message` | 通过（有 Normal completion，无 `[error]`） |
| `adaptive_mesh_converged` | 通过（无未收敛警告；profile 脚注为真；记录到 5 个 pass） |
| `mesh_statistics_captured` | 通过（53966 总单元；两片铜箔 tets 均 >0） |
| `raw_loss_points_complete` | 通过（100 kHz、400 kHz 两个频点均解析到原始 `SL`） |
| `pyaedt_sd_unit_crosscheck` | 通过（比值恒为 0.001，即 PyAEDT 显示单位 mW） |
| `r_ac_non_decreasing_with_frequency` | 通过（0.523 mΩ → 1.154 mΩ） |
| `low_frequency_dc_scale_consistency` | **不适用**（本模型仅要求 100 kHz/400 kHz，无 ≤10 kHz 点；`applicable=False`，不计为通过证据） |
| `highest_frequency_within_20pct_of_analytic` | 通过（400 kHz：4.183 vs 4.784，−12.57%，容差 20%） |

## 6. 原始文件清理

- `raw_cleanup.status = deleted_after_hash_manifest`：临时目录 `D:\Temp\19863\opencode\maxwell_live_20261228_114041_b_final` 已删除；共 **37 个文件、130,762,807 字节**（含 `.aedt`、`.aedtresults`、网格/场文件），每个文件的相对路径、大小与 SHA-256 列于 JSON `raw_cleanup.deleted_files`。
- 仓库内未保留任何 `.aedt`、`.aedtresults` 或网格文件。

## 7. 复现命令

```powershell
python -m planarmag.solvers.maxwell.live_benchmark --model B `
  --workdir D:\Temp\19863\opencode\maxwell_live_<timestamp> `
  --out-prefix maxwell_3d_two_foils --freqs 100000,400000 --adaptive-freq 400000 `
  --max-passes 12 --percent-error 1.0 --percent-refinement 25 `
  --skin-depth-mm 0.105 --tri-max-mm 1.0 --cleanup
```

## 8. 限制

- 仅研究基准算例；不构成 PCB 绕组、过孔、绝缘、热、工艺或制造验证；硬件 `NOT_RELEASED`。
- 只有总 `SolidLoss`；每片损耗按“两片相同、等值反向电流”假设平分，未单独输出每片损耗。
- 1-D 参考忽略有限宽度/端部效应；本模型也未做网格无关性多档扫描（仅记录自适应迭代历史）。
- `VERIFIED_LIVE` 仅表示真实求解完成且记录的后验检查通过，不等于精度认证。
