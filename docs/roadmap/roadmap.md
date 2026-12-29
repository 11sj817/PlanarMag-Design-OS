# PM-DOS 后续路线（V0.2–V1.0）

本路线用于控制建设节奏，不代表功能已具备。每个版本完成后必须更新验收记录；任何 Maxwell/PLECS/实测数据都必须真实运行/采集并记录失败与边界。

## V0.1.8（当前交付：通用联合支持门禁、隔离 v004 候选、多族 FEMM、Maxwell DC BLOCKED/端子证据缺口/绕组 dry-run、PLECS 53 列映射与策略、P2/P3 加固、L4 就绪包/绝缘 EMC 原型/AC-耦合研究数据、50 条文献基准与审计）

- **KI-14 / v004 / 多族 FEMM**：`domain.py` 通用 joint-feature support（pattern/退化与活跃交互区间/可选严格精确单元）；P1/P2 与新退化 r1 OOD，P3/H1–H5/TEST/VERIFY2 覆盖 1.0；v003/DB 未改。隔离 v004 候选（18 新真实 FEMM、55 文件/8,247,729 B 清理、主 DB/v003 未改）：held-out r1_staggered max **0.256%**（v003 4.585%）、r3_staggered 18 点 max **1.170%**（v003 1.0931%）、r4 OOD 拒识，`CANDIDATE_RESEARCH_ONLY` 未晋级；多族 FEMM 10 点/4 族 10/10 PASS、当前门禁覆盖 4/10、旧边际退化 r1 3.09–4.58% 现拒识（4,211,030 B 清理）；KI-14 仍 OPEN/HIGH。
- **Maxwell 3D**：2via 真实 DC Conduction 预检通过但可用内存 3.5–4.7 GiB <5 GB，**未启动 AEDT/无 R_dc**（BLOCKED，70/70 校验，0 B 临时）；端子平衡 9 SOLVED 均无端子 V/I/复功率 → `INSUFFICIENT_TERMINAL_EVIDENCE`；A–D 绕组/磁芯/热 dry-run 方案（115 executed=false、32 门限，无新求解）。内存 ≥5GB 后可重跑 `run_maxwell_via_dc_v018.py --execute`。
- **PLECS**：53/53 列只读结构映射（12 Measurements + 34 Startup_SR + 7 ThermalInputs；7 列数值互证、46 列结构性零一致）；策略评估 0.475 s=95M ticks/≥2.375M steps，0.1–2 ms 全在驱动/母线起坡前，完整窗口外推 0.6–10.5 h；建议先需批准的 0.1 ms 有界窗口；无 RPC/无模型改动，0.2 ms 仍 UNVERIFIED。
- **P2/P3 加固**：loss_budget/llc（92 项）、waveform_analysis（99）、l4_measurements（90；strict/preflight/合成隔离；真实 L4=0）、thermal/thermal_dynamic（110）；仅软件边界，非物理验证。
- **L4/绝缘 EMC/数据/审计**：L4 低能量就绪包空白模板（7 审批 PENDING、无加电）；L0 insulation/emc 显式输入原型（29 测试）；AC 137 + coupled 12 研究数据集分文件；耦合 12 点候选 `UNVERIFIED_RESEARCH_ONLY`；curated +10（累计 50 条/38 来源）；OA v018 48 片段（31,083,309 B 清理）；独立 v017 审计（成熟度约 28–33%）与测试隔离审计（残余 CRLF/`.gitattributes`/清单行尾债务）。
- V0.1.8 主要记录清理 **43,542,068 B ≈ 43.54 MB**（v004+多族 FEMM+OA；零散模块临时清理未汇总）。
- 仍未完成：真实 Maxwell DC Conduction（待内存 ≥5GB）、端子电流/复功率平衡真实导出、实体绕组/磁芯/热 FEA；PLECS 需批准的 0.1 ms 有界窗口/G1–G8；KI-14 正式重训/人工评审与更多独立族验证；L4 真实实验/热/绝缘/EMC 验证；AC/耦合数据接入独立代理正式评估。

