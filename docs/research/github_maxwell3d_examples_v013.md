# GitHub 上 PyAEDT 做 Maxwell 3D EddyCurrent 的实际脚本核对（v0.1.3）

- **调研日期**：2026-12-28（GitHub 元数据/文件为当日 UTC 快照；在线文档为当日读取）
- **目标**：为 PM-DOS `M08_Maxwell3D` 的 Maxwell 实跑寻找并核对可验证的公开 API 参考，重点是 **PyAEDT / `ansys.aedt.core` 1.9.0 + AEDT 2026 R1 + Maxwell 3D EddyCurrent** 的导体电流激励、涡流/矩阵设置、`SolidLoss`/`OhmicLoss` 类损耗读取与非图形运行
- **任务边界**：只读检索 GitHub、官方文档与本地已安装 PyAEDT 源码；**未启动 AEDT、未运行任何第三方代码、未执行任何 Maxwell 求解、未修改任何代码/配置、未 git commit/push**；只新增本文档
- **证据标签**：`[源码]` = 本轮实际读取的 GitHub 文件行号或本地 1.9.0 源码；`[官方文档]` = 本轮实际读取的 Ansys/PyAEDT 在线页面；`[三方实测]` = 公开仓库作者自己记录的实机结果（**非本机复现**）；`[推断]` = 由源码/文档推出但未实测；`UNVERIFIED` = 公开材料无法确认；`UNKNOWN` = 连可推断依据都不足

**版本口径**：PyAEDT 1.9.0 于 2026-10-10 发布（PyPI JSON：`1.9.0`，上传 `2026-10-10T15:36:41Z`，`Requires-Python <4,>=3.10`；GitHub Release `v1.9.0` 发布 `2026-10-10T16:43:53Z`；tag commit `5b5b7f59d8835eec15974060f3f658f2fa0ad46b`）。PyAEDT 版本化文档 `https://aedt.docs.pyansys.com/version/1.9/` 可访问（`HEAD 200`），`version/stable/` 当前为 1.12.x；`version/1.9.0/` 为 404。本机仍未做任何 Maxwell 建模/求解（0 次）。

---

## 0. 结论速览

1. **没有找到任何公开仓库显式锁定“PyAEDT 1.9.0 + AEDT 2026 R1 + Maxwell 3D EddyCurrent”并给出实跑记录。** 公开、可运行的 3D 涡流代码集中在四类，全部不是本机组合：
   - **Ansys 官方示例** `ansys/pyaedt-examples` @ `0009b3e`：面向 PyAEDT main，`AEDT_VERSION="2027.1"`、`NG_MODE=False`；
   - **Ansys 官方电子变压器工具包** `ansys/ansys-pyetk` @ `d513c96`：活跃维护，`solution_type="EddyCurrent"` + 矩阵/约简 + 损耗报告/场图，但 `pyaedt` 未锁版本，读取的 workflow 文件中未见 `analyze` 调用；
   - **第三方工程** `smarley2/AnsysPyAEDT` @ `455d7c5`：**最有价值的踩坑记录**；兼容矩阵记录 `pyaedt 1.2.0` + AEDT 2025 R2 Commercial 实测通过，2026-08-18 有 3D AC Magnetic 实机损耗/矩阵/收敛证据；
   - **第三方库** `WurthElektronik/Ansyas` @ `15242a6`（Würth Elektronik，MAS→Maxwell 3D 变压器，**只做 L/R/Z 矩阵，无损耗**）与 `Charlies993/PyECSim` @ `4eb3e29`（3D 涡流平面线圈 NDT，**锁 PyAEDT 0.15 + AEDT 2024 R1**）。
2. **唯一完整的官方“3D EddyCurrent 建模→求解→损耗读数”示例是 `examples/low_frequency/multiphysics/maxwell_icepak.py`**：`solution_type="EddyCurrent"` → `assign_coil` + `assign_winding(is_solid=False, current=…)` + `add_winding_coils` → `SourceACMagnetic`/`MatrixACMagnetic` + `assign_matrix` → `create_setup` + `Frequency/MaximumPasses/PercentError/MinimumConvergedPasses` → `analyze_setup("Setup1")` → `create_report(expressions="StrandedLossAC")` → `report.get_solution_data()` → `get_expression_data(formula="magnitude")`。该脚本把损耗值除以 1000 后按 W 打印，间接表明默认取回单位很可能是 **mW**（仍需用 `units_data` 或 `convert_to_SI=True` 核对，属 `UNVERIFIED`）。
3. **损耗表达式必须区分“报告量”与“场量”**：
   - **报告 Loss 类**（AEDT 2025 R2 实测可枚举，`smarley2`）：`CoreLoss`、`SolidLoss`、`PerWindingSolidLoss(<w>)`、`StrandedLoss`、`StrandedLossAC`、`StrandedLossR`。PyETK 报告用 `["CoreLoss","SolidLoss"]` 与 `["StrandedLoss","StrandedLossAC"]`；Ansys Help 定义 `StrandedLossAC = StrandedLoss + 交流邻近/趋肤涡流损耗`（Litz 线模型）。
   - **场量**：`OhmicLoss`（原生 `FieldsReporter.EnterQty("OhmicLoss")`，体积分/导出网格）或 PyAEDT 场图的 `quantity="Ohmic_Loss"`（PyETK）。Ansys Help 2024 R2 “Loss Quantities” 页（本轮直接读取）把 Ohmic loss 定义为导体中的焦耳损耗密度场，并注明 `EmLoss` 在 2D/3D 涡流求解器中合并欧姆/介电/磁滞损耗与 Litz 的 `StrandedLossAC`；Ansys Help 2025 R2 “Getting Started with Maxwell 3D AC Magnetic (Eddy Current) Problem” PDF 的检索摘要写明 AC Magnetic 的总欧姆损由 Field Calculator 对欧姆损耗密度做体积分求得（PDF 未直接打开，仅检索摘要）。
   - **`post.create_report` / `get_solution_data` 直接请求 `"OhmicLoss"` 没有可靠证据**（`sduwby/AnsysAgent` 的 `["CoreLoss","OhmicLoss"]` 属电机瞬态写法，且该仓库还有多处与 1.9.0 不符的旧参数）；`tbarcha-yek` 的 2026 R1.4 原生脚本只用 `FieldsReporter.EnterQty('OhmicLoss')`，没有报告表达式 `OhmicLoss`。
4. **1.9.0 的 `assign_matrix` 仍无字面键 `"EddyCurrent"`**：[源码] `maxwell.py` L473–486 分派表只含 `ElectroStatic/ACConduction/DCConduction/Magnetostatic/ACMagnetic("AC Magnetic")/ACMagneticAPhi`；[官方文档] 1.9 API 页 “Supported solution types” 同样不含 EddyCurrent。另一方面，官方 `choke.py`/`maxwell_icepak.py` 与 PyETK 都在 `solution_type="EddyCurrent"` 下调用 `assign_matrix`，说明在它们面向的新版 AEDT 上运行期 `m3d.solution_type` 大概率为 `"AC Magnetic"`；`smarley2` 在 2025 R2 上绕过 PyAEDT 直接调原生 `MaxwellParameterSetup.AssignMatrix`。**在 1.9.0 + 2026 R1 上，构造后必须先打印 `m3d.solution_type` 实测**，它同时影响 `assign_matrix`、`join_series/join_parallel` 和 `eddy_effects_on` 的位移电流分支（见 §4.9）。
5. **`is_solved` 不足以判定求解成功**：[三方实测] `smarley2` 在 2025 R2 记录：3D 涡流求解子进程 `3dedy` 在第一个自适应 pass 后退出（`Engine Detected Error`），轮询看到“没有求解在运行”即记为成功并发布了 1-pass 损耗，但全部矩阵项为 NaN；`Setup.is_solved` 在该坏求解上仍为 `True`。应联合使用 `setup.get_profile()[setup].status == "Normal Completion"`、`export_convergence(...)` 的逐 pass 误差表、`odesktop.GetMessages(project, design, 0)` 与结果数值检查。
6. **非图形运行与桌面清理**：官方 3D 涡流示例全部 `NG_MODE=False`（GUI）；`non_graphical=True` 的真实用例主要是 2D 的 `smoke_eddy_current.py`。`smarley2` 记录 `new_desktop=True + close_on_exit=False` 在初始化失败时会遗留无主 `ansysedt.exe`，且 `release_desktop()` 报成功后进程仍存活占 license seat（2025 R2 实测），需要按 PID 复查/终止。
7. 本轮**实际读取了 20 个仓库**的代码或文档（见 §2）；其中真正的 PyAEDT（`ansys.aedt.core`）3D 涡流脚本/工具 **5 个**（官方 examples、PyETK、smarley2、Ansyas、PyECSim[旧版]），原生 AEDT 3D 涡流脚本 **2 个**（tbarcha-yek、ML_MFT），其余为 2D/瞬态电机/静电场/仅几何/纯文档/旧 API 或名不副实的噪声。

---

## 1. 检索范围、方法与命中噪声

- **只读辅助**：`D:\Temp\19863\opencode\gh_search2.py`（仓库搜索）、`gh_code2.py`（本轮临时新增的代码搜索，可设 per_page 并分页打印）、`gh_meta.py`（repo 元数据 / tree / raw，带 Contents API 回退）、`gh_grep.py`（按行检索）。凭据经 `git credential fill` 取得，未落盘、未打印。
- **仓库检索（部分）**：`maxwell3d eddycurrent`、`pyaedt eddy current`、`pyaedt maxwell`、`ansys aedt maxwell python`、`maxwell 3d eddy current python`、`aedt maxwell3d`、`pyaedt planar transformer`、`maxwell ohmic loss pyaedt`、`pyaedt pushed:>2026-09-01`、`maxwell pyaedt pushed:>2026-06-01`、`aedt maxwell pushed:>2026-09-01`、`ansys maxwell python pushed:>2026-09-01`、`pyaedt transformer`。
- **代码检索（部分，除注明外均带 `language:python`）**：`Maxwell3d EddyCurrent`（48 命中）、`assign_current EddyCurrent`（32）、`add_eddy_current_sweep`（14）、`SolidLoss Maxwell3d`（11）、`OhmicLoss EddyCurrent`（880，噪声很大）、`non_graphical Maxwell3d`（117）、`assign_current_density_terminal`（6）、`MatrixACMagnetic`（13）、`eddy_effects_on`（34）、`StrandedLossAC`（97）、`PerWindingSolidLoss`（19）、`add_winding_coils`（42）、`assign_current swap_direction`（25）、`SolidLoss get_solution_data`（10）、`Ohmic_Loss AC Magnetic`（24）、`report_category AC Magnetic`（44）、`SolidLoss StrandedLoss`（9）、`Maxwell3d create_report`（28）、`Maxwell3d get_solution_data`（32）、`pyaedt==1.9 language:text`（1）、`pyaedt 1.9.0 language:text`（7）、`2026.1 pyaedt`（180）。
- **命中噪声类型（逐条已核实，见 §2、§3.8）**：
  1. **同名不同维数**：`agentic-simulation-lab/smoke_eddy_current.py` 文件名叫 eddy current，实际是 `Maxwell2d` + `SolutionsMaxwell2D.EddyCurrentXY`；
  2. **2D / 瞬态电机**：`maxwell_3_phase_cable.py`、`transformer_inductance.py` 是 2D；`AI-RICE/MachineDesign`、`ansys/magnet-segmentation-toolkit` 是 Time 域瞬态（`primary_sweep_variable="Time"`）的 `SolidLoss`；
  3. **文档/提示词当脚本**：`ansys/pyaedt-mcp/contexts.py` 是给 MCP/LLM 的 Markdown 代码片段集合，不执行、不当测试用例；
  4. **名不副实**：`hmp30072003-byte/skill-pyaedt-maxwell-winding-setup` 的 `build_maxwell_winding.py` 从未 import/调用 PyAEDT，只用 `importlib.util.find_spec("ansys")` 判断 backend 名，输出硬编码公式的损耗/温升；
  5. **旧 API**：`QY7/Power_toys` 用 `pyaedt.Maxwell3d(projectname=…, designname=…, specified_version=…, new_desktop_session=…)`、`analyze_all()`；`Charlies993/PyECSim` 锁 PyAEDT 0.15；`sduwby/AnsysAgent` 用 `assign_coil(input_object=…)`、`assign_winding(current_value=…)` 等 1.9.0 不存在的关键字；
  6. **打开既有工程 / 仅前处理**：`examples/.../transformer.py` 下载并打开已有 `.aedtz`，只设材料铁损模型；`DerekLF/CoupledCoilAnsysMaxwell` 只画螺旋线圈+`assign_coil`，无求解、无损耗；
  7. **合成数据**：`mohamanaboubakar18/Ansys_Transformer_Simulation` 的 `post_traitement_ansys.py` 在 CSV 少于 4 个 pass 时用 `np.exp/np.cos` 生成“收敛曲线”和铁损（L41–55），不能作为证据或代码参考。

---

## 2. 仓库/文件核对总表（20 个仓库，2026-12-28 读取）

> `pushed` 为 GitHub `GET /repos/{owner}/{repo}` 的 `pushed_at`（UTC）；“查看 commit”是读取文件所用的默认分支 HEAD 完整 SHA（或指定 tag）。许可来自 GitHub API `license.spdx_id`；“无”表示 API 为 `null`（默认保留所有权利，只读引用，不复制代码）。

