# Maxwell 基础验证与证据审计（Studio V1 / T11）

> 模块：`src/planarmag/studio/maxwell_audit.py` · 测试：`tests/test_studio_maxwell_audit.py` · 基线 `main@7ae4939`
> 硬件状态：**NOT_RELEASED**（所有 Maxwell 证据均为简化 2via 铜 coupon 或隔离 SPPS 低电流基准，不是完整变压器、绝缘/热/制造或可上电发布）。

## 1. 当前真实证据状态（只读汇总）

`catalog_maxwell_evidence()` 只读读取现有产物；文件被外部移动/精简时标记 `MISSING` 并回退到内置 compact summary（标注 `from_compact_summary=True`，不伪造新读数）。

| 证据 | 状态 | 关键数值 | 来源（相对仓库根） |
|---|---|---|---|
| PM020 主实验 terminal coupon | `VERIFIED`（48 行） | 48 行 = 12 DC（8 coarse + 4 fine）+ 36 AC；频率 0/100/100k/400k Hz；bare/landed × axial/transverse；fine 16 个唯一，无重复；KCL max **0.046278%**；P 偏差 max **0.061266%** | `artifacts/experiments/PM020-20261229-01a2c024/report/terminals.csv` |
| PM020 SPPS 隔离两端口 | `VERIFIED`（2 档） | 100 kHz coarse/fine：损耗 18.4617 / 18.4302 mW；`Lm,2m` 0.957684 / 0.956058 µH；`Lsc` 19.7833 / 19.6577 nH；线性无损磁芯/介质（µr=1300）为建模假设 | `.../report/summary.json#spps` |
| PM020 PLECS | 不计入 Maxwell | 1 个电路仿真窗口，显式排除在 Maxwell 3-D 计数之外 | `.../report/summary.json#windows` |
| V0.1.6 2via coupon 基准 | `VERIFIED_LIVE_BENCHMARK` | 100 kHz coarse/fine **2.416328 / 2.415684 mΩ**；400 kHz coarse/fine **2.561313 / 2.561307 mΩ**；网格差 −0.02666% / −0.000257%；100→400 kHz +6.000% / +6.028%；3/4 用例（可选复现跳过） | `artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json` |
| V0.1.7 低频准直流 | `UNVERIFIED_LIVE` | 100 Hz **2.386988992 mΩ**（SolidLoss 0.001193494496 W）；1 kHz **2.386992622 mΩ**；峰值相量约定 `R=2P/I_peak²`；单粗网格、无端子闭合、**不是 DC Conduction，不是认证 R_dc** | `artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json` |
| V0.1.8 DC Conduction | `BLOCKED` | 预检可用物理内存 4.177 GB < 5 GB，未启动 AEDT；`R_dc=null`、`attempted=false`、0 B 临时文件 | `artifacts/maxwell_via3d_dc_v018/via3d_dc_summary.json` |
| 旧版 9 条已求解记录 | `INSUFFICIENT_TERMINAL_EVIDENCE` | V0.1.4–V0.1.7 共 9 个 SOLVED 用例（15 总用例：9 solved / 4 failed / 2 skipped），0/9 有端子电流/端电压/复功率；仅有 SolidLoss→R_ac 算术，无法验证 KCL/功率平衡 | `artifacts/validation/maxwell_terminal_balance_v018.json` |

附注：PM020 的 12 行 DC 是真实 DC Conduction 端子记录，具备独立 V/I/P 闭合证据（见 §4）；V0.1.8 单用例 DC Conduction 仍为 `BLOCKED`，两者不互相替代。

## 2. 验证边界（必须保留的限定）

1. **几何/物理范围**：全部证据是简化 2via 双层铜 coupon（12×3×0.035 mm 上下铜带 + 2 个 0.30 mm 成品孔 / 25 µm 孔铜 / 1.6 mm 孔筒），PM020 增加了 pad/antipad 的 landed 变体；无完整磁芯/绕组/绝缘/介质损耗/温升/表面粗糙度/制造公差。
2. **SPPS 是隔离低电流基准**：两个串联原边匝、两个并联副边箔，线性无损磁芯与介质假设；不是商品磁材或整机变压器。
3. **网格**：coarse 0.20 mm / fine 0.15 mm；V0.1.6 只做了两级网格对比，V0.1.7/V0.1.8 为单粗网格。PLECS 电路窗口不属于 Maxwell 3-D 证据。
4. **DC 锚点缺失**：V0.1.7 是 100 Hz/1 kHz 的 EddyCurrent 准直流，不能称为 certified R_dc；V0.1.8 DC Conduction 因资源门禁未运行；旧 9 条无端子证据。
5. **硬件 NOT_RELEASED**：不得据此声称变压器效率、绝缘、热、EMC、制造或可上电。

## 3. 预检：5.0 GiB 内存硬门槛 + 单 AEDT 规则

`preflight_maxwell(require_gib=5.0)` 全程只读：不导入 `ansys.aedt.core`、不启动/结束任何进程、不发 RPC/网络请求。