## V0.1.7（历史：KI-14 域门禁离线加固、Maxwell 100 Hz/1 kHz 准直流锚点、FEMM 400 kHz 网格/间隙/1 MHz 3 档/100°C 宽频、PLECS 0.2 ms 局部窗口、L0 瞬态热/LLC 联合示例、40 条基准与审计）

- **KI-14 域门禁加固 + 追加 held-out**：`experiments/domain.py` 联合特征支持检查拒识未支持的退化 `staggered=1, n_rows<=1`；P1/P2 由域内→`OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION`，P3 2×4 rect 仍域内；硬预测数值不变；TEST/VERIFY2 域覆盖保持 1.0；v003/DB/官方评估哈希未变、未重训；**仅为离线门禁修复，不是模型精度提升，KI-14 仍 OPEN/HIGH**。5 个新非退化 `r3_staggered` held-out 真实 FEMM 点 5/5 PASSED、全部域内、误差 0.144–0.967%（R²=0.9951、MAPE=0.3622%），仅观察非官方 VERIFY2，不关闭 KI-14；清理 2,184,632 B。
- **Maxwell 3D 2via 低频锚点**：真实 AEDT 100 Hz SOLVED（SolidLoss 0.001193494496 W → R_ac=**2.386988992 mΩ**，179,096 单元/2 passes，能量 0.0282%/Δ0.1007%）+ 可选 1 kHz SOLVED（2.386992622 mΩ），wall 318.75 s ≤700 s；相对 naive/ladder −4.93%/−1.28%，低于 100 kHz 1.21%；状态 **`UNVERIFIED_LIVE`**（100 Hz EddyCurrent 准直流，非 DC Conduction/非认证 R_dc，单粗网格/无低频网格收敛/无端子功率平衡）；临时 82 文件/536,484,779 B 清理、无残留。V0.1.6 2via 独立只读审计 `VERIFIED_SCOPE_OK`（46/0/0），首轮 partial 保留、清理对账闭环。
- **FEMM 2-D AC V0.1.7**：4 层 400 kHz 3 档网格 8/8（最细两档 −0.233%/−0.232%，空气 ≤0.0431%，0.020 mm 完全复现 v015）；4 层间隙 0.1/0.2/0.5/0.8 mm 8/8（block −26.39%、interleaved −14.13%，Dowell 无 gap 依赖，0.2 mm 复现）；1 MHz 3 档网格 12/12（最细两档 0.0359%/0.1800%/0.0077%，6/6 复现 v016）；100°C 宽频 16/16（25 kHz–1 MHz，R_ac/R_dc 1.0152–5.1761 严格单调）。均为 2-D 孤立研究 coupon，非生产 AC 模型/训练数据。
- **PLECS 首次真实返回局部窗口**：真正设置 `SolverOpts.TimeSpan=0.0002 s`，`plecs.simulate` 15.895 s 无 fault 返回 1001 点 × 53 列；仅为 0.2 ms 启动局部窗口，状态 `UNVERIFIED_LIVE_PARTIAL_WAVEFORM`，非稳态、无周期纹波、Plain 信号无名/多数恒定、未做收敛/能量/信号映射验证，不能用于损耗/热/应力/放行；源模型未变，临时 580,293 B 清理。只读诊断确认 45 s 尝试也未设 TimeSpan，推断 CScript Ts=5 ns (~9,500 万 tick) + radau/MaxStep 2e-7 为完整窗口瓶颈。
- **新模块/示例（L0，非实测/FEA/PLECS）**：`analytical/thermal_dynamic.py`（39 测试；一阶瞬态阶跃/脉冲/分段恒定功率递推、τ/半衰期、过孔阵列/串并联；无默认值；curated 稳态 sanity Fineline/TI 16/40 孔，未编造热容）；LLC FHA + 损耗 + 显式 1-D 热联合示例（22 测试；主例 2.573965 W、97.4506%、T_w 95.114°C/T_core 99.949°C；3 拒绝 + 1 显式外推；理想解析非 PLECS/实验/设计放行）；N=20 等温温度缩放（18 测试；100°C 孔壁 0.3831–0.4742 W、总铜损 1.8835–2.1822 W、0/12 通过、N_min 31–38；无新求解，T 为输入）。
- **数据/文献/审计**：curated v017 +10（累计 40 条/31 来源，全部 `CURATED_NOT_REPRODUCED`）；v016 基准复现 1 REPRODUCED_L0（3.466942 mΩ）/4 单位 sanity/5 缺输入；FBW 外部趋势（2×858 行；仅无量纲外部参考 `UNVERIFIED_EXTERNAL_REFERENCE`）；OA v017 6 篇/48 片段（逐行 license/caution/warnings）清理 6 PDF/21,008,589 B；数据集 29 文件/976 记录/0 failures/90 warnings；独立 V0.1.6 进度审计（成熟度主观约 27–32%）与解析模块审计（正常域 VERIFIED、243 测试；P2/P3 加固项 list）。
- V0.1.7 记录清理合计 **907,641,989 B ≈ 907.64 MB**（Maxwell 536.48 MB + FEMM 0.348 GB 级四批 + v003 2.18 MB + PLECS 0.58 MB + OA 21.01 MB）；全部先哈希后删除。
- 仍未完成：KI-14 更通用联合支持/重训与独立多族验证；Maxwell 真实 DC Conduction/端子电流与复功率平衡/完整绕组与磁芯；PLECS 完整窗口/稳态/收敛/信号映射；L4 真实实验；热/绝缘/EMC；AC/耦合代理重训；解析模块 P2/P3 边界加固。

