# `artifacts/maxwell_v012` — Maxwell 3D AC Magnetic (EddyCurrent) 真实求解紧凑证据

日期：2026-12-28（UTC）。所有运行均为本机 Ansys Electronics Desktop **2026 R1** (`D:\Ansys\ANSYS Inc\v261\AnsysEM\ansysedt.exe`)、PyAEDT `ansys.aedt.core` 1.9.0、非图形会话 (`non_graphical=True, new_desktop=True`)；每次运行后释放 desktop 并确认无自己启动的 `ansysedt.exe` 残留。**硬件状态：`NOT_RELEASED`**（研究基准算例，不是 PCB 绕组/变压器/热/绝缘/制造模型）。

可复现脚本：`src/planarmag/solvers/maxwell/live_benchmark.py`（独立 CLI；import 时不加载 PyAEDT、不启动 AEDT）；离线单测：`tests/test_maxwell_live_benchmark.py`（31 项，全部通过，不要求真实求解）。

## 结果一览

| 文件 | 模型 | 求解 | 状态 | 关键结果 |
|---|---|---|---|---|
| `maxwell_3d_block_eddy.json` / `.md` | **模型 A**：单铜块 20×5×0.5 mm，σ=58 MS/m，1 A 峰值，100 kHz 网格自适应 + 1/10/100/400 kHz | `is_solved=True`，`analyze=True`，73.75 s，26131 单元，5 pass 收敛 | **`UNVERIFIED_LIVE`**（仅 `highest_frequency_within_20pct_of_analytic` 未通过） | R_ac/R_dc = 1.0010 (1k) / 1.0732 (10k) / **1.6933 (100k)** / **3.3372 (400k)**；较孤立板一维解 `Re[(z/2)coth(z/2)]` 高 +0.10% / +7.12% / **+44.86%** / **+41.69%**；较单面场 Dowell m=1 解低 28–30%（对照用，不是主参考） |
| `maxwell_3d_two_foils.json` / `.md` | **模型 B**：两层 20×5×0.5 mm 铜箔，0.2 mm 绝缘间隔，反向 1 A 峰值，100/400 kHz | `is_solved=True`，`analyze=True`，97.53 s，53966 单元，5 pass 收敛 | **`VERIFIED_LIVE`**（全部适用后验检查通过；≤10 kHz 直流尺度检查不适用，`applicable=False`） | 总 SolidLoss = 2.6164e-4 W (100k) / 5.7695e-4 W (400k)；每片 R_ac/R_dc = **1.8969 / 4.1829**；较单面场 Dowell m=1 `Re[z coth z]` 低 **−19.46% / −12.57%**（容差 20% 内），较孤立板解高 +62% / +78% |
| `maxwell_3d_block_length40_control_100khz.json` | 控制：40×5×0.5 mm @100 kHz | `is_solved=True`，50.66 s，40931 单元，4 pass | `UNVERIFIED_LIVE`（同样超出 20% 解析容差） | R_ac/R_dc=1.6762（较基线 20 mm 仅 −1.0% → 长度/端面不是主要偏差来源） |
| `maxwell_3d_block_thin_control_1p6mhz.json` | 控制：20×5×0.1 mm @1.6 MHz（Δ=1.914, w/t=50） | `is_solved=True`，26.25 s，19908 单元，6 pass | `UNVERIFIED_LIVE`（超出 20% 解析容差） | R_ac/R_dc=1.6932；vs 孤立板 +57.9%，vs 单面场 −5.9% |
| `maxwell_3d_block_eddy_coarse_100khz.json` | 探索：粗网格 20×5×0.5 mm @100 kHz（无皮肤深度网格） | `is_solved=True`，但 AEDT 警告 `Adaptive Passes did not converge`，仅 306 单元（铜内 44 tets） | `UNVERIFIED_LIVE` | SolidLoss=7.7262e-5 W → R_ac/R_dc=1.1203（−4.16% vs 孤立板解）；比收敛网格低估 100 kHz 损耗 33.8% |
| `exploratory_failures.json` | 失败与修正记录 | `probe_a2`：`analyze=False`，0.0 s 级报错 | `FAILED`（已定位并修正） | 原始报错：`Illegal external terminal 'I_in': An external terminal must border the edge of the problem region...`；修正：Region ±X 零偏置，使端面落在域边界 |
| `session_cleanup_manifest.json` | 会话级清理清单 | — | — | 已删探索探针目录（57 文件 / 656,664 B）与被替代的首轮模型 B 目录（37 文件 / 130,762,808 B），逐文件 SHA-256 |

## 关键结论

