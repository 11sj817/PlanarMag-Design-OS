# Studio V1 FEMM 2-D 自动化入口（`planarmag.studio.femm_runner`）

> 适用版本：PM-DOS Studio V1.0（新增模块 `src/planarmag/studio/femm_runner.py`）。
> **硬件状态始终为 `NOT_RELEASED`**：本模块只负责 2-D FEMM 的预检、case 规格生成、受控真实求解入口、批量汇总与既有证据只读目录，不产生制造/绝缘/热/上电放行证据。

## 1. 严格区分的三种模型口径

| 口径 | `case_type` / `model_scope` | `tier` | 物理与边界 | 现有真实求解入口 | 数据用途与禁止事项 |
|---|---|---|---|---|---|
| 2D DC 电流场（固定 0 V 孔壁） | `dc_current_flow` / `2D_DC_CURRENT_FLOW` | `L2_FEMM_2D_DC_FIXED0V` | FEMM current-flow (`csolv`) 0 Hz、单层铜箔平面薄片、进线端给定总电流、每个过孔孔壁为独立固定 0 V 电极、孔壁电阻按解析式后加；无 AC/3D/热/磁芯 | `planarmag.solvers.femm.adapter.solve_via_coupon`（经 `FemmSession`） | L2 固定 0 V 代理目标族（仅研究）；**不得**与 coupled 行或 AC 行混入同一数据集/目标；固定 0 V 是保守上界 |
| 2D DC 耦合孔壁 | `coupled_via_wall` / `2D_DC_COUPLED_VIA_WALL` | `L2_FEMM_2D_DC_COUPLED` | 同一 0 Hz 2-D 平面薄片；N+1 次多端口电导矩阵提取 + 每孔集总串联孔壁电阻 `R_b` + 直接 FEMM 复核；等温；无 AC/3D/热 | `coupled.extract_port_conductance_matrix` + `solve_coupled_network` + `solve_femm_with_via_potentials`（共用同一 `FemmSession`） | 仅耦合 DC 研究模型；`K_geom/S/孔壁损耗` **绝不能**与固定 0 V L2 代理目标或 AC 数据混合 |
| 2D AC 涡流/磁学探针 | `ac_eddy_current` / `2D_AC_EDDY_CURRENT` | `L2_FEMM_2D_AC_RESEARCH_PROBE` | FEMM magnetics (`newdocument(0)`、`mi_*/mo_*`) 在 `f>0` 时谐平面空气盒 `A=0` 中的孤立铜箔（单箔）或 4 层等厚等流 stack；无磁芯、无过孔/端接、无 3D/热 | 单箔：`ac_probe.simulate_ac_foil_case`；4 层 `block`/`interleaved` 等条件：`scripts/run_femm_ac_multilayer.py::simulate_multilayer_case` + `build_case_record` | AC 研究探针；**绝不**混入 L2 固定 0 V DC 训练/目标数据或 coupled 行；不是生产 AC 适配器 |

补充规则：

- **磁芯/气隙**：`options.include_core=True` 时 AC case 的 `core` 字段记录 `material/mu_r/gap_m` 元数据，`core.modeled=false`；现有 2D AC 探针是空气盒模型，不包含磁芯材料或气隙物理，因此该 case `live_supported=false`，真实运行返回 `BLOCKED`（不静默忽略 core 再用空气盒冒充）。DC/coupled 为传导模型，`core` 固定为 `present=false`（与磁芯无关）；手工给 DC case 设置 `core.present=true` 会被 `validate_case` 拒绝。
- **不可混合的强制**：每个 case 带 `is_l2_dc_target`、`is_ac_research_probe`、`may_enter_l2_dc_training`、`mixing_policy`；`validate_case` 会拒绝例如 AC case 标记为 `is_l2_dc_target=True`、coupled case 标记为 L2 目标、type/scope 不一致、DC case 带 `frequency_hz>0` 或 `ac` 字段、AC case 带 `coupon` 字段等输入。

## 2. 状态词表（与任务书一致）

