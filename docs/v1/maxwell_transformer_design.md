# PM-DOS Studio V1 Maxwell 完整变压器三维建模规格 / 干跑 / 证据导入（maxwell_design）

> 状态：离线干跑规格与只读证据导入层，研究用途，**硬件 NOT_RELEASED**。  
> 代码：`src/planarmag/studio/maxwell_design.py`  
> 测试：`tests/test_studio_maxwell_design.py`  
> 任务：T12 Maxwell 完整变压器三维建模（基线 `main@7ae4939`；仅新增本模块/测试/文档/报告与可选干跑 spec）  
> 约束：不启动/不调用 AEDT/Maxwell/PyAEDT、RPC、网络或子进程；不结束/干预任何已有 AEDT 进程；不伪造未运行结果或缺失证据；不写仓库既有文件。

## 1. 定位与边界

`maxwell_design` 是 Studio V1 的 Maxwell 三维建模**规格与证据层**，把“要建什么模型、用哪个求解器算什么物理量、现有真实结果覆盖到哪一步、差哪些输入才能真实运行”结构化、可审阅、可确定性复现，但**本层本身绝不执行求解**。

- **规划**：`maxwell_stage_specs(project)` 为任务书 A–F 六阶段生成求解器无关的参数化规格（几何/材料/区域/边界/激励/端口端子/网格自适应/求解器映射/参数/提取目标/预检/状态）。所有阶段 `executed=False`；未运行状态只取 `PLANNED / DESIGN_ONLY / BLOCKED`（顶层 `DRY_RUN_PLANNED`；非法项目输入 `INVALID_INPUT`）。
- **证据导入**：`import_existing_maxwell_results()` 只读导入仓库内既有真实 Maxwell 结果（PM020 SPPS、PM020 terminal 2via DC/AC、V0.1.6 2via benchmark、V0.1.7 低频锚点、V0.1.8 DC BLOCKED 与终端平衡审计、6 kW/16.5 kW 存档参考），缺失/不可解析文件标记 `MISSING/UNREADABLE`，不编造数值；给出逐阶段覆盖与缺口，供 GUI 展示。
- **干跑规格**：`build_pyaedt_case_spec(stage, project, out_dir)` 为输入完整的阶段（演示项目 A/B/C）生成确定性、参数化 JSON case spec，并可写一个**惰性 PyAEDT 干跑预览脚本**（只读 spec 并打印摘要，不导入 ansys/pyaedt、不连接 AEDT、不调用求解）；全部文件只写入 `out_dir`。输入不足/占位阶段返回 `BLOCKED/MISSING_INPUTS` 与缺失清单，不写文件。
- **只读预检**：`preflight_maxwell_design(stage, project)` 检查输入完整性、内存/磁盘门槛、已有 AEDT 系进程与基线/证据文件完整性；不降低内存门槛、不启动求解器、不结束任何进程。
- **边界**：单柱 SPPS 教学包络不是厂商磁芯图纸；8/16 层四柱与磁集成仅为参数化占位/候选；所有物理设计、热、绝缘、安规、制造均未签核，**NOT_RELEASED**。

## 2. 公共 API 与返回契约

```python
from planarmag.studio.maxwell_design import (
    maxwell_stage_specs,          # (project, *, root=None) -> dict
    build_stage_plans,            # 别名
    import_existing_maxwell_results,  # (*, root=None) -> dict
    build_pyaedt_case_spec,       # (stage, project, out_dir, *, root=None, write_script=True) -> dict
    preflight_maxwell_design,     # (stage, project, *, root=None) -> dict
)
```

`root` 为可选仓库根（默认由模块路径推导），供测试使用隔离目录。

### 2.1 `maxwell_stage_specs(project)` 顶层

| 键 | 说明 |
|---|---|
| `ok` / `status` | 成功 `True / "DRY_RUN_PLANNED"`；非法输入 `False / "INVALID_INPUT"` + `errors` |
| `hardware` | 恒为 `"NOT_RELEASED"` |
| `executed` / `solver_invoked` / `any_stage_executed` | 恒为 `False` |
| `project_id` / `project_profile` | 项目标识与解析画像：`winding_layer_count`、`layer_sequence`、`is_4L_SPPS` 系标志、`is_6layer/8layer/16layer_extension`、`is_6kw_reference`、`is_16k5_candidate`、`candidate_only`、`extension_class`、`missing_inputs` 无关的解析 warnings |
| `counts` / `stage_ids` / `stages` / `by_stage` | A–F 六阶段列表与索引 |
| `solver_mapping_policy` | 通用“物理量→求解器”策略（同 `SOLVER_BY_QUANTITY`） |
| `memory_gate_gib` / `memory_gate_floor_gib` / `disk_gate_gib` | 阶段内存门槛与下限（不得降低）、磁盘门槛 |
| `baseline` / `warnings` / `limitations` | 只读基线文件路径/是否存在/SHA-256、汇总告警与边界 |

每阶段 `stages[i]` 字段：`stage, name, name_en, status, executed, solver_invoked, input_status, design_only, missing_inputs, blocked_reasons, geometry, materials, regions, boundaries, excitations, ports, terminals, mesh_adaptive, solver_by_quantity, parameters, extraction_targets, preflight, assumptions, limitations, warnings, provenance, hardware`。任务书中的 “ports/terminals” 对应 `ports` 与 `terminals` 两个字段；“mesh/adaptive” 对应 `mesh_adaptive`。

### 2.2 `import_existing_maxwell_results()` 顶层