## V0.1.6（历史：Maxwell 2via 多频/两档网格 VERIFIED_LIVE_BENCHMARK、FEMM 网格/1 MHz/温度、域门禁漏洞 KI-14、解析模块、PLECS 600 s 超时与基准复现）

- **Maxwell 3D 2via**：首轮内存感知重试 SOLVED `400k_coarse`（2.561313438 mΩ）与 `100k_fine`（2.415683894 mΩ），`400k_fine` 因操作干扰 construct 失败（partial 目录保留）；`--resume-from` 仅补跑 `400k_fine` SOLVED（**2.561306864 mΩ**，SolidLoss 0.001280653432 W，303,941 单元/53,110 铜 tets，2 passes，0.0251%/0.0970%），100/400 kHz 网格变化 **−0.0267%/−0.00026%**，频率趋势 **+6.000%/+6.028%**，所有必需判据通过 → **`VERIFIED_LIVE_BENCHMARK`**，独立校验器 `VERIFIED`；可选 100k coarse 精确复现因预算跳过；实际 raw 删除 **1,178,152,129 B**（首轮+续跑，不重复计数），无残留。仅为简化 coupon，无焊盘/反焊盘/磁芯/热/DC 锚点/端子功率平衡（DC/低频锚点仅有 dry-run 计划）。
- **域门禁漏洞（KI-14 OPEN/HIGH）**：独立 FEMM 检查未见退化族 `r1_staggered`：特征/原始参数域判域内并会用硬预测，但真实 FEMM 偏差 **+4.44%/+4.73%**（预注册 2% 容限；对照 2×4 rect −0.03%）；未改 DB/未重训，v003 不得再用于该联合特征，需收紧门禁/重训并独立复验。
- **FEMM 2-D AC V0.1.6**：4 层 3 档铜网格（100 kHz block/interleaved 最细两档 −0.0786%/−0.0466%；空气网格 −0.0465%/−0.0272%；低于 Dowell 持续，block −29.95%/interleaved −20.17%）；双箔 4 档铜网格（400 kHz −0.0722%，100 kHz −0.0085%；空气网格 +0.0351%，空气盒 +0.4148%）；1 MHz 单箔 12/12（R_ac/R_dc 1.5197/1.5005/5.8656，网格噪声 ≤0.41%）；温度扫描 14/14（20→100°C R_dc +31.44%、R_ac +13.47–26.71%、R_ac/R_dc 降 3.6–13.7%）；临时 raw 清理合计 448.73 MB（287.94+70.85+58.31+31.63）。均为 2-D 研究 coupon，非生产 AC 适配器/训练数据。
- **Dowell vs FEMM 多层对照**：6 case/24 层；总量偏差 −29.89%…−16.06%（平均 −23.12%，6/6 FEMM 低于 Dowell）；层序 interleaved<block 两模型一致（FEMM 降幅 62.2%/64.1% vs Dowell 66.8%/67.0%）；仅此固定几何。
- **新模块（离线）**：`analytical/thermal.py`（55 测试；Fineline 192.915/193.008 K/W、TI 261.156 K/W）；`analytical/llc.py`（24 测试；FHA 增益/阻抗/电流/相位）；`analytical/loss_budget.py`（32 测试；Dowell+Steinmetz+过孔/铜条聚合）；`experiments/l4_measurements.py`（69 测试；L4 导入校验，仅合成示例）；`solvers/plecs/waveform_analysis.py`（63 测试；仅合成/解析未验证）。
- **PLECS**：用户授权唯一一次 600 s 长预算 simulate 运行 601.128 s 后服务端 `-34000` 超时，无波形；源模型未变，临时 243,541 B 清理；保持 `FAILED/UNVERIFIED`，不建议盲目加时。
- **数据/文献/审计**：curated v016 10 条（合计 30 条/23 来源，全 `CURATED_NOT_REPRODUCED`）；基准复现 2 条 `REPRODUCED_L0`（Fineline/TI 过孔热阻）、Dixon 3F35 仅单位/体积 sanity、17 条分类未复现；外部参考可用性 114 条 → 3 精确/17 近似 R_dc/91 不可计算/3 仅输入；数据集 26 文件/912 记录/0 failures/84 warnings；OA 审计发现片段缺逐行 license_note；独立 V0.1.5 进度审计（主观成熟度约 25–30%）与数据集审计。
- V0.1.6 清理合计 **1,628,296,671 B ≈ 1.63 GB**（含 Maxwell 1.178 GB、FEMM 0.449 GB、v003 1.17 MB、PLECS 0.24 MB）。
- 仍未完成：生产级 Maxwell 完整变压器/磁芯/热/端子功率平衡与 DC 锚点实跑；PLECS 真实波形（需先排查 CScript/MaxStep 或有界 TimeSpan）；L4 真实实验；热/绝缘/EMC 验证；v003 域门禁修复/重训与更多独立族验证；AC/耦合代理重训。