- **内存**：跨平台读取可用物理内存（Windows `GlobalMemoryStatusEx`；POSIX `os.sysconf` / `/proc/meminfo`）。门槛硬下限 **5.0 GiB**；`require_gib < 5.0` 时只记录 warning 并按 5.0 执行，**不会自行降低**。内存无法读取时同样 `BLOCKED`（不假定安全）。
- **已有进程**：只读查询 `ansysedt.exe`、`MAXWELLCOMENGINE.exe`、`3dedy.exe`、`3dedy`；只要存在任一 PID 即 `BLOCKED`，不终止、不接管、不复用。
- **工具版本**：要求 PyAEDT 发行版 `1.9.x` 与 `ansysedt.exe 2026.1` 可定位；缺失即 `BLOCKED`。
- **磁盘/许可证**：磁盘只给只读参考空余量并标 `UNVERIFIED`（真正写入门禁由适配器执行），许可证不探测并标 `UNVERIFIED`，须人工确认。
- 返回：`ok / status(OK|BLOCKED) / reasons / free_gib / processes / versions`，并附 `memory / checks / disk / license / warnings / launch_attempted=false / hardware=NOT_RELEASED`。

本轮本机实际只读预检（2026-12-30）：`status=BLOCKED`，`free_gib≈3.86–4.50 GiB`（随系统动态波动，始终低于 5.0 GiB），`processes.ansysedt.exe=[20600]`（外部运行中的 AEDT，仅只读识别），PyAEDT `1.9.0`，`ansysedt.exe` `2026.1.0.1`/`2026.1.0.0`，disk advisory ≈73.9 GiB（`UNVERIFIED`），license `UNVERIFIED`。**未启动/终止 AEDT，未调用求解器。**

## 4. 独立端子 V/I/P 证据与审计规则

`audit_terminal_records(records_or_csv=None, source_path=None)` 独立核对每条记录；**绝不从 `P/I` 反推 V 再用 `V·I=P` 自证**。

每条记录必须具备独立来源的：
- **端电压 V**：独立场/电极量（如 DC 的 Fields Calculator `Voltage` 在两端面的积分差；不得是 `P/I` 或 `Z·I` 派生值）；
- **端电流 I**：独立端子面电流积分（`J` 面积分或 AC 的磁场环量），最好同时有 in/out 两端用于 KCL；
- **损耗 P**：独立 `Ohmic_Loss` 体积积分（DC）或 `SolidLoss`（AC）。

闭合判据与分母约定：
- **直流（DC）**：稳态无峰值/RMS 系数。`R_V = V/I` 与 `R_P = P/I²` 比较（默认相对容差 1%）；`|V·I − P|/P`（默认 2%）；有出端电流时 `KCL = |I_in+I_out|/I_ref`（默认 2%）。
- **交流（AC）**：显式以 **RMS** 为分母（`S = V_rms·conj(I_rms)`，`P = Re(S)`，`R = P/|I_rms|²`）。峰/谷或峰值-RMS 混用（含 `peak` 约定、`|I|/drive_rms` 偏离 √2 因子、`current_peak_a` 与 `current_rms_a` 不一致、DC 记录带 RMS/peak 约定）直接 `FAILED`。
- **同源限制**：AC 记录若 V 仅来自 `Z·I`（或 `Z·drive_rms`）且损耗来自同一求解链 `SolidLoss`，即使外部算术一致，也标 `SOLVED_UNVERIFIED` + `INDEPENDENT_POWER_CLOSURE_UNVERIFIED`；只有源元数据明确独立时才可为 `VERIFIED`。
- 缺 V/缺 I/缺 P（例如只有 `loss_w`/`SolidLoss`/`R_ac`）→ `INSUFFICIENT_TERMINAL_EVIDENCE`；零分母/零或负功率/NaN/Inf/非有限值/闭合超差/KCL 超差 → `FAILED`。

对现有真实 `terminals.csv` 的审计结果（只读，SHA-256 记录在输出中）：
- **48 行原记录均报告 `VERIFIED`**；审计拆分：**12 行 DC 独立闭合 `VERIFIED`**（8 coarse + 4 fine），**36 行 AC 为 `SOLVED_UNVERIFIED`**（外部 KCL/P 算术一致：KCL max 0.046278%、P 偏差 max 0.061266%；但 `loop_voltage = Z·drive_rms`、损耗为同源 `SolidLoss`，独立功率闭合 `UNVERIFIED`）。
- fine 16 行 16 个唯一 `case_id`，无重复；coarse 32 行为 16 个物理点各 2 次重复（设计允许）。
- 缺失/不可读文件时返回 `available=false, status=SOURCE_UNAVAILABLE` 的可用 JSON 摘要，不抛异常。

## 5. DC Conduction 受保护入口