| 状态 | 含义 |
|---|---|
| `DRY_RUN` | 仅校验 case 规格并计算 `input_hash`；未调用任何求解器/适配器，未写求解结果，未创建输出目录 |
| `BLOCKED` | 环境/能力不满足：预检失败（缺 pyfemm、缺 FEMM 可执行、锁被占/残留、暂存路径不可写、内存/磁盘低于保护阈值等）、`live_supported=false`、会话打开失败或锁等待超时；不编造任何数值 |
| `FAILED` | 真实求解尝试报错、超时（协作式 deadline 检测）或门控检查与预期矛盾（如 KCL/能量/功率恒等式/R_ac≥R_dc 不通过）；错误与清理清单保留 |
| `SOLVED_UNVERIFIED` | 求解器可能已返回但读出字段不完整/无法完成校验（如 `FemmAcProbeError(stage="readout")`、stack `build_case_record` 读出异常）；不声称验证通过 |
| `VERIFIED_LIVE_DC` | 真实 0 Hz FEMM 电流场求解完成且全部门控通过（固定 0 V 或 coupled 口径；`tier` 区分） |
| `VERIFIED_LIVE_AC` | 真实 `f>0` FEMM 平面磁学求解完成且全部门控通过（仅限该探针模型范围） |

批量汇总（`run_femm_sweep`）的 `status` 为：`DRY_RUN`、`BLOCKED`、`FAILED`、`PARTIAL`（部分 live 通过）、`VERIFIED`（全部 live 通过）、`EMPTY`。

## 3. 公开 API

### 3.1 `preflight_femm(root=None, temp_root=None) -> dict`

**只读**启动前预检，不导入 `femm` 模块、不启动 FEMM、不创建/删除锁文件、不写任何文件、不结束任何进程。返回：

```
{schema_version, hardware, checked_at_utc, root, temp_root,
 ok, status("OK"|"BLOCKED"), live_ready, checks[], check_counts, diagnostics[],
 environment{pyfemm, femm_executable, lock, staging, memory, disk, processes, recent_results}}
```

检查项与门控（`required` 为 FAIL 时 `ok=false`、`status="BLOCKED"`）：

| 检查名 | 级别 | 说明 |
|---|---|---|
| `pyfemm_importable` | 必需 | `importlib.util.find_spec("femm")`：注意 pyfemm 发行版的 Python 导入名是 **`femm`**（不是 `pyfemm`）；只做 `find_spec`，不 import |
| `win32com_available` | 必需（当 `femm` 可导入） | `find_spec("win32com.client")`；pyfemm Windows COM 通道所需 |
| `femm_executable` | 必需 | 检查 `PMDOS_FEMM_EXE`/`FEMM_EXE`、PATH、常见 FEMM 4.2 目录（含 `D:\Tools\femm42\bin`）；只读 PE 版本 |
| `lock_path_writable` | 必需 | 对 `adapter._FemmFileLock.path`（默认 `D:\Temp\19863\opencode\femm.lock`）的父目录/最近存在祖先做只读 `os.access(W_OK)` 探测 |
| `femm_lock_state` | 视状态 | 无锁 PASS（非门控）；锁被存活 pid 持有 WARN（非门控，提示串行等待）；**残留锁（pid 不存活）FAIL 门控**（不自动删锁，提示确认无 FEMM 后手动移除） |
| `staging_root_ascii_writable` | 必需 | 暂存根目录（参数 > `PMDOS_FEMM_TEMP_ROOT` > `D:\Temp\19863\opencode`）必须为 ASCII 且可写（只读探测最近存在祖先，不创建目录） |
| `memory_available` | 必需（已知时） | 可用物理内存 ≥ **0.5 GiB**（FEMM 2-D 保护阈值，低于则 BLOCKED；未知仅 WARN） |
| `disk_temp_free` / `disk_project_free` | 必需（已知时） | 暂存盘/项目盘可用空间 ≥ **1.0 GiB**（低于则 BLOCKED；未知仅 WARN） |
| `femm_processes` | 非门控 | 只读进程列表查询 `femm.exe`；检测到已有进程时 WARN，明确**不会关闭/结束/重启用户 FEMM 进程** |
| `recent_results` | 非门控 | 只读调用 `catalog_existing_evidence()` 的紧凑摘要，供 GUI/诊断 |