## V0.1.5（历史：Maxwell 2via 多频/多网格验证失败如实记录、FEMM AC 扩展、跨模型对比、OOD 检查、PLECS RPC 实跑超时与文献/外部数据）

- Maxwell 3D 2via 多频/多档网格验证 campaign 真实执行 4 个新求解：3 个必需 case（400 kHz coarse、100 kHz fine、400 kHz fine）在 AEDT `analyze` 失败（`3dedy` 异常终止 ×2 + `Memory allocation error` ×1），仅可选 `100k_coarse_repro` SOLVED 并精确复现 V0.1.4（R_ac=2.416328138 mΩ，rel diff 0）；总体 `FAILED`，无收敛/频率趋势结论；268.63 MB 清理。
- FEMM 2-D AC 扩展：双铜箔 `VERIFIED_LIVE_AC_2D_TWO_FOIL`（100/400 kHz 每片 R_ac/R_dc 1.9250/4.0158 vs Maxwell 1.8969/4.1829，+1.48%/−3.99%）；4 层 block/interleaved 6/6（100 kHz 4.978 vs 1.881，−62.2%；400 kHz 11.188 vs 4.016，−64.1%）；单箔 4 档铜网格最细两档变化 0.260%/0.150%；空气盒最大变化 0.771%/0.859%，宽度趋势保持；合计 raw 约 241.6 MB 清理。
- 跨模型/OOD：4 同几何匹配点 FEMM vs Maxwell max 4.105%/mean 2.488%，50 不匹配点排除；18 点扫描 vs Dowell m=1 平均绝对偏差 23.49%（−29.83%…+58.36%）、vs 对称 1-D +17.17%…+91.58%，10/18 落区间内；r4_staggered OOD 真实 FEMM 检查正确回退（K_geom=1.329260；硬预测 +7.593% 仅观察）。
- 核心材料/文献/数据：Ferroxcube 温度边界 [-40,200]°C（实现方保守值非厂商声明）与 3C98/3F36/单点/3F4 B 下界诊断修复；6 个核心损耗示例；新增 10 条页核文献基准（合计 20 条/16 来源，均 `CURATED_NOT_REPRODUCED`）；6 篇 OA 论文 48 条未整理片段（10.25 MB 清理）；25 仓库调研→4 宽松许可源/114 条 `UNVERIFIED_EXTERNAL_REFERENCE`（673 KB；无宽松许可 via 3D FEM 数据）；数据集校验 25 文件/902 记录/0 failures/84 warnings。
- PLECS：RPC 传输可达、临时改名副本 `load`/`close` 真实成功，但两次有界 `simulate`（75 s 完整窗口、45 s 局部 5 ms）均被服务端最大运行时限中止，无波形；保持 UNVERIFIED，未改配置/进程，临时副本 0.20 MB 清理。
- 计划/审计：L4 低能量验证计划文档（未执行实验）；独立 V0.1.4 进度审计（主观成熟度约 22–27%）、核心材料审计、Maxwell 2via 解析复核。
- 完整测试 1090 项（9 跳过，opt-in live FEMM）；离线 CI 52 模块 998 测试（WSL Linux 预检通过，托管 CI 待推送确认）；V0.1.5 追加清理约 521 MB。
- 仍未完成：Maxwell 多频/多网格/DC 锚点/完整绕组与磁芯模型；PLECS 真实波形；L4 实测；热/绝缘/EMC；AC/耦合代理重训与更多独立族验证；生产级 FEMM 3-D/端接模型。