`ok, status("PARTIAL_EVIDENCE_PRESENT"/"NO_EVIDENCE_PRESENT"), hardware, read_only(True), solver_invoked(False), solver_launched(False), derived_from, evidence[], spps, terminal_2via, v016_2via_benchmark, v017_lowfreq_anchor, v018_dc_conduction, terminal_balance_audit, matrix6k_reference, candidate_16k5_interface, results[], stage_coverage{A..F,thermal}, missing_sources[], warnings[], limitations[]`。

`evidence[]` 每项含 `id, label, source_tier, status, available, stage_coverage, scope, limitations, files[{relpath, exists, sha256, error}]`；`results[]` 为 GUI 友好扁平行（`kind, stage, case_id, status, frequency_hz, metrics, scope, source`）。

### 2.3 `build_pyaedt_case_spec(stage, project, out_dir)` 返回

- 输入完整（A/B/C 且项目校验通过）：`ok=True, status="DRY_RUN", executed=False, solver_invoked=False, pyaedt_imported=False, out_dir, written_files, spec_sha256, spec_file_sha256, script{filename, path, sha256, executed:False,...}, missing_inputs:[], warnings[], preflight(实时只读预检结果), spec{...}`。
- 输入不足/占位阶段：`ok=False, status="BLOCKED", reason="MISSING_INPUTS", missing_inputs[...], blocked_reasons, written_files:[], spec:None, script:None, preflight{...}`，**不创建/不写任何文件**。
- 非法输入：`ok=False, status="INVALID_INPUT", errors[...]`，不写文件。
- 写文件仅发生在 `out_dir` 内：`maxwell_{stage}_case_spec.json` 与可选 `maxwell_{stage}_pyaedt_dry_run.py`（`write_script=False` 时不写脚本）；原子替换写入。`spec_sha256` 为对不含 `spec_sha256` 的 spec 载荷做 canonical JSON（`sort_keys=True, separators=(",",":"), ensure_ascii=False, allow_nan=False`）的 SHA-256；同项目重复调用（即使 `out_dir` 不同）得到相同的 `spec_sha256` 与相同 JSON/脚本文本，无时间戳。

### 2.4 `preflight_maxwell_design(stage, project)` 返回

`ok`（评估完成，非 `INVALID_INPUT`）、`status ∈ {"READY","BLOCKED","DESIGN_ONLY","INVALID_INPUT"}`、`ready`（仅 `READY` 为 True；仅表示干跑前置条件通过，不代表授权真实求解）、`ready_meaning`、`stage, stage_name, hardware, executed:False, solver_launched:False, solver_invoked:False, read_only:True, input_status, stage_spec_status, missing_inputs[], blocking_reasons[], input_checks[], resource_checks{memory{available_gib,total_gib,gate_gib,floor_gib,threshold_never_lowered:True,passed,status,source,error}, disk{free_gib,gate_gib,passed,path}, processes{checked_names,probe_available,source,running[],aedt_or_engine_running,passed,action}}, file_integrity[], checks[], warnings[], limitations[]`。

## 3. A–F 六阶段规格

| 阶段 | 名称 | 输入来源 | 演示项目状态 | 核心内容 |
|---|---|---|---|---|
| A | 双过孔+焊盘+反焊盘+铜箔 | V0.1.8 Stage A 草案 + V0.1.6 2via 基线（可用 `maxwell_design.inputs.A` 覆盖数值） | `PLANNED` | 12×3×0.035 mm 上下铜带、1.6 mm 孔壁、Ø0.30 mm 成品孔+25 µm 孔铜、1.0 mm 孔距（轴向 5.5/6.5 mm）、外表面 Ø0.8 mm 焊盘、Ø0.7 mm 避让孔的浮置反焊盘平面（z 0.7825–0.8175 mm，无端子）；EdyCurrent 100 kHz（可选 400 kHz）+ DC Conduction 1 A |
| B | 四层 SPPS 完整绕组 | 项目 `winding` 显式字段，缺失字段只读回退 `projects/EXPERIMENT-020/winding.json`；非 4 层 SPPS 项目用规范 4 层参考模式 | `PLANNED` | S1/P1/P2/S2（中心 z ±0.125、±0.375 mm，间距 250 µm，叠高 0.82 mm），槽/孔/端部 Lead1/Lead2/BridgeP/BridgeS/4 过孔/3 介质层；`Cut_I_P`（P2 引线）与 `Cut_I_S`（S1 引线）ZX 切面坐标与 `spps.py` 一致；无磁芯 |
| C | 带磁芯+气隙平面变压器 | B 绕组 + 项目 `core`（material/mu_r/gap_m/ae/aw；可选 `maxwell_design.inputs.C.core_geometry` 显式 3D 磁芯） | `PLANNED`（material gate 未通过） | 单柱教学包络（spps.py 布局）：上下磁轭+两根共享返回柱+中心柱气隙真空体；演示项目推导 22×20 mm 外廓、7×5 mm 中心柱（35 mm²）、总高 10 mm、gap 0.2 mm；与项目标量 `ae_m2=130 mm²` 不一致时显式告警 |
| D | 八层四柱 | 项目 `maxwell_design.inputs.D` 完整显式输入；否则参数化占位 | `DESIGN_ONLY` | 8 层 / 4 柱占位（2 层/柱仅参考拓扑）；6 kW 参考画像自动附加存档重算事实（SPPSSPPS、615 kHz、Lm_4M≈13.06 µH、Lsc≈77.7 nH、Pcu≈46.75 W、gap 0.32 mm），仍缺四柱几何/端接/材料曲线 |
| E | 十六层四柱 | 同上（`inputs.E`）；候选画像永不 `PLANNED` | `DESIGN_ONLY` | 16 层 / 4 柱占位（4 层/柱候选 SPPS×4）；16.5 kW 候选附加 `group16k5_interface` 事实（BLOCKED、16 层、SPPS×4、400 kHz、>400 kHz 要求、netlist/via_roles/excitation=null、migration=false） |
| F | 磁集成变压器+谐振电感 | 项目 `maxwell_design.inputs.F` 完整显式输入；否则参数化占位 | `DESIGN_ONLY` | 目标 Lr/谐振电感几何/共享磁路/耦合/屏蔽/材料曲线/端接/热边界全部缺失；端口占位 `PRI_P, SEC_S, LR_RESONANT`；不得预设拓扑定稿 |