当前环境实测（2026-12-30）：`ok=true`, `status="OK"`, 11 项 PASS / 0 WARN / 0 FAIL（`femm` 可导入，pyfemm 0.1.4 元数据，`win32com.client` 可导入，FEMM 位于 `D:\Tools\femm42\bin\femm.EXE` PE 4.2.0.0，锁与暂存路径可写且无锁，可用内存约 4.57 GiB，C 盘约 59.3 GiB / D 盘约 73.9 GiB，未检测到 `femm.exe` 进程，catalog 可读）。该结果只说明环境可尝试真实运行，不代表任何求解结果已验证。

若缺少 `pyfemm`：返回 `ok=false`, `status="BLOCKED"`，`checks` 中 `pyfemm_importable=FAIL`，`diagnostics` 给出安装建议；不会抛异常。

### 3.2 `list_femm_cases(project, options=None) -> list[dict]`

从项目/选项确定性生成 case 规格（纯函数，不调用求解器、不写文件）。支持：

- `project`：V1 项目（如 `projects/V1-STUDIO-DEMO/project.json`：`winding.sequence/layer_sequence`、`foil_width_m`、`foil_thickness_m`、`layer_currents_a`（按 RMS 处理 ×√2 转峰值）、`current_direction`、`vias`、`core`、`frequency_hz`）或 `requirements.*.value` 形式（如 `BENCHMARK-001/project_spec.json` 的频率/孔壁长度）。
- `options`（均可选）：
  - `kinds`：`["dc_current_flow", "coupled_via_wall", "ac_eddy_current"]` 或别名 `dc`/`coupled`/`ac`；未指定时按项目可用数据自动选择（有 vias 生成 dc+coupled，有 winding/layers 生成 ac）。
  - `ac_mode`：`stack`（默认；单层为单箔探针，多层为完整层堆 case）、`per_layer`（每层各生成一个孤立单箔 live-capable 探针）、`both`（多层时 stack + 每层单箔）。
  - `frequencies_hz` / `frequency_hz`：AC 频率列表（正有限 Hz）；否则取 `project.requirements.frequency_hz` / `frequency_hz` / `switching_frequency_hz`；仍无则默认 `[100 kHz, 400 kHz]` 并记 `assumptions`。
  - `layers`：显式层列表，每层 `{name, side?, width_m|width_mm, thickness_m|thickness_mm|thickness_um, current_peak_a | current_rms_a, sign?, gap_below_m?}`；未给 `layers` 时由 `winding` 推导，层名按序列出现顺序生成（如 `SPPS` → 自下而上 `S1,P1,P2,S2`）；层间距默认 0.2 mm（记假设）。
  - `layer_gap_m` / `layer_gap_mm`、`depth_m`（默认 1.0 m 挤出深度）、`temperature_c`（默认 20 °C；ρ(T) 用 `copper_resistivity` 计算）、`rho_ohm_m`（20 °C 基准电阻率）、`box_half_x_m`、`box_half_y_m`、`mesh_copper_m`、`mesh_copper_coarse_m`、`mesh_air_m`、`precision`、`min_angle_deg`、`acsolver`。
  - `include_core`（bool，默认 `false`）、`core_gap_m`/`gap_m`、`core_material`。
  - `via_coupon`（`FemmViaCoupon` 字段覆盖）、`via_layout`（`rows/cols/count/pattern/pitch_x_m/pitch_y_m/pad_width_m/...`）、`total_current_a`（默认 1.0 A 参考）、`temperature_c`、`mesh_size_m`、`arc_max_deg` 等。