`plan_dc_case(case: dict) -> dict`
- 归一化并严格校验单次 DC Conduction 用例规格：几何（默认 V0.1.8 2via coupon，支持 `length_m/width_m/foil_m/drill_m/plating_m/height_m` 别名及显式 SI 字段）、材料（σ、温度、自定义材料名）、激励（仅 `dc_current_injection_plus_sink`、`current_a>0`、频率必须 0）、两端子（`Current` + `Sink`，命名唯一）、网格/自适应设置/cores、预算（总预算 ≤700 s、case timebox ≤ 总预算、cleanup reserve < timebox，`min_free_gib` 强制 ≥5.0）。
- 强制确认独立 V/I/P 输出：`outputs.confirm_independent_v_i_p`（或顶层同名标志）必须为 `True`；输出字段包含 `terminal_voltage_v`、`terminal_current_in_a`、`terminal_current_out_a`、`ohmic_loss_w`、`r_v_from_voltage_ohm`、`r_p_from_loss_ohm`、`kcl_fraction`、`power_fraction` 以及独立来源契约。
- 返回 `input_sha256`（归一化规格的 canonical JSON SHA-256）、`preflight`（只读）、`adapter.compatible`（只有与现有 `scripts/run_maxwell_via_dc_v018.py` 的 canonical 2via coupon 几何/材料/端子一致才为真）、`status`（`PLANNED_READY` / `PLANNED_BLOCKED_PREFLIGHT` / `PLANNED_ADAPTER_INCOMPATIBLE`）、`executed=false`、`launch_attempted=false`。

`run_dc_case(spec, out_dir, allow_live=False) -> dict`
- 默认 **dry-run**：不创建目录、不写文件、不调用适配器/子进程，返回 `UNVERIFIED_DRY_RUN_NOT_EXECUTED`、已规划命令、预检状态与告警。
- 仅当 `allow_live=True` **且** 预检通过（≥5.0 GiB 可用物理内存且无已有 AEDT/Maxwell 进程、PyAEDT 1.9.x、ansysedt 2026.1）**且** 规格与适配器兼容 **且** `out_dir` 不存在时，才创建 `out_dir` 并调用现有 `scripts/run_maxwell_via_dc_v018.py --execute`（透传 `--memory-gate-gb` 且不小于 5.0）。**绝不绕过 5 GiB 或已有进程检查。**
- 不覆盖已有目录；失败/超时保留 `out_dir` 内已有与部分产物，并原子写入 `studio_dc_case_receipt.json`（含状态、命令、返回码、是否超时、`timeout_s=total_budget+60 s`、耗时、内存 before/after、进程快照、stdout/stderr 尾部、适配器摘要预览、告警）。超时记 `TIMEOUT`，预检/目录/兼容性阻止记 `BLOCKED`，适配器或摘要缺失记 `FAILED`；只有适配器摘要明确 `VERIFIED_LIVE_DC` 才设 `verified_live=true`。

## 6. AC/DC 锚点对比（只读）

`compare_ac_dc_anchors()` 汇总：
- 准直流 100 Hz 2.386988992 mΩ、1 kHz 2.386992622 mΩ（100 Hz→1 kHz 变化仅 +0.000152%，近似平坦）；
- 相对 V0.1.6 100 kHz fine 2.415683894 mΩ 为 −1.1879%（相对 100 kHz coarse −1.2142%）；相对 PM020 DC fine（bare/landed × axial/transverse 2.4465–2.5331 mΩ）为 −2.43% 至 −5.77%（跨几何/布局对照，不是闭合证明）；
- 频率趋势：V0.1.6 100→400 kHz +6.000%（coarse）/+6.028%（fine）；PM020 fine 各变体 +4.33%～+5.13%；DC/准直流最低；
- 网格差：V0.1.6 100 kHz −0.02666%、400 kHz −0.000257%；PM020 mesh_fraction max 0.1503%，coarse 重复偏差 0；
- V0.1.8 DC Conduction 仍 `BLOCKED`、`R_dc=null`；旧 9 条缺端子摘要完整保留（9 solved / 0 端子证据）。

## 7. 未实现与后续（由主控在资源允许时执行）

- **未执行任何新的真实 Maxwell/AEDT 求解**：本模块只做计划、预检、审计与受保护包装；当前环境已有 PID 20600 且内存 <5 GiB，因此 `preflight_maxwell()` 返回 `BLOCKED`，`run_dc_case(..., allow_live=True)` 会如实返回 `BLOCKED` 而非启动。
- **未实现**：完整变压器/磁芯/绝缘/热模型；多级 DC 网格收敛；独立端电压场积分与端子电流积分的真实 DC Conduction 运行（待主控在空闲且 ≥5 GiB 内存时调用 `run_dc_case`）；将 AC 记录升级为独立功率闭合（需要独立端子电压/损耗来源导出，当前 `Z·drive_rms` + `SolidLoss` 只能 `SOLVED_UNVERIFIED`）。
- 后续真实运行建议：释放/关闭外部 AEDT 会话并确认可用物理内存 ≥5.0 GiB、许可证可用后，经 `plan_dc_case()` → `run_dc_case(plan, out_dir, allow_live=True)`；保留 receipt 与适配器摘要，再以 `audit_terminal_records()` 验证独立 V/I/P 闭合。硬件仍为 **NOT_RELEASED**。
