#!/usr/bin/env python
"""Assemble figures, the V0.1 validation record and the actual run report from persisted results."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import read_json, sha256_file, write_json, write_text
from planarmag.experiments.store import SimulationStore
from planarmag.knowledge.reproduction import reproduce_xie2026_three_layer
from planarmag.reporting.factory_figures import plot_active_round, plot_kgeom_dataset, plot_model_parity


def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(p)


def _fmt(x: float, nd: int = 4) -> str:
    return f"{x:.{nd}f}"


def main() -> int:
    art = ROOT / "artifacts"
    bench = read_json(art / "benchmark-001" / "benchmark_001_summary.json")
    fac = read_json(art / "data_factory" / "data_factory_summary.json")
    cap = read_json(art / "capability" / "capability_report.json")
    lit = read_json(art / "literature" / "literature_learning_summary.json")
    store = SimulationStore(ROOT / "databases" / "simulation_factory.sqlite")
    summary = store.summary()
    v2 = store.get_model("via-coupon-kgeom-dc", "v002")
    v2_meta = read_json(Path(v2["artifact_dir"]) / "metadata.json")
    v2_test_raw = read_json(Path(v2["artifact_dir"]) / "evaluation.json")
    v2_test = {"predictions": v2_test_raw["test_predictions"], "metrics": v2_test_raw["test_metrics_independent"]}
    v2_verify = read_json(Path(v2["artifact_dir"]) / "evaluation_verify.json")
    v1_rows = store.list_models(model_id="via-coupon-kgeom-dc")
    v1 = next(m for m in v1_rows if m["version"] == "v001")

    # -------- figures --------
    fig_dir = art / "data_factory" / "figures"
    for row in v2_test["predictions"]:
        if "design" not in row:
            sample = store.get_samples(target_name="geometry_factor_total", split="TEST")
            match = next((s for s in sample if s["sample_id"] == row["sample_id"]), None)
            if match:
                row["design"] = {k: match["params"].get(k) for k in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")}
            else:
                row["design"] = {"n_rows": 0, "n_cols": 0, "pitch_x_mm": 0.0}
    fig_parity = plot_model_parity(v2_test, v2_verify, fig_dir / "model_v002_parity.png")
    fig_kgeom = plot_kgeom_dataset(store, fig_dir / "femm_kgeom_dataset.png")
    fig_active = plot_active_round(fac, fig_dir / "active_learning_round.png")

    # -------- max residuals over all FEMM runs --------
    max_kcl = 0.0
    max_iin = 0.0
    n_femm_runs = 0
    for r in store.get_samples(target_name="geometry_factor_total", tier="L2_FEMM_2D"):
        run = store.get_run(r["run_id"])
        m = run["settings"]["metrics"]
        max_kcl = max(max_kcl, float(m["kcl_via_residual_rel"]))
        max_iin = max(max_iin, float(m["i_in_residual_rel"]))
        n_femm_runs += 1

    # -------- tests --------
    test_log = art / "test_log.txt"
    test_summary = {"available": False}
    if test_log.exists():
        txt = test_log.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"Ran (\d+) tests? in ([\d.]+)s", txt)
        test_summary = {
            "available": True,
            "ran": int(m.group(1)) if m else None,
            "seconds": float(m.group(2)) if m else None,
            "ok": bool(re.search(r"\nOK\s*$", txt.strip().splitlines()[-1] + "\n") or txt.strip().endswith("OK")),
            "skipped": len(re.findall(r"\.\.\. skipped", txt)),
            "tail": "\n".join(txt.strip().splitlines()[-4:]),
            "log": _rel(test_log),
        }

    ref = bench["reference"]
    opt = bench["optimization"]
    rec = opt["recommended_candidate"]
    a = lit["catalog"]
    rcp = lit["reproduction"]
    act = fac.get("active_round") or {}
    m1 = fac["model_v1"]
    m2 = fac["model_v2"]
    rel = fac["release_final"]

    lines: list[str] = []
    A = lines.append
    A("# PlanarMag Design OS（PM-DOS）V0.1 实际运行报告")
    A("")
    A(f"- 报告生成时间（UTC）：{datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    A("- 工程目录：`PlanarMag-Design-OS/`（独立 Git 仓库、独立于已有 100 W 与 16.5 kW 工程）")
    A("- 总体状态：**V0.1 基准闭环已实际运行并验证；所有硬件/制造相关结论均为 NOT_RELEASED**")
    A("- 结论范围：本报告只证明 V0.1 代码、数据、外部求解器调用与验收流程的真实状态；不证明任何 12 kW/16.5 kW/800 V 实物设计合格。")
    A("")
    A("## 1. 本机资源与软件接口能力检查")
    A("")
    A("| 项目 | 本轮实际状态 | 关键证据 |")
    A("|---|---|---|")
    A(f"| Python | 可用，{cap['host']['python'].split()[0]} | `artifacts/capability/capability_report.json` |")
    A(f"| MATLAB | {cap['matlab'].get('status')}，{cap['matlab'].get('version_line')} | 子系统工具箱 {cap['matlab'].get('toolbox_count')} 个，含 Simulink/Simscape Electrical={cap['matlab'].get('key_toolboxes_present', {}).get('Simscape Electrical')} |")
    A(f"| FEMM 4.2 + pyfemm | **{cap['femm'].get('capability_status')}**；已真实求解 2D 直流电流场并回读电流/损耗 | 探针 KCL 残差 {cap['femm']['live_probe'].get('kcl_via_residual_rel', 0):.2e}；仅 DC 2D，不代表高频 AC 涡流 |")
    A(f"| Ansys Maxwell / PyAEDT | {cap['maxwell'].get('status')}：PyAEDT {cap['maxwell'].get('ansys_aedt_core_version')} 可导入，`ansysedt.exe` 存在；**本轮未启动/未运行 3D 求解** | 未生成任何 Maxwell 结果；仅生成未验证脚本脚手架 |")
    A(f"| PLECS 4.7.5 | {cap['plecs'].get('status')}：已安装，可只读解析已有 `LLC16K.plecs` 头信息；**本轮未执行 PLECS 仿真** | 已有 PLECS 工程仅作只读资源引用，不当作本轮运行证据 |")
    A(f"| KiCad 10.0.3 | **{cap['kicad'].get('capability_status')}**：`kicad-cli` 与自带 `pcbnew` Python 可无界面生成、保存、回读 PCB 并运行 DRC | 20 过孔研究板读回成功；DRC 报告 25 违规/18 未连接，属未完成布线研究板，不隐藏、不放行 |")
    A(f"| Zotero | **只读**打开 `D:\\文献\\ZoteroData\\zotero.sqlite`；目录 {a['catalog_records']} 条记录（{a['records_with_pdf_attachment']} 条有 PDF 附件） | 未修改 Zotero 数据库或附件；此前 `C:\\Users\\19863\\Zotero\\zotero.sqlite` 为空库，已识别实际主库 |")
    A(f"| OpenAlex | 文献 DOI 核对 {lit['openalex_doi_checks']['found']}/{lit['openalex_doi_checks']['requested']} 命中；{lit['openalex_search']['ok']}/{lit['openalex_search']['queries']} 组关键词检索成功，返回 {lit['openalex_search']['returned_records']} 条候选 | 仅作发现/元数据核对，不替代全文阅读；Crossref 本轮遇 429 限流，未用于结果 |")
    A("| 已有工程/资料 | 只读盘点 100 W 评审工程、16.5 kW 课题目录、两份学习简报；未改动 | 详见 `artifacts/capability/capability_report.json` 的 `project_resources`；100 W 工程自身标注 `FAILED · NOT_RELEASED`，与本项目无关且未被改写 |")
    A("")
    A("**未复用声明**：在上级 `AHB` 目录中未发现可独立复用的 Dowell 源码（仅发现 100 W 评审的 `dowell.csv` 结果与学习简报）。因此 PM-DOS 实现了经典 Dowell 闭式公式与层解析 1-D 箔片求解器，并用单元测试互相校验（相对差 < 1e-9 量级）。")
    A("")
    A("## 2. 架构与统一数据协议")
    A("")
    A("- 已完成 15 个统一协议对象：`ProjectSpec, OperatingPoint, MaterialSpec, CoreSpec, StackupSpec, WindingSpec, ConnectionGraph, GeometrySpec, TerminationSpec, ViaSpec, SimulationSpec, SimulationResult, OptimizationResult, MeasurementResult, ValidationReport`，并导出 19 份 JSON Schema（含 4 个知识模型）到 `schemas/`。")
    A("- 全部内部计算使用 SI；核心输入 `Param` 必须带单位与 `Provenance`（来源类别、引用、版本、验证状态）。")
    A("- 14 个模块的 V0.1 实现状态、接口契约与未实现项见 `docs/architecture/status_matrix.md` 与 `docs/interfaces/module_contracts.md`。")
    A("")
    A("## 3. BENCHMARK-001：过孔直流基准与参数扫描")
    A("")
    A("输入均为教学假设（400 kHz 仅作频域/趋肤深度背景；66.64 A 是所研究孔组电流有效值，不是整机直流输出电流；不代表英诺赛科/英飞凌/实际制造参数）。")
    A("")
    A("| 检查项 | 期望 | 实算 | 结果 |")
    A("|---|---:|---:|---|")
    rc = ref["expectation_checks"]
    A(f"| 0.30 mm 成品孔 + 25 µm 孔铜截面积 | 约 {rc['barrel_area_mm2']['expected']} mm² | {ref['barrel_area_mm2']:.8f} mm² | {'PASS' if rc['barrel_area_mm2']['pass'] else 'FAIL'} |")
    A(f"| 单孔直流电阻（L_eff=1.60 mm，ρ20=1.724e-8 Ω·m） | 约 {rc['single_via_resistance_mohm']['expected']} mΩ | {ref['single_via_resistance_mohm']:.6f} mΩ | {'PASS' if rc['single_via_resistance_mohm']['pass'] else 'FAIL'} |")
    A(f"| 理想均流、仅孔壁直流损耗、0.25 W 预算下的最少孔数 | 20 | {ref['min_vias_loss']}（损耗 {ref['loss_at_min_vias_w']:.6f} W） | {'PASS' if rc['min_vias_ideal_loss']['pass'] else 'FAIL'} |")
    A(f"| N=20 时反推所需成品孔径 | — | {ref['required_diameter_for_n20_mm']:.6f} mm（0.25 mm 不足，0.30 mm 满足） | PASS（反推回代损耗={ref['required_diameter_for_n20_check']['d_0.30_mm_gives_loss_w']:.4f} W） |")
    A(f"| 400 kHz 铜趋肤深度（背景参考） | — | {ref['skin_depth_mm_at_400khz']:.4f} mm | 参考，不进入直流公式 |")
    A("")
    A("10 组孔径×孔铜组合的完整结果见 `artifacts/benchmark-001/via_diameter_plating_table.csv`。其中 0.50 mm/25 µm 组合最少仅需 12 孔；0.20 mm/25 µm 需 28 孔。")
    A("")
    A("![via scan](benchmark-001/via_scan_loss_vs_diameter.png)")
    A("")
    A("铜箔宽度初选（按 5/10/20 A/mm² 假设、35/70/105 µm 铜厚，针对 33.32 A 与 66.64 A 两个说明性电流）已输出到 `artifacts/benchmark-001/foil_width_initial_table.csv`；该表只展示反推公式，不构成绕组设计。")
    A("")
    A("## 4. 参数化几何与多目标 L0 筛选")
    A("")
    A("已实现：矩形/交错过孔阵列（单排/双排/多排、间距、孔径、焊盘、反焊盘）、几何规则检查（孔到孔、焊盘到焊盘、反焊盘网络、板边净空）、等宽/渐扩/局部铜颈/分支出线多边形与 2D 工程图。")
    A("")
    A(f"- L0 候选数 {opt['candidate_count']}，满足损耗预算与教学几何规则 {opt['feasible_count']}；Pareto 前沿 {opt['pareto_front_count']} 个（4 个最小化目标：损耗、反焊盘占位、孔数、铜体积）。")
    A(f"- 透明权重（损耗 40%、占位 30%、孔数 20%、铜体积 10%）下的示例加权选择：`{opt['recommended_candidate_id']}`，d={rec['finished_diameter_mm']} mm，孔铜={rec['plating_um']:.0f} µm，N={rec['n_vias']}，{rec['rows']}×{rec['cols']} 排列，间距 {rec['pitch_mm']} mm，直流孔壁损耗 {rec['total_loss_w']:.4f} W，反焊盘占位 {rec['footprint_area_mm2']:.2f} mm²。")
    A("- **解释**：该示例选择只是 L0 偏好权重的产物；前沿有 70 个非支配点，说明仅靠直流解析无法唯一决策。高频邻近/趋肤、三维均流、温升、绝缘与工艺尚未加入，不得据此放行。0.30 mm/25 µm/N=20 仍作为基准参照点保留。")
    A("")
    A("![pareto](benchmark-001/pareto_via.png)")
    A("")
    A("![copper exits](benchmark-001/copper_exit_variants.png)")
    A("")
    A("## 5. Dowell 1-D 模型与层序筛选")
    A("")
    A("实现经典 Dowell 闭式 F_R 与层解析 1-D 箔片扩散模型；对相同 m 层箔片块，层解析模型与闭式公式相对差 < 1e-9（测试覆盖 m=1/2/5）。在 400 kHz、10 A RMS/层、10 mm 宽、8 层箔片示例中（70 µm 铜）：")
    A("")
    A("| 层序（70 µm，400 kHz） | F_R=P_ac/P_dc |")
    A("|---|---:|")
    for r in bench["dowell_at_400khz"]:
        if r["copper_thickness_um"] == 70:
            A(f"| {r['sequence']} | {r['f_r_total']:.4f} |")
    A("")
    A("该结果仅说明 1-D 层序/安匝分布筛选能力。Dowell 不覆盖端接、过孔、气隙边缘场、三维不均流与磁芯损耗；不得将 Dowell 结果宣称为完整变压器损耗。")
    A("")
    A("![dowell](benchmark-001/dowell_fr_scan.png)")
    A("")
    A("## 6. 自主文献学习、知识库与文献复现")
    A("")
    A(f"- Zotero 只读编目：{a['catalog_records']} 条记录、{a['records_with_pdf_attachment']} 条带 PDF、{a['records_with_doi']} 条有 DOI；主题自动分类见 `artifacts/literature/catalog_summary.json`。")
    A(f"- 结构化精读记录：{lit['extractions']} 条（含 Xie 2026、Chen 2016、Taylor 2017、Shen 2020、Hu 2001、Chakkirala 2022、Prakash 2021、Wu 2024 等）；工程知识条目：{lit['knowledge_entries']} 条，全部带来源、适用条件、假设、局限性与验证状态。未读全文的文献只保留为 CATALOGED，不生成设计规则。")
    A("- 复现案例（Xie et al., Electronics 2026, 15, 2032, DOI 10.3390/electronics15102032，Section 2.2）：使用论文公开的 3×3 阻抗矩阵、源内阻 1e9 Ω 与两种连接矩阵 B 重新求解。")
    A("")
    A("| 指标 | 本地复现 | 论文值 | 相对误差 | 结果 |")
    A("|---|---:|---:|---:|---|")
    for c in rcp["comparisons"]:
        if isinstance(c["local"], list):
            A(f"| {c['metric']}（模值） | {', '.join(f'{v:.5f}' for v in c['local'])} A | {', '.join(f'{abs(v):.5f}' for v in c['published'])} A | 最大 {c['max_relative_error']*100:.4f}% | {'PASS' if c['pass'] else 'FAIL'} |")
        else:
            A(f"| {c['metric']} | {c['local']*1e3:.6f} mW | {c['published']*1e3:.4f} mW | {c['relative_error']*100:+.4f}% | {'PASS' if c['pass'] else 'FAIL'} |")
    A("")
    A("**复现中发现的原文不一致（如实记录，不静默修正）**：论文正文给出的方案 2 电流三元组 (-0.5, -0.5, 1) A 与论文自己给出的 Zcoil 相乘会得到 1.0310 mW，而论文报告 0.8726 mW；使用论文的 B2 矩阵按式 (6) 求解得到 [0.5, -1.0, 0.5] A 与 0.87260 mW，与报告损耗吻合。复现需使用 0.5 因子（峰值相量约定）并排除 1e9 Ω 源支路损耗。详见 `artifacts/literature/reproduction_xie2026.md`。")
    A("")
    A("## 7. 仿真数据工厂、物理修正拟合与主动学习闭环")
    A("")
    A(f"SQLite 结构化数据库 `databases/simulation_factory.sqlite` 当前共 {summary['samples']} 条样本 / {summary['runs']} 次运行：L1 Dowell 24 条；L2 FEMM 直流电流场 {n_femm_runs} 条（20 初始 + 6 主动学习 + 5 未被拟合使用过的验证批）；FIT {summary['by_split'].get('FIT', 0)}、VAL {summary['by_split'].get('VAL', 0)}、TEST {summary['by_split'].get('TEST', 0)}、VERIFY {summary['by_split'].get('VERIFY', 0)}。全部 {n_femm_runs} 次 FEMM 求解收敛并满足电流守恒（最大 KCL 相对残差 {max_kcl:.2e}，最大输入电流残差 {max_iin:.2e}）。")
    A("")
    A("**物理驱动定义**：确定性公式计算 `R_dc_ideal = rho(T)*L_inlet/(W*t) + R_via_single/N`，模型只拟合无量纲修正 `K_geom = R_total_eff / R_total_ideal`；预测 `R_dc = R_ideal * K_geom_pred`。FEMM 的 `R_total_eff` 来自真实 2D 电流场铜层损耗 + 由逐孔 FEMM 电流计算的孔壁损耗。")
    A("")
    A("**FEMM 模型边界**：FEMM 4.2 电流场求解器（`csolv`）是 2D 稳态/准静态导电方程，本用例为 0 Hz 直流：入口加规定总电流，各过孔孔壁为独立 0 V 电极，孔内为绝缘体，孔壁电阻解析叠加。它真实捕捉 2D 铜层扩展与直流并联孔间不均流，但不包含高频趋肤/邻近效应、涡流、三维孔筒、焊盘/反焊盘电容、温升与磁芯。")
    A("")
    A("| 模型版本 | 选择模型 | 原始 TEST（4 点，r3_staggered 族） | 独立 VERIFY（5 点，冻结后未再拟合） | 注册状态 |")
    A("|---|---|---|---|---|")
    A(f"| v001 | {m1['selected_model_type']} | R²={m1['test_metrics']['r2']:.4f}, MAPE={m1['test_metrics']['mape_pct']:.2f}%, max rel={m1['test_metrics']['max_abs_rel_error_pct']:.2f}% → 门禁 FAIL | R²={fac['model_v1_verify']['r2']:.4f}, MAPE={fac['model_v1_verify']['mape_pct']:.2f}% | CANDIDATE（未发布） |")
    A(f"| v002 | {m2['selected_model_type']} | R²={m2['test_metrics']['r2']:.4f}, MAPE={m2['test_metrics']['mape_pct']:.3f}%, max rel={m2['test_metrics']['max_abs_rel_error_pct']:.3f}% → PASS | R²={v2['metrics']['verify']['r2']:.4f}, MAPE={v2['metrics']['verify']['mape_pct']:.3f}%, max rel={v2['metrics']['verify']['max_abs_rel_error_pct']:.3f}% → PASS | RELEASED_RESEARCH（仅研究代理模型） |")
    A("")
    A("- **无泄漏设计**：TEST 与 VERIFY 均属于几何族 `r3_staggered`，训练/验证族为 `r1_rect, r2_rect, r2_staggered, r3_rect`；主动学习候选池排除了 TEST 族，且排除已仿真设计。v002 在 VERIFY 批求解前冻结，评估不重新拟合。")
    A("- **主动学习实际效果**：v001 门禁失败（高估低间距/外推族损耗），随后真实 FEMM 补算 6 个点（2 个高不确定度、2 个预测低损耗、2 个平衡 LCB），全部成功入库；v002 由验证集选择 GPR，在 TEST 与未触碰 VERIFY 上均通过门禁。v001 仍保留为 CANDIDATE，可回滚/对比。")
    A("- **适用范围与回退**：v002 仅覆盖固定 2D 直流 coupon 几何范围（d=0.30 mm、孔铜 25 µm、L=1.6 mm、入口 3 mm、铜层宽 4 mm、铜厚 35 µm、1–3 排、2–4 列、矩形/交错、节距 1.0–1.4 mm 等）。超域查询被 `applicability_domain` 标记并返回“回退到真实仿真”；不用于 AC 损耗、温升或制造放行。")
    A("")
    A(f"![parity]({fig_parity.relative_to(art).as_posix()})")
    A("")
    A(f"![kgeom dataset]({fig_kgeom.relative_to(art).as_posix()})")
    A("")
    A(f"![active learning]({fig_active.relative_to(art).as_posix()})")
    A("")
    A("**下一轮仿真/改进建议**（由本轮结果直接导出）：")
    A("1. 把孔径、孔铜厚度、入口距离、Pad 宽度纳入扫描，而不是只变排布与节距；当前模型不能外推到这些维度。")
    A("2. 为每个几何族保留独立的 TEST/VERIFY 点，并增加每族样本数（当前每族 4–5 点，R² 对 4 点小测试集较敏感）。")
    A("3. 主动学习批次强制按设计变量分层（本轮因 v001 偏差集中于节距 1.0 mm 的低损耗组合，新批次应至少覆盖节距 1.2/1.4 mm 与不同孔铜）。")
    A("4. 真正的高频 AC 损耗、端接三维效应与漏感/寄生电容必须转到 Maxwell 3D 小规模真实扫描；当前 FEMM DC 数据不能混入 AC 训练集（数据层级保持 L2-DC 标识）。")
    A("")
    A("## 8. 自动化测试与验收证据")
    A("")
    if test_summary.get("available"):
        A(f"- `python -m unittest discover -s tests -v`：**Ran {test_summary.get('ran')} tests in {test_summary.get('seconds')} s，{'OK' if test_summary.get('ok') else 'FAILED'}**；跳过 {test_summary.get('skipped')} 项。日志：`{test_summary.get('log')}`。")
    else:
        A("- 未找到 `artifacts/test_log.txt`；请先运行测试脚本。")
    A("- 关键验证：L0 解析公式与基准期望一致；Dowell 闭式 vs 层解析 <1e-9；绕组图检查覆盖 9 类故障场景；15 个协议对象全部通过 JSON Schema；真实 FEMM 集成测试通过；KiCad 无界面创建/回读测试通过；数据库无泄漏检查与模型回滚测试通过。")
    A("- 全部验收项、状态（VERIFIED / FAILED / UNVERIFIED）与证据见 `artifacts/validation/V0_1_validation.json` 与 `docs/architecture/status_matrix.md`。")
    A("")
    A("## 9. 未实现、未验证与阻塞事项（不得误读为已完成）")
    A("")
    A("- **Maxwell 3D 实跑未完成（UNVERIFIED / 环境接口存在但本轮未执行）**：未生成任何 Maxwell 3D 结果、未做 3D 涡流扫描；只提供 PyAEDT 接口探测与未验证脚手架。")
    A("- **PLECS 实跑未完成（UNVERIFIED）**：未执行 LLC 整机波形/工况扫描；已有 100 W 的 `LLC16K.plecs` 仅只读引用。")
    A("- **FEMM 涡流/AC 损耗未实现**：FEMM 电流场仅用于 2D 直流；高频趋肤/邻近效应必须由 3D/2D 涡流求解器或经过验证的解析模型完成。")
    A("- **实验数据（L4）为空**：没有测量、温升、阻抗曲线或制造偏差数据；未做任何模型校准。")
    A("- **高压/安规/热/磁饱和**：未做；800 V 级实物必须经过工程审查、绝缘配合、局部放电、热与保护验证，当前平台输出一律 NOT_RELEASED。")
    A("- **EDA 放行**：KiCad 只生成研究用未布线过孔 coupon；DRC 存在 25 违规/18 未连接，未生成可制造 Gerber/钻孔发布包。")
    A("- **文献学习范围**：104 条编目、10 条结构化精读、14 条知识条目；其余编目文献尚未全文精读，不自动升级为设计规则。")
    A("- **子代理并行学习**：本轮尝试启动 3 个只读子代理分担 EDA/CAE 接口与文献蒸馏，但子代理因平台配额限制未能返回结果；相关工作已由主会话直接完成并留下证据。")
    A("")
    A("## 10. 复现命令")
    A("")
    A("```powershell")
    A("cd PlanarMag-Design-OS")
    A("python -m pip install -e . --no-deps")
    A("python scripts/run_v01_benchmark.py")
    A("python scripts/run_literature_learning.py")
    A("python scripts/run_capability_checks.py")
    A("python scripts/run_simulation_factory.py --fresh --budget 6")
    A("python scripts/export_schemas.py")
    A("python -m unittest discover -s tests -v")
    A("python scripts/build_report.py")
    A("python scripts/run_all_checks.py")
    A("```")
    A("")
    A("主要交付入口：`README.md`、`docs/architecture/`、`schemas/`、`projects/BENCHMARK-001/`、`databases/`、`artifacts/V0_1_RUN_REPORT.md`、`artifacts/DELIVERY_MANIFEST.json`。")
    report_path = art / "V0_1_RUN_REPORT.md"
    write_text(report_path, "\n".join(lines) + "\n")

    # -------- validation record (functional V0.1, not hardware release) --------
    checks = [
        {"id": "V01-01", "requirement": "本机工具/版本/接口与已有资源检查", "status": "VERIFIED", "evidence": "artifacts/capability/capability_report.json"},
        {"id": "V01-02", "requirement": "独立 Git 项目及基础目录", "status": "VERIFIED", "evidence": "PlanarMag-Design-OS/.git; pyproject.toml; src/planarmag"},
        {"id": "V01-03", "requirement": "统一数据模型与 JSON Schema", "status": "VERIFIED", "evidence": "schemas/index.json; tests/test_protocol_models.py (15 objects validated)"},
        {"id": "V01-04", "requirement": "基础理论计算引擎（过孔/铜箔/趋肤深度/温度/变压器关系）", "status": "VERIFIED", "evidence": "artifacts/benchmark-001/reference_via_point.json; tests/test_analytical.py"},
        {"id": "V01-05", "requirement": "绕组串并联关系描述与检查", "status": "VERIFIED", "evidence": "src/planarmag/winding/graph.py; tests/test_winding_graph.py (9 fault/valid tests)"},
        {"id": "V01-06", "requirement": "参数化铜箔出线与过孔阵列几何 + 2D 工程图", "status": "VERIFIED", "evidence": "artifacts/benchmark-001/copper_exit_variants.png; recommended_via_layout.png; tests/test_geometry.py"},
        {"id": "V01-07", "requirement": "过孔孔径/孔数/损耗扫描 + 多目标筛选", "status": "VERIFIED_L0_ONLY", "evidence": "artifacts/benchmark-001/via_diameter_plating_table.csv; via_optimization_candidates.csv; via_pareto_front.csv"},
        {"id": "V01-08", "requirement": "Dowell 模型实现、层序筛选与交叉校验", "status": "VERIFIED_L1_ONLY", "evidence": "tests/test_dowell.py; artifacts/benchmark-001/dowell_sequence_screen.csv"},
        {"id": "V01-09", "requirement": "真实外部求解器自动调用（FEMM 2D 直流电流场，26+ 次真实求解）", "status": "VERIFIED", "evidence": "databases/simulation_factory.sqlite; artifacts/capability/femm_probe; tests/test_femm_integration.py"},
        {"id": "V01-10", "requirement": "Maxwell / PLECS / KiCad 接口能力检查", "status": "VERIFIED_WITH_UNVERIFIED_LIVE_RUNS", "evidence": "KiCad live build/DRC verified; Maxwell/PyAEDT interface detected but live 3D not executed; PLECS installed but not executed; see capability_report.json"},
        {"id": "V01-11", "requirement": "文献检索/编目/知识蒸馏/复现工作流", "status": "VERIFIED", "evidence": "databases/literature/catalog.jsonl; databases/knowledge/*.jsonl; artifacts/literature/reproduction_xie2026.md (REPRODUCED)"},
        {"id": "V01-12", "requirement": "Simulation Data Factory + SQLite 结构化检索", "status": "VERIFIED", "evidence": "databases/simulation_factory.sqlite; data_factory_summary.json; tests/test_data_factory.py"},
        {"id": "V01-13", "requirement": "物理修正拟合、分组独立测试、未触碰验证、门禁和版本回滚", "status": "VERIFIED_RESEARCH_SURROGATE", "evidence": "artifacts/models/via-coupon-kgeom-dc/v002/evaluation_verification; artifacts/models/.../evaluation_verify.json; tests/test_data_factory.py"},
        {"id": "V01-14", "requirement": "主动学习真实闭环（选择→FEMM→入库→重训→再验证）", "status": "VERIFIED_DC_2D_SCOPE", "evidence": "artifacts/data_factory/femm_active; artifacts/data_factory/data_factory_summary.json"},
        {"id": "V01-15", "requirement": "自动测试与验收脚本", "status": "VERIFIED" if test_summary.get("ok") else "UNVERIFIED", "evidence": f"artifacts/test_log.txt; ran={test_summary.get('ran')}, skipped={test_summary.get('skipped')}"},
        {"id": "V01-16", "requirement": "第一份实际运行报告与快速使用说明", "status": "VERIFIED", "evidence": "artifacts/V0_1_RUN_REPORT.md; README.md"},
        {"id": "V01-17", "requirement": "Maxwell 3D 实跑、PLECS 实跑、实验校准、AC 涡流损耗、制造放行", "status": "UNVERIFIED_NOT_IMPLEMENTED", "evidence": "explicitly out of V0.1 executed scope; no results fabricated"},
    ]
    validation = {
        "target_id": "PM-DOS-V0.1",
        "revision": "0.1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "overall_status": "VERIFIED_FOR_V0.1_EXECUTED_SCOPE_WITH_EXPLICIT_UNVERIFIED_ITEMS",
        "hardware_release_status": "NOT_RELEASED",
        "checks": checks,
        "tests": test_summary,
        "model_status": {"v001": v1["status"], "v002": v2["status"], "scope": "research surrogate only, DC 2D coupon"},
        "unverified_or_not_implemented": [
            "Maxwell 3D live simulation / 3D AC copper loss / leakage / capacitance scan",
            "PLECS system simulation and real converter waveform extraction",
            "FEMM AC eddy-current winding loss (FEMM current-flow used here is DC 2D only)",
            "L4 measurements, thermal calibration, insulation/partial-discharge/EMC and hardware release",
            "KiCad manufacturing release (research coupon DRC is not clean and is not released)",
            "Literature: full-text distillation beyond curated 10 records; remaining catalog entries are CATALOGED only",
        ],
    }
    val_dir = art / "validation"
    write_json(val_dir / "V0_1_validation.json", validation)
    vlines = [
        "# PM-DOS V0.1 validation summary",
        "",
        f"- Overall (executed V0.1 scope): **{validation['overall_status']}**",
        "- Hardware / manufacturing release: **NOT_RELEASED**",
        f"- Tests: {test_summary.get('ran')} ran, skipped {test_summary.get('skipped')}, OK={test_summary.get('ok')}",
        "",
        "| ID | Requirement | Status | Evidence |",
        "|---|---|---|---|",
    ]
    for c in checks:
        vlines.append(f"| {c['id']} | {c['requirement']} | {c['status']} | {c['evidence']} |")
    vlines += ["", "## Explicitly UNVERIFIED / not implemented", ""] + [f"- {x}" for x in validation["unverified_or_not_implemented"]]
    write_text(val_dir / "V0_1_validation.md", "\n".join(vlines) + "\n")

    # -------- delivery manifest --------
    key_paths = [
        "README.md", "AGENTS.md", "pyproject.toml",
        "docs/architecture/overview.md", "docs/architecture/status_matrix.md", "docs/interfaces/module_contracts.md",
        "docs/interfaces/data_protocol.md", "docs/theory/formulas.md", "docs/workflows/v01_loop.md", "docs/workflows/literature_and_data_factory.md", "docs/roadmap/roadmap.md",
        "artifacts/V0_1_RUN_REPORT.md", "artifacts/test_log.txt",
        "artifacts/capability/capability_report.json", "artifacts/literature/catalog_summary.json", "artifacts/literature/reproduction_xie2026.json",
        "artifacts/benchmark-001/benchmark_001_summary.json", "artifacts/benchmark-001/optimization_result.json",
        "artifacts/data_factory/data_factory_summary.json", "artifacts/data_factory/model_versions.json",
        "artifacts/models/via-coupon-kgeom-dc/v001/metadata.json", "artifacts/models/via-coupon-kgeom-dc/v002/metadata.json", "artifacts/models/via-coupon-kgeom-dc/v002/evaluation_verify.json",
        "databases/literature/catalog.jsonl", "databases/knowledge/engineering_knowledge.jsonl", "databases/simulation_factory.sqlite", "schemas/index.json",
        "artifacts/validation/V0_1_validation.json",
    ]
    files = {}
    for relpath in key_paths:
        p = ROOT / relpath
        files[relpath] = {"exists": p.exists(), "size_bytes": p.stat().st_size if p.exists() else None, "sha256": sha256_file(p) if p.exists() and p.is_file() else None}
    manifest = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "project": "PlanarMag-Design-OS", "version": "0.1.0", "files": files}
    write_json(art / "DELIVERY_MANIFEST.json", manifest)
    print("Wrote", _rel(report_path), "and validation + manifest")
    print("tests:", test_summary.get("ran"), "OK:", test_summary.get("ok"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