- 每个 case 包含：`schema_version="studio_femm_case_v1"`、`case_id`、`case_type`、`model_scope`、`model_scope_label`、`tier`、`solver`、`solver_api`、`frequency_hz`、`is_l2_dc_target`、`is_ac_research_probe`、`may_enter_l2_dc_training`、`mixing_policy`、`live_supported`、`live_supported_reason`、`current`、`geometry`、`materials`、`layer_stack`、`core`、`mesh`、`assumptions`、`limitations`、`hardware`，以及 DC/coupled 的 `coupon` 或 AC 的 `ac`、最后计算 `input_hash`。
- vias 推导：缺少 `rows/cols` 时按 `count` 取最接近因子对（如 6→2×3、20→4×5）；`arrangement` 含 `stagger` 用交错；`pad_width_m` 未给时自动取 `max(4 mm, (rows-1)*pitch_y + d + 0.3 mm)` 以满足适配器教学规则；最终通过构造 `FemmViaCoupon` 强制校验（非法几何抛 `ValueError`）。
- AC 层堆：单层栈等价于现有孤立单箔探针（`ac.model="single_foil_isolated"`）；多层栈 `ac.model="multilayer_stack"`。仅当 4 层、等宽、等厚、等 `|I_peak|`、等正间隙、`temperature_c==20 °C`、符号为 `block`（`[+,+,-,-]` 或其全局反号）或 `interleaved`（`[+,-,+,-]` 或其全局反号）且空气盒/网格满足脚本约束时，`ac.bridge` 给出既有 4 层脚本的 `config`/`entry` 参数且 `live_supported=true`；否则 `live_supported=false` 并在 `live_supported_reason` 说明（提示改用 `ac_mode="per_layer"` 的单箔 live 探针或调整层堆）。

### 3.3 `run_femm_case(case, out_dir=None, allow_live=False, *, timeout_s=None, temp_root=None, run_id=None, preflight=None, root=None, lock_wait_s=10.0) -> dict`

- **默认 `allow_live=False` 为 dry-run**：校验 case（失败抛 `ValueError`）→ 返回 `status="DRY_RUN"` 记录；不调用求解器/适配器、不创建 `out_dir`、不写文件（`output_dir=null, artifact=null, raw_cleanup=null`，所有 `metrics.*` 为 `null`，不伪造数字）。
- **仅 `allow_live=True`**：
  1. 校验 case、`timeout_s`、`run_id`，计算 `input_hash`；若 `live_supported=false` → `BLOCKED`（记录原因）。
  2. 调用 `preflight_femm`（或使用传入的 `preflight`）；不通过 → `BLOCKED`，`blocked_reason` 含失败检查名。
  3. 分配新输出目录：`out_dir` 不存在则直接用；**已存在则使用 `out_dir/run_<run_id>`**（绝不覆盖既有内容）；`out_dir=None` 时写到 `artifacts/v1_studio/femm_runs/<case_slug>/<run_id>/`。结果写入 `result.json`（紧凑 JSON，原子写）。
  4. 分配临时目录 `<temp_root>/<run_id>_tmp`（默认 `D:\Temp\19863\opencode\<run_id>_tmp`，ASCII 必须；冲突加 `_2`），并临时设置 `PMDOS_FEMM_WORKDIR` 指向它；`finally` 恢复环境变量。
  5. 通过现有 `FemmSession` 打开会话（共享跨进程文件锁）；进入前若锁文件存在，最多等待 `lock_wait_s`（默认 10 s），仍被占则 `BLOCKED`（不删锁、不并发启动 FEMM）；进入时将适配器锁超时临时收敛到剩余 deadline 并恢复。
  6. 按口径调用现有入口（见第 1 节表格），随后计算门控检查、数量指标、mesh 数量并写入结果。
  7. 无论成功/失败/超时/会话失败：收集 `<run_id>_tmp` 下所有原始文件（相对路径、字节数、SHA-256、`deleted`），删除临时目录，记录 `raw_cleanup`；保留 `errors` 与失败记录 `result.json`。