## V0.1.4（历史：Maxwell–FEMM 交叉验证、Maxwell 3D 过孔实跑、FEMM AC 扫描与核心材料注册）

- Maxwell 3D 单铜板（5×0.5 mm 截面）与 FEMM 2-D AC 同截面对照：100/400 kHz 下 FEMM R_ac/R_dc=1.7628/3.3494 vs Maxwell 1.6933/3.3372（+4.11%/+0.37%），证实 +42–45% 对 1-D 偏差来自有限宽度 3-D 边缘效应，而非 Maxwell 错误；29.81 MB 临时 raw 清理。
- Maxwell 3D 2via 双层铜 coupon 真实 100 kHz 求解成功（UNVERIFIED_LIVE）：SolidLoss=1.2082e-3 W，R_ac=2.4163 mΩ，179,101 单元、2 自适应 pass 收敛；单频/无多档网格/无 DC 锚点，268.26 MB 工程用后哈希清理，无残留进程。
- FEMM AC 18 组单箔扫描（VERIFIED_LIVE_AC）：100 kHz R_ac/R_dc=1.1720–2.1149，400 kHz=1.4592–4.1379；观测“越宽 R_ac/R_dc 越高”，修正预设方向；49.22 MB raw 清理。
- 核心材料注册 `analytical/core_materials.py`（41 条、显式条件、越界拒绝/显式外推、N87/3C90/3C98 等警告）；10 条人工回原页复核文献基准点；数据集 14 文件/717 记录/0 failures。
- 独立 V0.1.3 进度审计：`docs/reviews/v013_progress_audit.md`（主观成熟度约 20–25%；证据基础设施 60–70%；物理/多物理 10–15%）。
- 完整测试 723 项（5 跳过）；离线 CI 38 模块 642 测试；V0.1.4 追加清理约 347 MB。
- 仍未完成：Maxwell 生产级模型/多档网格收敛/多频率过孔/完整绕组与磁芯；PLECS 实时仿真；L4 实测；热/绝缘/EMC；耦合目标代理重训与跨族独立验证。