### 3.1 状态与输入校验

- `PLANNED`：输入满足干跑规格（A 始终；B 需 4L SPPS 项目几何/激励或可用规范参考基线；C 需 core 的 `material/mu_r/gap_m/(ae_m2+aw_m2 或显式 core_geometry)` + 频率 + 绕组电流 + 绕组几何）。
- `DESIGN_ONLY`：参数化占位（D/E/F 缺完整 3D 几何/材料曲线/激励，或 16.5 kW 候选未确认）；`design_only=True`，`input_status="MISSING_INPUTS"`，`blocked_reasons` 含 `DESIGN_ONLY_MISSING_3D_INPUTS` 或 `CANDIDATE_PARAMETERS_UNCONFIRMED`。
- `BLOCKED`（阶段级）：B/C 缺关键输入（核心尺寸/材料/激励/基线几何等），`blocked_reasons=["MISSING_INPUTS"]`，`missing_inputs` 列出具体键（如 `core.material`、`core.mu_r`、`core.gap_m`、`core.ae_m2`、`core.aw_m2`、`excitation.primary_current_rms_a`、`winding.outer_x_m` 等）。
- 非法输入（非 mapping 项目、负数/0 尺寸、NaN/Inf、布尔冒充整数、层序与层数不一致、核心 `mu_r<=1`、负气隙、非法 Steinmetz 区间、非法 stage、空/文件型 `out_dir` 等）→ `INVALID_INPUT`，不生成任何规格/文件。
- 所有 `excitations`、`extraction_targets`、`simulation_plan` 条目均 `executed=False`（提取目标另 `extracted=False`）；无任何阶段声称已求解。

### 3.2 演示项目（`projects/V1-STUDIO-DEMO/project.json`）解析结果

- 4 层 SPPS；`foil_thickness_m=70 µm` 来自项目，`outer_x/y=16/14 mm`、`bore=8/6 mm`、`dielectric=180 µm (er=4.2)` 等来自 SPPS 基线并记录 provenance；铜 `sigma=58 MS/m` 来自项目。
- 激励：200 kHz，`I_P=2.170 A rms @0°`，`I_S=8.333 A rms @180°`（相位为规划假设）；层电流取项目 `layer_currents_a`（P1/P2=+2.170 A，S1/S2=-4.170 A）；Np·Ip=8.68 vs Ns·Is=8.333（4.0% 不平衡告警，磁化电流未分解）。
- 磁芯：3C95、mu_r=2300、gap=0.2 mm、Ae=130 mm²、le=74 mm、Ve=9.6e-6 m³、Aw=100 mm²、100 °C（TEACHING_EXAMPLE_ASSUMPTION）；无 Steinmetz/材料卡 → `core_loss_readiness=BLOCKED_REQUIRES_MATERIAL_CARD`。
- 3D 磁芯包络（SPPS 基线布局）中心柱 7×5=35 mm² 与项目标量 Ae=130 mm² 相差 73.1%，显式告警并要求真实 3D 磁芯图纸或 `inputs.C.core_geometry`，不静默混用。
- 项目提供 `core.steinmetz` 时标记 `PROJECT_CURVE_PENDING_REVIEW`，只有显式 `material_card_validated=true` 才标 `PROJECT_CURVE_VALIDATED`；缺少 `core.mu_r` 时绝不静默回退基线 mu_r。

## 4. 物理量–求解器映射（`solver_by_quantity` / `SOLVER_BY_QUANTITY`）