- 超时是**协作式 deadline**：在阶段开始/结束（会话打开、每次求解调用前后）检查；默认 `timeout_s` 为 DC 300 s、coupled 900 s、AC 单箔 300 s、AC 4 层栈 900 s。**不会为了超时去终止 FEMM 或用户进程**；单个阻塞中的 FEMM COM 调用无法安全抢占（见第 7 节）。
- 门控摘要（全部写入 `checks`，均为 bool；阈值/观测写入 `source_result_summary`）：
  - 固定 0 V DC：`adapter_status_passed`、`adapter_converged`、`current_balance_ok`（`i_in_residual_rel < 1e-5`）、`kcl_via_ok`（`kcl_via_residual_rel < 1e-5`）、`p_sheet_nonnegative`、`mesh_reported`。
  - coupled：`barrel_r_consistent_with_analytical`、5 项 extraction 检查（互易 <1e-2、行和 <1e-4、无源/正定、块功率 <1e-2、网格一致）、5 项网络检查（KCL/能量/功率恒等式/孔壁定律/非负）、4 项直接 FEMM 复核（status PASSED、孔流相对差 <1e-2、薄片损耗相对差 <1e-2、V_in 相对差 <1e-2）。
  - AC 单箔：`finite_impedance`、`current_matches_prescribed`（≤1e-5）、`block_loss_power_identity`（≤1e-5）、`r_ac_not_below_r_dc`（`R_ac/R_dc > 1 - 1e-6`；涡流不能降低电阻，小穿透时比值≈1 属正常，不设 1% 门槛）、`mesh_reported`；另记录 `r_ac_above_rdc_by_1pct`（非门控观测）。
  - AC 4 层栈：复用脚本 `build_case_record` 的 8 项布尔门控（finite/current/net_ampturn/block_current/net_block_current/power_identity/per_layer_nonnegative/f_r_ge_one）+ `mesh_reported` + 汇总 `passed`。
- 结果记录字段：`run_id`、`case_id`、`case_type`、`model_scope`、`tier`、`hardware="NOT_RELEASED"`、`status`、`executed`、`solver_invoked`、`input_hash`、时间戳、`solver{name,version,api,tier}`、`frequency_hz`、`current`、`geometry`、`materials`、`layer_stack`、`core`、`mesh{nodes,elements,settings}`、`metrics{mesh_nodes,mesh_elements,energy_j,resistance_ohm,reactance_ohm,inductance_h,loss_w,p_sheet_w,p_barrel_w,f_r,sharing_factor,geometry_factor_total,geometry_factor_sheet,r_sheet_eff_ohm,r_barrel_eff_ohm,r_total_eff_ohm,via_current_max_over_mean,via_current_min_over_mean,total_current_a,current_peak_a,temperature_c}`、`checks`、`limitations`、`assumptions`、`is_l2_dc_target/is_ac_research_probe/may_enter_l2_dc_training`、`mixing_policy`、`errors[]`、`blocked_reason`、`preflight_summary`、`raw_cleanup`、`output_dir`、`artifact{json,bytes,sha256}`（返回值含自身文件大小/SHA-256；磁盘内 `result.json` 的 `artifact` 仅含 `json` 路径，避免自引用哈希）、`source_result_summary`、`case_spec`。
- 所有返回记录经 `_clean_json` 处理（非有限 float→`null`），可直接 `json.dumps(..., allow_nan=False)`。

### 3.4 `run_femm_sweep(cases, out_dir, allow_live=False, *, stop_on_failure=False, max_cases=None, timeout_s=None, temp_root=None, preflight=None, root=None, lock_wait_s=10.0) -> dict`

- 先在内存中校验全部 case（非法/混用输入直接 `ValueError`，不创建任何目录）；空队列/非法 `max_cases` 同样拒绝。
- 输出目录不覆盖：`out_dir` 不存在则直接使用；已存在则创建新的 `out_dir/sweep_<run_id>/`（再冲突加后缀）。每个 case 的结果目录为 `<sweep_dir>/cases/<序号>_<case_slug>/`（仅 live 尝试时创建；dry-run 不创建 case 子目录）。
- `allow_live=False`：对每个 case 调 dry-run，写 `sweep_summary.json`（`status="DRY_RUN"`，仅含 case 规格校验与 `DRY_RUN` 记录，没有任何求解数值）。
- `allow_live=True`：预检只跑一次并共享给每个 case（各 case 写自己的 `result.json`，含 `BLOCKED`/`FAILED`）；`stop_on_failure=True` 时遇 `FAILED`/`BLOCKED` 停止，剩余 case 在汇总中记 `SKIPPED`。
- 汇总含：`run_id`、`out_dir`、`allow_live`、`dry_run`、`status`（总体）、`counts`（按状态 + `SKIPPED`）、`preflight_summary`、`cases[]`（index、case_id、case_type、model_scope、tier、frequency_hz、status、executed、live_supported、output_dir、result_json、blocked_reason、errors、metrics_headline）、`elapsed_s`、`limitations`；返回值额外附 `sweep_summary{json,bytes,sha256}`。