1. **真实求解已跑通**：模型 A（单频→4 频点扫频）与模型 B（两频点）均在 AEDT 2026 R1 + PyAEDT 1.9.0 非图形会话中真实求解（`is_solved=True`、`Normal completion`、profile 脚注 `Adaptive Passes converged`）。没有伪造任何求解结果；原始 `.aedt/.aedtresults/网格/场` 文件全部删除并按 SHA-256 留痕。
2. **API 实测要点**：
   - 由 `Maxwell3d(..., solution_type="EddyCurrent")` 创建后，运行期 `m3d.solution_type` 返回 **`"AC Magnetic"`**；`available_report_quantities(report_category="EddyCurrent")` 打印警告并自动改写为 `AC Magnetic`，两者返回同一列表：`CoreLoss, SolidLoss, StrandedLoss, StrandedLossAC, StrandedLossR`，**没有 `OhmicLoss`**；实际非零损耗量是 `SolidLoss`（`CoreLoss=0`）。
   - `get_solution_data(expressions="SolidLoss", report_category="AC Magnetic", setup_sweep_name="Setup_EC : LastAdaptive")` 返回 mA 级显示单位 **mW**（= 原始瓦特 ×1000），且已包含扫频全部频点；权威 R_ac 取求解器 `*.sd` 中的 `SL(<W>)`，并与 PyAEDT 值做恒定单位比核对。
   - 3D 实心导体的 `assign_current` 端面必须位于问题域边界（Region ±X 零偏置）；原 `adapter.py` 的 `eddy_current_api_plan` 用 `create_region(Percentage Offset)` + `assign_winding(assignment=[对象名])`，该组合未经真实求解验证且不满足面端子外部端子边界条件（本轮未修改 `adapter.py`）。
   - 电流幅值为峰值相量，损耗为时间平均 → `R_ac = 2·P/I_peak²`；1 kHz 点与 R_dc 吻合到 +0.10% 验证了该约定。
3. **模型 A 未标 `VERIFIED_LIVE` 的原因**：求解与网格自适应均成功，但 100/400 kHz 的 FEM `R_ac/R_dc` 比一维孤立薄板解高 +42–45%，超过预设 20% 解析容差。两个控制算例表明这不是有限长度/端面效应（L=20→40 mm 仅变 −1.0%），而是横截面有限宽度（w/t=10）的边缘/二维场效应；FEM 落在孤立板（2.355）与单面场（4.784）两个一维界之间（400 kHz：3.337）。未导出场图，机理归因属推断。
4. **模型 B 的 `VERIFIED_LIVE` 边界**：表示真实求解完成且所有*适用*后验检查通过（含与单面场 Dowell m=1 参考 −12.6% 在 20% 容差内）；模型 B 没有 ≤10 kHz 点，直流尺度检查记为不适用（`applicable=False`），该约定由模型 A 的 1 kHz 点单独佐证。

## 文件说明

- `maxwell_3d_block_eddy.json` / `.md` — 模型 A 紧凑记录（几何/材料/端子/设置/求解/消息/日志尾部/网格统计/自适应 pass/原始 `.sd` 报告量与值/PyAEDT 值/解析对照/后验检查/删除文件清单）。
- `maxwell_3d_two_foils.json` / `.md` — 模型 B 同上。
- `maxwell_3d_block_length40_control_100khz.json`、`maxwell_3d_block_thin_control_1p6mhz.json` — 控制算例（与主记录同一 schema）。
- `maxwell_3d_block_eddy_coarse_100khz.json` — 粗网格探索探针紧凑记录。
- `exploratory_failures.json` — 真实失败（外部端子必须位于域边界）与观察记录。
- `session_cleanup_manifest.json` — 会话内所有被删临时目录的逐文件大小/SHA-256 清单。
- `SHA256SUMS.txt` — 本目录所有紧凑交付文件（JSON/MD）的 SHA-256 清单。
- 仓库内**没有** `.aedt`、`.aedtresults`、`.ms`、`.profile`、`.sd`、网格或场文件。

## 复现（CLI 示例）

```powershell
# 模型 A（4 频点，100 kHz 为扫频点，400 kHz 自适应）
python -m planarmag.solvers.maxwell.live_benchmark --model A `
  --workdir D:\Temp\19863\opencode\maxwell_live_<timestamp> --out-prefix maxwell_3d_block_eddy `
  --freqs 1000,10000,100000,400000 --adaptive-freq 400000 --max-passes 12 --percent-error 1.0 `
  --percent-refinement 25 --skin-depth-mm 0.105 --tri-max-mm 1.0 --cleanup
# 模型 B（两片反向电流，0.2 mm 间隔）
python -m planarmag.solvers.maxwell.live_benchmark --model B `
  --workdir D:\Temp\19863\opencode\maxwell_live_<timestamp> --out-prefix maxwell_3d_two_foils `
  --freqs 100000,400000 --adaptive-freq 400000 --max-passes 12 --percent-error 1.0 `
  --percent-refinement 25 --skin-depth-mm 0.105 --tri-max-mm 1.0 --cleanup
# 离线单测
python -m unittest tests.test_maxwell_live_benchmark -v
```