## V0.1.3（真实 Maxwell 3D / FEMM AC / 文献与公开数据 + 清理）

- **Maxwell 3D 真实求解**：AEDT 2026 R1 + PyAEDT 1.9.0 非图形 AC Magnetic (EddyCurrent) 单铜板 1/10/100/400 kHz（R_ac/R_dc=1.0010/1.0732/1.6933/3.3372；对双面 1-D 偏差 +0.1/7.1/44.9/41.7%，有限宽度 3-D 边缘效应，`UNVERIFIED_LIVE`）；双铜箔 0.2 mm 间隙反向电流 100/400 kHz 每片 R_ac/R_dc=1.8969/4.1829（对 Dowell m=1 −19.46%/−12.57%；20% 容差内 `VERIFIED_LIVE`，15% 默认严格阈值会 FAIL）；约 465 MB 临时工程用后哈希清理；独立校验器结果为 overall FAILED（1/3/3）如实保留。
- **FEMM 2-D AC 磁学探针**：`ac_probe.py` 真实跑通单铜箔 0/100/400 kHz（R_ac/R_dc=1.9205/3.7065，两档铜网格差 0.408%，`VERIFIED_LIVE_AC`）；17.32 MB raw 清理；仅单箔 2-D 探针。
- **FEMM 耦合全布局**：全部 12 个 N=20 布局（S=1.2145–1.5036，K=1.1468–1.3287，0.291–0.361 W，0/12 满足 0.25 W，N_min 24–29）；最佳布局两档耦合网格敏感性 0.011–0.019%；raw 16.18+3.05 MB 清理。
- **PLECS**：LLC16K 只读结构提取（95 组件/70 连接/201 参数）；RPC 端口 1080 未监听，实跑保持 BLOCKED/UNVERIFIED；未修改配置/进程。
- **文献/公开数据**：OpenAlex 108 元数据；Zotero 114 PDF → 496 片段；OA 4 论文 → 40 片段（PDF 17.25 MB 清理）；MKF(MIT) 86 个 R_ac/R_dc 参考点 + MAS(Apache) 4 样本；41 条厂商 Steinmetz 参数（10 材料，带来源差异警示）；`validate_datasets.py` 13 文件/707 记录/0 failures。
- **清理/审计**：`compact_solver_artifacts.py`（dry-run 默认、SHA-256 清单后删除）；`docs/workflows/artifact_retention.md`；`validate_maxwell_results.py`、`summarize_new_data.py`、`datasets/SCHEMA.md`；离线 CI 扩到 33 模块 539 测试；完整测试 620 项（4 跳过）。
- 仍未完成：Maxwell 生产级验证/过孔/完整绕组 3-D、PLECS 实时仿真、L4 实测、耦合目标代理重训、热/绝缘/EMC。

## V0.1.2（20 个并行子代理实现 + GitHub 开源调研结合）