### 3.5 `catalog_existing_evidence(root=None) -> dict`

**只读**汇总既有真实 FEMM 证据，返回紧凑摘要/相对路径/状态/tier/适用范围，不复制原始 `.fec/.anc/.fem/.ans` 或 JSONL，不修改数据库（SQLite 以 `mode=ro` URI 打开）。当前仓库实测（2026-12-30）：

| 组 | 观测结果 |
|---|---|
| `l2_dc_fixed0v` | `databases/simulation_factory.sqlite` 中 `tier=L2_FEMM_2D, solver=FEMM_CURRENT_FLOW`：**58 runs / 58 PASSED**（splits: FIT 28, LAYOUT_SCAN 12, TEST 4, VAL 4, VERIFY 5, VERIFY2 5）；对应 artifact coupon JSON 58 个（20+6+5+10+5+12）；`tier=L2_FEMM_2D`，固定 0 V 口径 |
| `n20_layout_scan_fixed0v` | `n20_layout_scan_summary.json`：12 candidates / 12 passed（engineering study only） |
| `dc_coupled` | `n20_coupled_full_summary.json`：**12/12 layouts VERIFIED**（tier `L2_FEMM_2D`，coupled 0 Hz 研究模型）；另有 `n20_mesh_sensitivity`（VERIFIED，2/2 层）、`n20_coupled_probe`（2 layouts）、3×3 教学探针、`benchmark-001/n20_coupled_loss_summary.json`（后处理摘要，非独立求解） |
| `dc_mesh_convergence` | `femm_mesh_convergence` 与 `femm_mesh_convergence_refined` 两个研究（各 PASSED、mesh_converged=true、各 4 个 coupon JSON，共 8） |
| `ac_research` | `artifacts/data_factory/femm_ac_probe` 共 14 个研究 JSON：13 个 AC 研究研究 + 1 个 V0.1.3 基础探针（4 cases）；原始 `cases/runs` 条目 123（+4 基础=127）；v0.1.8 manifest 记录 **137 条 AC 研究 records**（manifest 把多网格/空气盒子 run 展开为 records）；全部为 `L2_FEMM_2D_AC_RESEARCH_PROBE` 空气盒孤立铜箔/层堆探针 |
| `research_export` | `ac_coupled_research_v018/manifest.json`：AC 137 + coupled 12 独立研究文件，含非混合声明与禁止用途；manifest 自洽核对 `source_record_sum=137` |
| 汇总 | `sources_total=24`，`missing_core_groups=[]`，`ok=true`, `status="OK"`（缺失/不可读时返回 `PARTIAL`/`MISSING` 与 `warnings`，不抛异常） |

局限：所有既有证据均为研究/教学 coupon；coupled 为 0 Hz 集总孔壁电阻、AC 为空气盒 2-D 探针；无 3-D、磁芯完整损耗、热或实验验证；硬件 `NOT_RELEASED`。少数历史原始 `.fec/.anc` 文件仍存在于 `artifacts/data_factory/femm_coupled_probe/` 下（既有 tracked 证据），catalog 只读引用不复制/不删除。

### 3.6 CLI

```powershell
python -m planarmag.studio.femm_runner --preflight
python -m planarmag.studio.femm_runner --catalog
python -m planarmag.studio.femm_runner --project projects/V1-STUDIO-DEMO/project.json --dry-run
python -m planarmag.studio.femm_runner --project projects/V1-STUDIO-DEMO/project.json --list-cases
python -m planarmag.studio.femm_runner --project projects/V1-STUDIO-DEMO/project.json --dry-run --out <new_summary_dir>
# 真实求解必须显式 --allow-live（仅主控在确认 preflight 与环境后使用）：
python -m planarmag.studio.femm_runner --project <project.json> --options <options.json> --allow-live --out <run_root>
```

`--dry-run` 与 `--allow-live` 互斥（argparse 退出码 2）；`--dry-run` 无 `--out` 时仅向 stdout 打印 `DRY_RUN` 预览 JSON（不写文件）；带 `--out` 时写 `sweep_summary.json`（内容只有 `DRY_RUN` 记录）。退出码：0 成功/`DRY_RUN`/`VERIFIED`/`PARTIAL`，1 输入或运行错误，2 参数错误，3 `BLOCKED`/`FAILED`。

