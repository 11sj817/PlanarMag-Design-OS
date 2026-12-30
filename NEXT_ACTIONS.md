# NEXT_ACTIONS — 下一轮可执行优先级

## V1.0-dev 第二轮 · 2026-12-30

本轮已贯通参数、逐层布线、孔组硬约束、双网格 FEMM、仿真复排、版本与研究板导出。峰值初筛保留 E0036 与 E0115。旧版 E0141 仅供历史复核。整体 PARTIAL，硬件 NOT_RELEASED。

下一步在外部 AEDT 工作结束、可用内存满足候选实际门槛后开展三维复核。当前 B 预检要求 8.69 GiB，5 GiB 仅为最低保护值。需补 4:1 激励、热阻及材料域证据，实测 0 条。

[第二轮简报与复跑证据](docs/v1/round2.md)

---

## 历史记录 · 上一轮

## P0（继续 V1.0 核心物理闭环）
1. **Maxwell B/C 真实端到端**：等外部 AEDT 释放且可用内存 ≥5 GiB，先运行 `python -m planarmag.studio.maxwell_audit` 预检；通过后按 `maxwell_design.stage_specs` 生成 B/C case，在独立新输出目录/新实验 ID 真实求解 4 层 SPPS 带焊盘/反焊盘/真实叠层/磁芯气隙；导出独立端子 V/I/复功率/损耗，关闭 KI-V1-01 所需证据缺口。禁止绕过内存/单 AEDT 门卫。
2. **修复 PLECS 元数据字段**（KI-V1-05）：`live_simulation_executed` 语义与 `executed/rpc_called` 对齐，补回归测试；保留已有 20+20 结果与清理清单不动。
3. **冷启动/扩展 PLECS**：设计状态连续的分段或单次长窗（禁止多段从零拼接）；评估 ZVS/效率/损耗分解；主控显式授权后才发 RPC。
4. **热模型真实边界**：为 demo 项目补充显式 `rth_*`/磁芯损耗输入（或运行可解释集总示例），保持无默认真实材料；与实测温升校准后再谈热预测。

## P1（科研可用性/数据）
5. 用真实厂商磁芯几何/材料曲线替换教学示例；扩展 Core DB 导入校验与来源字段；更新优化/理论与选型结果。
6. 补齐 6 kW/12 kW DB055/16.5 kW 原始资料；统一 6 kW 口径（per-transformer vs total）并复现 12.2 W/约 18 W/层电流；Shindo 4×2 数字化复核误差条。
7. 扩大 ML 独立族/数据，正式评审 v001 与 KI-14；禁止把未验证样本入训练。
8. 从简化 KiCad via 研究板升级到完整 4 层 SPPS 叠层/网络/绕组研究板（仍不生成制造发布包）。

## P2（工程化/交付）
9. 评估 L4 低能量试片（需审批/硬件安全），使用 `qa.import_l4_record(strict=True)` 导入真实原始文件哈希；保持 L4 计数与来源清晰。
10. 运行完整历史回归（`scripts/run_ci_checks.py`、独立审计）并处理与新 Studio 的隔离/清单影响；对外部 PM020 归档/清单问题只记录、不越权修改。
11. 用户/维护者评审后决定是否 commit/push；在推送前不自动推送远程（任务书要求）。
12. 继续用 Playwright/浏览器对 16 面板逐一回归（尤其任务暂停/恢复、模型训练、KiCad 导出、L4 校验）。

## 常用复核命令
```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
python scripts\run_v1_studio_tests.py
python scripts\verify_studio_ui_v1.py
python -c "from planarmag.studio.service import StudioService; s=StudioService(auto_start_engine=False); print(s.run_qa(run_tests=False)['summary'])"
python -m planarmag.studio.environment
python scripts\run_studio.py --port 8765 --no-browser
```