- 审查修复：原始几何/材料参数域并入适用域（外推 plating/barrel/copper/temp 等判域外）；VERIFY2 物理重复点替换为独立设计 + `run_femm_job` 跨 split 物理重复拦截；重建后跨 split 重复组数 0。
- 历史保护与审计：`--fresh` 默认归档旧 DB/模型/data_factory 到 `artifacts/archive/<UTC>_fresh/`；`scripts/audit_delivery.py` 独立只读审计；`scripts/build_report.py` 全动态 V01/KI、437 文件 SHA-256 清单。
- FEMM：4 档块网格+圆弧细化（节点 4449→12335 单调增长、`mesh_refinement_effective=True`）；跨进程文件锁；多端口导纳+串联 R_b 耦合原型（3×3 与 2 个 N=20 布局实跑，旧固定 0 V 高估总 K_geom 约 20–25%，N=20 耦合孔壁损耗 0.291–0.361 W，仍 0/2 满足 0.25 W 预算）。
- 模型：v003 重建后 TEST R²=0.99856/MAPE=0.228%、独立 VERIFY2（5 点无重复）R²=0.98919/MAPE=0.595%/最大相对误差 1.093%/5/5 域内，保持 `RELEASED_RESEARCH`（仅固定 0 V DC 2D 研究代理）；v002 仍 `CANDIDATE`。
- 新能力：Steinmetz/iGSE 磁芯损耗元（无材料库）；绕组层序/连接图综合；矩形/45° 倒角平面螺旋几何；主动学习动态排除 held-out 族并分层；Maxwell/PyAEDT 1.9 适配器（非 GUI 会话探测通过，无真实求解）；PLECS 只读探测（RPC 配置可见，端口未监听，无调用）。
- KiCad 研究板真实 DRC 0 违规/0 未连接（仍非制造放行）。
- 工程化：GitHub Actions 离线 CI（15 模块 202 测试）；GitHub 3 份开源资料调研（40+ 仓库条目、跨文档有重叠，固定 commit/许可证）并写入 `docs/research/`；仓库为私有 `11sj817/PlanarMag-Design-OS`。
- 已知/未解决：VERIFY2 仅 5 点且与 TEST 同族（KI-02）；v002 域门禁拒绝（KI-03）；固定参数域限制（KI-05）；耦合模型未覆盖全部布局/未重训代理；真实 Maxwell 3D/PLECS/L4/AC 损耗仍未执行（NOT_RELEASED）。

## V0.1.1（20 子代理审计后的优化增量）

- 修复 Dowell 大 Δ 渐近分支与层解析高 Δ 数值失稳；统一 ρ；补齐严格输入校验；正弦磁通密度改用精确 √2π。
- 重写绕组图检查器：空绕组、缺端子、默认极性、反并联、三匝闭环、via 标签冲突、非法字段。
- 修复适用域零方差特征缺陷；新增域覆盖 100% 门禁、GPR 正则化、10 点有意域扩展、未触碰 VERIFY2、v003 研究发布（仅 DC 2D coupon）。
- FEMM：58 个真实 L2 求解，节点/单元数、ρ(T)、4 档网格收敛、12 个 N=20 布局扫描。
- BENCHMARK-001 L0：加入不可行候选（8 个被过滤）、3 目标 Pareto（10 点）、多边形板边 DRC、分支边界修复。
- 报告/清单自校验哈希；82 项测试通过；20 个只读子代理意见已整合或列为后续。

## V0.1（首个基础版本）

- 统一 15 对象协议 + JSON Schema；独立工程/Git。
- L0 过孔/铜箔理论引擎；过孔阵列/出线几何与 2D 图；BENCHMARK-001。
- 经典 + 层解析 Dowell 1-D 模型（互校通过）。
- 真实 FEMM 4.2 2D DC 电流场适配器；20 初始 + 6 主动 + 5 验证真实求解。
- 文献只读编目/知识蒸馏/Xie 2026 复现；OpenAlex DOI/检索。
- SQLite 数据工厂与检索；物理修正 fitting、主动学习、模型版本/回退、研究门禁。
- KiCad 10 无界面研究板 + DRC；Maxwell/PLECS 仅接口探测，明确 UNVERIFIED。

## V0.2：完整绕组拓扑与几何生成

- 从 `ConnectionGraph` 自动生成 SP/PS/SPPS/PSPS、矩阵变压器等参数化绕组层序，并接入拓扑检查器与 Dowell 层序扫描。
- 将 M05 几何统一导出到 FEMM/KiCad/Maxwell，统一由 `GeometrySpec` 派生，避免重复建模式参数集。
- 增加完整 PCB 板框、磁芯孔、器件焊盘/同步整流管/输出电容位置、分支/渐扩出线与反焊盘；输出 SVG/DXF/STEP 预览。
- 增加绝缘/爬电/电气间隙规则参数化（仅作为设计检查项，不替代安规认证）。