## 4. 真实运行前提与保护

真实 `allow_live=True` 运行的前提（任一不满足即 `BLOCKED`）：

1. 当前 Python 中 `femm` 模块可导入（`pyfemm` 发行版，当前元数据 0.1.4），且 `win32com.client` 可用；
2. FEMM 4.2 可执行文件存在（本机 `D:\Tools\femm42\bin\femm.EXE`，PE 版本 4.2.0.0）；
3. 共享锁路径 `D:\Temp\19863\opencode\femm.lock` 可写且没有残留（死 pid）锁；锁被存活进程持有时有限等待（默认 10 s）后 `BLOCKED`；
4. ASCII 暂存根目录 `D:\Temp\19863\opencode`（可用 `PMDOS_FEMM_TEMP_ROOT` 覆盖）可写，且 `D:\Temp\19863\opencode\<run_id>_tmp` 可创建；
5. 可用内存 ≥ 0.5 GiB、暂存盘与项目盘可用空间 ≥ 1.0 GiB（预检探测）；
6. case 的 `live_supported=true`（多层 stack 仅支持既有脚本的 4 层等参数 `block`/`interleaved`、20 °C 条件；core/gap 元数据 case 不可 live）。

说明：本仓库 `studio/environment.py` 的 `solver_pyfemm` 检查用 `find_spec("pyfemm")` 判断导入名，而 pyfemm 实际导入名是 `femm`；`femm_runner.preflight_femm` 直接检查 `femm` 模块与 `pyfemm` 发行版元数据，避免该误判（未修改既有 environment 模块）。

## 5. 锁、临时文件与“不关闭用户程序”策略

- **锁**：所有真实调用共用既有 `planarmag.solvers.femm.adapter.FemmSession`，它持有 `_FemmFileLock`（`D:\Temp\19863\opencode\femm.lock`，`O_CREAT|O_EXCL`，跨进程串行，进程内可重入）。`femm_runner` 在进入前做有限轮询（不删除锁文件），进入时临时收敛适配器锁超时并在 `finally` 恢复；退出时调用 `session.__exit__` 只释放本进程打开的 pyfemm/COM 句柄。
- **绝不关闭/终止用户程序**：本模块不调用 `taskkill`/`os.kill`/`TerminateProcess` 结束任何 FEMM、AEDT、PLECS 等进程，也不关闭预存的 FEMM 窗口/文档；预检检测到已有 `femm.exe` 时只记录 WARN。pyfemm 在 Windows 上通过 COM `Dispatch("femm.ActiveFEMM")` 取得引用，`closefemm()` 仅是释放该引用（不会杀进程）。
- **ASCII 暂存与临时策略**：所有原始 solver 文件（`.fec/.anc/.fem/.ans` 及适配器输出）只写入 ASCII 临时目录 `<temp_root>/<run_id>_tmp/`（默认 `D:\Temp\19863\opencode\<run_id>_tmp/`）。求解期间临时设置 `PMDOS_FEMM_WORKDIR` 让适配器的 `_ascii_staging_dir()` 使用该 run 临时目录；AC 探针/多层脚本的 work_dir、coupled 的 artifact_dir 均指向其子目录。
- **清理清单**：求解结束（无论成功/失败/超时）先递归列出临时目录内每个文件的相对路径、字节数、SHA-256、`deleted=false`，然后 `shutil.rmtree` 删除，回填 `deleted=true`、`total_bytes`、`all_deleted`、`temp_dir_exists_after_cleanup`。只保留紧凑 `result.json` / `sweep_summary.json`（及工程既有证据）。
- **不覆盖输出**：`run_femm_case` 发现 `out_dir` 已存在时改用 `out_dir/run_<run_id>`；`run_femm_sweep` 发现 `out_dir` 已存在时改用 `out_dir/sweep_<run_id>`；`run_id` 含 UTC 时间戳与随机后缀，写入用同目录临时文件 + `os.replace` 原子替换。

## 6. 当前示例/摘要产物

`artifacts/v1_studio/designs/T10/`（本子代理离线示例，仅作交接证据，不是求解结果）：