| 物理量键 | 求解器 | 适用/边界 | 明确不做 |
|---|---|---|---|
| `dc_resistance_conduction_loss` | **Maxwell 3D DC Conduction**（`DCConduction` 模板） | R_dc、直流导通损耗、直流端子压降；恒定 sigma(T)。PM020 terminal hz=0 组为真实 DC Conduction；V0.1.8 独立简化 2via DC 尝试因内存门槛 BLOCKED | 不用于趋肤/邻近 AC 损耗、电感矩阵、磁芯损耗、热热点；不设 Frequency/sweep |
| `inductance_matrix_coupling` | **EddyCurrent 低频（AC Magnetic）** 或 **Magnetostatic**（显式备选） | Lm、漏感 Lsc/Lr、自感/互感矩阵、耦合 k。现有 SPPS 用 100 kHz EddyCurrent + 线性无损磁芯（mu_r=1300）+ `MatrixACMagnetic`；V0.1.7 用 100 Hz/1 kHz 准直流 EddyCurrent（**不是 DC Conduction，不认证 R_dc**）；Magnetostatic 仅为未在仓库演练的显式接口备选；饱和/直流偏置/非正弦需升级 Magnetic Transient | 不把 100 Hz 准直流锚点称为 DC Conduction；不在未声明线性/低电流假设时外推 Lm/Lsc |
| `ac_winding_loss_skin_proximity` | **Maxwell 3D EddyCurrent（AC Magnetic）** | R_ac、AC 铜损、集肤/邻近效应、分体/分层 SolidLoss；开启涡流、关闭位移电流；峰值相量约定 `R_ac=2·SolidLoss/I_peak²` | 不替代 DC Conduction 的 R_dc；不直接给出磁芯损耗 |
| `core_loss` | **需显式材料曲线/模型**：带经过验证 CoreLoss 材料模型的 EddyCurrent，或 Steinmetz/材料曲线后处理/AC 损耗；非线性/直流偏置/非正弦升级 **Magnetic Transient** | 需要材料卡（mu_i、B_sat(T)、电导率/叠片均质化、Steinmetz/CoreLoss 系数及频率/磁通/温度有效范围、来源/哈希/签核）；仓库无已验证磁芯材料卡，`readiness=BLOCKED_REQUIRES_MATERIAL_CARD`（C）或 `DESIGN_ONLY_MISSING_MATERIAL_CARD`（D/E/F） | **不能**把铜 EddyCurrent 的 SolidLoss 当磁芯损耗，也不能把仓库 Steinmetz 摘录自动当已验证材料卡（`same_solver_as_copper_loss=False`） |
| `local_hotspot_thermal` | **非 Maxwell**：独立热模块（Icepak/Mechanical/外部热网络） | 仅接收分体损耗密度/磁芯损耗密度；热边界（环境、h、发射率、叠层热导、TIM）未定义；`maxwell_solver=False`，`readiness=OUT_OF_SCOPE_SEPARATE_THERMAL_MODULE` | Maxwell 电磁层不产出温度场/温升/热签核 |

每个阶段 `solver_by_quantity` 五键齐全，每键含 `needed, solver, solution_type, readiness, executed:False, assumptions, outputs, notes`（DC/AC/电感另有 `priority`、`alternative_solution_type` 等）。A 阶段 `inductance_matrix_coupling.needed=False`（`NOT_REQUIRED_FOR_STAGE_A`）；A/B `core_loss.needed=False`（`NOT_REQUIRED`，但仍写明若加磁芯必须用材料曲线）。

## 5. 现有真实证据导入与覆盖

### 5.1 PM020 四层 SPPS 低电流线性无损磁芯单柱教学算例（`pm020_spps_4layer`）

来源：`artifacts/experiments/PM020-20261229-01a2c024/report/winding.json` + `summary.json` + `projects/EXPERIMENT-020/winding.json`。状态 `VERIFIED`（两档真实 Maxwell 3D EddyCurrent，AC Magnetic，100 kHz）。**范围限定：仅低电流线性无损磁芯 SPPS 单柱教学算例**——铜 58 MS/m、20 °C、介质 er=4.2 无损、线性磁芯 mu_r=1300、气隙 0.2 mm、四层 SPPS（S1/P1/P2/S2）+ 端部回流/桥接铜片 + 4 过孔；端口 RMS 相量 `I_P=1.0-j0.25 A`、`I_S=-2.0 A`（1 A 基波端口基准），不对应商品磁材、整机或满载。

| 量 | coarse（1.1 mm 网格；80,437 tets；3 passes；Energy Error 0.74857%） | fine（0.75 mm；118,026 tets；2 passes；0.63817%） | 两档相对差（\|coarse−fine\|/fine） |
|---|---:|---:|---:|
| `Lpp` 原边自感（µH） | 0.966358668 | 0.964694751 | — |
| `Lss` 副边自感（µH） | 0.242166544 | 0.241737639 | — |
| `M` 互感（µH） | 0.478842176 | 0.478028932 | — |
| `2M` / `Lm`（µH） | 0.957684353 | 0.956057865 | 0.17012% |
| `Lsc` 短路电感（nH） | 19.783315255 | 19.657690980 | 0.63906% |
| `k` 耦合系数 | 0.989842623 | 0.989890341 | — |
| 铜损 `loss_w`（mW） | 18.46170261 | 18.43024585 | 0.17068% |
| 柱截面平均 `Bz` rms（mT） | 3.316742197 | 3.304673671 | 0.36520% |
| 截面 `B` rms 最大（mT） | 6.901479422 | 7.121311666 | — |

两档网格相对差均 < `winding.json` 的 `limits.mesh_fraction=0.05`（通过）；模块由两档数值重算的相对差与 `report/winding.json checks` 一致到 1e-12 量级。完整 Z 矩阵、L 矩阵、V/I 相量、分体损耗（P/S）与原始 `source/attempt` 均保留在导入结果 `spps.runs[]`。

### 5.2 PM020 双过孔端接试片（`pm020_terminal_2via`）

来源：`report/summary.json`（16 组 fine 汇总，每组 `n_solved=3`：coarse/fine/repeat）、`report/terminals.csv`（48 行逐算例，含派生诊断列）。16 组 = `bare / landed` × `axial / transverse` × `0 / 100 / 100000 / 400000 Hz`，全部汇总 `VERIFIED`。