## V0.3：Dowell 与 FEMM 自动筛选

- 增加 2D FEMM 磁学/电流场联合工作流（明确物理范围），补齐 2D 交流损耗评估的可行路径或与外部 2D 涡流求解器的适配。
- 用真实 FEMM 数据进行网格收敛研究；引入改进 1D/2D 解析模型（MLM/Ferreira 等）并建立基准对比。
- 消除候选过孔/铜箔模型与 FEMM 求解器输入之间的重复参数化。

## V0.4：Maxwell 3D 端接与过孔优化

- 用 PyAEDT 1.9.0 在真实许可会话中建立 A–E 分级 3D 模型（先 A/B，再 C/D）。
- 小规模真实 3D 扫描：R_ac、铜损、漏感、励磁电感、电感矩阵、局部电流拥挤；按需单独提取寄生电容。
- 保存网格/收敛/求解设置与原始工程；新增真实 L3 数据集；与 FEMM DC/L1/L0 对比，量化 DC→AC 与 2D→3D 修正。禁止把 L2 DC 模型当 AC 模型使用。
- 补全 `solvers/maxwell/adapter.py` 的真实参数化建模与结果读取，替换当前未验证脚手架。

## V0.5：PLECS 整机联合验证

- 建立可自动运行的 PLECS 适配器（先确认官方支持接口/批处理方式）；读取真实 LLC/ISOP 工况波形。
- 由 PLECS 提供真实绕组/孔组 RMS 电流与谐波，回灌 Dowell/FEMM/Maxwell 损耗；Maxwell 寄生参数回灌 PLECS。
- 覆盖轻载/额定/过载、ZVS 边界与同步整流网络；记录模型哈希/步长/求解器版本。

## V0.6：KiCad 自动工程生成

- 由 GeometrySpec 生成带叠层、网络、过孔、焊盘、板框的完整 `.kicad_pcb`/原理图；保留已有 EasyEDA/Altium 工具不修改。
- 设计生成与制造发布分离：DRC/连通性全清、工程审查、版本冻结后才可生成 Gerber/钻孔发布包；研究版继续带水印/标签。
- 增加制造规则参数库（按实际板厂确认），禁止把教学规则/单家演示数据当通用规范。

## V0.7：多目标优化与实验反馈

- 将过孔/绕组/层序/端接/孔径/器件位置纳入统一多目标优化（NSGA-II、贝叶斯优化、约束处理），目标包含铜损、端接损耗、漏感/励磁、温升、面积、成本；硬约束含绝缘、拓扑、制造规则。
- 引入 `MeasurementResult` 导入/不确定度/误差来源；L4 数据与 L0–L3 对比，按型号/工况校准模型，保留原始数据。
- 热模型/热测试数据接入，区分热优化与电气 AC 优化。

## V0.8+：多保真度、代理模型与自主智能体

- 在数据量足够且多源层级明确后，再引入 XGBoost/神经网络/多保真度 GP 与主动学习批量策略；严格分组训练/验证/独立测试与域检测。
- 自然语言需求 → 结构化任务；任务状态机（PENDING/RUNNING/PASSED/FAILED/BLOCKED/REVIEW_REQUIRED）、断点恢复、资源配额、日志与独立验收。
- AI 只做任务组织/分析/调用工具，物理计算与放行仍由可验证公式/求解器/实验决定。

## V1.0：完整工程设计闭环及可复用正式版本

- L0–L4 全链路可追溯；多项目版本管理（12 kW 参考、16.5 kW 研究、低压实验、过孔测试板等）；报告自动生成（Markdown/DOCX）。
- 通过独立复核与真实样机校准；硬件仍按安全审查流程单独放行，不因软件 V1.0 自动放行。