- `preflight.json`：真实只读 `preflight_femm()` 输出（OK，11 PASS）。
- `catalog.json`：真实只读 `catalog_existing_evidence()` 输出（58 DC / 12 coupled / 13 AC studies / 137 manifest records 等）。
- `dry_run_cases.json`：`--project projects/V1-STUDIO-DEMO/project.json --dry-run` 输出（3 cases：DC、coupled、AC 4 层 stack；stack 因项目各层电流不等且 20 °C 4 层等流条件不满足而 `live_supported=false`，可用 `options.ac_mode="per_layer"` 得到 4 个单箔 live-capable 探针）。
- `test_log.txt`：离线单元测试日志（37 tests OK）。

## 7. 未实现 / 边界（不夸大）

- **无 3-D**：不建模 3-D 孔壁/端接/绕组窗口/边缘场；3-D 需 Maxwell 3D。
- **磁芯完整损耗/气隙**：现有 2-D AC 探针是空气盒孤立铜箔/层堆，不含磁芯材料、磁滞/涡流磁芯损耗、气隙边缘磁通；`include_core=True` 只是规格元数据且禁止 live。磁芯损耗仍需 L0/L1 材料模型或 Maxwell 3D，且本模块不提供磁芯损耗数字。
- **任意多层 AC live**：既有 4 层脚本仅支持 4 层等宽/等厚/等流/等间隙/20 °C 的 `block`/`interleaved`；其他层数/不等流/其他温度的多层 stack 只能 dry-run 规格（`live_supported=false`），可用 `ac_mode="per_layer"` 的单箔探针逐层近似，但单箔探针**不含层间邻近效应**。
- **无 3-D/热/绝缘/EMI/机械**：不产生温升、绝缘、安规、EMI 或制造放行结论；全部 `NOT_RELEASED`。
- **超时限制**：deadline 为协作式（阶段边界/锁等待/调用前后检查），无法安全中断一次已阻塞在 FEMM COM 调用中的同步求解而不终止 FEMM 进程（本模块明确不终止）；若真实调用卡死，需要用户在外部处理 FEMM 后由主控重新调度（本模块不会谎报超时成功或杀用户进程）。
- **未做**：字段求解后处理绘图/CSV 导出、自动网格收敛研究（runner 只做单 case/固定 mesh；既有 mesh convergence 证据见 catalog）、AC 多层 Dowell 对比自动写入（脚本内现有 mechanistic 门控仍生效；本 runner 仅保留总计/逐层损耗/F_R）、多频率单次会话复用（每个 case 一个会话/一次求解）、Maxwell/AEDT 侧集成与 GUI 端点接线（由主控/其他子代理完成）。
- **数值边界**：AC 单箔 `r_ac_not_below_r_dc` 仅验证涡流不降低电阻的物理下界；小穿透（如 70 µm @ 200 kHz）比值≈1 是正常物理，不代表模型错误，也不代表高于 1% 的 AC 损耗已被验证——是否需网格/频率收敛研究由主控另行安排。
- **真实 live 尚未由本子代理执行**：按约束本子代理只做代码、离线/mock 测试和只读目录索引，没有调用 FEMM/pyfemm 实际求解；真实运行前提与预期路径已由 preflight（只读）和 mock live 测试覆盖，真实 FEMM 结果需主控在有预算/授权时运行验证。

## 8. 测试

`tests/test_studio_femm_runner.py`：37 个离线 unittest（mock `FemmSession`/适配器/探针，临时目录），覆盖预检结构/缺 pyfemm/残留锁/低内存、既有证据 catalog（真实仓库只读 + 缺失根）、case 生成（V1 示例、层序 SPPS、RMS→峰值、多层/单层/逐层、4 层 bridge 判定、core/gap、非法输入拒绝）、dry-run 不写文件、mock live DC/coupled/AC 单箔/AC 4 层成功路径、失败/超时/门控失败/readout 未验证/会话打开失败/锁占用/不覆盖 out_dir/临时清理清单/不关锁不删锁、sweep 队列与 CLI（`--dry-run`/`--list-cases`/`--catalog`/`--preflight`）。运行方式：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONPATH='src'
python -m unittest tests.test_studio_femm_runner -v
```