- **hz=0（4 组）是真实 Maxwell 3D DC Conduction**（核对运行 `readback.json` 的 `solution_type="DC Conduction"`；`R_dc=P/I²`，1 A DC）。
- **hz=100/100k/400k（12 组）是 EddyCurrent（AC Magnetic）**，1 A 峰值（`drive_rms_a=1/√2 A`），等效 `R_ac=P/I_rms²`。
- **landed** 变体在 `terminal.py` 中包含外表面 Ø0.8 mm 焊盘与中部浮置铜层（Ø0.7 mm 反焊盘避让孔），即 Stage A 的“焊盘+反焊盘+铜箔”要素；**bare** 无焊盘/浮置层。

| fine 网格 `R`（mΩ） | 0 Hz（DC Conduction） | 100 Hz | 100 kHz | 400 kHz |
|---|---:|---:|---:|---:|
| bare / axial | 2.494658 | 2.509514 | 2.525678 | 2.646842 |
| bare / transverse | 2.533145 | 2.547651 | 2.562048 | 2.673082 |
| landed / axial | 2.446524 | 2.466009 | 2.483856 | 2.611250 |
| landed / transverse | 2.488639 | 2.507826 | 2.522843 | 2.637734 |

**未验证边界（随导入保留，不得隐藏）：**

1. **独立端子功率闭合 UNVERIFIED**：V0.1.8 `maxwell_terminal_balance_v018` 审计判 `INSUFFICIENT_TERMINAL_EVIDENCE / UNVERIFIED`——其范围 V0.1.4/V0.1.5/V0.1.6(partial+complete)/V0.1.7 共 15 个算例、9 个已解算例中，具有每端子复电流、端电压/压降、复功率或规范 `terminal_evidence` 的均为 0；`terminal_balance_verified=false`。PM020 terminal summary 同样没有 canonical `terminal_evidence` 块，`terminals.csv` 仅有派生诊断列；因此功率闭合仍标 UNVERIFIED。
2. **旧 pilot 边界 FAILED**：`summary.old_boundary` 记录 `pilot/pilot-cbb51a` 状态 `FAILED`、原因 `via_sum_fraction`、`via_sum_fraction≈0.190867 > 0.05`；历史 9 个 SOLVED 记录未通过独立边界核对（历史 Ω 2.416328138 vs pilot 2.416183378），不得作为合格结果引用。
3. 16 组是 fine 网格汇总而非 16 个独立几何；`n_solved=3` 含 coarse/fine/repeat。

### 5.3 V0.1.6 2via benchmark（`v016_2via_benchmark`）

来源：`artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json`。状态 **`VERIFIED_LIVE_BENCHMARK`**（`L3_MAXWELL_3D_LIVE`，硬件 NOT_RELEASED）；范围仅为**简化双层铜带 + 2 个镀铜过孔筒试片**（12×3×0.035 mm 铜带、1.6 mm 孔壁、Ø0.30 mm 成品孔/25 µm 镀层/1.0 mm 孔距、x-min 端子），**无焊盘/反焊盘/磁芯/介质损耗/热/完整绕组**。

| 频率 | coarse 0.20 mm：R_ac（mΩ）/ 单元 / 顶层铜 tets | fine 0.15 mm：R_ac（mΩ）/ 单元 / 顶层铜 tets | 两档相对变化 |
|---|---|---|---:|
| 100 kHz | 2.416328138（V0.1.4 复用参考）/ 179,101 / 31,085 | 2.415683894 / 303,938 / 52,799 | −0.02666% |
| 400 kHz | 2.561313438 / 179,100 / 32,172 | 2.561306864 / 303,941 / 53,110 | −0.00026% |

频率趋势 400 kHz vs 100 kHz：coarse +6.000%、fine +6.028%（正向趋肤/邻近趋势，`passed=true`）；两档网格收敛均通过 5% 准则；可选 `100k_coarse_repro` 因预算 `SKIPPED_BUDGET`（未执行），报告中保留。

### 5.4 V0.1.7 低频锚点（`v017_lowfreq_anchor`）

来源：`artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json`。状态 **`UNVERIFIED_LIVE`**，`status_qualifier=QUASI_DC_LOWFREQUENCY_EDDYCURRENT_ANCHOR_NOT_DC_CONDUCTION`，`is_certified_rdc=false`，**不是 DC Conduction、不是认证 R_dc**。

- 100 Hz（`100hz_coarse`，0.20 mm 单档粗网格）：SOLVED，`R_ac=2.386988992 mΩ`，原始 `SolidLoss=0.001193494496 W`。
- 1 kHz 可选（`1khz_coarse_optional`）：SOLVED，`R_ac=2.386992622 mΩ`，`SolidLoss=0.001193496311 W`。
- 未做多档网格收敛、直流/端子功率闭合与独立峰值/RMS 确认；仅作为低频极限合理性锚点。

### 5.5 V0.1.8 DC 尝试与终端平衡审计

- `v018_dc_conduction`：`status=BLOCKED`、`real_dc_conduction_solved=false`、`is_dc_conduction_result=false`；AEDT 启动前被内存门槛拦截：`available 4.177 GiB < gate 5.0 GiB`（总物理内存 15.788 GiB），0 字节临时数据、无 R_dc 数值。该尝试针对简化 2via 铜试片（无焊盘），与 PM020 terminal 已完成的 hz=0 DC Conduction 组不是同一批次。
- `terminal_balance_audit`：`overall_status=INSUFFICIENT_TERMINAL_EVIDENCE`、`overall_verdict=UNVERIFIED`；建议未来每个已解算例导出规范 `terminal_evidence`（每端子复电流、端电压、复功率、相位、KCL/功率/loss 平衡字段）。

### 5.6 6 kW / 16.5 kW 存档参考（非 PM-DOS 新求解）