| # | 仓库（URL） | 许可 | pushed（UTC） | 查看 commit（HEAD/日期） | 本轮实际读取的代码/文件 | 性质判定 | 3D 涡流相关度 |
|---|---|---|---|---|---|---|---|
| 1 | [ansys/pyaedt-examples](https://github.com/ansys/pyaedt-examples) | MIT | 2026-12-28T03:40:00Z | `0009b3e49015c85650b260193c3e1acd346ad04a`（2026-12-25） | `low_frequency/multiphysics/maxwell_icepak.py`、`team_problem/bath_plate.py`、`team_problem/asymmetric_conductor.py`、`magnetic/choke.py`、`motor/aedt_motor/transformer.py`（另看 `maxwell_3_phase_cable.py`、`transformer_inductance.py`） | 官方真实示例（PyAEDT main，AEDT 2027.1） | ★★★ 建模→求解→损耗/场后处理最全；`choke.py` 无 analyze |
| 2 | [ansys/pyaedt](https://github.com/ansys/pyaedt) | MIT | 2026-12-27T21:14:45Z | `v1.9.0` = `5b5b7f59d8835eec15974060f3f658f2fa0ad46b`；main `295d80d5be3d0be5dbb724b8ab1814229084dc84` | `tests/system/general/test_maxwell_3d.py` @ `v1.9.0`；本地 1.9.0 源码 `maxwell.py`、`constants.py`、`aedt_constants.py`、`design_solutions.py`、`solve_setup.py`、`setup_templates.py`、`analysis.py`、`design.py`、`desktop.py`、`post/common.py`、`report/common.py`、`solution_data.py`、`maxwell_boundary.py`、`mesh.py` | 官方源码/系统测试 | ★★★ 1.9.0 签名的唯一权威；测试覆盖激励/矩阵/setup |
| 3 | [ansys/ansys-pyetk](https://github.com/ansys/ansys-pyetk) | Apache-2.0 | 2026-12-27T21:06:25Z | `d513c9630a547163a020e1fd29aa022741de2873`（2026-12-22） | `electronic_transformer/backend/workflows/setup.py`、`post_processing.py`、`winding.py`、`backend/api.py`、`run_backend.py`、`pyproject.toml`、`ui/actions.py`（grep） | 官方真实工具包（PyAEDT 未锁版本） | ★★★ 平面/电子变压器：EddyCurrent setup、约简矩阵、损耗/场报告命名 |
| 4 | [smarley2/AnsysPyAEDT](https://github.com/smarley2/AnsysPyAEDT) | Apache-2.0 | 2026-10-27T14:05:45Z | `455d7c5ab2d11287dec30546d100e72702e7f505`（2026-09-08） | `adapters/pyaedt/maxwell3d.py`、`live_app.py`、`solve_watch.py`、`desktop_cleanup.py`、`gateway.py`、`simulation/result_expressions.py`、`simulation/maxwell_plan.py`、`simulation/plan_builder.py`（grep）、`compatibility/aedt-matrix.yml`、`docs/development/m8a-live-solve-evidence.md`、`m8b-results-evidence.md` | 第三方真实工程；兼容矩阵 `pyaedt 1.2.0` + AEDT 2025.2 实测 | ★★★ 损耗读取/单位/收敛/求解判决/桌面清理最有价值 |
| 5 | [WurthElektronik/Ansyas](https://github.com/WurthElektronik/Ansyas) | MIT | 2026-06-10T07:43:24Z | `15242a639832dd9167c278a76b973047b2525996`（2026-04-15） | `src/Ansyas/backends/ansys/solver.py`、`excitation.py`、`meshing.py`、`src/Ansyas/ansyas.py`、`outputs.py`、`tests/test_integration_ansys.py`、`pyproject.toml`、`requirements.txt` | 第三方真实库（依赖 `pyaedt` 未锁版本） | ★★ 3D 涡流矩阵/扫频/skin-depth；**无损耗**，部分调用已落后 1.9 |
| 6 | [Charlies993/PyECSim](https://github.com/Charlies993/PyECSim) | MIT | 2025-09-18T03:57:31Z | `4eb3e29c74bee65612042e90cef2ded459460d54` | `simulation_loader.py`、`example.py`、`README.md` | 第三方真实脚本；README 锁 PyAEDT 0.15 + AEDT 2024 R1 | ★ 3D 涡流平面线圈 NDT；API 漂移，不可直接照搬 |
| 7 | [tbarcha-yek/Planar-Magnetics-Studio](https://github.com/tbarcha-yek/Planar-Magnetics-Studio) | **无** | 2026-12-25T06:06:42Z | `a28446f43d6a5595dcf5095c7f1c9791422c62cb` | `MAXWELL_2026.md`、`maxwell_tests/foil_circuit/04_check_foil_loss.py`、`maxwell_tests/rlc_validation/_maxwell.py`（grep）、`planar_magnetics_maxwell.py`（grep） | 原生 AEDT IronPython 脚本，**非 PyAEDT** | ★★ 2026 R1.4 命名与 `OhmicLoss` 场积分旁证；无许可只读 |
| 8 | [Schwalbe262/ML_MFT](https://github.com/Schwalbe262/ML_MFT) | **无** | 2023-02-15T15:21:04Z | `162a4478c3192c86d515b317c633f5fc5f3d788e` | `core_type/solid_model/run_ansys_ref.py`（grep） | 原生 AEDT 脚本模板（2023） | ★ 原生 `EddyCurrent`+`AssignCoilTerminal`+`OhmicLoss` 体积分命名表达式 |
| 9 | [Charlie-Wang-03/agentic-simulation-lab](https://github.com/Charlie-Wang-03/agentic-simulation-lab) | Apache-2.0 | 2026-10-12T13:06:39Z | `715684d49065a8452ef6bebb7ccda804be8a773b` | `benchmarks/electromagnetics/cases/smoke_eddy_current.py` | 真实可运行 PyAEDT 脚本，但 **Maxwell 2D** | 噪声（2D）；可借 FieldsReporter 导出 `OhmicLoss` 写法 |
| 10 | [QY7/Power_toys](https://github.com/QY7/Power_toys) | **无** | 2023-08-14T10:26:20Z | `807c00d3e82b426da6179d6f554382b885894e03` | `power_toys/components/transformer/tranformer.py`（grep） | 真实脚本但 PyAEDT 0.x 旧 API | 噪声（不兼容 1.9.0） |
| 11 | [sduwby/AnsysAgent](https://github.com/sduwby/AnsysAgent) | **无** | 2026-09-06T16:45:27Z | `5c56ad13076cacd047a32c8182127795e201aeb6` | `tools/maxwell_tools.py`、`tools/result_tools.py`（grep/节选） | 真实代码但电机/瞬态中心，多个旧关键字 | 噪声（不可靠；`OhmicLoss` 报告未验证） |
| 12 | [ansys/pyaedt-mcp](https://github.com/ansys/pyaedt-mcp) | Apache-2.0 | 2026-12-27T21:03:51Z | `f41f484a787a338b98b713848791a2e17249b0aa` | `src/ansys/aedt/mcp/contexts.py`（grep） | 文档/提示词，不是可运行脚本 | 噪声（文档） |
| 13 | [hmp30072003-byte/skill-pyaedt-maxwell-winding-setup](https://github.com/hmp30072003-byte/skill-pyaedt-maxwell-winding-setup) | MIT | 2026-12-12T14:09:52Z | `6b1e793a641d276182f02ae8f323d618f0d44a60` | `.agents/skills/pyaedt-maxwell-winding-setup/scripts/build_maxwell_winding.py` | **伪 PyAEDT**（无 ansys 调用，硬编码损耗公式） | 噪声 |
| 14 | [DerekLF/CoupledCoilAnsysMaxwell](https://github.com/DerekLF/CoupledCoilAnsysMaxwell) | **无** | 2026-09-03T15:03:41Z | `da5b8cffcf4c2791708ade0c71f6cf87283a2cbf` | `3.1.1 Single Coil Python script.py`（grep/节选） | 真实 PyAEDT 但仅几何+`assign_coil` | 噪声（无求解/损耗） |
| 15 | [AI-RICE/MachineDesign](https://github.com/AI-RICE/MachineDesign) | MIT | 2026-12-21T12:32:43Z | `47cd379e5409a71693a16bcba8c0441c4f54c36e` | `machine_design/designs/computation.py`（grep） | 真实 `Maxwell2d` 瞬态电机 | 噪声（2D/瞬态 `SolidLoss`） |
| 16 | [ansys/magnet-segmentation-toolkit](https://github.com/ansys/magnet-segmentation-toolkit) | MIT | 2026-12-28T00:20:46Z | `757ca8ad74448d1a85b676bb0aa64307a6edc467` | `backend/workflows/aedt.py`（grep） | 官方工具，Time 域瞬态 | 噪声（瞬态 `SolidLoss`+`units_data` 用法） |
| 17 | [Justin-618/ansys-maxwell-skill](https://github.com/Justin-618/ansys-maxwell-skill) | **无** | 2026-06-12T03:31:02Z | `f64b8c811ad8a514d80c77fa8f51a7d14a96c16a` | `scripts/maxwell_workflow.py`（grep） | 通用 PyAEDT 项目/电机工作流 | 噪声（无涡流/损耗细节） |
| 18 | [geexie/QmQ](https://github.com/geexie/QmQ) | **无** | 2024-12-22T10:08:11Z | `f3468bc3856c25dc847f3cae140c69e91d608b8d` | `m3d.py`（grep） | 真实 PyAEDT，Maxwell3D **ElectroStatic** | 噪声 |
| 19 | [kkkk-rapper/Ansys_cc](https://github.com/kkkk-rapper/Ansys_cc) | **无** | 2026-05-14T05:10:32Z | `14e3ff4c800c91b00f3921423fba5fe42a9754f8` | `aedt_ops.py`（grep） | 真实 PyAEDT，ElectroStatic 石英晶体 | 噪声（但有一条 `get_solution_data` 逐条查询经验） |
| 20 | [mohamanaboubakar18/Ansys_Transformer_Simulation](https://github.com/mohamanaboubakar18/Ansys_Transformer_Simulation) | **无** | 2026-11-01T01:31:10Z | `50b602b8635b6e2d31d561ebea8ab0a4abfe7b9a` | `scripts_python/post_traitement_ansys.py`（grep） | 仅 CSV+matplotlib 后处理，含合成收敛/损耗补数 | 噪声/不可用 |

> 另有仅看 tree/元数据、**未计入 20 个**的仓库：`14122-adj/Maxwell-skills`（Unlicense，电机建模为主，代码搜索命中 `SolidLoss/StrandedLoss` 于 `run_motor.py` 等但未深读）、`mkxia57/hatlab_aedt`（HFSS 特征模）、`iam-vuvandat/3D-MBGRN`（电机+原生脚本）、`yhrYHR0216/maxwell-pyaedt-simulator`（仅 2D transient 与 3D magnetostatic 模板，无 eddy current）、`LaplaceYoung/ansys-aedt-mcp`（PolyForm-Noncommercial-1.0.0，前序文档已读）、`DerekLF` 之外还有若干仅有 2D/3D 电机的仓库未列入。

---

## 3. 逐仓库代码事实（只引用行号与短表达式，不复制第三方代码块）

### 3.1 ansys/pyaedt-examples @ `0009b3e`（MIT）— 官方示例库

所有读到的 `low_frequency` 示例顶部均为 `AEDT_VERSION = "2027.1"`、`NG_MODE = False`（`maxwell_icepak.py` L33–34、`choke.py` L28–29、`asymmetric_conductor.py` L29–31、`bath_plate.py` L28–30）。版本号高于本机 2026 R1，且默认打开 GUI；调用顺序可参考，版本与 `non_graphical` 必须替换。

**`examples/low_frequency/multiphysics/maxwell_icepak.py`（3D EddyCurrent + 求解 + 损耗，★最完整）**

- L22–25 导入 `MatrixACMagnetic, SourceACMagnetic`；L64–70 `Maxwell3d(project=…, design="1 Maxwell", solution_type="EddyCurrent", version=AEDT_VERSION, non_graphical=NG_MODE)`（未传 `new_desktop`、未传 `close_on_exit`）。
- L86–96 用 `create_rectangle(orientation="XZ"…)` + `sweep_around_axis(axis=Axis.Z)` 建线圈/铁芯圆环，`create_region(pad_percent=[20,20,20,20,500,100])`；L88 `create_rectangle(…, name="Coil_terminal")` 做线圈端子 sheet。
- L133–141 从 `copper` 复制 `copper_litz`：`stacking_type="Litz Wire"`、`wire_diameter="0.08mm"`、`wire_type="Round"`、`strand_number=24`；`assign_material(region, "vacuum")`、`(coil, "copper_litz")`、`(core, "ferrite")`。
- L149–154：`turns=20`、`wire_current=0.5`；`assign_coil(["Coil_terminal"], conductors_number=turns, name="Coil_terminal")`；`assign_winding(is_solid=False, current=wire_current*turns, name="Winding1")`；`add_winding_coils(assignment="Winding1", coils=["Coil_terminal"])`。
- L161–162 `mesh.assign_length_mesh(["Core"], maximum_length=15, maximum_elements=None, name="Inside_Core")`、`["Coil"]` 同理 `maximum_length=30`。
- L170–172 `cu_litz.conductivity.add_thermal_modifier_free_form("1.0/(1.0+0.00393*(Temp-20))")`；`modeler.set_objects_temperature(["Coil"], ambient_temperature=22)`。
- L182–188 `SourceACMagnetic(name="Winding1")` → `MatrixACMagnetic(signal_sources=sources, matrix_name="Matrix1")` → `matrix = m3d.assign_matrix(matrix_args)`。
- L197–201 `setup = m3d.create_setup(name="Setup1")`；`setup.props["Frequency"]="150kHz"`、`MaximumPasses=4`、`PercentError=0.5`、`MinimumConvergedPasses=2`；**本示例未调用 `setup.update()`**。
- L207 `m3d.analyze_setup("Setup1")`（未看返回值、未查 `is_solved`、未查消息）。
- L222–228 `report = m3d.post.create_report(expressions="Matrix1.R(Winding1,Winding1)")` → `solution = report.get_solution_data()` → `solution.get_expression_data(formula="magnitude")[0][0]`；`report_loss = m3d.post.create_report(expressions="StrandedLossAC")` → 同样取 `[0][0]`。
- L246/L358 以 `em_loss / 1000` 打印为 W（返回值的默认显示单位是 mW 的间接证据）；L347–354 温度反馈后同一表达式改取 `[1][0]`（同一 report 的第二个 variation）。
- L255–364 Icepak 双向耦合；L363–364 `ipk.save_project()`、`ipk.release_desktop()`。本文件没有单独的 Maxwell 侧 `save_project()`；PM-DOS 适配器必须自行保存工程。

**`examples/low_frequency/team_problem/bath_plate.py`（TEAM 3，3D 涡流，从零建模 + 参数化求解）**

- L47–55 `Maxwell3d(project=…, design="TEAM_3_Bath_Plate", solution_type=SolutionsMaxwell3D.ACMagnetic, version=AEDT_VERSION, non_graphical=NG_MODE, new_desktop=True)`；`model_units="mm"`。
- L69–70 `mat = m3d.materials.add_material(name="team3_aluminium"); mat.conductivity = 32780000`（注意：直接赋值、未调用 `mat.update()`）；L76 `create_air_region(x_pos=100, …, z_neg=100)`。
- L82–94 建 `LadderPlate` 并 `subtract(blank_list="LadderPlate", tool_list=["CutoutTool1","CutoutTool2"], keep_originals=False)`。
- L112–137：`create_cylinder` 建 `SearchCoil`（半径 40、高 20）与孔 `Bore`（半径 20），`subtract`，`section(assignment="SearchCoil", plane="YZ")`，`separate_bodies`，`delete("SearchCoil_Section1_Separate1")`；然后对截面 sheet 施加 `assign_current(assignment=["SearchCoil_Section1"], amplitude=1260, solid=False, name="SearchCoil_Excitation")`（**3D 中对截面对象名施加绞线电流**，不是端面）。
- L154–158 `setup = m3d.create_setup(name="Setup1")`；`props["Frequency"]="200Hz"`、`HasSweepSetup=True`、`MaximumPasses=1`；`setup.add_eddy_current_sweep(sweep_type="LinearStep", start_frequency=50, stop_frequency=200, step_size=150, clear=True)`。
- L165–174 `eddy_effects_on(["LadderPlate"], enable_eddy_effects=True, enable_displacement_current=True)`；`eddy_effects_on(["SearchCoil"], enable_eddy_effects=False, enable_displacement_current=True)`（注释说 stranded 线圈忽略涡流设置）。
- L181–198 `param = m3d.parametrics.add(variable="Coil_Position", start_point=-20, end_point=0, step=20, variation_type="LinearStep", name="CoilSweep")`；`param["SaveFields"]=True`、`param["CopyMesh"]=False`、`param["SolveWithCopiedMeshOnly"]=True`；`m3d.save_project()`；`param.analyze(cores=NUM_CORES)`（**求解走 optimetrics 对象，不是 `m3d.analyze`**）。
- L279–286 `create_fieldplot_surface(assignment=ladder_plate.faces, quantity="Mag_J", intrinsics={"Freq":"50Hz","Phase":"0deg"}, plot_name="Mag_J")`；L292–293 `save_project()`、`release_desktop()`。无损耗报告。

**`examples/low_frequency/team_problem/asymmetric_conductor.py`（TEAM 7，3D 涡流，从零建模 + `m3d.analyze`）**

- L49–56 `solution_type=SolutionsMaxwell3D.ACMagnetic`、`new_desktop=True`；L69–79 `create_setup("Setup1")`、`Frequency="200Hz"`、`HasSweepSetup=True`、`add_eddy_current_sweep(sweep_type="SinglePoints", start_frequency=50, units="Hz", clear=True)`、`UseHighOrderShapeFunc=True`、`PercentError=0.4`（设置顺序：先 add sweep 再写 props）。
- L157 `assign_current(assignment="Coil_Section1", amplitude="Coil_Excitation", solid=False)`（振幅为设计变量名称字符串）。
- L482 `m3d.analyze(cores=NUM_CORES)`；L491–503 `create_fieldplot_surface(… quantity="Mag_J"/"Mag_B"/"Mesh", intrinsics={"Freq":"200Hz","Phase":"0deg"})`；L509–510 `save_project()`、`release_desktop()`。

**`examples/low_frequency/magnetic/choke.py`（3D EddyCurrent + 矩阵 + 扫频，但没有 analyze）**

- L49–51 `solution_type="EddyCurrent"`、`new_desktop=True`。
- L165–210 `get_object_faces(...)` 取面；`assign_current(assignment=[face_in], amplitude=1000, phase="0deg", swap_direction=False, name="phase_1_in")`、对面 `swap_direction=True`；三相 `phase` 用 `"0deg"/"120deg"/"240deg"`，每相 in/out 各一个 Current 边界。
- L217–218 `SourceACMagnetic(name=cs1_in.name)` 等（只取 in 侧作为矩阵 signal source）；`MatrixACMagnetic(signal_sources=…, matrix_name="current_matrix")`。
- L253/260 `create_setup("MySetup")`；`add_eddy_current_sweep(sweep_type="LinearCount", start_frequency=100, stop_frequency=1000, step_size=12, units="kHz", clear=True)`；**文件内没有 `analyze`/`analyze_setup` 调用**（只用后面场图/报告前序设置）。

**`examples/low_frequency/motor/aedt_motor/transformer.py`（平面变压器，但打开已有工程、不求解）**

- L42–52 下载 `Ex2-PlanarTransformer_2023R2.aedtz` 与 `mf3_25kHz.csv` 等；L73–79 `Maxwell3d(project=aedt_file, design="02_3D eddycurrent_CmXY_for_thermal", version=AEDT_VERSION, new_desktop=True, non_graphical=False)`（未显式指定 `solution_type`）。
- L87–105 `mat = m3d.materials.add_material("newmat")`；`m3d.materials[mat.name].set_coreloss_at_frequency(points_at_frequency=pv, coefficient_setup="kw_per_cubic_meter", core_loss_model_type="Power Ferrite")`；`get_core_loss_coefficients(...)`；L109–110 `save_project()`、`release_desktop()`。无几何/激励/求解/损耗读数；可借“铁损材料模型设置”的调用形状。

**2D 示例（不计入 3D 涡流）**：`general/maxwell_3_phase_cable.py` L46–51 `Maxwell2d` + `solution_type="AC MagneticXY"`；L141–145 `m2d.assign_winding(assignment=phase_a.name, current=200, name="PhaseA")`（2D 可直接传对象名）；L155–166 `SourceACMagnetic` + `MatrixACMagnetic`；L187 `m2d.analyze_setup(name=setup.name)`。`motor/aedt_motor/transformer_inductance.py` 是 `MagnetostaticXY`，L174–175 `assign_current(assignment=lv, amplitude="Amp_turns", name="LV")` 与 `swap_direction=True`，L182 `analyze_setup(use_auto_settings=False, cores=NUM_CORES)`。

### 3.2 ansys/pyaedt @ `v1.9.0`（MIT）— 官方系统测试与本地同源源码

**`tests/system/general/test_maxwell_3d.py`（v1.9.0，1163 行）**

- L71–80 `m3d_app` fixture = `add_app(application=Maxwell3d)`；`maxwell_versioned = SolutionsMaxwell3D`。
- L135–156 `test_assign_winding`：`assign_winding(face_id)` 无其它参数可为真；`assign_winding(assignment=face_id, current=20e-3)` → `props["Current"] == "0.02A"`；`current="20e-3A"` 原样保留为 `"20e-3A"`；`resistance="1ohm"`、`inductance="1H"`、`voltage="10V"` 原样保留；`name` 可自定义。
- L159–177 `test_assign_coil`：`props["Conductor number"] == "1"`；`polarity="Negative"` → `props["Point out of terminal"] == True`；`name` 可自定义。
- L426–438 `test_eddy_effects_on`：先 `m3d_app.solution_type = maxwell_versioned.Transient`；无导体时 `eddy_effects_on(box1, enable_eddy_effects=True)` 抛 `AEDTRuntimeError("No conductors defined in active design.")`；box1 设铜后对 box1 开启返回 True、`oboundary.GetEddyEffect(box1.name)` 为真而 box2 为假；对 `[box1.name]` 关闭后两者都为假。
- L441–445 `test_set_core_losses`：`m3d_app.solution_type = maxwell_versioned.EddyCurrent`；建 `material="Material_3F3"` 的 box；`set_core_losses(["my_box"])` 与 `set_core_losses(["my_box"], True)` 均为真。
- L484–504 `test_assign_matrix_ac_magnetic`：`solution_type = SolutionsMaxwell3D.ACMagnetic`；两铜 box 的 `top_face_z` 各 `assign_current(amplitude=1, name="Current1/2")`；`bottom_face_z` 各 `assign_current(amplitude=1, name="Current3/4", swap_direction=True)`；`SourceACMagnetic(name=current1.name)` ×2 → `MatrixACMagnetic(signal_sources=[…])` → `m3d_app.assign_matrix(matrix_args)` 返回 `MaxwellMatrix` 且 `matrix.signal_sources[i].name` 对应。**测试没有用 `EddyCurrent` 字面值调用 `assign_matrix`**。
- L758–767 `test_assign_current_density_terminal`：`assign_current_density_terminal(box.faces[0], density_name)` 为真；同名重复赋值抛 `AEDTRuntimeError`；`assign_current_density_terminal([box.faces[0], box.faces[1]], "current_density_t_2")` 为真；切到 `Transient` 后对 `box.faces[0]` 再赋（新名字）抛 `AEDTRuntimeError`。
- L1041–1051 `test_solution_types_setup`：`m3d_app.solution_type = maxwell_versioned.EddyCurrent` 后 `create_setup(setup_type=m3d_app.solution_type)` 为真、可 `setup.delete()`；其后还对 `Transient/ElectroStatic/DCConduction/ACConduction/ElectricDCConduction/ElectricTransient` 做同样测试。
- L201–209 `test_expression_cache`：`create_setup()` 后设 `MaximumPasses=12`、`MinimumPasses=2`、`MinimumConvergedPasses=1`、`PercentRefinement=30`、`Frequency="200Hz"`，`setup.update()`，`setup.enable_expression_cache(["CoreLoss"], "Fields", "Phase='0deg' ", True)` 为真（该测试标 `skipif(is_linux)`）。
- L185–197 `test_create_parametrics`：`setup_parametrics.add_calculation(calculation="SolidLoss", ranges={}, report_type="Magnetostatic", solution=m3d_app.existing_analysis_sweeps[0])`。
- L717–756 `test_assign_current_density`：`m3d_app.solution_type = maxwell_versioned.EddyCurrent` 后 `assign_current_density(box.name, "current_density_1", "40deg", current_density_x="3", current_density_y="4")` 等；非法坐标系列/相位单位抛 `ValueError`。

**本地 1.9.0 源码**（`D:\DevTools\Python313\Lib\site-packages\ansys\aedt\core\`）与前序文档核对的 7 个文件 git blob 与 tag `v1.9.0` 一致（`maxwell.py` `9056c16f…`、`generic/constants.py` `b72f9390…`、`generic/aedt_constants.py` `93ab7f93…`、`visualization/post/common.py` `589d72fc…`、`modules/setup_templates.py` `ef1fd582…`、`application/analysis.py` `073d4c3d…`、`application/design.py` `2e8a1517…`）。本轮补充核对的关键行号见 §4 与附录 B。

### 3.3 ansys/ansys-pyetk @ `d513c96`（Apache-2.0）— 官方电子变压器工具包，★

- **定位**：`pyproject.toml` L6–11 `name="ansys-pyetk"`、`requires-python >=3.12`、`license = "Apache-2.0"`、依赖含 `pyaedt`（**未锁版本**）；是生成电子变压器 Maxwell 3D 模型 + 报告/场图模板的官方工具包。在 `setup.py`、`post_processing.py`、`winding.py`、`api.py`（grep）与 `ui/actions.py`（grep）中没有看到 `analyze(`/`is_solved`/`get_profile`/`get_solution_data`/`export_convergence` 调用；未逐文件检查整个仓库，不能据此断言仓库完全没有求解入口，但读取的部分不能当作“已带求解闭环”的示例。
- **启动** `backend/api.py` L498–505：`Maxwell3d(project=self.properties.active_project, design=self.properties.active_design, version=self.properties.aedt_version.split()[0], non_graphical=self.properties.non_graphical, new_desktop=False, student_version="STUDENT" in self.properties.aedt_version, port=self.properties.selected_process if self.properties.use_grpc else 0)`；`non_graphical` 默认在 L78 设 `False`。
- **`workflows/setup.py`**：
  - L59 `self.__aedt.solution_type = "EddyCurrent"`。
  - L129–140 `setup = self.__aedt.create_setup(name="Setup1")`；随后 `props["MinimumPasses"]=2`、`MaximumPasses=max_num_passes`、`MinimumConvergedPasses=1`、`PercentError=percent_error`、`Frequency=frequency`、`PercentRefinement=30`、`SolveFieldOnly=False`、`SolveMatrixAtLast=True`、`UseIterativeSolver=False`、`RelativeResidual=0.0001`、`HasSweepSetup=frequency_sweep`；**未调用 `setup.update()`**（无 sweep 分支不会再触发 update；依赖 `props` 写入即生效，1.9.0 稳妥写法应补 `update()` 并回读）。
  - L142–150 有 sweep 时 `setup.add_eddy_current_sweep(sweep_type=sweep_type, start_frequency=start_sweep_freq, stop_frequency=stop_sweep_freq, step_size=samples, units="Hz", save_all_fields=True)`；`sweep_type` 由 `Linear→"LinearCount"`、否则 `"LogScale"`（L71–74）。
  - L152–160 `signal_sources = [SourceACMagnetic(name=f"Layer_{n+1}") …]`；`MatrixACMagnetic(signal_sources=signal_sources, matrix_name="Matrix1")`；`self.__aedt.assign_matrix(matrix_args)`。
  - L162–197 `reduce_matrix()`：对串/并侧递归 `self.__matrix.join_series(sources=new_red_list, matrix_name="ReducedMatrix1", join_name=name)` 或 `join_parallel(...)`。
  - L304–324 `mesh.assign_length_mesh(assignment=core.objects_list, maximum_length=mesh_op_sz, maximum_elements=None, name="Core")`；`winding.objects_list` 用 `maximum_length=mesh_op_sz/2`、`name="Layers"`。
- **`workflows/winding.py`**：
  - L162–165 对所有 Litz 绕组对象 `eddy_effects_on(assignment=[obj.name...], enable_eddy_effects=False)`，失败抛 `RuntimeError("Failed to disable eddy effects on Litz windings.")`。
  - L153–158 Litz 材料：`mat.stacking_type="Litz Wire"`、`wire_type="Round"`、`wire_diameter=f"{strand_diameter}mm"`、`strand_number`。
  - L725–737 每层 `assign_winding(assignment=None, winding_type="External", is_solid=layer.conductor.type not in LITZ_TYPES, current=0.0, resistance=0.0, inductance=0.0, voltage=0.0, parallel_branches=1, phase=0, name="Layer_<n>")`。
  - L743–744 每个端子截面 `assign_coil(assignment=value, name=value)`；`add_winding_coils(assignment="Layer_<n>", coils=value)`（**此处 `coils` 传的是单个字符串，不是 list**；1.9.0 签名标注 `coils: list`，是否接受字符串未验证）。
- **`workflows/post_processing.py`（★报告/场量命名参考）**：
  - L79–83 `post.create_fieldplot_surface(assignment=surface_list, quantity="Mag_J", plot_name="J")`；L85–89 `quantity="Ohmic_Loss", plot_name="Ohmic_Loss"`。
  - L92 `set_core_losses(assignment=self.__core.objects_list, core_loss_on_field=True)`；L95–105 场图 `quantity="Mag_B"`、`quantity="Core_Loss"`。
  - L107–110 先 `self.__aedt.save_project()`，再设 `ohmic_plot.folder_settings.scale_settings.log = True; ohmic_plot.folder_settings.update()`（注释：保存工程要在改 log 设置之前）。
  - L172–178 `post.create_report(plot_name="Loss Table", expressions=["CoreLoss", "SolidLoss"], plot_type="Data Table")`。
  - L180–189 `report = post.create_report(plot_name="Stranded Loss", expressions=["StrandedLoss", "StrandedLossAC"], primary_sweep_variable="Freq", plot_type="Rectangular Plot")`；`if not report: raise RuntimeError(...)`。
  - L152–164 漏感表达式用 `CplCoef(Side_x,Side_y)` 与 `L(Side_x,Side_x)*(1-(CplCoef)^2)`；`create_report(plot_name="PyETK Leakage_Inductance", domain="Sweep", expressions=…, primary_sweep_variable="Freq", plot_type="Data Table", context={"Matrix1": "ReducedMatrix1"})`；随后按 `report.traces` 改名/设数字格式。
  - L156–164 对应把 reduced matrix 作为 `context={"Matrix1":"ReducedMatrix1"}` 的官方真实用法。

### 3.4 smarley2/AnsysPyAEDT @ `455d7c5`（Apache-2.0）— 最详细的实机踩坑记录，★

- **定位与版本**：`pyproject.toml` L5–11 `name="pyaedt-inductor-designer"`、`requires-python >=3.10,<3.14`、L23 `aedt = ["pyaedt>=0.27,<2"]`；`compatibility/aedt-matrix.yml` L3–17：`release: "2025.2"`, `edition: commercial`, `status: passed`, `pyaedtVersion: "1.2.0"`（live probe 2026-07-17），`discoveredLimits` 记 “pyaedt 1.2.0 assign_matrix lacks 'AC Magnetic with DC'; adapter uses raw AssignMatrix” 与 “non-graphical SetDesignSettings fails on an empty 2D design; set model depth after geometry”。**不是 1.9.0 实测**；`docs/development/m8b-results-evidence.md` 的 2026-08-18 实机证据（AEDT 2025 R2 Commercial）未在文档中钉死 PyAEDT 版本。
- **`adapters/pyaedt/maxwell3d.py`（3D 主流程，779 行）**：
  - L577–586 启动：`Maxwell3d(project=…, design=…, solution_type=plan.solution_type, version=str(request.release), non_graphical=request.non_graphical, new_desktop=True, close_on_exit=False, student_version=…)`；`simulation/maxwell_plan.py` L26–27 `SOLUTION_TYPE = "EddyCurrent"`、`SOLUTION_TYPE_DC = "AC Magnetic with DC"`。
  - L153–170 启动异常时调用 `release_orphaned_desktops()`（清理失败启动留下的无主桌面进程）。
  - 几何/材料（L173–299）：`_stage_units` `model_units="meter"`；`materials.add_material(spec.name)` 后设 `permeability`（B-H 曲线或标量）、`conductivity`、`mass_density`，`set_power_ferrite_coreloss(cm,x,y)` 不被接受即抛错；`create_polyline(..., cover_surface=True, close_surface=False)` + `sweep_around_axis(name, axis="Z", sweep_angle=360)`。
  - 端子（L301–318）：`create_circle(orientation="YZ", origin=…, radius=…, num_sides=CONDUCTOR_FACETS, name=…)` + `modeler.rotate(name, axis="Z", angle=…)`；注释：端子必须与导体端面完全同面/同分面。
  - 激励（L329–358）：每匝 `app.assign_coil(turn.terminal.name, conductors_number=1, polarity=…, name=f"{turn.name}_Coil")`；每组 `app.assign_winding(assignment=None, winding_type="Current", is_solid=group.is_solid, current=group.current_peak_a, phase=group.phase_deg, name=group.name)`；若 DC 偏置则 `winding.props["DC Current"] = f"{…}A"; winding.update()`；最后 `app.add_winding_coils(assignment=group.name, coils=coil_names)`（`coils` 是 list）。
  - 涡流（L361–368）：solid 绕组 `eddy_effects_on(solid, enable_eddy_effects=True)`；stranded 绕组 `eddy_effects_on(stranded, enable_eddy_effects=False)`；**未显式传 `enable_displacement_current`（用默认 True）**，与官方 3D 示例显式 `False` 不同。
  - 空气域（L371–376）：`create_air_region(pad, pad, pad, pad, pad, pad)`（六个位置参数）。
  - 网格（L379–403）：`app.mesh.assign_initial_mesh_from_slider(level=…, method=…, curvilinear=False, dynamic_surface=False, flex_mesh=False, auto_model_resolution=True)`；`assign_length_mesh(conductors, maximum_length=plan.mesh.conductor_max_length_m, name="ConductorLength")`、`assign_length_mesh([plan.core.name], …, name="CoreLength")`。注释：curvilinear=False 是针对 “AC Magnetic with DC” 实机验证；普通 EddyCurrent 是否可用 True 未说明。
  - Setup（L406–412）：`setup = app.create_setup(name=plan.setup.name)`；`setup.props["Frequency"] = f"{hz:g}Hz"`、`MaximumPasses`、`PercentError`、`setup.update()`。
  - **矩阵（L415–424）：绕过 PyAEDT `assign_matrix`**，直接 `module = app.odesign.GetModule("MaxwellParameterSetup"); module.AssignMatrix([f"NAME:{matrix_name}", entries])`，`entries` 形如 `["NAME:MatrixEntry", "Source:=", group.name]`；注释：PyAEDT `assign_matrix()` 分派表缺少 “AC Magnetic with DC”，而原生调用对两种 3D 求解类型均 live-verified。
  - 报告（L427–430）：`app.post.create_report(expressions=[report.expression], plot_name=report.name)`；`plan_builder.py` L161–170 的表达式是 `Matrix1.R(w,w)`、`Matrix1.L(w,w)`。
  - 校验/求解（L433–445）：`app.validate_simple() != 1` 抛 `RuntimeError("Design validation failed.")`；`analyze_watched(app, plan.setup.name, cancellation=…)` 后用 `app.setup_convergence(plan.setup.name)` 记录收敛摘要。
  - Section sheet（L484–524）：B/J 读取截面必须**在 solve 前**以 `non_model=True` 创建（注释：已求解后再给设计加几何会使解失效）；sheet 名字不能含连字符等 AEDT 拒绝的字符。
- **`adapters/pyaedt/solve_watch.py`（求解监视）**：
  - L48–86：`app.analyze_setup(setup_name, blocking=False)` 启动；`time.sleep(2)` 轮询 `app.are_there_simulations_running`（**属性，不加括号**），连续 5 次空闲才认为结束；取消时 `app.stop_simulations(clean_stop=True)` 并抛 `RunCancelled`；最后 `status = app.solve_status(setup_name)`，`status` 非空且不等于 `"Normal Completion"` 即抛错。
  - L59–66 记录真实事故：2026-08-18 一次 live Maxwell 3D 求解在第一个自适应 pass 后丢失涡流子进程（`"Unable to create child process: 3dedy"`、`"Simulation completed with execution error"`）；轮询只见桌面空闲便记为 `succeeded`，发布了那一 pass 产生的损耗，而所有矩阵项为 NaN；AEDT profile 状态一直是 `Engine Detected Error`。
- **`adapters/pyaedt/live_app.py`（结果读取）**：
  - L25–56 `si_scale(unit)`：`_BASE_UNITS={H,ohm,Ohm,W,J,A,V,T,F,S,Hz}` 与前缀 `f,p,n,u,µ,m,k,K,M,G`；注释：3D 矩阵电感可能以 nH 返回而电阻以 ohm 返回，曾出现把 10.445 uH 误当 10445.18 H 的错误；未知单位直接丢弃该值。
  - L86–122 `solution_values(expressions)`：**逐个表达式** `data = self._app.post.get_solution_data(expressions=[expression])`；docstring 说一次批量请求是 all-or-nothing——任一表达式（如 `Total_Energy`）不被设计识别，整批返回空，连 L/R/CoreLoss 一起丢（2025.2，2026-08-14 实测）；对每个表达式 `data.get_expression_data(expression, "real")` 与 `"imag"`，取最后一个值，乘以 `si_scale(data.units_data.get(expression))`；全部失败才抛 `RuntimeError("Maxwell returned no solution data for the request.")`。
  - L142–158 `solve_status`：`setup.get_profile()` → `(profile or {}).get(name)` → `getattr(entry, "status", None)`；docstring 明确：`Setup.is_solved` 对坏求解也为 `True`，不能用它判定；“空状态”当作 AEDT 未声明（不判失败）。
  - L160–184 `convergence_rows`：`setup.get_profile()` 只描述 timing steps、没有自适应误差；改用 `self._app.export_convergence(name, output_file=str(target))` 写出 `convergence.prop`，再由 `convergence_file.parse_convergence` 解析为 `(pass, error_percent)` 行。
  - L124–140 `setup_convergence`：`"{passes} passes, {error:.4g}% error"`。
  - L186–202 场值 `self._app.post.get_scalar_field_value(quantity, scalar_function=…, object_name=…, object_type=…)`。
  - L225–273 截面创建踩坑：AEDT 的旋转是绕全局原点；离轴圆要先建在 +X 轴半径处再绕 Z 旋转，否则截面落在空气里（曾读出 2.5e-11 量级电流密度）。
  - L275–290 `desktop_messages`：`self._app.odesktop.GetMessages(self._app.project_name, self._app.design_name, 0)`；会话级，**必须在释放桌面前读**；失败要抛出，不能当空消息。
- **`simulation/result_expressions.py` L14–32 + `docs/development/m8b-results-evidence.md` L155–187（[三方实测] 2026-08-18，AEDT 2025 R2 Commercial，Maxwell 3D AC Magnetic）**：
  - `SOLID_LOSS_EXPRESSION="SolidLoss"`、`CORE_LOSS_EXPRESSION="CoreLoss"`。
  - 实测枚举类别与量：
    - **Loss**：`CoreLoss`, `SolidLoss`, `PerWindingSolidLoss(<w>)`, `StrandedLoss`, `StrandedLossAC`, `StrandedLossR`
    - **L / Lnom / R / Rnom / Z / Znom / Coupling Coeff**：`Matrix1.<name>(<w>,<w>)`
    - **Winding**：`FluxLinkage(<w>)`, `InducedVoltage(<w>)`, `InputCurrent(<w>)`
    - **Design**：`Volume(<object>)`, `Area(<terminal>)`
  - 单次已求解读数（M8b 测试设计：1 绕组 20 匝 2 A RMS @125 kHz）：`Matrix1.L(w1,w1)=21 423.5 nH`、`Matrix1.Lnom` 同值、`Matrix1.R(w1,w1)=0.073144 ohm`、`Matrix1.Z(w1,w1)=0.073144+j16.826 ohm`、`SolidLoss=292.84 mW`、`CoreLoss=80.68 mW`；同一文档表格另列 `R=0.073144 Ω`、`L=21.4235 µH`、`Z=j16.826 Ω`；收敛 1 pass 0.544%；3D 该次求解约 16 分钟。
  - 没有 energy 类：`Total_Energy`、`TotalEnergy`、`Energy`、`Total_Magnetic_Energy` 都请求过，均不返回（`result_expressions.py` L17–28；`m8b` L189–196）；M8b 里曾因批量列表带 `Total_Energy` 导致整批失败（`live_app.py` L87–96）。
  - 收敛来自 `ExportConvergence`；`get_profile()[setup].status` 区分 `Engine Detected Error` 与 `Normal Completion`（`m8b` L198–223）。
- **`adapters/pyaedt/desktop_cleanup.py` L1–9, L42–97（[三方实测] 2025.2，2026-08-14/17）**：`new_desktop=True` + `close_on_exit=False` 时桌面进程属于本次 run 而非解释器；初始化抛异常会留下无主 gRPC 端口/进程，下一次启动看到两个会话并 attach 错；`release_desktop(close_projects=True, close_desktop=True)` 报成功后进程仍存活（2026-08-17 两次）→ 取 `desktop_class.aedt_process_id` 或 `app.aedt_process_id`，仍存活则 `os.kill(pid, signal.SIGTERM)`；`release_orphaned_desktops()` 遍历 `ansys.aedt.core.internal.desktop_sessions._desktop_sessions` 逐个 `release_desktop(close_projects=True, close_on_exit=True)`（本地 1.9.0 也有 `internal/desktop_sessions.py` 与 `_desktop_sessions` 字典，L30）。
- **`adapters/pyaedt/gateway.py` L102–157**：启动兼容探针用 `solution_type="Magnetostatic"`、`new_desktop=True`、`close_on_exit=False`，读 `app.desktop_install_dir` 正则 `v(\d{3})` 推断 release、`desktop_class.student_version` 判断 edition，成功/失败都在 `finally` 调 `release_live_app(app)`；L25–32 把 `v261` 解析为 year=2026, release=1。

### 3.5 WurthElektronik/Ansyas @ `15242a6`（MIT）— 真实 3D 涡流变压器生成器，只做矩阵

- **定位**：`pyproject.toml` L6–8 `name="Ansyas"`, `version="0.9.16"`, description “automates the 3D simulation in Ansys Maxwell and Icepak of any magnetic component described in MAS language”；L27–33 依赖 `cadquery, pyaedt, OpenMagneticsVirtualBuilder, numpy, PyMKF`（**pyaedt 未锁版本**）；MIT。`tests/test_integration_ansys.py` 有真实集成测试（`_run_eddy_current_simulation`，需 AEDT：`@unittest.skipUnless` 风格未细读，但 L261–292 明确调用 PyAEDT 求解）。
- **启动** `src/Ansyas/ansyas.py` L317–324：`Maxwell3d(project=self.project_name, solution_type=solution_type, non_graphical=non_graphical, version=specified_version, new_desktop=new_desktop_session, close_on_exit=False)`；默认 `solution_type="EddyCurrent"`（L242）；L327–331 检查 `_odesign` 非空才继续；L293–308 Icepak 分支。测试 L282–285 传 `non_graphical=True, solution_type="EddyCurrent", new_desktop_session=True`；L288–292 `set_units("meter")`、`create_magnetic_simulation(mas=mas, single_frequency=True)`、`analyze()`、`outputs_extractor.get_results()`。
- **激励** `backends/ansys/excitation.py`：
  - L38–61 `create_winding(name, winding_type, amplitude, is_solid=True, resistance=0, inductance=0, phase=0)` → `assign_winding(winding_type=winding_type.title(), is_solid=is_solid, current=amplitude if current else 0, resistance=…, inductance=…, voltage=amplitude if voltage else 0, parallel_branches=1, phase=phase, name=name)`（**不传 `assignment`**）。
  - L63–77 `assign_coil(assignment=face, conductors_number=…, polarity=…, name=…)` → 返回 `terminal.name`；L79–93 `add_winding_coils(assignment=winding_name, coils=coil_name)`（逐个线圈名字符串传入，非 list）。
  - L95–106 `create_matrix(excitations, name)`：`self._project.assign_matrix(assignment=excitations, matrix_name=name)` —— **1.9.0 的 `assign_matrix(args)` 只接受一个 dataclass 位置参数，没有这两个关键字；这段在 1.9.0 会 `TypeError`**（第三方落后 API 的实证，不可照抄）。
  - L205–222 `set_core_losses(assignment=objects, core_loss_on_field=on_field)`。
- **求解** `backends/ansys/solver.py`：
  - L95 `self._setup = self._project.create_setup("Setup")`；L97–101 Transient 写 `StopTime/TimeStep`；L103–109 `EddyCurrent|AC Magnetic` 分支写 `props["Frequency"] = f"{setup.frequency * 3}"`（**疑点：无单位后缀且乘 3，与官方示例不一致，不应照抄**）、`PercentRefinement`、`MaximumPasses`、`PercentError`、`HasSweepSetup=True`。
  - L120–182 `add_frequency_sweep(...)` 调 `setup.add_eddy_current_sweep(sweep_type=…, start_frequency=…, stop_frequency=…, step_size=…, units="Hz", clear=False, save_all_fields=True)`；`add_default_frequency_sweeps(single_frequency=…)` 对单频用 `LinearStep`、`start=f`、`stop=f*1.001`、`step=f*0.001`、`clear=True, save_all_fields=False`（注释 “Stop must be > start” 是第三方经验，官方文档未写）；全频时两段 `LinearStep`（1–100 kHz 步长 10 kHz；100 kHz–1 MHz 步长 100 kHz，`clear=False`）。
  - L184–190 `analyze()`：`self._project.analyze()`（无 setup 名、无返回值/收敛检查，异常被吞返回 False）；L304–321 `save_project()` 先 `oeditor.CleanUpModel()` 再 `save_project`；`close()` 调 `release_desktop(close_projects=True, close_desktop=True)`。
  - L215–272 `_get_matrix_data(category, include_phase)`：`context={"solution_matrix": "windings"}`；`post.available_report_quantities(context=context, quantities_category=category)`（L/R/Z）；`post.get_solution_data(expressions=available_quantities, context=context)`；按 `int(sqrt(len(available_quantities)))` 推绕组数，再 `data.get_expression_data(expression=expression, formula="mag", convert_to_SI=True)`（Z 另取 `formula="phasedeg"`）；按 `data.units_sweeps` 把频率换成 Hz（GHz/MHz/kHz/Hz）。`outputs.py` L22–75 同样只输出 `inductanceMatrix/resistanceMatrix/impedanceMatrix`，**没有 SolidLoss/OhmicLoss/温度**。
- **网格** `backends/ansys/meshing.py`：L59–62 `assign_initial_mesh_from_slider(slider_value, curvilinear=settings.curvature_refinement)`；L88–107 `assign_skin_depth(faces, skin_depth=f"{skin_depth*1000}mm", maximum_elements=None, layers_number=num_layers)`（1.9.0 签名另有 `triangulation_max_length="0.1mm"`、`layers_number` 默认 `"2"` 字符串）；L124–128 `assign_curvature_extraction(assignment=…, num_per_curvature=…)`。
- **结论**：可参考“3D 涡流 L/R/Z 矩阵 + 扫频 + skin-depth 网格 + 场量 `convert_to_SI=True`”；**不要照抄 `assign_matrix(assignment=…)`、`Frequency*3`、`analyze()` 无校验**；它没有损耗提取，也没有 `is_solved/get_profile`。

### 3.6 Charlies993/PyECSim @ `4eb3e29`（MIT）— 真实 3D 涡流平面线圈 NDT 脚本，但版本老

- `README.md` L25–26：使用前需安装 **ANSYS EM 2024 R1** 及 **`pyaedt` 0.15**；MIT；树仅 5 个文件，`simulation_loader.py` 约 91 KB、1844 行。
- 真实调用轮廓（`simulation_loader.py`）：
  - L62–70 `solver_type` 默认 `'Transient'`，可为 `'EddyCurrent'`；L103–110 `Maxwell3d(project=os.path.join(self.project_path, f"{self.project_name}.aedt"), design=self.design_name, solution_type=self.solution_type, non_graphical=self.non_graphical, close_on_exit=True)`。
  - 激励 L946–967：`assign_coil(target_objects, conductors_number=conductors_number, name=coil_name + "_for_coil")`；`assign_winding(winding_type="Voltage"|"Current", is_solid=solid, current=amplitude_str, phase=phase_str, name=…_for_winding)`（**无 assignment**）；`add_winding_coils(winding_name, coil_name)`（**位置参数，第二参是单个字符串**）；`amplitude_str` 为 `f"{amplitude} A"` 或 `"$"+var`，phase 为 `f"{phase} deg"`/`"$"+var`。
  - 网格/涡流：L1179/L1245 `self.maxwell_3d.eddy_effects_on(object_name)`；L1311–1312 若 `solution_type=="EddyCurrent"` 则 `self.maxwell_3d.assign_radiation(region)`（Transient 不设）。
  - 求解 L1553–1575：`setup = m3d.create_setup(name=setup_name)`；`props["Frequency"] = Freq`，float 时 `Freq = f'{frequency} MHz'`（**单位是 MHz 浮点 assumption**），str 时 `'$'+variable`；`PercentRefinement=15`、`MaximumPasses=500`、`PercentError=…`、`setup.update()`；`m3d.save_project()`；`m3d.analyze(cores=cores, tasks=tasks, use_auto_settings=use_auto_settings)`（在变量名数量为 3 或 `sole_solve=True` 时）。
  - 后处理仅感应电压 L1788–1812：`expressions = [f"mag(InducedVoltage({winding_name}))"]`；`post.get_solution_data(domain="Sweep", primary_sweep_variable="Freq", expressions=expressions, context="InducedVoltage")`；`data.export_data_to_csv(save_name + ".csv", delimiter=",")`；Transient 分支用 `primary_sweep_variable="Time"` + `variations`。
- **局限**：`context="InducedVoltage"` 在 1.9.0 中 `context` 文档为 `str|dict`（字符串可作 matrix 名→非矩阵表达式未必可用）；`assign_radiation(region)`、`add_winding_coils(w, c)` 等写法未在 1.9.0 验证；无损耗；仅可借鉴“平面螺旋线圈 3D 涡流 + 辐射边界 + 感应电压导出”的流程。

### 3.7 原生 AEDT 3D 涡流参考（非 PyAEDT，无许可证，只读事实）

- **`tbarcha-yek/Planar-Magnetics-Studio` @ `a28446f`（无许可证）**
  - `MAXWELL_2026.md` L1–25：标题 “PM_FWX_01 · Studio 7.25.0 vs Maxwell 2026 R1.4”；在 500 kHz、100 °C 下 Standard/Fine 各 25/27 项比较满足 5%，数据来自 “the supplied three Eddy Current runs”，排除铁损与介电位移电流；电流向量为峰值 `(P1,S1)=(1,0)/(0,1)/(1,2.5) A`；总铜热 `½ vᵀR v`；PCB 铜耗分区积分；无许可。
  - `maxwell_tests/foil_circuit/04_check_foil_loss.py`（原生 IronPython，“Tools > Run Script”）：L54 接受 `acmagnetic/eddycurrent/acmagnetictomega/eddycurrenttomega`；L291–295 `fields.EnterQty('OhmicLoss')` + `fields.ExportToFile(stem+'.fld', stem+'.pts', SOLUTION, ['Freq:=', '500000Hz', 'Phase:=', '0deg'], ['NAME:ExportOption', 'IncludePtInOutput:=', True, 'RefCSName:=', 'Global', 'PtInSI:=', True, 'FieldInRefCS:=', False])`；L299 注释 “AC Magnetic OhmicLoss is already averaged over time”，对网格点值乘权重求和得到 W。
  - `maxwell_tests/rlc_validation/_maxwell.py`（原生 IronPython 2.7）：L377–382 按版本选名 `base = "AC Magnetic" if newer else "EddyCurrent"`（`newer` = release ≥ 2025.2），A-Phi 时 `formulation = "AC Magnetic APhi" if newer else "EddyCurrentAPhiFormulation"`；L447–471 对 `OhmicLoss/Wm/J2/E2/EJ` 做体积分，换算系数 `{"Wm":.25,"J2":.5/SIGMA,"E2":1.,"EJ":.5,"OhmicLoss":1.}`；L543–546 注释 2024 R2 A-Phi 不保证有 OhmicLoss，改用峰值 E。
  - 该仓库没有 PyAEDT 调用（`planar_magnetics_maxwell.py` 只是 tkinter UI，grep 未见 `pyaedt/ansys.aedt/Dispatch`）。价值是 **Maxwell 2026 R1 的求解类型/场量命名与原生 `OhmicLoss` 体积分旁证**；不可复制代码。
- **`Schwalbe262/ML_MFT` @ `162a447`（无许可证，2023）**：`core_type/solid_model/run_ansys_ref.py`（1809 行，`import ScriptEnv; ScriptEnv.Initialize("Ansoft.ElectronicsDesktop")` 模板）：L14 `InsertDesign("Maxwell", …, "EddyCurrent", "")`；L19–20 `InsertSetup("EddyCurrent", …)`；L1648+ `AssignCoilTerminal`；L1710–1725 `MaxwellParameterSetup.AssignMatrix`；L1726–1727 `MeshSetup.AssignSkinDepthOp`；L1747–1748 `ReportSetup.CreateReport(…, "EddyCurrent", "Data Table", "Setup1 : LastAdaptive", …)`；L1779–1790 `FieldsReporter.EnterQty("OhmicLoss")` + `EnterVol("Tx_in")`/`EnterVol("Rx_in")` → `AddNamedExpression("Tx_loss"/"Rx_loss", "Fields")` → `ReportSetup.CreateReport("copper loss", "Fields", …)`。这是“**逐对象 OhmicLoss 体积分→命名表达式→Fields 报告**”的原生雷诺；2023 年模板，版本偏旧。

### 3.8 噪声 / 不相关 / 不可靠（逐条核实）

- **`Charlie-Wang-03/agentic-simulation-lab` @ `715684d`（Apache-2.0）**：`benchmarks/electromagnetics/cases/smoke_eddy_current.py`（134 行）L1 docstring 即写 “Maxwell 2D AC magnetic skin-effect benchmark”；L62–65 `from ansys.aedt.core import Maxwell2d`、`SolutionsMaxwell2D.EddyCurrentXY`；L69–72 `create_circle` + `subtract`；L73 `create_region(50, name="AirRegion")`；L75–76 `assign_current(inner.name, amplitude="100A", name="Current")` 与 `assign_current(shield.name, amplitude="100A", swap_direction=True, name="ReturnCurrent")`；L78 `eddy_effects_on([inner.name, shield.name], enable_eddy_effects=True, enable_displacement_current=False)`；L79 `mesh.assign_length_mesh([inner.name, shield.name], inside_selection=True, maximum_length="1.5mm", name="SkinMesh")`；L80 `create_setup("Setup1", Frequency="1000Hz", MaximumPasses=1, PercentError=5.0)`；L81 `solved = bool(app.analyze(setup=setup.name, cores=2, use_auto_settings=False))`；L83 `app.save_project(project_file)`；L84 `app.odesktop.GetMessages(app.project_name, app.design_name, 0)`；L86–93 通过原生 `app.odesign.GetModule("FieldsReporter")` 的 `EnterQty("OhmicLoss")` → `ExportOnGrid(..., "Setup1 : LastAdaptive", ["Freq:=", "1000Hz", "Phase:=", "0deg"], …)` 导出场值再积分；L123 `app.release_desktop(close_projects=True, close_desktop=True)`，L126–127 按自有 PID 清理并复查进程。**它是真实可运行脚本，但为 2D**，不能当 3D 模板；可借鉴 `analyze` 返回值使用、消息窗口与 PID 清理。
- **`QY7/Power_toys` @ `807c00d`（无许可证，2023）**：`power_toys/components/transformer/tranformer.py` L1–3 `import pyaedt; from pyaedt.maxwell import Maxwell3d`；L326–338 `pyaedt.Maxwell3d(projectname=…, designname=…, solution_type="EddyCurrent", specified_version="2022.1", non_graphical=False, new_desktop_session=True)`；L388–404 `assign_current(['left_winding_cross'/'right_winding_cross'], …)`；L405/423 `analyze_all()`；L325 `set_core_losses(self.core_list, True)`。**与 1.9.0 不兼容**（命名空间/构造参数名/`analyze_all` 均已变化）。
- **`sduwby/AnsysAgent` @ `5c56ad1`（无许可证）**：`tools/maxwell_tools.py` L302–340 连接/创建 `Maxwell3d(**kwargs)`（`non_graphical`、`new_desktop=False`）；L792–797 `app.assign_coil(input_object=[conductor_name], conductors_type="Stranded", winding_name=phase_name)`；L819–839 `app.assign_winding(coil_terminals=…, winding_name=…, winding_type="Current", current_value=current_expr, phase_angle="…deg", number_of_turns=…, parallel_branches=…, polarity=…)` —— 这些参数名均不在 1.9.0 签名中（1.9.0 为 `assignment/conductors_number/polarity/name` 与 `assignment/winding_type/is_solid/current/phase/parallel_branches/name` 等），说明面向很旧的 PyAEDT/ACT 模板；L938–942 `create_setup(name=…)` 后写 `MaximumPasses`/`Frequency=f"{…}Hz"`；L976–984 `app.analyze_setup(setup_name)` 后直接把 `solved=True`，未核验；`tools/result_tools.py` L200–216 `get_losses` 用 `expressions=["CoreLoss", "OhmicLoss"]` + `report_category=_report_category(app)` + `create_report_and_get_data(...)`。**电机瞬态中心，未见到 3D 涡流实跑证据（未通读整个仓库），不推荐**。
- **`ansys/pyaedt-mcp` @ `f41f484`（Apache-2.0）**：`src/ansys/aedt/mcp/contexts.py` 是 MCP 提示上下文（大量 Markdown 代码块），不是可执行文件；L309–320 列 `EddyCurrent` 等解答类型；L375–397 给 `m3d.assign_winding(assignment="Coil_A", …)`、`create_setup("Setup1")` 片段（其 `assignment` 对 3D 线圈语义未验证）；L1485–1489 `post.create_report(expressions=["CoreLoss", "SolidLoss"], primary_sweep_variable="Time")` 是瞬态式用法。**仅文档，不能作为 API 证据**。
- **`hmp30072003-byte/skill-pyaedt-maxwell-winding-setup` @ `6b1e793`（MIT）**：`build_maxwell_winding.py` 共 136 行；L16–22 `DEFAULT_PARAMETERS`；L39–66 `evaluate_engineering_kernel` 用 `copper_loss_w = 185.0 * (load ** 2)`、`core_loss_w = 62.0 * (load ** 1.35)`、`peak_temp_c = t_amb + total_loss_w * 0.28` 等硬编码；L86–91 仅 `importlib.util.find_spec("ansys")` 决定 `backend`；**全文件没有任何 `ansys.aedt.core` 调用**。不能当 PyAEDT 示例。
- **`DerekLF/CoupledCoilAnsysMaxwell` @ `da5b8cf`（无许可证）**：`3.1.1 Single Coil Python script.py`（367 行）L5–9 `from ansys.aedt.core import Maxwell3d; m3d = Maxwell3d()` 连接活动会话；L16 `insert_design`；L22 `model_units="mm"`；L141 `create_equationbased_curve` 等建螺旋；L228 `create_region`；L265–270 `create_box` 做引线；L298 `unite`；L307 `assign_material`；L341–360 `get_faceid_from_position` + `assign_coil(assignment=[in_face]/[out_face], …)`。**无 `assign_winding`、无 `create_setup`、无 `analyze`、无报告**；仅几何+线圈端子生成器。
- **`AI-RICE/MachineDesign` @ `47cd379`（MIT）**：`machine_design/designs/computation.py` L3 `from ansys.aedt.core import Maxwell2d`；L119–121 `setup.props["OutputPerObjectCoreLoss"]=False`、`OutputPerObjectSolidLoss=True`、`OutputError=True`；L130–138 `m2d.post.create_report(expressions=…, plot_type="Rectangular Plot")`；L162 `m2d.analyze_setup(self.setup_name, use_auto_settings=False, cores=num_cores)`；L164 `m2d.post.get_solution_data(expressions=self.solution_expressions, primary_sweep_variable="Time")`。**2D 瞬态电机**。
- **`ansys/magnet-segmentation-toolkit` @ `757ca8a`（MIT，官方）**：`backend/workflows/aedt.py` L321 `self.aedtapp.analyze_setup(self.properties.setup_to_analyze, use_auto_settings=False)`；L337–343 `post.create_report(expressions="SolidLoss", plot_name="Losses", primary_sweep_variable="Time")`、`data = post.get_solution_data(expressions="SolidLoss", primary_sweep_variable="Time", domain="Sweep")`、`unit=data.units_data["SolidLoss"]`、按时间点求平均。**Time 域瞬态**，只旁证 `SolidLoss` 报告名 + `units_data` 的官方用法，与频域涡流无关。
- **`mohamanaboubakar18/Ansys_Transformer_Simulation` @ `50b602b`（无许可证）**：`scripts_python/post_traitement_ansys.py` 只有 pandas/numpy/matplotlib，读 `../data/export_pertes_maxwell.csv`；L41–55 当 CSV passes<4 或铁损为 0 时用 `pertes_cuivre = base_cuivre + 14.5*np.exp(-0.55*passes)*np.cos(passes)`、`pertes_fer = 38.4*(1-0.45*np.exp(-0.65*passes))` 合成数据并写回 DataFrame；无 PyAEDT。**不可作为数值或代码参考**。
- **其他噪声（读了文件但与 3D 涡流无关）**：`geexie/QmQ/m3d.py`（无许可证）L4 `from ansys.aedt.core import Maxwell3d`、L19 `Maxwell3d(project=…, version="2024.1", new_desktop=True, non_graphical=True, close_on_exit=True)`、L22 `m3d.solution_type = m3d.SOLUTIONS.Maxwell3d.ElectroStatic`、L39 `create_setup(name="Setup1", MaximumPasses=20, PercentError=1)`、L45 `analyze(cores=1)`、L48–50 `available_report_quantities(solution='Setup1 : LastAdaptive', quantities_category='C')` + `get_solution_data(expressions=expressions, report_category='C')`；`kkkk-rapper/Ansys_cc/aedt_ops.py`（无许可证）L83–94 `from ansys.aedt.core import Desktop, Maxwell3d`、`solution_type="Electrostatic"`、L358–375 `MatrixElectric` + `assign_matrix`、L502–511 注释“一次性把 N² 个 expressions 传给 get_solution_data 时对部分 expr 找不到值，一个一个查更稳”（与 smarley2 的 all-or-nothing 经验相互印证）；`Justin-618/ansys-maxwell-skill/scripts/maxwell_workflow.py`（无许可证）L134–148 `Maxwell3d/Maxwell2d` 构造、L540 `maxwell.solution_type = args.solution_type`、L635 `assign_winding(assignment=None, …)`，属通用项目/电机工作流，无涡流/损耗细节。

---

## 4. 综合调用模式：PyAEDT 1.9.0 + AEDT 2026 R1 参考（未执行，UNVERIFIED）

> 每条都标来源类型；“1.9.0 + 2026 R1 下会怎样”一律是 `[推断]` 或 `UNVERIFIED`。本轮**没有**启动 AEDT，也没有运行下面任何代码片段。

### 4.1 启动、版本与桌面生命周期

| 项 | 1.9.0 事实 | 来源 | 备注 / 坑 |
|---|---|---|---|
| 版本字符串 | `_normalize_version_to_string` 接受 `"2026.1"`、`"2026R1"`、`"2026 R1"`、`261`、`26.1`、float `2026.1`；输出统一为 `"20xx.y"` | [源码] `generic/general_methods.py` | 官方示例的 `"2027.1"` 在本机不可用；传 `version="2026.1"` 或 `"2026R1"` |
| `Maxwell3d` 构造 | `Maxwell3d(project=None, design=None, solution_type=None, setup=None, version=None, non_graphical=False, new_desktop=False, close_on_exit=False, student_version=False, machine="", port=0, aedt_process_id=None, remove_lock=False)` | [源码] `maxwell.py` L2881–2916；[官方文档] 1.9 API | 必须显式传 `solution_type`（默认 Magnetostatic） |
| `SolutionsMaxwell3D` | 在 `settings.aedt_version` 为 `"2026.1"` 时走基值：`EddyCurrent == "AC Magnetic"`、`ACMagnetic == "AC Magnetic"`、`ACMagneticwithDC == "AC Magnetic with DC"`；`__versioned` 仅有 `"2025.1"` 键（`EddyCurrent`→`"EddyCurrent"`） | [源码] `generic/constants.py` L816–864, L1319–1376 | `SolutionsMaxwell3D.EddyCurrent` 与 `.ACMagnetic` 在 2026.1 上下文是同一字符串 |
| 设计解答选项 | `Maxwell3dConstants.solution_types` 同时登记 `"EddyCurrent"`（native `EddyCurrent`，report_type `EddyCurrent`，default_setup 7）与 `"AC Magnetic"`（native `AC Magnetic`，report_type `AC Magnetic`，default_setup 7） | [源码] `generic/aedt_constants.py` L452–475 | 构造时 `solution_type="EddyCurrent"` → `SetSolutionType("EddyCurrent")`；之后 `m3d.solution_type` 读 `odesign.GetSolutionType()`（`design_solutions.py` L70–77）→ **运行期字符串 UNVERIFIED** |
| 非图形 | `non_graphical=True` 受支持；`desktop.py` docstring 示例 `Desktop(version="2026.1", non_graphical=True)`；`aedt_version_id` 示例 `"2026.1.4"` | [源码] `desktop.py` L34, L660, L701, L903–947 | 官方 3D 涡流示例全部没用非图形；`non_graphical=True` 实跑证据只来自 2D 的 `smoke_eddy_current.py` 等 |
| 释放 | `m3d.release_desktop(close_projects=True, close_desktop=True) -> bool`（默认即 True/True）；`m3d.close_desktop()` | [源码] `application/design.py` L3114, L3047 | 官方示例的 `release_desktop()` 不传参也会关项目和桌面 |
| 清理 | `new_desktop=True + close_on_exit=False` 初始化失败会遗留无主进程，下次启动可能 attach 错会话；`release_desktop` 报成功但进程仍存活 | [三方实测] smarley2 `desktop_cleanup.py` L1–9, L42–77（2025.2） | 1.9.0 可取 `app.desktop_class.aedt_process_id`；私有 `_desktop_sessions` 存在于 `internal/desktop_sessions.py` L30（非公开 API） |

**建议记录**：构造后立刻把 `m3d.solution_type`、`m3d.design_solutions.report_type`、`m3d.aedt_version_id`、`m3d.desktop_class.aedt_version_id`、`m3d.post.available_report_types()` 写入 JSON，再继续建几何。

### 4.2 几何 / 材料 / 区域

- 单位：`m3d.modeler.model_units = "mm"`（官方全部 3D 示例）或 `"meter"`（smarley2）；建模坐标带单位字符串或不带均按当前 `model_units` 解释。内部 SI 记录与 AEDT 显示单位分离。
- 材料：`mat = m3d.materials.add_material("name"); mat.conductivity = <S/m>`（`bath_plate.py` L69–70 直接赋值 `32780000`；未 `update()` 也未见失败记录）；`assign_material(assignment, material)`（`maxwell_icepak.py` L139–141）或建几何时 `material="copper"`；Litz：复制 `copper` 后设 `stacking_type="Litz Wire"`、`wire_diameter`、`wire_type`、`strand_number`（`maxwell_icepak.py` L133–137；PyETK winding.py L153–158）；铁损：`set_coreloss_at_frequency(points_at_frequency=pv, coefficient_setup="kw_per_cubic_meter", core_loss_model_type="Power Ferrite")`（`transformer.py` L100–104）或 `set_power_ferrite_coreloss(cm,x,y)`（smarley2 `_stage_materials` L193–197）。
- 区域：`create_air_region(x_pos=…, y_pos=…, z_pos=…, x_neg=…, y_neg=…, z_neg=…)`（`bath_plate.py` L76）；`create_region(pad_percent=[…])`（`maxwell_icepak.py` L96）；`create_air_region(pad, pad, pad, pad, pad, pad)`（smarley2 位置参数，L373）；三者 1.9.0 签名均可用，优先用关键字以免位置歧义。

### 4.3 导体电流激励：三条 API 路径对比

| 路径 | 1.9.0 签名与行为（源码事实） | 公开真实用例 | 适用 / 注意 |
|---|---|---|---|
| **A. `assign_current`** | `assign_current(assignment: list 或 str, amplitude=1, phase="0deg", solid=True, swap_direction=False, name=None, excitation_model="Single Potential") -> BoundaryObject`。数值 `amplitude` → `str(amplitude)+"A"`，字符串原样；3D 中 `assignment` 解析后首元素是 int（面 ID）→ 写 `props["Faces"]`，否则写 `props["Objects"]`；`props["Current"]=amplitude`；对 EddyCurrent/ACMagnetic 等写 `props["Phase"]=phase`、`props["IsSolid"]=solid`、`props["Point out of terminal"]=swap_direction`（`maxwell.py` L784–895）。 | `choke.py` L169–210（端面 in/out，数值 1000，`swap_direction=True` 反向，三相 phase 字符串）；`bath_plate.py` L132–137 与 `asymmetric_conductor.py` L157（截面 sheet 用对象名，`solid=False`）；v1.9.0 test L484–504（双面 + `swap_direction=True`）；`smoke_eddy_current.py` L75–76（2D，对象名+`swap_direction`）。 | 实心铜（要涡流/趋肤）保持 `solid=True`；绞线/等效块 `solid=False`。3D 必须形成闭合电流路径（in/out 成对，端面或截面 sheet）；`amplitude=1` 默认是 **1A** 不是 1mA；`phase` 用带单位字符串（"120deg"）；想用设计变量可直接传变量名字符串（`amplitude="Coil_Excitation"`）。 |
| **B. `assign_coil` + `assign_winding` + `add_winding_coils`** | `assign_coil(assignment: list, conductors_number=1, polarity="Positive", name=None)`；`assign_winding(assignment=None, winding_type="Current", is_solid=True, current=1, resistance=0, inductance=0, voltage=0, parallel_branches=1, phase=0, name=None)`；`add_winding_coils(assignment: str, coils: list)`。`assign_winding` 的 `current` 经 `value_with_units(current,"A")`（数值→`"…A"`），`resistance`→`ohm`、`inductance`→`H`、`voltage`→`V`、`phase`→`deg`；若传 `assignment` 会自动为每个面/对象 `assign_coil` 并 `add_winding_coils`（`maxwell.py` L1354–1447, L1490–1514, L1450）。 | `maxwell_icepak.py` L151–154（`assign_coil(["Coil_terminal"], conductors_number=20)` + `assign_winding(is_solid=False, current=10, name="Winding1")` + `add_winding_coils(assignment="Winding1", coils=["Coil_terminal"])`）；v1.9.0 test L135–156（`assign_winding(face_id, current=20e-3)` → `"0.02A"`）；smarley2 `_stage_excitations` L329–354（每匝一个 `assign_coil`，`assign_winding(assignment=None, winding_type="Current", is_solid=…, current=…, phase=…, name=…)` 后一次传线圈名列表）；PyETK winding.py L725–744（`winding_type="External"` + `coils=value` 字符串，需验证 1.9.0 是否接受）。 | 多匝/平面绕组首选；`assignment` 是端子面/sheet，不是“线圈名称列表”；`current` 是绕组电流（A），不是安匝；`conductors_number` 与 `current` 的安匝语义要按物理定义核对（官方 icepak 把 20 匝端子配 `current=wire_current*turns=10 A`，是否等价 20 匝×0.5 A 需用 R/L 实跑对照）；`polarity="Negative"` 反向；`winding_type="Current"` 才有电流激励，`"External"` 需外电路（PyETK 配套 circuit 工作流）。 |
| **C. `assign_current_density_terminal` / `assign_current_density`** | `assign_current_density_terminal(assignment: list[int] 或 list[FacePrimitive], current_density_name=None) -> bool`：3D 写 `Faces`；单面为 `CurrentDensityTerminal`，多面建 `CurrentDensityTerminalGroup`（子名自动 `_1.._N`，首名作 boundary 名）；仅允许 `EddyCurrent/ACMagnetic/Magnetostatic`；重名抛错；**没有幅值参数**。`assign_current_density(assignment, current_density_name=None, phase="0deg", current_density_x="0", current_density_y="0", current_density_z="0", current_density_2d="0", coordinate_system="Global", coordinate_system_type="Cartesian") -> bool`，3D 指定 J 分量（A/m²） | 仅 v1.9.0 系统测试 L717–767（`EddyCurrent` 下 `assign_current_density(box.name, "current_density_1", "40deg", current_density_x="3", current_density_y="4")`；terminal 单面/双面/重名/Transient 抛错） | **本轮未找到任何公开 3D 涡流示例用它做导体电流激励**；它没有电流幅值、与 `assign_current` 的边界配对/A-Phi 语义未核清 → `UNVERIFIED`，不建议作为 PM-DOS 首跑路径。 |

> 另：`assign_voltage(assignment, amplitude=1, …)` 在 1.9.0 把数值 `amplitude` 当 **mV**（前序文档已核对，`maxwell.py` L1183 附近）；涡流电流源起步不要用数值 `assign_voltage`，除非显式写 `"10V"` 这类字符串并核验电压/电流结果。

### 4.4 涡流效应与网格

- `eddy_effects_on(assignment, enable_eddy_effects=True, enable_displacement_current=True) -> bool`（`maxwell.py` L638–739）：
  - 只遍历 `get_all_conductors_names()`；无导体抛 `AEDTRuntimeError("No conductors defined in active design.")`；
  - 3D：若 `enable_eddy_effects=False` 则强制 `enable_displacement_current=False`（L693–695），即使显式传 True；
  - `supports_disp = self.solution_type in [EddyCurrent, ACMagnetic, TransientAPhi]`（L697–701）。在 2026.1 上下文 `EddyCurrent/ACMagnetic` 都是 `"AC Magnetic"`；**若运行期 `m3d.solution_type` 返回字面 `"EddyCurrent"`，`supports_disp` 为 False，不会写入 `Displacement Current`，也不会读取 `GetDisplacementCurrent`（推断，需探针）**；
  - 官方物理区分：`bath_plate.py` L165–174 铝板开涡流+位移电流，SearchCoil 关涡流（其 `enable_displacement_current=True` 在 1.9.0 会被强制成 False）；PyETK 对全部 Litz 绕组 `enable_eddy_effects=False`（L162–165）；`smoke_eddy_current.py`（2D）两铜导体 `True, False`；smarley2 实心开、绞线关（不传 displacement 参数）。
- 网格（1.9.0 `modules/mesh.py`）：
  - `assign_skin_depth(assignment, skin_depth="0.2mm", maximum_elements=None, triangulation_max_length="0.1mm", layers_number="2", name=None)`（L1297–1305）；Ansyas 代码传 `skin_depth=f"{m*1000}mm"`、`layers_number=num_layers`（int）且未传 `triangulation_max_length`，其是否在 1.9.0/目标版本实跑未验证；
  - `assign_length_mesh(assignment, maximum_length=…, maximum_elements=None, name=…)`（`maxwell_icepak.py` L161–162、v1.9.0 test L212–217、PyETK setup.py L319–324、smarley2 `_stage_mesh`）；
  - `assign_initial_mesh_from_slider(level, method, curvilinear, dynamic_surface, flex_mesh, auto_model_resolution)`（smarley2 L385–392）；Ansyas 的旧式 `assign_initial_mesh_from_slider(slider_value, curvilinear=…)` 说明该签名跨版本变过；
  - 非模型截面 sheet：`modeler.create_rectangle(..., non_model=True)` / `create_circle(..., non_model=True)`，必须在求解前创建（smarley2 `live_app.py` L213–266、L484–493）。

### 4.5 Setup 与扫频

- `create_setup(name="MySetupAuto", setup_type=None, **kwargs) -> SetupMaxwell`（`maxwell.py` L2589–2643）：
  - `setup_type=None` → `design_solutions.default_setup` → `solution_types[self.solution_type]["default_setup"]`；`"EddyCurrent"` 与 `"AC Magnetic"` 两个 key 都是 7。若运行期字符串不在 `solution_types` 键集合里会 `KeyError`（未验证）；
  - 字符串 `setup_type` 也接受 `"EddyCurrent"`/`"AC Magnetic"`（经 `SetupKeys.SetupNames` 转数字）；
  - kwargs 循环 `if setup[arg_name] is not None: setup[arg_name]=arg_value` → **拼错/不存在的关键字被静默跳过**；末尾自动 `setup.update()`；
  - 1.9.0 EddyCurrent 默认 props（`modules/setup_templates.py` L314–334）：`MaximumPasses=6`、`MinimumPasses=1`、`MinimumConvergedPasses=1`、`PercentRefinement=30`、`PercentError=1`、`SolveMatrixAtLast=True`、`UseIterativeSolver=False`、`RelativeResidual=1e-5`、`NonLinearResidual=0.0001`、`Frequency="60Hz"`、`HasSweepSetup=False`、`UseHighOrderShapeFunc=False`、`SolveFieldOnly=False`、`SmoothBHCurve=False`、`UseMuLink=False`。
- 显式配置写法（综合官方示例/smarley2/PyETK）：`setup = m3d.create_setup(name="Setup_EC")`；`setup.props["Frequency"]="150kHz"`；`setup.props["MaximumPasses"]=…`；`setup.props["PercentError"]=…`；可选 `MinimumConvergedPasses`、`PercentRefinement`、`UseHighOrderShapeFunc=True`（`asymmetric_conductor.py` L78）、`SolveMatrixAtLast=True`；最后 `setup.update()` 并把 `dict(setup.props)` 存入 manifest 回查。
- `add_eddy_current_sweep(sweep_type="LinearStep", start_frequency=0.1, stop_frequency=100, step_size=0.1, units="Hz", clear=True, save_all_fields=True) -> SweepMaxwellEC | bool`（`modules/solve_setup.py` L4281–4370；[官方文档] 1.9 API 页一致）：
  - 仅 `self.setuptype in [7, 60]` 生效，否则 `logger.warning("This method only applies to Maxwell Eddy Current Solution.")` 并返回 `False`（L4333–4335）；
  - 写 `RangeType`、`RangeStart=f"{start}{units}"`、`RangeEnd=f"{stop}{units}"`；`LinearStep` → `RangeStep=f"{step}{units}"`（L4342–4343）；`LinearCount` → `RangeCount=step`（L4344–4345）；`LogScale` → `RangeSamples=step`（L4346–4347）；`SinglePoints` → `RangeEnd` 再被覆写为 `f"{start}{units}"`（L4348–4349），即只需 `start_frequency`；
  - 无既有 sweep 时置 `HasSweepSetup=True` 并 `sweep.create()`；`clear=True` 覆盖 `SweepRanges.Subrange` 并清空 `self.sweeps`；`clear=False` 追加子区间；末尾 `self.update()`；
  - 官方真实参数：`LinearStep(50, 200, 150, Hz, clear=True)`、`SinglePoints(50, Hz, clear=True)`、`LinearCount(100, 1000, 12, kHz, clear=True)`；PyETK `LinearCount/LogScale` + `step_size=samples`；
  - Ansyas 的单频 `LinearStep(start=f, stop=f*1.001, step=f*0.001)` 注释 “Stop must be > start” 是第三方经验，官方文档未写此限制 → 若在 2026 R1 用 `SinglePoints` 或 `LinearStep` 需实测；`save_all_fields=True` 是默认值，多频大模型注意磁盘。

### 4.6 求解、收敛与失败判定

- `m3d.analyze(setup=None, cores=None, tasks=None, gpus=None, acf_file=None, use_auto_settings=True, solve_in_batch=False, machine="localhost", run_in_thread=False, revert_to_initial_mesh=False, blocking=True) -> bool`（`application/analysis.py` L1752–1837）：**先 `self.save_project()`（L1816）**；`solve_in_batch=True` 走 `solve_in_batch(...)`（保存/关闭/批处理/重开），否则 `analyze_setup(...)`。1.9.0 的 `maxwell.py`/`analysis.py` 中**没有 `def solve(`**（grep 验证）→ 没有 `m3d.solve()`。
- `m3d.analyze_setup(name=None, cores=None, tasks=None, gpus=None, acf_file=None, use_auto_settings=True, num_variations_to_distribute=None, allowed_distribution_types=None, revert_to_initial_mesh=False, blocking=True) -> bool`（L1994–2048）。返回值 bool = “成功/未抛异常”，**不等于解有效**。
- 真实调用样例：`asymmetric_conductor.py` L482 `m3d.analyze(cores=NUM_CORES)`；`maxwell_icepak.py` L207 `m3d.analyze_setup("Setup1")`；`smoke_eddy_current.py` L81 `solved = bool(app.analyze(setup=setup.name, cores=2, use_auto_settings=False))`；`bath_plate.py` L198 `param.analyze(cores=NUM_CORES)`（optimetrics，不是 `m3d.analyze`）；smarley2 `analyze_setup(name, blocking=False)` + Python 轮询。
- 非阻塞轮询（1.9.0 有这些成员）：`analyze_setup(name, blocking=False)`；`m3d.are_there_simulations_running`（**property，返回 float，见 analysis.py L2115–2133；不要加括号**）；`m3d.stop_simulations(clean_stop=True)`（L2159）；smarley2 `solve_watch.py` L48–86 的 2 s×连续 5 次空闲 + `solve_status` 判定。
- 核验手段：
  - `setup.is_solved`（`solve_setup.py` L372、L2252）：只查“报告量/解是否可用”；[三方实测] 对坏求解也为 True（2025 R2）；
  - `setup.get_profile()` → `self._app.get_profile(setup_name)` → `Profiles`（L442–458）；smarley2 用 `profile[setup_name].status`（`"Normal Completion"` / `"Engine Detected Error"`）且实测该判决在重新打开工程后仍在；**1.9.0 + 2026 R1 的 `Profiles` 结构与 `.status` 字段未实测**；
  - `m3d.export_convergence(setup, variations="", output_file=None) -> str`（`analysis.py` L1101–1136，`oModule.ExportConvergence`）：`setup` 可传 `"Setup1"` 或 `"Setup1 : LastAdaptive"`（自动去掉 `" : "` 后半），返回 `.prop` 文件路径；用解析该文件得到逐 pass 误差，而不是遍历 `get_profile()`（smarley2 经验：`get_profile()` 只有 timing steps）；
  - `m3d.odesktop.GetMessages(m3d.project_name, m3d.design_name, 0)`：会话级消息，**必须在 `release_desktop` 前读**（`smoke_eddy_current.py` L84；smarley2 `live_app.py` L287–290）；
  - 求解前 `m3d.validate_simple() == 1`（smarley2 L434；官方 `ansys/magnet-segmentation-toolkit` 的 `validate_and_analyze` 也是先 `validate_simple()` 再 `analyze_setup`，见 `backend/workflows/aedt.py` L308–321）。
- 1.9.0 还有 `solve_in_batch(...)`、`solve_inside(...)`（`maxwell.py` 列出的方法名，见 1.9 API 页），本轮未核对语义，非图形批处理路线可另行调研。

### 4.7 后处理：损耗、矩阵与报告类别

| 量 | 2025 R2 实测 / 公开用例 | 1.9.0 可用调用 | 2026 R1 状态 / 注意 |
|---|---|---|---|
| 实心导体铜损 | Loss 类 `SolidLoss`（smarley2 枚举与读数 292.84 mW）；PyETK Loss Table `["CoreLoss","SolidLoss"]` | `post.get_solution_data(expressions=["SolidLoss"], setup_sweep_name="Setup1 : LastAdaptive", report_category="AC Magnetic")` 或 `post.create_report(expressions="SolidLoss").get_solution_data()` | 名称/类别/默认单位 `UNVERIFIED`；按表达式逐个取 |
| 铁损 | `CoreLoss`；需材料有铁损系数且 `set_core_losses(...)`（v1.9.0 test L441–445；PyETK L92；`transformer.py` L100–104） | 同上；`setup.enable_expression_cache(["CoreLoss"], "Fields", "Phase='0deg' ", True)`（test L209） | 若想用 `CoreLoss` 需先定义铁损材料模型；`UNVERIFIED` |
| 绞线/利兹线铜损 | `StrandedLoss`、`StrandedLossAC`、`StrandedLossR`、`PerWindingSolidLoss(<w>)`；官方 `maxwell_icepak.py` 对 Litz + `is_solid=False` 用 `StrandedLossAC`；Ansys Help：`StrandedLossAC = StrandedLoss + 邻近/趋肤交流涡流损耗`（Litz 模型下报告），`StrandedLossR` 仅电压型绕组且用户输入 R、非外电路 | `post.create_report(expressions="StrandedLossAC") → report.get_solution_data() → get_expression_data(formula="magnitude")`（1.9.0 `CommonReport.get_solution_data` 存在，见下） | 官方示例按 `em_loss/1000` 当 W，**默认显示单位很可能是 mW**；`StrandedLossAC` 在非 Litz/无细丝建模时是否退化为 StrandedLoss 或不可用 `UNVERIFIED` |
| 场量欧姆损 | 原生 `FieldsReporter.EnterQty("OhmicLoss")` 体积分/导出（ML_MFT L1779–1790；tbarcha 04 L291–301）；Ansys Help “Loss Quantities”（2024 R2，直接读取）与 2025 R2 入门 PDF 摘要；PyETK 场图 `quantity="Ohmic_Loss"`（L87）；`Core_Loss`、`Mag_J`、`Mag_B` | `post.create_fieldplot_surface(assignment=faces, quantity="Ohmic_Loss"（或 "Mag_J"/"Core_Loss"）, intrinsics={"Freq":"500kHz","Phase":"0deg"}, plot_name=…)`；`post.get_scalar_field_value(quantity, scalar_function=…, object_name=…, object_type=…)` | 场图字符串是 `Ohmic_Loss`（下划线），原生 FieldsReporter 是 `OhmicLoss`（无下划线）；`post` 报告表达式 `"OhmicLoss"` **无可靠证据，UNVERIFIED，不要默认可用** |
| 矩阵 L/R/Z | `Matrix1.L(w1,w1)`、`R`、`Z`、`Lnom/Rnom/Znom`、`CplCoef(w1,w2)`；3D 实测 L 以 nH 显示、R 以 ohm 显示；Z 复数 `0.073144+j16.826 ohm` | `assign_matrix(MatrixACMagnetic(signal_sources=[SourceACMagnetic(name=…)], matrix_name="Matrix1"))`；`post.available_report_quantities(context={"Matrix1":"ReducedMatrix1"}, quantities_category="L"/"R"/"Z")`；`post.get_solution_data(expressions=…, context={"Matrix1":"ReducedMatrix1"})`；约简 `matrix.join_series(sources=[…], matrix_name="ReducedMatrix1", join_name=…)` / `join_parallel(...)` | 1.9.0 分派表没有 `"EddyCurrent"` 字面键（见 §0 第 4 条）；`join_series` 的前置检查 `self._app.solution_type not in [SolutionsMaxwell3D.EddyCurrent, SolutionsMaxwell3D.ACMagnetic]`（`maxwell_boundary.py` L683）在 2026.1 上下文两者都是 `"AC Magnetic"`，若运行期返回字面 `"EddyCurrent"` 也会抛错 |
| 电感/电压/电流 | Winding 类 `FluxLinkage(<w>)`, `InducedVoltage(<w>)`, `InputCurrent(<w>)`（smarley2 枚举）；PyECSim 用 `mag(InducedVoltage(w))` | `post.get_solution_data(domain="Sweep", primary_sweep_variable="Freq", expressions=["mag(InducedVoltage(w))"], …)` | PyECSim 是旧版 PyAEDT；1.9.0 下用 `expressions=["InducedVoltage(w)"]` + `get_expression_data(..., formula="mag")` 更稳 |
| 能量 | AC Magnetic **没有** energy 类：`Total_Energy/TotalEnergy/Energy/Total_Magnetic_Energy` 均不返回（smarley2 2025 R2 实测） | — | 不要向 `get_solution_data` 批量列表里放能量表达式，否则整批可能为空 |

**三种读数写法的 1.9.0 核对**：

1. **Report 对象法（官方 `maxwell_icepak.py`）**：`report = m3d.post.create_report(expressions="StrandedLossAC")`（[源码] `create_report` 返回 `Standard | … | bool`，`post/common.py` L1658–1670）；`report.get_solution_data()` 是 1.9.0 `visualization/report/common.py` L2070–2103 的 `CommonReport.get_solution_data()`，内部用 `self.traces` 的表达式名与 `self._post.get_solution_data_per_variation(...)` 取数，无数据返回 `False`。**风险**：`create_report` 在无 GUI/无显示环境下可能仍会真正创建报告图，并且失败时可能返回 `False`；必须判空，且多频时 `[0][0]` 只取第一个点，应结合 `primary_sweep_values` / `variations` 定位频率。
2. **`post.get_solution_data` 直取法（推荐数据优先）**：签名 `get_solution_data(expressions=None, setup_sweep_name=None, domain=None, variations=None, primary_sweep_variable=None, report_category=None, context=None, subdesign_id=None, polyline_points=1001, math_formula=None) -> SolutionData | bool`（`post/common.py` L1863–1875）。**逐表达式请求**（smarley2 L87–103 实测；Ansys_cc L502–511 同经验）；`setup_sweep_name` 用 `"Setup_AC : LastAdaptive"` 或 `"Setup_AC : Sweep1"`（具体 sweep 名从 `m3d.setup_sweeps_names` 查）；`domain="Sweep"`（频域）；`report_category="AC Magnetic"` 显式给；矩阵加 `context={"Matrix1":"ReducedMatrix1"}`（有约简时）或 `context={"Matrix1":"Matrix1"}`/省略。
3. **取数与单位**：`data.units_data[expr]` 给显示单位（1.9.0 `solution_data.py` L450–454）；`data.get_expression_data(expression, formula="real"|"imag"|"mag"|"magnitude"|"phase"|"phasedeg"|"db10"|"db20", convert_to_SI=True, use_quantity=False)`（L649–670、L743–745）可自动换算 SI；`convert_to_SI=False` 时按 `units_data` 手算（smarley2 `si_scale`）。返回 `(x, y)` 两个 numpy 数组；`data.primary_sweep_values`、`data.units_sweeps` 给出扫描轴与单位（Ansyas solver.py L229–250 用它换算 GHz/MHz/kHz/Hz）。

**报告类别（≥2025.2）**：
- [源码] `post.available_report_quantities(report_category="EddyCurrent", …)` 在 `desktop_class.aedt_version_id >= "2025.2"` 时自动把 `"EddyCurrent"` 改为 `"AC Magnetic"` 并 warning（`post/common.py` L421–425，注释：“From 2025R2, EddyCurrent category does not exist anymore”）。但 `create_report`/`get_solution_data` 的 `_get_report_object` 本身不会做这个替换。
- [源码] `report_category=None` 时：`create_report`/`get_solution_data` 先走 `_check_category_context`（L1422–1434）用 `get_all_report_quantities()` 按表达式自动匹配类别并 warning “No report category provided. Automatically identified …”，否则用 `design_solutions.report_type`（L1521–1522）。[官方示例日志] maxwell_icepak 文档页日志显示 “Automatically identified AC Magnetic”。因此 `report_category=None` 在 2025.2+ 可能可用，但**建议显式 `"AC Magnetic"` 并先调 `available_report_types()`/`available_quantities_categories()` 核对**。
- 1.9.0 的 `Maxwell3dConstants` 里 `"EddyCurrent"` 的 `report_type` 仍是 `"EddyCurrent"`、`"AC Magnetic"` 的是 `"AC Magnetic"`（`aedt_constants.py` L460–475）；若 AEDT 2026 R1 已取消 `EddyCurrent` 报告类别且运行期 `report_type` 为 `"EddyCurrent"`，不显式给 `report_category` 或自动识别失败就有风险 → `UNVERIFIED`。

### 4.8 参考骨架（合成示意，UNVERIFIED，未执行）

> 下面不是第三方代码摘抄，只是把 §4.1–4.7 的 1.9.0 签名拼成最小顺序；**几何（闭合铜回路/端面/空气域）、振幅与材料参数都必须用 PM-DOS 自有数据替换，且本机尚未实跑**。

```python
# UNVERIFIED：仅说明 1.9.0 签名顺序，未在本机执行；不可当“已可求解”脚本。
from ansys.aedt.core import Maxwell3d
from ansys.aedt.core.modules.boundary.maxwell_boundary import MatrixACMagnetic, SourceACMagnetic

# 1) 启动 + 运行期字符串探针
m3d = Maxwell3d(
    project=r"...\pmdos_ec_probe.aedt", design="EC_Probe",
    solution_type="EddyCurrent", version="2026.1",
    non_graphical=True, new_desktop=True, close_on_exit=False,
)
probe = {
    "pyaedt": __import__("ansys.aedt.core", fromlist=["__version__"]).__version__,
    "aedt_version_id": m3d.desktop_class.aedt_version_id,
    "solution_type": m3d.solution_type,
    "report_types": list(m3d.post.available_report_types()),
}

# 2) 几何/材料/区域（需真实闭合导体 + 两个端子面 + 空气域）
m3d.modeler.model_units = "mm"
m3d.modeler.create_box(origin=[0, 0, 0], sizes=[10, 5, 0.07], name="cu_solid", material="copper")
m3d.modeler.create_air_region(x_pos=50, y_pos=50, z_pos=50, x_neg=50, y_neg=50, z_neg=50)

# 3) 激励：面/端面路径 A；面 ID 用 list，in/out 成对
#    face_in, face_out 需由真实几何取得；此处仅示意参数名
# m3d.assign_current(assignment=[face_in], amplitude="1A", phase="0deg", solid=True, name="I_in")
# m3d.assign_current(assignment=[face_out], amplitude="1A", phase="0deg", solid=True, swap_direction=True, name="I_out")

# 4) 涡流效应（1.9.0：enable_eddy_effects=False 会强制 displacement=False）
m3d.eddy_effects_on(assignment=["cu_solid"], enable_eddy_effects=True, enable_displacement_current=False)

# 5) Setup + 扫频（可选）
setup = m3d.create_setup(name="Setup_EC")
setup.props["Frequency"] = "100kHz"
setup.props["MaximumPasses"] = 10
setup.props["PercentError"] = 1.0
setup.update()
# setup.add_eddy_current_sweep(sweep_type="LinearStep", start_frequency=100, stop_frequency=400,
#                               step_size=100, units="kHz", clear=True, save_all_fields=False)

# 6) 矩阵（先确认 probe["solution_type"]；1.9.0 分派表无 "EddyCurrent" 字面键）
# matrix = m3d.assign_matrix(MatrixACMagnetic(
#     signal_sources=[SourceACMagnetic(name="I_in")], matrix_name="Matrix1"))
# 若抛 AEDTRuntimeError，记录原始错误，不要静默改用未经验证的回退

# 7) 求解（没有 m3d.solve()；analyze 会先 save_project）
# ok = m3d.analyze_setup("Setup_EC", cores=2, use_auto_settings=False, blocking=True)
# 必须另存：validate_simple()、setup.is_solved、setup.get_profile()、export_convergence(...)、
#           odesktop.GetMessages(project, design, 0)（释放前读）、求解日志/时间

# 8) 后处理：逐表达式请求，记录 units_data；损耗名/类别先枚举再取
# q = m3d.post.available_report_quantities(report_category="AC Magnetic",
#         display_type="Data Table", quantities_category="Loss", context={"Matrix1": "Matrix1"})
# data = m3d.post.get_solution_data(expressions=["SolidLoss"], setup_sweep_name="Setup_EC : LastAdaptive",
#                                   report_category="AC Magnetic", context={"Matrix1": "Matrix1"})
# val = data.get_expression_data("SolidLoss", formula="mag", convert_to_SI=True) if data else None

# 9) 保存/释放 + PID 复查（release 报成功不等于进程退出）
# m3d.save_project()
# m3d.release_desktop(close_projects=True, close_desktop=True)
```

### 4.9 坑清单（现象 / 出处 / 状态）

1. **版本号照抄官方示例会找不到 AEDT**：示例写 `AEDT_VERSION="2027.1"`，本机是 v261（2026 R1）；1.9.0 可传 `"2026.1"`/`"2026R1"`。来源：[源码] 官方示例 L28/33 + 本地 `general_methods.py`；[官方文档] 1.9 API。
2. **`EddyCurrent` vs `AC Magnetic` 字符串分层**：构造参数可写 `"EddyCurrent"`；`SolutionsMaxwell3D.EddyCurrent` 在 2026.1 上下文等于 `"AC Magnetic"`；`m3d.solution_type` 取 `odesign.GetSolutionType()`；`assign_matrix` 分派表只有 `ACMagnetic` 没有字面 `"EddyCurrent"`；`join_series/join_parallel` 前置检查、`eddy_effects_on` 的 `supports_disp` 都依赖运行期字符串。来源：[源码] `constants.py`、`maxwell.py` L473–486/L697–701、`maxwell_boundary.py` L683；[官方文档] 1.9 `assign_matrix` 页；**1.9.0+2026 R1 运行期值 `UNVERIFIED`**。
3. **`assign_matrix` 只接受一个 dataclass 参数**：`assign_matrix(MatrixACMagnetic(signal_sources=[SourceACMagnetic(name=…)], matrix_name=…))`。Ansyas `assign_matrix(assignment=…, matrix_name=…)`、`post.common.available_report_quantities` docstring 里的 `assign_matrix(assignment=["Cur1",…])` 都是旧写法，1.9.0 会 `TypeError`（后者只是 docstring 滞后）。来源：[源码] `maxwell.py` L342–345、L485–494；Ansyas excitation.py L101–104。
4. **`create_setup` 未知 kwarg 被静默忽略**：`if setup[arg_name] is not None`；官方 PyETK 的 `setup.py` 写完 props 也没 `update()`（仅 add_eddy_current_sweep 分支触发 update）。稳妥：显式 `setup.props[...]` + `setup.update()` + 回读。来源：[源码] `maxwell.py` L2638–2642；PyETK setup.py L129–150。
5. **`add_eddy_current_sweep` 细节**：仅 setuptype 7/60；`clear=True` 覆盖既有子区间，`clear=False` 追加；`LinearCount` 的 `step_size` 是点数（RangeCount）；`SinglePoints` 只需 `start_frequency`；`save_all_fields=True` 默认。来源：[源码] `solve_setup.py` L4281–4370；[官方文档] 1.9 页；官方示例参数。
6. **激励单位/方向**：`assign_current` 数值按 A、字符串原样；`assign_winding` 数值 `current` 按 A；`assign_voltage` 数值按 **mV**；`swap_direction=True` 写 `Point out of terminal=True` 反向；`polarity="Negative"` 对 `assign_coil` 同理；3D 面 ID 列表写 `Faces`，对象名写 `Objects`，二选一别混。来源：[源码] `maxwell.py` L843–895、L1420–1431、L1490–1514；test L135–177。
7. **`eddy_effects_on(enable_eddy_effects=False)` 强制关闭 displacement**（L693–695）；官方 bath_plate 传 `False, True` 的注释意图与实际写入不一致（1.9.0 推断）。`supports_disp` 依赖运行期字符串（见坑 2）。来源：[源码] `maxwell.py` L638–739。
8. **`analyze` 会先 `save_project()`**（L1816）；`analyze_setup` 不会。用 `analyze(setup=…)` 时覆盖的是当前 `project_file`，若工程路径没先设好会把文件写到默认位置；官方示例都先给 `project=完整路径`。来源：[源码] `analysis.py` L1816；官方示例 L47–48/L64–66。
9. **`is_solved` 会假阳性**：坏求解（子进程 `3dedy` 退出、`Engine Detected Error`、矩阵 NaN）仍可为 True；应同时检查 `get_profile()[setup].status`、`export_convergence`、`GetMessages`（释放前）和数值量级/NaN。来源：[三方实测] smarley2 `solve_watch.py` L59–66、`live_app.py` L142–184、`m8b` L198–223；1.9.0+2026 R1 `UNVERIFIED`。
10. **损耗表达式/单位**：报告 Loss 类用 `SolidLoss`/`CoreLoss`/`StrandedLoss*`；`OhmicLoss`/`Ohmic_Loss` 是场量，不是报告表达式；官方 `StrandedLossAC` 取回值除以 1000 才当 W，默认显示单位很可能是 mW；用 `units_data`/`convert_to_SI=True` 且记录原始值+单位。来源：[三方实测] smarley2 `result_expressions.py`、`m8b` L155–187；[官方文档] Ansys Help Loss Quantities、PyAEDT 示例日志；[源码] `solution_data.py` L450–454、L743–745。
11. **批量 `get_solution_data` 是 all-or-nothing**：列表里一个未知量（如 `Total_Energy`）会让整批为空；逐表达式查（smarley2 2025.2 实测；Ansys_cc L502–511 同经验）。来源：[三方实测]+[源码经验]。
12. **报告类别在 ≥2025.2 改名**：`"EddyCurrent"` 类别不存在；`available_report_quantities` 自动改写并 warning；`create_report/get_solution_data` 不自动改写，只能靠 `report_category=None` 的自动识别或显式 `"AC Magnetic"`。来源：[源码] `post/common.py` L421–425、L1422–1434、L1521–1522；[官方示例日志] “Automatically identified AC Magnetic”。
13. **桌面进程残留**：`new_desktop=True + close_on_exit=False` 初始化失败留无主进程；`release_desktop()` 报成功后进程仍可能在；`GetMessages` 释放前读。来源：[三方实测] smarley2 `desktop_cleanup.py`、`live_app.py` L275–290；`smoke_eddy_current.py` L123–127。1.9.0+2026 R1 非图形行为 `UNVERIFIED`。
14. **`add_winding_coils` 的 `coils` 类型**：1.9.0 签名标注 `list`；官方 `maxwell_icepak.py` L154 与 v1.9.0 test / smarley2 传 list；PyETK winding.py L744、PyECSim L966–967 传单个字符串。混合来源，1.9.0 下字符串是否被接受 `UNVERIFIED`，PM-DOS 用 list。

---

## 5. 对 PM-DOS 下一步的建议（只读调研结论，不改代码）

1. **先做一次“只探针、不建物理模型”的 1.9.0 + 2026 R1 会话**（仅在用户明确授权启动 AEDT 时）：以 `non_graphical=True, new_desktop=True, close_on_exit=False` 新建空 `Maxwell3d(solution_type="EddyCurrent", version="2026.1")`，记录 `m3d.solution_type`、`design_solutions.report_type`、`available_report_types()`、`available_quantities_categories()`、`create_setup()` 的 `setup.props`（验证 default_setup=7）、以及空会话/最小模型下 `assign_matrix(MatrixACMagnetic(...))` 是否抛 `AEDTRuntimeError`；结束时保存 JSON 并复查 PID 是否退出。该探针不接入默认测试/CI，不标记为仿真结果。
2. **首跑用路径 A（`assign_current` 双端面）+ `SolidLoss`**：单块实心铜闭合导体（如 U 形/带两端面的铜块）+ 空气域 + `eddy_effects_on(True, False)` + `create_setup("Setup_EC")` + `analyze_setup(..., blocking=True)`；先 `validate_simple()`，求解后保存 `is_solved`、`get_profile()`、`export_convergence`、`GetMessages`、`SolidLoss`（逐表达式、带单位）与 `Ohmic_Loss` 场图/积分（若场图可用）并做量级/网格趋势核对。A 通过后再试路径 B（`assign_coil`+`assign_winding(is_solid=False)`+`add_winding_coils`）的 Litz/stranded 与 `StrandedLossAC`，并与路径 A/解析电阻对照。
3. **不把 `"OhmicLoss"` 当作报告表达式硬编码**；损耗清单以 `available_report_quantities(quantities_category="Loss")` 的实测枚举为准，并把枚举结果写入 run manifest（同时记录 `report_category` 实际值）。
4. **许可白名单**：MIT/Apache-2.0 仓库（`ansys/pyaedt`、`ansys/pyaedt-examples`、`ansys/ansys-pyetk`、`smarley2/AnsysPyAEDT`、`WurthElektronik/Ansyas`、`Charlies993/PyECSim`）可作为阅读与（保留版权/许可/commit 声明后）短片段参考；**无许可证仓库**（`tbarcha-yek`、`ML_MFT`、`sduwby`、`QY7`、`DerekLF`、`mohamanaboubakar18` 等）只读事实，不复制代码/数据；本文档未复制任何第三方代码块。
5. **保留升级/回退余地**：若探针显示 1.9.0 在 2026 R1 上 `assign_matrix`/位移电流/损耗类别存在阻断，则在适配器内按实测字符串选择（并在 manifest 记录原生字符串），或评估升版 PyAEDT；不要在未实测前把 `"AC Magnetic"` 作为唯一构造值写死。

---

## 6. 仍未确认（UNVERIFIED / UNKNOWN）

- **UNVERIFIED（核心）**：PyAEDT 1.9.0 + AEDT 2026 R1 下 `Maxwell3d(solution_type="EddyCurrent")` 的 `m3d.solution_type` 运行期返回值；`assign_matrix`、`join_series/join_parallel`、`eddy_effects_on` 的 `Displacement Current` 分支是否因此报错/失效；构造 `solution_type="AC Magnetic"` 是否绕过该问题。
- **UNVERIFIED**：AEDT 2026 R1 的 Loss 报告类别名称（`EddyCurrent` 是否已完全不存在）、可枚举损耗表达式是否仍为 `CoreLoss/SolidLoss/PerWindingSolidLoss/StrandedLoss/StrandedLossAC/StrandedLossR`、默认显示单位是否 mW、`StrandedLossAC` 对非 Litz/`is_solid=False` 绕组的可用性。
- **UNVERIFIED**：2026 R1 中 `post.create_report(expressions=…).get_solution_data()` 在 `non_graphical=True` 下是否要求 GUI/渲染、`report_category=None` 自动识别是否总能识别为 `"AC Magnetic"`；`data.get_expression_data(..., convert_to_SI=True)` 对 mW/dB 损耗的换算结果。
- **UNVERIFIED**：`setup.get_profile()` 在 1.9.0 + 2026 R1 的 `Profiles` 结构、`.status` 字段、`export_convergence` 的 `.prop` 文本格式是否与 smarley2 在 2025 R2 观察一致；`is_solved` 假阳性是否同样存在。
- **UNVERIFIED**：1.9.0 + 2026 R1 的 `non_graphical=True` 启动/释放、`new_desktop=True` 会话附着、`release_desktop` 后进程残留；公开材料没有此组合的实跑记录。
- **UNVERIFIED**：`assign_current_density_terminal`/`assign_current_density` 在 3D 涡流导体激励中的正确用法与物理语义（无公开示例；仅系统测试）；`add_winding_coils(coils=<str>)` 在 1.9.0 是否接受。
- **UNKNOWN**：`OhmicLoss` 能否作为报告表达式（不是场量）在任何 AEDT 2026 R1 涡流报告中使用；`StrandedLossAC`/`SolidLoss` 与场量 `Ohmic_Loss` 体积分的数值一致性。
- **未做**：本轮没有执行任何求解/第三方代码，没有验证 Ansys license、网格无关性、AC 铜损/电感数值精度；没有读取 `Sunidhi-Satika/Planar_Transformer` 等无许可证仓库代码（前序文档已读，本文只引用其结论作为背景，不作为新增证据）。所有硬件仍为 `NOT_RELEASED`。

---

## 附录 A：主要引用链接（2026-12-28 读取）

**PyAEDT 1.9.0 源码 / 系统测试（MIT）**
- 系统测试 v1.9.0：<https://github.com/ansys/pyaedt/blob/v1.9.0/tests/system/general/test_maxwell_3d.py>
- `maxwell.py` v1.9.0：<https://github.com/ansys/pyaedt/blob/v1.9.0/src/ansys/aedt/core/maxwell.py>
- `maxwell_boundary.py` v1.9.0：<https://github.com/ansys/pyaedt/blob/v1.9.0/src/ansys/aedt/core/modules/boundary/maxwell_boundary.py>
- `generic/constants.py` v1.9.0：<https://github.com/ansys/pyaedt/blob/v1.9.0/src/ansys/aedt/core/generic/constants.py>
- `generic/aedt_constants.py` v1.9.0：<https://github.com/ansys/pyaedt/blob/v1.9.0/src/ansys/aedt/core/generic/aedt_constants.py>
- `visualization/post/common.py` v1.9.0：<https://github.com/ansys/pyaedt/blob/v1.9.0/src/ansys/aedt/core/visualization/post/common.py>
- `application/design_solutions.py` v1.9.0：<https://github.com/ansys/pyaedt/blob/v1.9.0/src/ansys/aedt/core/application/design_solutions.py>
- `modules/solve_setup.py` v1.9.0：<https://github.com/ansys/pyaedt/blob/v1.9.0/src/ansys/aedt/core/modules/solve_setup.py>
- `modules/setup_templates.py` v1.9.0：<https://github.com/ansys/pyaedt/blob/v1.9.0/src/ansys/aedt/core/modules/setup_templates.py>
- `application/analysis.py` v1.9.0：<https://github.com/ansys/pyaedt/blob/v1.9.0/src/ansys/aedt/core/application/analysis.py>
- 发布元数据：<https://pypi.org/pypi/pyaedt/1.9.0/json>；<https://api.github.com/repos/ansys/pyaedt/releases/tags/v1.9.0>

**官方文档（本轮实际读取）**
- PyAEDT 1.9 API `Maxwell3d`：<https://aedt.docs.pyansys.com/version/1.9/API/_autosummary/ansys.aedt.core.maxwell.Maxwell3d.html>
- `Maxwell3d.assign_current`（1.9）：<https://aedt.docs.pyansys.com/version/1.9/API/_autosummary/ansys.aedt.core.maxwell.Maxwell3d.assign_current.html>
- `Maxwell3d.assign_winding`（1.9）：<https://aedt.docs.pyansys.com/version/1.9/API/_autosummary/ansys.aedt.core.maxwell.Maxwell3d.assign_winding.html>
- `Maxwell3d.assign_matrix`（1.9，Supported solution types 不含 EddyCurrent）：<https://aedt.docs.pyansys.com/version/1.9/API/_autosummary/ansys.aedt.core.maxwell.Maxwell3d.assign_matrix.html>
- `Maxwell3d.create_setup`（1.9）：<https://aedt.docs.pyansys.com/version/1.9/API/_autosummary/ansys.aedt.core.maxwell.Maxwell3d.create_setup.html>
- `Maxwell3d.analyze`（1.9）：<https://aedt.docs.pyansys.com/version/1.9/API/_autosummary/ansys.aedt.core.maxwell.Maxwell3d.analyze.html>
- `SetupMaxwell.add_eddy_current_sweep`（1.9）：<https://aedt.docs.pyansys.com/version/1.9/API/_autosummary/ansys.aedt.core.modules.solve_setup.SetupMaxwell.add_eddy_current_sweep.html>
- `Maxwell3d.assign_current_density_terminal`（1.9）：<https://aedt.docs.pyansys.com/version/1.9/API/_autosummary/ansys.aedt.core.maxwell.Maxwell3d.assign_current_density_terminal.html>
- Ansys Maxwell Help “Loss Quantities”（2024 R2，本轮直接读取）：<https://ansyshelp.ansys.com/public/Views/Secured/Electronics/v242/en/Subsystems/Maxwell/Content/LossQuantities.htm>
- Ansys Help “Getting Started with Maxwell 3D AC Magnetic (Eddy Current) Problem”（2025 R2 PDF，仅检索摘要，未直接打开）：<https://ansyshelp.ansys.com/public/Views/Secured/Electronics/v252/en/PDFs/Maxwell%203D%20AC%20Magnetic%20(Eddy%20Current)%20Problem.pdf>
- PyAEDT 示例页 Maxwell 3D-Icepak：<https://examples.aedt.docs.pyansys.com/version/dev/examples/low_frequency/multiphysics/maxwell_icepak.html>
- PyAEDT 示例页 Bath plate：<https://examples.aedt.docs.pyansys.com/version/dev/examples/low_frequency/team_problem/bath_plate.html>
- PyAEDT 示例页 Asymmetric conductor：<https://examples.aedt.docs.pyansys.com/version/dev/examples/low_frequency/team_problem/asymmetric_conductor.html>

**Ansys 官方示例 / 工具包**
- `maxwell_icepak.py` @ `0009b3e`：<https://github.com/ansys/pyaedt-examples/blob/0009b3e49015c85650b260193c3e1acd346ad04a/examples/low_frequency/multiphysics/maxwell_icepak.py>
- `bath_plate.py` @ `0009b3e`：<https://github.com/ansys/pyaedt-examples/blob/0009b3e49015c85650b260193c3e1acd346ad04a/examples/low_frequency/team_problem/bath_plate.py>
- `asymmetric_conductor.py` @ `0009b3e`：<https://github.com/ansys/pyaedt-examples/blob/0009b3e49015c85650b260193c3e1acd346ad04a/examples/low_frequency/team_problem/asymmetric_conductor.py>
- `choke.py` @ `0009b3e`：<https://github.com/ansys/pyaedt-examples/blob/0009b3e49015c85650b260193c3e1acd346ad04a/examples/low_frequency/magnetic/choke.py>
- `transformer.py` @ `0009b3e`：<https://github.com/ansys/pyaedt-examples/blob/0009b3e49015c85650b260193c3e1acd346ad04a/examples/low_frequency/motor/aedt_motor/transformer.py>
- PyETK `setup.py` @ `d513c96`：<https://github.com/ansys/ansys-pyetk/blob/d513c9630a547163a020e1fd29aa022741de2873/src/ansys/aedt/toolkits/electronic_transformer/backend/workflows/setup.py>
- PyETK `post_processing.py` @ `d513c96`：<https://github.com/ansys/ansys-pyetk/blob/d513c9630a547163a020e1fd29aa022741de2873/src/ansys/aedt/toolkits/electronic_transformer/backend/workflows/post_processing.py>
- PyETK `winding.py` @ `d513c96`：<https://github.com/ansys/ansys-pyetk/blob/d513c9630a547163a020e1fd29aa022741de2873/src/ansys/aedt/toolkits/electronic_transformer/backend/workflows/winding.py>
- PyETK `api.py` @ `d513c96`：<https://github.com/ansys/ansys-pyetk/blob/d513c9630a547163a020e1fd29aa022741de2873/src/ansys/aedt/toolkits/electronic_transformer/backend/api.py>
- `pyaedt-mcp/contexts.py` @ `f41f484`：<https://github.com/ansys/pyaedt-mcp/blob/f41f484a787a338b98b713848791a2e17249b0aa/src/ansys/aedt/mcp/contexts.py>
- `magnet-segmentation-toolkit/aedt.py` @ `757ca8a`：<https://github.com/ansys/magnet-segmentation-toolkit/blob/757ca8ad74448d1a85b676bb0aa64307a6edc467/src/ansys/aedt/toolkits/magnet_segmentation/backend/workflows/aedt.py>

**第三方仓库（保留 commit/许可；无许可者只引用链接与事实）**
- `smarley2/AnsysPyAEDT` `maxwell3d.py`：<https://github.com/smarley2/AnsysPyAEDT/blob/455d7c5ab2d11287dec30546d100e72702e7f505/src/inductor_designer/adapters/pyaedt/maxwell3d.py>
- `smarley2/AnsysPyAEDT` `live_app.py`：<https://github.com/smarley2/AnsysPyAEDT/blob/455d7c5ab2d11287dec30546d100e72702e7f505/src/inductor_designer/adapters/pyaedt/live_app.py>
- `smarley2/AnsysPyAEDT` `solve_watch.py`：<https://github.com/smarley2/AnsysPyAEDT/blob/455d7c5ab2d11287dec30546d100e72702e7f505/src/inductor_designer/adapters/pyaedt/solve_watch.py>
- `smarley2/AnsysPyAEDT` `desktop_cleanup.py`：<https://github.com/smarley2/AnsysPyAEDT/blob/455d7c5ab2d11287dec30546d100e72702e7f505/src/inductor_designer/adapters/pyaedt/desktop_cleanup.py>
- `smarley2/AnsysPyAEDT` `result_expressions.py`：<https://github.com/smarley2/AnsysPyAEDT/blob/455d7c5ab2d11287dec30546d100e72702e7f505/src/inductor_designer/simulation/result_expressions.py>
- `smarley2/AnsysPyAEDT` `m8b-results-evidence.md`：<https://github.com/smarley2/AnsysPyAEDT/blob/455d7c5ab2d11287dec30546d100e72702e7f505/docs/development/m8b-results-evidence.md>
- `smarley2/AnsysPyAEDT` `aedt-matrix.yml`：<https://github.com/smarley2/AnsysPyAEDT/blob/455d7c5ab2d11287dec30546d100e72702e7f505/compatibility/aedt-matrix.yml>
- `WurthElektronik/Ansyas` `solver.py`：<https://github.com/WurthElektronik/Ansyas/blob/15242a639832dd9167c278a76b973047b2525996/src/Ansyas/backends/ansys/solver.py>
- `WurthElektronik/Ansyas` `excitation.py`：<https://github.com/WurthElektronik/Ansyas/blob/15242a639832dd9167c278a76b973047b2525996/src/Ansyas/backends/ansys/excitation.py>
- `WurthElektronik/Ansyas` `ansyas.py`：<https://github.com/WurthElektronik/Ansyas/blob/15242a639832dd9167c278a76b973047b2525996/src/Ansyas/ansyas.py>
- `WurthElektronik/Ansyas` `meshing.py`：<https://github.com/WurthElektronik/Ansyas/blob/15242a639832dd9167c278a76b973047b2525996/src/Ansyas/backends/ansys/meshing.py>
- `WurthElektronik/Ansyas` `outputs.py`：<https://github.com/WurthElektronik/Ansyas/blob/15242a639832dd9167c278a76b973047b2525996/src/Ansyas/outputs.py>
- `Charlies993/PyECSim` `simulation_loader.py`：<https://github.com/Charlies993/PyECSim/blob/4eb3e29c74bee65612042e90cef2ded459460d54/simulation_loader.py>
- `tbarcha-yek/Planar-Magnetics-Studio` `MAXWELL_2026.md`：<https://github.com/tbarcha-yek/Planar-Magnetics-Studio/blob/a28446f43d6a5595dcf5095c7f1c9791422c62cb/MAXWELL_2026.md>
- `tbarcha-yek/Planar-Magnetics-Studio` `04_check_foil_loss.py`：<https://github.com/tbarcha-yek/Planar-Magnetics-Studio/blob/a28446f43d6a5595dcf5095c7f1c9791422c62cb/maxwell_tests/foil_circuit/04_check_foil_loss.py>
- `tbarcha-yek/Planar-Magnetics-Studio` `_maxwell.py`：<https://github.com/tbarcha-yek/Planar-Magnetics-Studio/blob/a28446f43d6a5595dcf5095c7f1c9791422c62cb/maxwell_tests/rlc_validation/_maxwell.py>
- `Schwalbe262/ML_MFT` `run_ansys_ref.py`：<https://github.com/Schwalbe262/ML_MFT/blob/162a4478c3192c86d515b317c633f5fc5f3d788e/core_type/solid_model/run_ansys_ref.py>
- `Charlie-Wang-03/agentic-simulation-lab` `smoke_eddy_current.py`：<https://github.com/Charlie-Wang-03/agentic-simulation-lab/blob/715684d49065a8452ef6bebb7ccda804be8a773b/benchmarks/electromagnetics/cases/smoke_eddy_current.py>
- `QY7/Power_toys` `tranformer.py`：<https://github.com/QY7/Power_toys/blob/807c00d3e82b426da6179d6f554382b885894e03/power_toys/components/transformer/tranformer.py>
- `sduwby/AnsysAgent` `maxwell_tools.py`：<https://github.com/sduwby/AnsysAgent/blob/5c56ad13076cacd047a32c8182127795e201aeb6/tools/maxwell_tools.py>
- `sduwby/AnsysAgent` `result_tools.py`：<https://github.com/sduwby/AnsysAgent/blob/5c56ad13076cacd047a32c8182127795e201aeb6/tools/result_tools.py>
- `hmp30072003-byte/skill-pyaedt-maxwell-winding-setup` `build_maxwell_winding.py`：<https://github.com/hmp30072003-byte/skill-pyaedt-maxwell-winding-setup/blob/6b1e793a641d276182f02ae8f323d618f0d44a60/.agents/skills/pyaedt-maxwell-winding-setup/scripts/build_maxwell_winding.py>
- `DerekLF/CoupledCoilAnsysMaxwell` `3.1.1 Single Coil Python script.py`：<https://github.com/DerekLF/CoupledCoilAnsysMaxwell/blob/da5b8cffcf4c2791708ade0c71f6cf87283a2cbf/3.1.1%20Single%20Coil%20Python%20script.py>
- `AI-RICE/MachineDesign` `computation.py`：<https://github.com/AI-RICE/MachineDesign/blob/47cd379e5409a71693a16bcba8c0441c4f54c36e/machine_design/designs/computation.py>
- `mohamanaboubakar18/Ansys_Transformer_Simulation` `post_traitement_ansys.py`：<https://github.com/mohamanaboubakar18/Ansys_Transformer_Simulation/blob/50b602b8635b6e2d31d561ebea8ab0a4abfe7b9a/scripts_python/post_traitement_ansys.py>
- `geexie/QmQ` `m3d.py`：<https://github.com/geexie/QmQ/blob/f3468bc3856c25dc847f3cae140c69e91d608b8d/m3d.py>
- `kkkk-rapper/Ansys_cc` `aedt_ops.py`：<https://github.com/kkkk-rapper/Ansys_cc/blob/14e3ff4c800c91b00f3921423fba5fe42a9754f8/aedt_ops.py>
- `Justin-618/ansys-maxwell-skill` `maxwell_workflow.py`：<https://github.com/Justin-618/ansys-maxwell-skill/blob/f64b8c811ad8a514d80c77fa8f51a7d14a96c16a/scripts/maxwell_workflow.py>

---

## 附录 B：本地 PyAEDT 1.9.0 源码核对行号速查

本地前缀 `D:\DevTools\Python313\Lib\site-packages\ansys\aedt\core\`：

| 文件 | 行号 | 事实 |
|---|---|---|
| `maxwell.py` | 342–345, 473–499 | `assign_matrix(self, args)` 单参数；dispatcher 无字面 `"EddyCurrent"`，无匹配抛 `AEDTRuntimeError`；`isinstance(args, schema)` 类型错抛 `TypeError` |
| `maxwell.py` | 638–739 | `eddy_effects_on`；L678–680 无导体抛错；L693–695 `enable_eddy_effects=False` 强制 displacement=False；L697–701 `supports_disp` 列表；L738 `SetEddyEffect` |
| `maxwell.py` | 784–895 | `assign_current` 签名；L843–844 数值→`"…A"`；L849 `convert_to_selections`；L851–865 3D `Faces`/`Objects`；L866–886 `IsSolid`/`Point out of terminal`/`Phase`/`CurrentExcitationModel` |
| `maxwell.py` | 1354–1447 | `assign_winding` 签名 + props（L1420–1431）+ 自动 `assign_coil`/`add_winding_coils`（L1432–1446） |
| `maxwell.py` | 1450, 1490–1514 | `add_winding_coils(assignment, coils)`；`assign_coil(assignment, conductors_number=1, polarity="Positive", name=None)` |
| `maxwell.py` | 1932–1973 | `assign_current_density(assignment, current_density_name=None, phase="0deg", current_density_x="0", current_density_y="0", current_density_z="0", …, coordinate_system="Global", coordinate_system_type="Cartesian")` |
| `maxwell.py` | 2589–2643 | `create_setup`；`setup_type=None` 取 `default_setup`；L2638–2642 kwargs 静默跳过 + `setup.update()` |
| `maxwell.py` | 2881–2916 | `Maxwell3d.__init__` 签名 |
| `maxwell.py` | 3070–3140 | `assign_current_density_terminal`；允许解答类型（L3104–3111）；3D `Faces`；多面 group 命名；重名由 `_create_boundary` 抛错 |
| `generic/constants.py` | 816–864, 1319–1376 | `DynamicMeta` 版本化；`SolutionsMaxwell3D` 基值与 `__versioned["2025.1"]` |
| `generic/aedt_constants.py` | 452–475 | `Maxwell3dConstants.solution_types` 的 `EddyCurrent` 与 `AC Magnetic` 条目（default_setup 7，report_type 分别 EddyCurrent / AC Magnetic） |
| `application/design_solutions.py` | 70–77, 97–108 | `solution_type` 读 `odesign.GetSolutionType()`；setter 查 `_solution_options` 后 `SetSolutionType` |
| `application/design.py` | 3047, 3114 | `close_desktop()`；`release_desktop(close_projects=True, close_desktop=True)` |
| `modules/setup_templates.py` | 305–334 | `SweepEddyCurrent`/`EddyCurrent` 默认值（`Frequency="60Hz"` 等） |
| `modules/solve_setup.py` | 372, 442–458, 2252, 4281–4370 | `is_solved`；`get_profile()`；`SetupMaxwell.is_solved`；`add_eddy_current_sweep`（L4333–4335 setuptype 7/60，L4339–4349 各 sweep 类型，L4351–4365 clear/追加/update） |
| `application/analysis.py` | 1101–1136, 1752–1837, 1994–2048, 2115–2133, 2159 | `export_convergence`；`analyze`（L1816 `save_project()`）；`analyze_setup`；`are_there_simulations_running` property；`stop_simulations` |
| `visualization/post/common.py` | 350–425, 1405–1452, 1513, 1521–1522, 1638–1670, 1863–1875 | `available_report_quantities`（L421–425 ≥2025.2 改写 + warning）；`_check_category_context` 自动识别；`_get_report_object` 默认类别；`create_report` 返回类型；`get_solution_data` 签名 |
| `visualization/report/common.py` | 2070–2103 | `CommonReport.get_solution_data()`（官方 icepak `report.get_solution_data()` 在 1.9.0 可用） |
| `visualization/post/solution_data.py` | 450–454, 649–670, 743–745 | `units_data[expr] = nominal_variation.GetDataUnits(expr)`；`get_expression_data(expression, formula="real", convert_to_SI=False, use_quantity=False, sweeps=None)`；`convert_to_SI` 分支 |
| `modules/boundary/maxwell_boundary.py` | 157–204, 621–695 | `SourceACMagnetic`（`return_path="infinite"` 仅 2D）、`MatrixACMagnetic(signal_sources, matrix_name=None)`；`join_series/join_parallel`；L683 前置检查 `solution_type in [EddyCurrent, ACMagnetic]` |
| `modules/mesh.py` | 1297–1305 | `assign_skin_depth(assignment, skin_depth="0.2mm", maximum_elements=None, triangulation_max_length="0.1mm", layers_number="2", name=None)` |
| `desktop.py` | 34, 660, 701, 901–947, 2322 | `Desktop(version="2026.1", non_graphical=True)` 示例；版本归一化；`aedt_version_id`/`aedt_version_string` 示例 `"2026.1"`/`"2026.1.4"`；`release_desktop(close_projects=True, close_on_exit=True)` |
| `internal/desktop_sessions.py` | 30 | `_desktop_sessions: dict[int, "Desktop"] = {}`（私有会话注册表，smarley2 清理逻辑引用） |
| `generic/general_methods.py` | — | `_normalize_version_to_string` 接受 3 位/5 位/float/`2025R2`/`2025 R2` 等格式并归一为 `20xx.y` |

> 本文所有第三方仓库均通过 GitHub REST/raw 读取元数据与文件；引用遵守各仓库许可（MIT/Apache-2.0 保留署名与 commit；无许可证/非商业仓库仅引用链接与事实）。文中没有复制任何第三方源码块；§4.8 骨架为本轮合成的原创示意并标 `UNVERIFIED`。
