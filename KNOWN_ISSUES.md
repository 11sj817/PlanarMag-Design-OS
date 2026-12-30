# KNOWN_ISSUES — PM-DOS V1.0-dev Round 2

## V1.0-dev 第二轮 · 2026-12-30

本轮已贯通参数、逐层布线、孔组硬约束、双网格 FEMM、仿真复排、版本与研究板导出。峰值初筛保留 E0036 与 E0115。旧版 E0141 仅供历史复核。整体 PARTIAL，硬件 NOT_RELEASED。

下一步在外部 AEDT 工作结束、可用内存满足候选实际门槛后开展三维复核。当前 B 预检要求 8.69 GiB，5 GiB 仅为最低保护值。需补 4:1 激励、热阻及材料域证据，实测 0 条。

[第二轮简报与复跑证据](docs/v1/round2.md)

---

## 历史记录 · 上一轮

> 硬件/制造始终 `NOT_RELEASED`。以下问题均以实际证据记录，不因 UI/测试通过而关闭。

| ID | 严重度 | 状态 | 问题 | 影响/当前处理 | 关闭条件 |
|---|---|---|---|---|---|
| KI-V1-01 | HIGH | OPEN | AC 独立功率闭合未证：既有 36 AC 行 `V=Z·I` 与 SolidLoss 同源，`Re(Z)I_rms²−loss` 仅约 5e-13 W 恒等 | 仅 DC 独立闭合；UI/QA/T11 标 `UNVERIFIED`，不用于设计签核 | 独立端电压/独立供电功率提取（非 SolidLoss 反推）并通过 3% 门槛 |
| KI-V1-02 | HIGH | OPEN | SPPS 教学模型 `Dielectric2.CoreDrill r=0.175 mm` 与 Series 铜筒外壁零径向间隙；`Cut_I_S` 距 SRight 筒壁 0.075 mm；无真实焊盘/反焊盘/叠层 | T13 rev2/T15/T16/T17 记录；不制造/不放行 | 修正几何/间隙 + 真实叠层/工艺 + 3-D 复核 |
| KI-V1-03 | HIGH | OPEN | 完整 Maxwell 4/8/16 层四柱/磁集成 3-D A–F 未实跑；预检因内存 <5 GiB + 外部 AEDT PID 20600 `BLOCKED` | `maxwell_design` 仅干跑规格/inert script；A/B/C 复用既有简化 SPPS，D/E/F `DESIGN_ONLY` | AEDT 空闲/内存≥5 GiB，主控按门卫真实求解 B/C 后再扩展 D–F 并独立验收 |
| KI-V1-04 | MEDIUM | PARTIAL | PLECS 仅 48 V `eqA48_5` 热启动数值窗口（本轮 20+20 通过）；冷启动 `labHot=0`、全 0.475 s、容差/步长收敛、长期热稳态未证 | 报告/结果明确 `PASS_20PLUS20_HOT_START_NUMERICS_ONLY`，不可用于冷启动/逐器件损耗/热结论 | 冷启动/状态连续分段或等效验证 + 步长/容差/重复性 |
| KI-V1-05 | LOW | FIXED_CODE (archived field annotated) | 本轮 PLECS live 归档 `result.json` 的 `live_simulation_executed=false` 与 `executed=true/rpc_called=true/WAVEFORM_RETURNED/20001×53` 不一致（T13 字段语义 bug） | 代码已修：成功 `plecs.simulate` VERIFIED_LIVE 后置 `live_simulation_executed=True`；回归测试 37/37 通过；归档 result/manifest 为审计哈希保持原样，旁注 `artifacts/v1_studio/plecs_runs/v1_hot_20plus20/field_correction.{json,md}` 记录正确语义；真实运行由 executed/RPC/波形/清理证据支持 | 已完成；后续 live 运行直接输出 true |
| KI-V1-06 | MEDIUM | OPEN | demo 热分析缺显式 `rth_*` 与 `p_core_w` → `UNVERIFIED`；热模型仅 L0 集总 1-D，无 3-D/热点/热反馈/实验校准 | 显式输入算例 26 tests 通过；demo 不失真为已验证 | 真实热边界/材料/校准数据；3-D 热或实验 |
| KI-V1-07 | MEDIUM | OPEN | 磁芯几何仅 12 条教学示例（`TEACHING_EXAMPLE_ASSUMPTION`），仓库无厂商 Ae/Aw/Ve/le；Steinmetz 为厂商典型拟合且部分材料缺 b_max 严格 UNVERIFIED | Core library/理论/优化在结果内明示来源；优化磁芯损耗标外推/UNVERIFIED | 导入有来源的真实磁芯几何/材料曲线并复核 |
| KI-V1-08 | MEDIUM | OPEN | ML 仅固定 DC 2-D coupon `K_geom`，TEST 仅 4 点/单一 r3_staggered 族；v001 仅 `CANDIDATE_RESEARCH_ONLY`；KI-14（r1/r4）未闭 | DataLab 域门禁/回退；禁止 AC/热/耦合/制造使用 | 更多独立族/数据 + 正式评审/重训 + 域门禁与 holdout 通过 |
| KI-V1-09 | MEDIUM | OPEN | 6 kW 12.2 W/约 18 W、Fig.12 层电流、效率未复现；12 kW DB055 仅摘要；16.5 kW 层连接/孔功能/激励 `BLOCKED`；Shindo 基准仅数字化自洽 | benchmarks 标 `UNVERIFIED/UNAVAILABLE/NOT_ATTEMPTED/BLOCKED`；未编造 | 补齐原厂/论文原件、端接/SR 回流/材料曲线并统一口径求解/实验 |
| KI-V1-10 | HIGH（安全） | OPEN | 真实 L4 实验=0；绝缘/局放/EMC/机械/热/制造未验证 | L4 模板/校验/合成隔离就绪；所有硬件 `NOT_RELEASED` | 正式审批/低能量样机/测量/独立评审（800 V+ 需工程评审） |
| KI-V1-11 | MEDIUM | OPEN | KiCad 导出仅简化单网络 `VIA_GROUP` 过孔阵列研究板（4 层预留，无内层走线/完整 SPPS/网络/Gerber）；DRC 0/0 不等于制造放行 | `kicad_export` 标 `PARTIAL/not_for_fabrication=true`；不生成制造发布包 | 完整叠层/网络/绕组/DRC + 工程审查（仍不自动制造放行） |
| KI-V1-12 | LOW | OPEN | 环境检查 `solver_pyfemm` 用 `find_spec("pyfemm")` 误判（实际导入名 `femm`）→ 警告；`femm_runner.preflight_femm` 正确识别 `femm` | 不影响 FEMM 真实 DC 运行；文档已说明 | 修 environment 检查导入名 |
| KI-V1-13 | LOW | OPEN | 并发外部 PM020 工作区归档/清单状态 `IN_FLIGHT_OR_UNKNOWN`（T01/T20 观察到快照变化与 315 未入清单 `.tmp/.writer`）；外部 `README/AGENTS/roadmap` 有陈旧测试数字 | 主控未改外部文件；本报告只记录 | 由外部工作区所有者完成归档/清单统一并解释 |
| KI-V1-14 | LOW | OPEN | 本轮未执行 git commit/push；Studio 新文件均为未提交状态（按任务书不自动推送） | 交付保留工作树与检查点；需用户/维护者评审后决定提交 | 用户明确要求提交/推送且通过最终评审 |

## 已修复（本轮）
- T02 任务测试时序 flake（`resume`→worker 取走→`cancel` 竞态）：引擎在提交前生成确定性快照、worker 调 handler 前检查 `cancel_requested`；5 次 18/18 + 定向 10 次 0 失败。
- T12 测试隔离：不再断言全局 `ansys` 未加载，改为新增模块集合/拦截导入；单独 60/60、与 T11 合并 107/107。
- 窗口运行 `V1-STUDIO-DEMO` 示例工程初始 schema 与 T03/T05 不一致：已补 `mean_turn_length_m`、`windings` 等显式字段；理论/绕组实际运行通过。