- `matrix6k_reference`：`recalculation.json` 为 6 kW 八层 `SPPSSPPS` 存档矩阵重算（`source_class=L3_RECALC_FROM_STORED_MATRIX`，615 kHz，gap 0.32 mm，mu_r=1300，sigma=44.127 MS/m，铜厚 0.07 mm，pitch 0.35 mm）：`Lm_4M=[13.06108, 13.06169] µH`、`Lsc=[77.7042, 77.7968] nH`、`Pcu=46.751 W`；`SR_615k.json` 把存档 PLECS 波形施加于该线性矩阵，`Pcu_fundamental_matrix_W=46.937 W`，端口 `I_T1_P, I_T1_S, I_T2_P, I_T2_S`。**不是新建模、不是四柱 3D 几何**；缺端接/SR 焊盘与回流路径/过孔落点/完整材料曲线/欧姆与磁芯损耗完整归因。论文口径差异（Lm 25/13 µH、Lr 85/70 nH、12.2 W 副边损耗、~18 W SR 端接损耗、98.75% 效率等）见 `matrix6k/difference.csv`，仅作参考对照。
- `candidate_16k5_interface`（`group16k5_interface.json`）：`status=BLOCKED`、`layers=16`、`layout_candidate="SPPS x 4"`、`candidate_hz=400000`、`group_requirement="resonance >400 kHz"`、`confirmed_netlist=null`、`via_roles=null`、`excitation=null`、`migration=false`。**仅候选接口，绝不当定稿**。

### 5.7 阶段覆盖矩阵（`stage_coverage`）

| 阶段 | `covered` / `coverage` / `fully_covered` | 真实证据 | 未覆盖/缺口 |
|---|---|---|---|
| A | True / PARTIAL / False | PM020 terminal 16 组（hz=0 DC Conduction 4 组 + EddyCurrent 12 组，landed 含焊盘+浮置反焊盘层）、V0.1.6 2via benchmark、V0.1.7 100 Hz/1 kHz 准直流锚点 | 统一规范 `terminal_evidence` 缺失 → 独立功率闭合/KCL UNVERIFIED；V0.1.8 独立简化 2via DC 尝试 BLOCKED；旧 pilot 边界 FAILED；带焊盘+反焊盘的单次规范场解（导出 V/I/复功率）尚未执行 |
| B | True / PARTIAL / False | PM020 SPPS 4 层单柱 coarse/fine（两档真实 VERIFIED，网格差 <5%） | 仅 100 kHz 低电流线性无损磁芯单柱教学算例（I_P≈1.03 A rms/i_S=2 A rms）；无独立无磁芯 B 求解、无满载/多频/多工况；非厂商/整机 |
| C | True / PARTIAL / False | 同 SPPS（含线性无损磁芯 mu_r=1300 与 0.2 mm 气隙） | 无磁芯损耗（无验证材料卡/Steinmetz-CoreLoss 有效范围）；无饱和/直流偏置/非线性 B-H/Magnetic Transient；无四柱/多柱 3D 磁芯；无热 |
| D | False / NONE / False | 仅 6 kW 八层存档矩阵重算参考（非新求解、非四柱） | 八层四柱 3D 几何、绕组-柱映射、端接/SR 焊盘/过孔落点、材料曲线、独立激励全部缺失 |
| E | False / NONE / False | 仅 16.5 kW 候选接口（BLOCKED） | 候选网表/孔功能/独立激励未确认；16 层四柱 3D 几何、材料曲线缺失 |
| F | False / NONE / False | 无 | Lr 目标、谐振电感几何、共享磁路/耦合/屏蔽、材料曲线、端接、热边界全部缺失 |
| thermal | False / NONE / False | 无 | 无热求解器结果；环境/对流/辐射/叠层热导/TIM 边界未定义；属于独立热模块 |

## 6. 缺失项清单（完整 8/16 层、磁集成、热、端接、材料曲线）

- **四柱 3D 几何（D/E）**：外廓、4 柱中心/截面、磁轭、逐柱气隙、层-柱映射、完整螺旋/端部/过孔布局；现有项目只有层数/层序/标量磁芯参数。
- **磁芯材料曲线**：mu_i（或 B-H）、B_sat(T)、电导率/叠片均质化、Steinmetz/CoreLoss 系数及频率/磁通/温度有效范围、来源/哈希/人工签核；仓库 `datasets/core_loss/steinmetz_parameters_v013.jsonl` 摘录不是自动验证材料卡。
- **端接与功率闭合**：SR 焊盘、端子回流铜带、过孔功能/落点、端接几何；规范 `terminal_evidence`（每端子复电流/电压/复功率/相位）以做 KCL 与 `P_terminal` vs `SolidLoss(+CoreLoss)` 闭合。
- **磁集成（F）**：谐振电感目标 Lr（6 kW 的 70/85 nH 与 Lsc≈77.7 nH 只是参考/短路漏感代理）、磁集成拓扑（独立/共享磁路/漏感利用）、耦合系数、屏蔽、饱和裕量。
- **16.5 kW 候选**：确认网表、逐组孔功能、独立激励/相量、谐振 >400 kHz 的验证计划、材料/端接/热输入。
- **热**：ambient、h/发射率、PCB/介质/磁芯叠层热导、TIM、损耗密度映射网格与误差控制；独立热求解器尚未选择/执行。

## 7. 干跑 case spec 与预览脚本

`build_pyaedt_case_spec` 输出（演示项目 A/B/C）：
- `spec` 含 `schema_version, module, stage, stage_name, project_id, hardware, status="DRY_RUN", executed:False, solver_neutral:True, solver_by_quantity, solver_settings{eddy_current, dc_conduction, magnetostatic, magnetic_transient, core_loss, thermal}, geometry, materials, regions, boundaries, excitations, ports, terminals, mesh_adaptive, simulation_plan, outputs, parameters, preflight(静态), assumptions, limitations, warnings, missing_inputs:[], provenance, project_profile, baseline, spec_sha256`。
- `solver_settings.eddy_current`：setup `Setup_EC`，`MaximumPasses=12`、`MinimumPasses=1`、`MinimumConvergedPasses=1`、`PercentError=1.0`、`Frequency=<f>Hz`、`SolveMatrixAtLast=True`、`MatrixACMagnetic Matrix1`、eddy on / displacement current off、2 cores。
- `solver_settings.dc_conduction`：`setup_type="DC Conduction"`、`aedt_setup_template="DCConduction"`，不含 Frequency/sweep；inlet `I_in/I_P`，outlet `Sink_out/S_SINK`。
- `simulation_plan`（全部 `executed=False`）：
  - A：`A1_EC_coarse_100k`、`A2_EC_fine_100k`、`A3_EC_coarse_400k_optional`、`A_DC1_coarse_1A`（DC Conduction）。
  - B：`B1_EC_coarse_<freq>`、`B2_EC_fine_<freq>`、`B_LF_EC_100Hz_optional`、`B_DC_optional`。
  - C：`C1_EC_coarse_<freq>`、`C2_EC_fine_<freq>_optional`、`C_LF_EC_100Hz_optional`、`C_CORE_LOSS_conditional`（`status=BLOCKED_REQUIRES_MATERIAL_CARD`，solver `EddyCurrent/CoreLoss or Magnetic Transient`）、`C_DC_optional`。
- 预览脚本 `maxwell_{stage}_pyaedt_dry_run.py`：仅 `import json, pathlib`，读取同级 `maxwell_{stage}_case_spec.json` 并打印摘要与哈希；明确 `DRY_RUN_ONLY=True`、`SOLVER_INVOKED=False`；无 ansys/pyaedt/subprocess/socket；本模块从不执行它（测试以 `runpy` 证明其无外部调用）。
- **注意**：A/B/C 的 `spec/preflight` 是静态输入预检；真实资源/进程状态只在 `preflight_maxwell_design` 返回值中，不参与 `spec_sha256`，以保证哈希确定性。

## 8. 预检与门槛（不得降低）

| 阶段 | 内存门槛 GiB（`MEMORY_GATE_GIB`） | 依据 |
|---|---:|---|
| A | 6.713 | V0.1.8 plan Stage A `memory_gate_gb_max`（A2 fine 0.15 mm） |
| B | 8.69 | V0.1.8 plan Stage B fine gate |
| C | 14.163 | V0.1.8 plan Stage C fine gate |
| D | 16.0 | 规划占位（无几何/网格，只可上调） |
| E / F | 24.0 | 规划占位（只可上调） |
| 下限 | 5.0 | `MEMORY_GATE_FLOOR_GIB`（与 environment / V0.1.8 DC gate 一致） |

- 内存探测：Windows `GlobalMemoryStatusEx`（ctypes）/ POSIX `sysconf`；探测失败 fail-closed（`MEMORY_PROBE_UNAVAILABLE`，不得当作通过）。
- 磁盘门槛 20 GiB（`DISK_GATE_GIB`；`shutil.disk_usage` 只读）。
- 进程检测：psutil（若可用）或 Windows `CreateToolhelp32Snapshot` / `/proc` 只读枚举；监控 `ansysedt.exe, MAXWELLCOMENGINE.exe, 3dedy.exe, 3dedy`；发现任一运行即 `EXISTING_AEDT_PROCESS_RUNNING` → BLOCKED，**不结束/不干预**；探测不可用 fail-closed。
- 文件完整性：对基线/证据文件只读 SHA-256 与 JSON 解析；阶段所需基线缺失 → `FILE_INTEGRITY_FAILED`（A 需 `maxwell_winding_core_plan_v018.json`；B/C 实际回退基线时需 `projects/EXPERIMENT-020/winding.json`）。
- 本机当前实况（只读观察，未干预）：`ansysedt.exe` PID 20600 正在运行，可用物理内存约 4 GiB，低于所有阶段门槛 → 未打补丁的真实预检为 `BLOCKED`（`EXISTING_AEDT_PROCESS_RUNNING` + `MEMORY_BELOW_GATE`），符合“不动并发外部 AEDT/PM020、不放水门槛”。

## 9. 层扩展与候选策略

- 4 层 SPPS：B 项目模式（项目字段 + SPPS 基线回退）；C 项目+磁芯。
- 6 层扩展：B 自动切为 `CANONICAL_4L_SPPS_REFERENCE`（EXPERIMENT-020 4 层参考，明确 `project_alignment=CANONICAL_4L_SPPS_REFERENCE_NOT_PROJECT_STACK`）；C 将 SPPS 基线尺寸按 6 层参数化为叠层（告警 `6-layer extension ... not a validated stackup`），按层序生成层名/层电流（P 层各 `I_P/parallel_primary`，S 层各 `I_S/parallel_secondary`）。
- 8 层扩展：若画像为 6 kW 参考（id/name/description/`maxwell_design.scenario=6kw_8layer`），C 按 8 层参数化，D 为 `DESIGN_ONLY` 附加 6 kW 存档事实与缺失清单（端接/材料曲线/四柱几何）；否则 D 纯占位。
- 16 层扩展：C 按 16 层参数化（叠高 3.82 mm < 2×window_height 6 mm 仍可容纳，但层叠未验证→告警）；E 为 `DESIGN_ONLY` 占位；若识别为 16.5 kW 候选（`16.5kW/16k5/16500/group16k5` 或 `maxwell_design.candidate=true`）则 C/D/E/F 均为 `DESIGN_ONLY`、携带 `CANDIDATE_PARAMETERS_UNCONFIRMED` 与 `group16k5_interface` 事实，`build_pyaedt_case_spec` 一律 `BLOCKED/MISSING_INPUTS` 不写文件，绝不把候选当定稿。
- D/E/F 仅当项目在 `maxwell_design.inputs.{D,E,F}` 提供全部必需键（如 D/E：`four_post_geometry, material_card, winding_map, terminations, excitations`；F：`resonant_inductor, coupling_spec, geometry, material_card, excitations`）才升级为 `PLANNED`（仍不执行）。16.5 kW 候选画像永不升级为 `PLANNED`。

## 10. 未来真实运行前置条件

1. **输入补齐与评审**：B/C 统一标量磁芯参数与 3D 磁芯图纸（或 `inputs.C.core_geometry`）；D/E/F 补齐四柱/磁集成几何、层-柱映射、端接、材料卡与激励；所有激励相量/相位参考与峰值/RMS 约定书面确认。
2. **材料卡**：经人工签核的磁芯材料卡（mu_i 或 B-H、B_sat(T)、电导率/均质化、Steinmetz/CoreLoss 有效范围、来源哈希）；在此之前 core_loss 目标保持 BLOCKED，不得声称磁芯损耗/饱和/热结果。
3. **资源与进程**：无并发 `ansysedt.exe / MAXWELLCOMENGINE.exe / 3dedy`；可用内存 ≥ 阶段门槛（A 6.713 / B 8.69 / C 14.163 / D 16 / E,F 24 GiB，≥5.0 GiB 下限）、磁盘 ≥ 20 GiB；由独立真实运行器（非本层）在受管预算/超时/清理清单下执行。
4. **求解器环境**：PyAEDT 1.9.0 / AEDT 2026.1；DC Conduction 使用 `DCConduction` 模板；验证多端口 assign_current / 多层 cut / MatrixACMagnetic 与分体 CoreLoss API；PyAEDT 干跑脚本只是预览，必须另写/评审真实运行器。
5. **验收门槛**：两档网格收敛（能量误差 ≤1%、Delta Energy ≤1%、mesh 变化阈值 A 3%/B/C 5%）；规范 `terminal_evidence`（每端子复电流、端电压、复功率）通过 KCL ≤1%、有功功率 vs SolidLoss(+CoreLoss) ≤2%、`P_terminal` 与 loss 推导电阻差 ≤1%；分体损耗归属闭合；原始 `.aedt/.aedtresults` 哈希清单与清理记录；失败记录不隐藏。
6. **物理边界**：任何真实运行前/后均保持 `NOT_RELEASED`；改变层数/几何/材料/激励后重新生成新版本规格与哈希，旧结论标 SUPERSEDED/INVALIDATED。

## 11. 测试与验收

- 命令：`$env:PYTHONDONTWRITEBYTECODE=1; python -m unittest tests.test_studio_maxwell_design -v`（离线；临时目录仅位于 `D:\Temp\19863\opencode`）。
- 覆盖：A–F 字段完整与 `executed=False`；五物理量求解器映射；SPPS 项目 B/C 规格（几何/叠层/切面/激励/磁芯包络/材料门槛/显式覆盖/材料曲线）；6/8/16 层扩展与 16.5 kW 候选；缺核心尺寸/材料/激励 → `BLOCKED/MISSING_INPUTS` 且不写文件；非法输入拒绝；证据导入真实值与源 artifact 交叉核对；空/部分 root 的 graceful missing；case spec 确定性/哈希/JSON/惰性脚本不执行 PyAEDT；预检 READY/BLOCKED/DESIGN_ONLY 各门槛与内存不降级；AST 与 patch 断言无子进程/求解器/网络调用。
- 实际结果见 `artifacts/v1_studio/subagents/T12/report.md` 与测试日志（`D:\Temp\19863\opencode\T12_test_final.log`）。

## 12. 只读来源

- `projects/V1-STUDIO-DEMO/project.json`、`projects/EXPERIMENT-020/winding.json`、`projects/EXPERIMENT-020/campaign.json`
- `artifacts/experiments/PM020-20261229-01a2c024/report/{winding.json,summary.json,terminals.csv,measurements.json}`
- `artifacts/experiments/PM020-20261229-01a2c024/matrix6k/{recalculation.json,SR_615k.json,group16k5_interface.json,difference.csv}`
- `artifacts/maxwell_winding_core_plan_v018.json`（Stage A 几何草案/内存门槛）
- `artifacts/maxwell_via3d/via3d_live_summary.json`（V0.1.4 参考）、`artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json`、`artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json`、`artifacts/maxwell_via3d_dc_v018/via3d_dc_summary.json`、`artifacts/validation/maxwell_terminal_balance_v018.json`
- 只读参考实现：`src/planarmag/solvers/maxwell/{spps.py,terminal.py,winding_core_plan_v018.py,planar3d_runner.py,adapter.py}`、`src/planarmag/experiments/winding_spec.py`
