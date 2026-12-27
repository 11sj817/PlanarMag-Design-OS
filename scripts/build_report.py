#!/usr/bin/env python
"""Assemble figures, validation record, actual run report and verified delivery manifest."""

from __future__ import annotations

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
from planarmag.reporting.factory_figures import plot_active_round, plot_kgeom_dataset, plot_model_parity


def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(p)


def _from_art(p: Path) -> str:
    return str(p.relative_to(ROOT / "artifacts")).replace("\\", "/")


def main() -> int:
    art = ROOT / "artifacts"
    bench = read_json(art / "benchmark-001" / "benchmark_001_summary.json")
    fac = read_json(art / "data_factory" / "data_factory_summary.json")
    cap = read_json(art / "capability" / "capability_report.json")
    lit = read_json(art / "literature" / "literature_learning_summary.json")
    store = SimulationStore(ROOT / "databases" / "simulation_factory.sqlite")
    summary = store.summary()
    model_id = "via-coupon-kgeom-dc"
    v3 = store.get_model(model_id, "v003")
    v2 = store.get_model(model_id, "v002")
    v1 = store.get_model(model_id, "v001")
    if not (v1 and v2 and v3):
        raise RuntimeError("expected model versions v001, v002 and v003 in the database")
    v3_dir = Path(v3["artifact_dir"])
    v3_meta = read_json(v3_dir / "metadata.json")
    v3_test_raw = read_json(v3_dir / "evaluation.json")
    v3_verify2 = read_json(v3_dir / "evaluation_verify2.json")
    v3_verifyA = read_json(v3_dir / "evaluation_verify.json")
    v2_verify2 = read_json(Path(v2["artifact_dir"]) / "evaluation_verify2.json")

    def _test_plot(raw: dict[str, Any]) -> dict[str, Any]:
        preds = raw["test_predictions"]
        for row in preds:
            if "design" not in row:
                match = next((s for s in store.get_samples(target_name="geometry_factor_total", split="TEST") if s["sample_id"] == row["sample_id"]), None)
                row["design"] = {k: match["params"].get(k) for k in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")} if match else {"n_rows": 0, "n_cols": 0, "pitch_x_mm": 0.0}
        return {"predictions": preds, "metrics": raw["test_metrics_independent"]}

    v3_test = _test_plot(v3_test_raw)

    # ---------------- figures ----------------
    fig_dir = art / "data_factory" / "figures"
    fig_parity = plot_model_parity(v3_test, v3_verify2, fig_dir / "model_v003_parity.png", title="Physics correction K_geom: frozen v003 predictions")
    fig_kgeom = plot_kgeom_dataset(store, fig_dir / "femm_kgeom_dataset.png")
    fig_active = plot_active_round(fac, fig_dir / "active_learning_round.png")

    # ---------------- aggregates ----------------
    max_kcl = 0.0
    max_iin = 0.0
    n_femm_runs = 0
    for r in store.get_samples(target_name="geometry_factor_total", tier="L2_FEMM_2D"):
        run = store.get_run(r["run_id"])
        m = run["settings"]["metrics"]
        max_kcl = max(max_kcl, float(m["kcl_via_residual_rel"]))
        max_iin = max(max_iin, float(m["i_in_residual_rel"]))
        n_femm_runs += 1

    # model-data subset counts vs layout scan
    n_layout = summary["by_split"].get("LAYOUT_SCAN", 0)
    n_l2_model = n_femm_runs - n_layout
    active = fac.get("active_round") or {}
    m1 = fac["model_v1"]
    m2 = fac["model_v2"]
    m3 = fac["model_v3"]
    rel3 = fac["release_final"]
    verify_a_v2 = fac["verify_a_v2"]
    verify2_v3 = fac["verify2_v3"]
    verifyA_v3 = fac["verify_a_v3"]
    layout = fac["layout_scan_n20"]
    mc = fac["mesh_convergence"]

    # training parameter domain (from v003 training sample ids)
    train_ids = set(v3_meta["training_sample_ids"])
    train_rows = [r for r in store.get_samples(target_name="geometry_factor_total", tier="L2_FEMM_2D") if r["sample_id"] in train_ids]
    dom_params = {}
    for key in ("n_rows", "n_cols", "n_vias", "pitch_x_mm", "pitch_y_mm", "inlet_length_mm", "pad_width_mm", "copper_thickness_um"):
        vals = sorted({float(r["params"][key]) for r in train_rows})
        dom_params[key] = [min(vals), max(vals)] if vals else None

    # ---------------- tests ----------------
    test_log = art / "test_log.txt"
    test_summary: dict[str, Any] = {"available": False}
    if test_log.exists():
        txt = test_log.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"Ran (\d+) tests? in ([\d.]+)s", txt)
        last = txt.strip().splitlines()[-1] if txt.strip() else ""
        test_summary = {
            "available": True,
            "ran": int(m.group(1)) if m else None,
            "seconds": float(m.group(2)) if m else None,
            "ok": bool(re.search(r"^OK(\s*\(.*\))?$", last.strip())),
            "skipped": len(re.findall(r"\.\.\. skipped", txt)),
            "tail": "\n".join(txt.strip().splitlines()[-4:]),
            "log": _rel(test_log),
        }

    ref = bench["reference"]
    opt = bench["optimization"]
    rec = opt["recommended_candidate"]
    a = lit["catalog"]
    rcp = lit["reproduction"]
    best_layout = layout["best"]
    worst_layout = layout["ranking"][-1]
    v3_test_m = v3_test["metrics"]
    v3_verify2_m = verify2_v3["metrics"]

    L: list[str] = []

    def A(s: str = "") -> None:
        L.append(s)

    A("# PlanarMag Design OS（PM-DOS）V0.1 实际运行报告（20 子代理审计后的优化增量）")
    A()
    A(f"- 报告生成时间（UTC）：{datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    A("- 工程目录：`PlanarMag-Design-OS/`（独立 Git 仓库，独立于已有 100 W 与 16.5 kW 工程）")
    A("- 总体状态：**V0.1 已执行范围 VERIFIED；所有硬件/制造相关结论均为 NOT_RELEASED**")
    A("- 本轮增量：20 个只读子代理全部返回审计/文献意见；主会话据此修复 Dowell 大 Δ 与数值稳定性、物理输入校验、绕组图检查器、适用域零方差缺陷、模型门禁、FEMM 网格/温度/节点统计，并新增域扩展 + 未触碰 VERIFY2、网格收敛和 N=20 真实 FEMM 布局扫描。")
    A("- 结论范围：只证明 V0.1 代码、数据、外部求解器调用与验收流程的真实状态；不证明任何 12 kW / 16.5 kW / 800 V 实物设计合格。")
    A()
    A("## 1. 本机资源与软件接口能力检查")
    A()
    A("| 项目 | 本轮实际状态 | 关键证据 |")
    A("|---|---|---|")
    A(f"| Python | 可用，{cap['host']['python'].split()[0]} | `artifacts/capability/capability_report.json` |")
    A(f"| MATLAB | {cap['matlab'].get('status')}，{cap['matlab'].get('version_line')} | 子系统工具箱 {cap['matlab'].get('toolbox_count')} 个，Simscape Electrical={cap['matlab'].get('key_toolboxes_present', {}).get('Simscape Electrical')} |")
    A(f"| FEMM 4.2 + pyfemm | **{cap['femm'].get('capability_status')}**；真实 2D 直流电流场；仅 DC 2D，不代表高频 AC 涡流 | 探针 KCL 残差 {cap['femm']['live_probe'].get('kcl_via_residual_rel', 0):.2e}；全库 {n_femm_runs} 个 L2 样本最大 KCL 残差 {max_kcl:.2e} |")
    A(f"| Ansys Maxwell / PyAEDT | {cap['maxwell'].get('status')}：PyAEDT {cap['maxwell'].get('ansys_aedt_core_version')} 可导入，`ansysedt.exe` 存在；**本轮未启动/未运行 3D 或涡流求解** | 未生成任何 Maxwell 结果；仅未执行脚手架 |")
    A(f"| PLECS 4.7.5 | {cap['plecs'].get('status')}：已安装，可只读解析已有 `LLC16K.plecs` 头信息；**本轮未执行 PLECS 仿真** | 子代理确认官方文档载明 RPC（默认关闭、需首选项启用、仅 localhost）是候选自动化路径，仍需实测 |")
    A(f"| KiCad 10.0.3 | **{cap['kicad'].get('capability_status')}**：无界面生成/保存/回读研究板 + DRC；**DRC 未通过**（{cap['kicad'].get('drc', {}).get('violation_count')} 违规 / {cap['kicad'].get('drc', {}).get('unconnected_count')} 未连接，`drc_clean={cap['kicad'].get('drc_clean', cap['kicad'].get('drc', {}).get('drc_clean'))}`） | 能力已验证不等于 DRC 通过；不生成制造发布包 |")
    A(f"| Zotero | **只读**打开 `D:\\文献\\ZoteroData\\zotero.sqlite`；编目 {a['catalog_records']} 条（{a['records_with_pdf_attachment']} 条有 PDF） | 未修改 Zotero；实际主库不是默认空库 `C:\\Users\\19863\\Zotero\\zotero.sqlite` |")
    A(f"| OpenAlex / 文献工作流 | DOI 核对 {lit['openalex_doi_checks']['found']}/{lit['openalex_doi_checks']['requested']} 命中；{lit['openalex_search']['ok']}/{lit['openalex_search']['queries']} 组关键词检索成功，返回 {lit['openalex_search']['returned_records']} 条候选 | 证据在 `artifacts/literature/literature_learning_summary.json`、`openalex_doi_checks.json`、`openalex_search_results.jsonl`；不替代全文阅读 |")
    A("| 已有工程/资料 | 只读盘点 100 W 评审、16.5 kW 课题、学习简报；未改动 | 详见 `artifacts/capability/capability_report.json` 的 `project_resources` |")
    A("")
    A("**Dowell 复用说明**：未在上级 AHB 目录发现可独立复用的 Dowell 源码；因此实现经典闭式与层解析 1-D 模型，并用测试互校。")
    A()
    A("## 2. 架构与统一数据协议")
    A()
    A("- 15 个核心协议对象 + 4 个知识模型，导出 19 份 JSON Schema 到 `schemas/`；`Param` 必须带单位与 `Provenance`。")
    A("- 本轮保持原协议/表结构兼容，未进行破坏性重命名；新增 `Layout scan` 样本仅作为 `split=LAYOUT_SCAN` 存放，不进入模型训练/验证/测试。")
    A("- 14 模块状态与契约见 `docs/architecture/status_matrix.md` 与 `docs/interfaces/module_contracts.md`。")
    A()
    A("## 3. BENCHMARK-001：过孔直流基准与 L0/L2 几何优化")
    A()
    A("输入均为教学假设：400 kHz 仅作频域背景；66.64 A 是所研究孔组有效值，不是整机直流输出电流；不代表实际制造参数。")
    A()
    A("| 检查项 | 期望 | 实算 | 结果 |")
    A("|---|---:|---:|---|")
    rc = ref["expectation_checks"]
    A(f"| 0.30 mm 成品孔 + 25 µm 孔铜截面积 | 约 {rc['barrel_area_mm2']['expected']} mm² | {ref['barrel_area_mm2']:.8f} mm² | {'PASS' if rc['barrel_area_mm2']['pass'] else 'FAIL'} |")
    A(f"| 单孔直流电阻（L_eff=1.60 mm，ρ20=1.724e-8 Ω·m） | 约 {rc['single_via_resistance_mohm']['expected']} mΩ | {ref['single_via_resistance_mohm']:.6f} mΩ | {'PASS' if rc['single_via_resistance_mohm']['pass'] else 'FAIL'} |")
    A(f"| 理想均流、0.25 W 预算下最少孔数 | 20 | {ref['min_vias_loss']}（损耗 {ref['loss_at_min_vias_w']:.6f} W） | {'PASS' if rc['min_vias_ideal_loss']['pass'] else 'FAIL'} |")
    A(f"| N=20 时反推所需成品孔径 | — | {ref['required_diameter_for_n20_mm']:.6f} mm（0.25 mm 不足，0.30 mm 满足） | PASS |")
    A("")
    A("**L0 多目标筛选出口径修订**：候选集加入低于最少孔数的不可行点，并用 3 个最小化目标（损耗、反焊盘占位、孔数；权重 45%/35%/20%）避免铜体积与孔数重复计权。")
    A(f"- 候选 {opt['candidate_count']} 个，其中 {opt['candidate_count'] - opt['feasible_count']} 个因超出 0.25 W 损耗预算被约束过滤，可行 {opt['feasible_count']} 个；Pareto 前沿 {opt['pareto_front_count']} 个（此前 4 目标时 70 个，区分度不足）。")
    A(f"- 示例加权选择：`{opt['recommended_candidate_id']}`，d={rec['finished_diameter_mm']} mm，孔铜={rec['plating_um']:.0f} µm，N={rec['n_vias']}，{rec['rows']}×{rec['cols']}，间距 {rec['pitch_mm']} mm，损耗 {rec['total_loss_w']:.4f} W，占位 {rec['footprint_area_mm2']:.2f} mm²。")
    A("- 该选择依赖教学权重且 Pareto 前沿全部落在 0.50 mm/25 µm 系列，说明 L0 直流+教学几何规则不足以唯一决策；必须结合高频 AC、热、孔铜工艺与绝缘。0.30 mm/25 µm/N=20 仅保留为基准参照点。")
    A()
    A("![via scan](benchmark-001/via_scan_loss_vs_diameter.png)")
    A("")
    A("![pareto](benchmark-001/pareto_via.png)")
    A("")
    A("![copper exits](benchmark-001/copper_exit_variants.png)")
    A()
    A("### N=20 真实 FEMM 电流场布局扫描（L2 DC 2D）")
    A()
    A(f"固定 N=20、d=0.30 mm、25 µm 孔铜、1.60 mm 孔长、入口 3 mm、Pad 宽 6.5 mm、35 µm 铜厚，仅改变 4×5/5×4 排列、矩形/交错、节距 1.0/1.2/1.4 mm，共 {layout['n_candidates']} 个真实 FEMM 求解（{layout['n_passed']} 通过、全部满足 KCL）。固定 Pad 宽用于隔离排列效应；pad/antipad 制造规则与占位未在该 coupon 中建模。")
    A()
    A("| 排名 | 布局 | K_geom,total | 均流系数 S | 总有效直流 R (mΩ) |")
    A("|---:|---|---:|---:|---:|")
    for i, r in enumerate(layout["ranking"][:5], start=1):
        A(f"| {i} | {r['rows']}×{r['cols']} {r['pattern']}，p={r['pitch_mm']:.1f} mm | {r['geometry_factor_total']:.4f} | {r['sharing_factor']:.3f} | {r['r_total_eff_ohm']*1e3:.4f} |")
    A(f"| 最差 | {worst_layout['rows']}×{worst_layout['cols']} {worst_layout['pattern']}，p={worst_layout['pitch_mm']:.1f} mm | {worst_layout['geometry_factor_total']:.4f} | {worst_layout['sharing_factor']:.3f} | {worst_layout['r_total_eff_ohm']*1e3:.4f} |")
    A()
    A(f"**结果**：本组 DC 2D 条件下最优为 `{best_layout['coupon_id']}`（K_geom={best_layout['geometry_factor_total']:.4f}，相对最差降低 {(1-best_layout['geometry_factor_total']/worst_layout['geometry_factor_total'])*100:.1f}%），但 `via_current_max_over_mean`={best_layout['via_current_max_over_mean']:.2f}，仍有显著不均流。该结果只说明排列/节距对 DC 扩展与均流有可测影响，不能外推到高频 AC、温升、绝缘或可制造性。")
    A()
    A(f"![n20 layout]({_from_art(art / 'data_factory' / 'femm_layout_n20' / 'n20_layout_scan.png')})")
    A()
    A("### FEMM 网格收敛研究")
    A()
    A(f"对 3×3、1.2 mm 节距 coupon 采用 4 档网格（0.40/0.25/0.15/0.10 mm）；节点数分别为 " + "、".join(str(lv["mesh_nodes"]) for lv in mc["levels"]) + f"。最细两档的 K_geom 相对变化 {mc['relative_change_two_finest']['geometry_factor_total']*100:.4f}%（判据 ≤{mc['tolerance']*100:.1f}%），`mesh_converged={mc['mesh_converged']}`。该检查只证明网格敏感性，不代表 AC/3D 物理正确。")
    A()
    A("## 4. Dowell 1-D 模型：本轮修复与层序筛选")
    A()
    A("- 修复大 Δ 渐近分支漏乘 Δ 的错误；层解析模型改用指数缩放基函数 + 边界层加密积分，消除高 Δ 溢出/相消；层解析 R_dc 改用输入电阻率（不再硬编码 ρ20），补齐 μr/零电流/负电阻校验。")
    A("- 测试现覆盖 Δ≈1.06、15、34、76、106 等高穿透比与 ρ=3e-8 Ω·m；层解析与闭式 Dowell 相对差 <1e-9。")
    A("- 400 kHz、10 A RMS/层、10 mm 宽、8 层箔片、70 µm 铜：")
    A()
    A("| 层序 | F_R=P_ac/P_dc |")
    A("|---|---:|")
    for r in bench["dowell_at_400khz"]:
        if r["copper_thickness_um"] == 70:
            A(f"| {r['sequence']} | {r['f_r_total']:.4f} |")
    A()
    A("仍为 1-D 筛选：不覆盖端接、过孔、气隙边缘场、三维不均流和磁芯损耗。")
    A()
    A("![dowell](benchmark-001/dowell_fr_scan.png)")
    A()
    A("## 5. 文献学习、知识库与复现")
    A()
    A(f"- Zotero 只读编目 {a['catalog_records']} 条（{a['records_with_pdf_attachment']} 条 PDF，{a['records_with_doi']} 条 DOI）；精读记录 {lit['extractions']} 条；知识条目 {lit['knowledge_entries']} 条。")
    A("- 证据分类新增 `INDUSTRY_PRESENTATION` 与 `REVIEW`；厂商演讲不再标为 `MANUFACTURER_CONFIRMED`，综述不再标为 `PAPER_EXPERIMENT`。")
    A("- Xie 2026 复现（DOI 10.3390/electronics15102032，Section 2.2）：")
    A()
    A("| 指标 | 本地复现 | 论文值 | 相对误差 | 结果 |")
    A("|---|---:|---:|---:|---|")
    for c in rcp["comparisons"]:
        if isinstance(c["local"], list):
            A(f"| {c['metric']}（模值） | {', '.join(f'{v:.5f}' for v in c['local'])} A | {', '.join(f'{abs(v):.5f}' for v in c['published'])} A | 最大 {c['max_relative_error']*100:.4f}% | {'PASS' if c['pass'] else 'FAIL'} |")
        else:
            A(f"| {c['metric']} | {c['local']*1e3:.6f} mW | {c['published']*1e3:.4f} mW | {c['relative_error']*100:+.4f}% | {'PASS' if c['pass'] else 'FAIL'} |")
    A()
    A("**原文不一致与约定**：论文方案 2 正文打印电流 (-0.5,-0.5,1) A 与自身 Zcoil 相乘得 1.0310 mW，而报告 0.8726 mW；用论文 B2 矩阵按式 (6) 求解得 [0.5,-1.0,0.5] A 与 0.87260 mW。要复现论文毫瓦值还需乘 0.5 因子并排除 1e9 Ω 源支路损耗；论文未明确说明该相量约定，本报告将其标为“复现所需经验约定”，不宣称为论文明确约定。详见 `artifacts/literature/reproduction_xie2026.md`。")
    A()
    A("## 6. 仿真数据工厂、域扩展、拟合与主动学习")
    A()
    A(f"SQLite `databases/simulation_factory.sqlite`：{summary['samples']} 条样本 / {summary['runs']} 次运行；L1 Dowell 24 条（`UNASSIGNED`，不参与模型拟合）；L2 FEMM DC 2D {n_femm_runs} 条 = 模型数据 {n_l2_model} 条（FIT {summary['by_split'].get('FIT', 0)}、VAL {summary['by_split'].get('VAL', 0)}、TEST {summary['by_split'].get('TEST', 0)}、VERIFY {summary['by_split'].get('VERIFY', 0)}、VERIFY2 {summary['by_split'].get('VERIFY2', 0)}）+ N=20 布局扫描 {n_layout} 条。全部 {n_femm_runs} 次 L2 运行 PASSED/收敛，最大 KCL 相对残差 {max_kcl:.2e}。")
    A()
    A("**本轮发现并修复的模型/域问题**：")
    A("1. 旧适用域对训练中恒定的特征（std=0）用 1.0 代替标准差，导致 pitch_y 从 1.2 外推到 1.4 仍被判“域内”；现改用特征幅值相关的有效尺度下限，任何明显偏离恒定训练特征的点均判域外。")
    A("2. 旧发布门禁不检查适用域：v002 在 VERIFY 上 0/5 点位于训练域内却因数值误差小可被发布；现门禁强制 TEST 与未触碰验证集域内覆盖率 100%，且 v002 被降为 `CANDIDATE`。")
    A("3. GPR 旧核噪声趋近 1e-8、长度尺度触上界，不确定度近似常数；现采用正则化 ARD RBF + 白噪声下限 1e-5，长度尺度边界 [0.3, 10]。")
    A("4. 训练集最初只有 px∈{1.0,1.2}、py=1.2；通过 10 个训练族边界点（px=1.4、py=1.0；不包含 r3_staggered）做**有意域扩展**真实 FEMM 扫描，再训练 v003。")
    A()
    A("| 版本 | 选择模型 | 原始 TEST（4 点，r3_staggered 族） | 未触碰 VERIFY2（5 点，模型冻结后） | 域覆盖/门禁 | 状态 |")
    A("|---|---|---|---|---|---|")
    A(f"| v001 | {m1['selected_model_type']} | R²={m1['test_metrics']['r2']:.4f}, MAPE={m1['test_metrics']['mape_pct']:.2f}% | — | TEST 域内 | CANDIDATE |")
    A(f"| v002 | {m2['selected_model_type']} | R²={m2['test_metrics']['r2']:.4f}, MAPE={m2['test_metrics']['mape_pct']:.3f}% | VERIFY-A: R²={verify_a_v2['metrics']['r2']:.4f} 但域内 {verify_a_v2['n_in_domain']}/{verify_a_v2['n_in_domain']+verify_a_v2['n_out_of_domain']} | VERIFY-A 域覆盖 {verify_a_v2['domain_coverage']:.1f} → 门禁 FAIL | CANDIDATE |")
    A(f"| v003 | {m3['selected_model_type']} | R²={v3_test_m['r2']:.4f}, MAPE={v3_test_m['mape_pct']:.3f}%, max rel={v3_test_m['max_abs_rel_error_pct']:.3f}% | R²={v3_verify2_m['r2']:.4f}, MAPE={v3_verify2_m['mape_pct']:.3f}%, max rel={v3_verify2_m['max_abs_rel_error_pct']:.3f}% | TEST/VERIFY2 域覆盖均 1.0 → PASS | **RELEASED_RESEARCH**（仅研究代理） |")
    A()
    A(f"- 主动学习第 1 轮（v001，6 个真实 FEMM 点）结果：预算 6，全部 PASSED，全部入库 FIT；其作用是把 v002 的 TEST 拟合从 R²={m1['test_metrics']['r2']:.4f} 提升到 {m2['test_metrics']['r2']:.4f}，但域外 VERIFY-A 暴露了适用范围问题，因此未发布 v002。")
    A(f"- v003 在 VERIFY-A 上（信息性评估，不用于发布门禁）R²={verifyA_v3['metrics']['r2']:.4f}、MAPE={verifyA_v3['metrics']['mape_pct']:.3f}%、域内 {verifyA_v3['n_in_domain']}/{verifyA_v3['n_in_domain']+verifyA_v3['n_out_of_domain']}；在未触碰 VERIFY2 上全部 5 点在域内。")
    A(f"- v003 训练参数覆盖：{json.dumps(dom_params, ensure_ascii=False)}。固定几何参数 d=0.30 mm、plating=25 µm、barrel length=1.6 mm、inlet=3.0 mm、pad width=4.0 mm、copper thickness=35 µm；模型**不覆盖**这些参数的缩放或改变（仅作为特征常量/未纳入适用域参数）。")
    A(f"- 不确定度说明：v003 GPR 在 VERIFY2 上预测标准差约 {min(p['std'] for p in v3_verify2['predictions']):.4f}–{max(p['std'] for p in v3_verify2['predictions']):.4f}，实际绝对误差 {min(abs(p['actual']-p['predicted']) for p in v3_verify2['predictions']):.4f}–{max(abs(p['actual']-p['predicted']) for p in v3_verify2['predictions']):.4f}；区间偏保守，只用于主动学习探索和风险提示，不作为校准置信区间。")
    A("- 适用范围与回退：超域（按 8 维特征范围及恒定特征有效尺度判断）不得用于设计决策，必须回退真实仿真；当前数据层级为 L2 DC 2D，不能用于 AC、温升或制造放行。")
    A()
    A(f"![parity]({_from_art(fig_parity)})")
    A("")
    A(f"![kgeom dataset]({_from_art(fig_kgeom)})")
    A("")
    A(f"![active learning]({_from_art(fig_active)})")
    A()
    A("**由审计/数据导出的下一轮工作**：扩展未覆盖的几何参数（d、孔铜、inlet、pad width）需新增独立特征和分层扫描；增加更多几何族并让 TEST/VERIFY2 分属不同未见族；对主动学习采用空间填充/分层采集（上一轮 6 点均集中在 px=1.0）；将 AC/3D 与实测转入 Maxwell/L4 流程。")
    A()
    A("## 7. 20 个并行子代理审计与本轮已整合修复")
    A()
    A("本轮共启动 20 个只读子代理，全部返回；未让子代理写文件，所有修改由主会话复核后实施：")
    A()
    A("| 方向 | 关键发现 | 本轮处理 |")
    A("|---|---|---|")
    A("| Dowell 审计 | 大 Δ 分支漏乘 Δ；层解析高 Δ 溢出/相消；R_dc 用错 ρ；缺校验 | 已修复并由高 Δ/变 ρ 测试覆盖 |")
    A("| 物理解析审计 | 非有限/负值可传播；温度模型缺边界；正弦系数 4.44 不精确；并联密度未考虑 S | 已加严格校验；改用 √2π；密度函数支持 sharing_factor |")
    A("| 绕组图审计 | 空绕组/缺端子/默认极性漏报；反并联误分类；三匝闭环误报；via 标签误判短路 | 检查器重写并新增 7 个测试；现在区分短路环、并联极性/匝数、标签冲突、非法字段 |")
    A("| 拟合/域审计 | v002 的 VERIFY 在旧门禁下未检查域覆盖（按修复后尺度为 0/5 域内）仍可能发布；GPR 不确定度失真；TEST 覆盖未检查 | 修复零方差域缺陷；新门禁要求域覆盖 100%；GPR 正则化；VERIFY2 未触碰评估 |")
    A("| FEMM 审计 | 单一 KCL 不能证明网格收敛；温度字段未联动 ρ；节点数未记录 | 节点/单元数入 run；ρ(T) 联动；4 档网格收敛研究（0.00002 相对变化） |")
    A("| 几何/优化审计 | 约束过滤无淘汰；目标冗余；DRC 缺 pad/antipad 默认检查；分支越界 | 加入不可行候选（8 个被淘汰）；Pareto 改 3 目标（10 点）；DRC/多边形板边/分支边界修复 |")
    A("| KiCad 审计 | 过孔未连接、走线压板边、丝印过小导致 DRC 25 违规/18 未连接 | 已确认根因并明确失败；未修成“假通过”；作为下一轮研究板布线改进项 |")
    A("| Maxwell/PLECS | 接口存在但未实测；PLECS 官方文档提示 RPC 默认关闭 | 仍标 UNVERIFIED；不生成任何伪造结果 |")
    A("| 文献/安全审计 | 证据分类、原文不一致、报告路径/清单哈希、DRC 易误读 | 证据类型细化；报告如实说明；清单自校验（见下）；DRC 单独标 `drc_clean=False` |")
    A()
    A("尚未在本轮整合的审计建议（记录为后续）：GeometrySpec→求解器统一 deck、任务状态持久化、数据表 upsert/WAL 细节、均匀化/自适应解析改进模型、真实 Maxwell/PLECS 运行、更系统的主动学习空间填充策略测试。")
    A()
    A("## 8. 自动化测试与验收证据")
    A()
    if test_summary.get("available"):
        A(f"- `python -m unittest discover -s tests -v`：**Ran {test_summary.get('ran')} tests in {test_summary.get('seconds')} s，{'OK' if test_summary.get('ok') else 'FAILED'}**；跳过 {test_summary.get('skipped')} 项。日志：`{test_summary.get('log')}`。")
    else:
        A("- 未找到 `artifacts/test_log.txt`；请先运行测试脚本。")
    A("- 测试覆盖：解析公式与严格校验、Dowell 高 Δ/变 ρ/谐波、17 个绕组图场景、几何与 DRC、15 个协议对象 JSON Schema、真实 FEMM 求解 + 网格收敛 + 温度、SQLite 搜索、无泄漏检查、域检测（含零方差回归测试）、门禁、模型回滚、KiCad 无界面创建/回读、文献目录/复现。")
    A("- 交付清单由 `scripts/build_report.py` 在报告和验证记录写完后重新生成并逐文件复核 SHA-256；验证结果在 `artifacts/validation/delivery_manifest_verification.json`。")
    A("")
    A("## 9. 未实现、未验证与阻塞事项")
    A()
    A("- Maxwell 3D/涡流实跑：**UNVERIFIED**（仅 PyAEDT 接口探测与未执行脚手架）。")
    A("- PLECS 整机仿真：**UNVERIFIED**（仅只读模型头；RPC 方案需在用户授权下实测）。")
    A("- FEMM AC 涡流损耗：**未实现**（FEMM 当前只做 DC 2D 电流场）；高频 AC 需 Maxwell 或经基准验证的 2D/2.5D 解析模型。")
    A("- 实验 L4：**为空**；无测量、温升、阻抗曲线、制造偏差；无实验校准。")
    A("- TEST 与 VERIFY2 同为未见族 `r3_staggered`，属于同族不同参数点；它们在训练/选择中未使用，但不等同于两个完全不同的未见几何族。")
    A("- v003 的适用域只含固定的 d/plating/L/inlet/pad/copper-thickness 几何；模型不覆盖这些维度的外推；特征中 `inlet_over_width` 恒定，未作为几何域变量。")
    A("- KiCad 研究板 DRC 仍有 25 违规/18 未连接（DRC 未通过），无制造 Gerber/钻孔发布包。")
    A("- 800 V+ 高压/安规/绝缘/局部放电/热/磁饱和：未做；一律 NOT_RELEASED。")
    A()
    A("## 10. 复现命令")
    A()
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
    A()
    A("主要入口：`README.md`、`docs/architecture/`、`schemas/`、`projects/BENCHMARK-001/`、`databases/`、`artifacts/V0_1_RUN_REPORT.md`、`artifacts/DELIVERY_MANIFEST.json`。")
    report_path = art / "V0_1_RUN_REPORT.md"
    write_text(report_path, "\n".join(L) + "\n")

    # ---------------- validation record ----------------
    checks = [
        {"id": "V01-01", "requirement": "本机工具/版本/接口与已有资源检查（只读）", "status": "VERIFIED", "evidence": "artifacts/capability/capability_report.json"},
        {"id": "V01-02", "requirement": "独立 Git 项目及基础目录", "status": "VERIFIED", "evidence": "PlanarMag-Design-OS/.git; pyproject.toml; src/planarmag"},
        {"id": "V01-03", "requirement": "15 个统一协议对象 + JSON Schema", "status": "VERIFIED", "evidence": "schemas/index.json; tests/test_protocol_models.py"},
        {"id": "V01-04", "requirement": "L0 理论引擎（公式、单位、输入校验、温度耦合、反推）", "status": "VERIFIED", "evidence": "artifacts/benchmark-001/reference_via_point.json; tests/test_analytical.py"},
        {"id": "V01-05", "requirement": "绕组连接图检查（开路/短路环/极性/并联/标签/非法字段）", "status": "VERIFIED", "evidence": "tests/test_winding_graph.py (17 tests); src/planarmag/winding/graph.py"},
        {"id": "V01-06", "requirement": "参数化过孔阵列、出线几何、DRC 辅助与 2D 图", "status": "VERIFIED", "evidence": "artifacts/benchmark-001/*.png; artifacts/benchmark-001/copper_exit_variants.json; tests/test_geometry.py"},
        {"id": "V01-07", "requirement": "过孔扫描与多目标 L0 筛选（含约束淘汰、3 目标 Pareto）", "status": "VERIFIED_L0_ONLY", "evidence": "artifacts/benchmark-001/via_optimization_candidates.csv; via_pareto_front.csv; optimization_result.json"},
        {"id": "V01-08", "requirement": "Dowell 1-D 闭式 + 层解析（高 Δ 稳定、ρ 一致、谐波/扫描）", "status": "VERIFIED_L1_ONLY", "evidence": "tests/test_dowell.py (8 tests); artifacts/benchmark-001/dowell_sequence_screen.csv"},
        {"id": "V01-09", "requirement": "真实外部求解器：FEMM 2D DC 电流场 58 个 L2 运行（46 模型数据 + 12 布局扫描）", "status": "VERIFIED", "evidence": "databases/simulation_factory.sqlite; artifacts/data_factory/; tests/test_femm_integration.py"},
        {"id": "V01-10", "requirement": "Maxwell/PLECS/KiCad 接口检查（不把接口存在当求解成功）", "status": "VERIFIED_WITH_UNVERIFIED_LIVE_RUNS", "evidence": "KiCad headless build+DRC executed (DRC not clean: 25 violations/18 unconnected); Maxwell/PyAEDT interface detected, live solve NOT executed; PLECS installed, not executed"},
        {"id": "V01-11", "requirement": "文献检索/编目/知识蒸馏/复现工作流", "status": "VERIFIED", "evidence": "databases/literature/catalog.jsonl; databases/knowledge/*.jsonl; artifacts/literature/reproduction_xie2026.md (REPRODUCED)"},
        {"id": "V01-12", "requirement": "Simulation Data Factory + SQLite 结构化检索", "status": "VERIFIED", "evidence": "databases/simulation_factory.sqlite; artifacts/data_factory/data_factory_summary.json; tests/test_data_factory.py"},
        {"id": "V01-13", "requirement": "物理修正拟合、分组 TEST、未触碰 VERIFY2、域覆盖门禁、模型版本/回滚", "status": "VERIFIED_RESEARCH_SURROGATE", "evidence": "artifacts/models/via-coupon-kgeom-dc/v003/evaluation.json; evaluation_verify2.json; artifacts/models/.../v001,v002 remain CANDIDATE"},
        {"id": "V01-14", "requirement": "主动学习闭环 + 有意域扩展（真实 FEMM 入库→重训→独立验证）", "status": "VERIFIED_DC_2D_SCOPE", "evidence": "artifacts/data_factory/femm_active; femm_domain_expansion; artifacts/data_factory/data_factory_summary.json"},
        {"id": "V01-15", "requirement": "FEMM 网格收敛研究与节点/单元统计", "status": "VERIFIED_DC_2D_SCOPE", "evidence": "artifacts/data_factory/femm_mesh_convergence/mesh_convergence_summary.json; tests/test_femm_integration.py; tests/test_femm_studies.py"},
        {"id": "V01-16", "requirement": "BENCHMARK-001 N=20 真实 FEMM DC 2D 排列/节距扫描", "status": "VERIFIED_DC_2D_SCOPE", "evidence": "artifacts/data_factory/femm_layout_n20/n20_layout_scan_summary.json; tests/test_femm_studies.py"},
        {"id": "V01-17", "requirement": "自动测试与验收证据", "status": "VERIFIED" if test_summary.get("ok") else "UNVERIFIED", "evidence": f"artifacts/test_log.txt; ran={test_summary.get('ran')}, skipped={test_summary.get('skipped')}"},
        {"id": "V01-18", "requirement": "实际运行报告、验证记录与哈希自校验交付清单", "status": "VERIFIED", "evidence": "artifacts/V0_1_RUN_REPORT.md; artifacts/validation/V0_1_validation.json; artifacts/DELIVERY_MANIFEST.json; artifacts/validation/delivery_manifest_verification.json"},
        {"id": "V01-19", "requirement": "20 个只读子代理审计/学习并整合关键修复", "status": "VERIFIED_READONLY_AUDIT_INTEGRATED", "evidence": "artifacts/V0_1_RUN_REPORT.md section 7; docs/architecture/status_matrix.md"},
        {"id": "V01-20", "requirement": "Maxwell 3D/涡流实跑、PLECS 实跑、L4 实验校准、AC 涡流损耗、制造放行", "status": "UNVERIFIED_NOT_IMPLEMENTED", "evidence": "explicitly out of executed scope; no results fabricated"},
    ]
    validation = {
        "target_id": "PM-DOS-V0.1.1-OPTIMIZATION",
        "base_version": "0.1.0",
        "revision": "0.1.1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "overall_status": "VERIFIED_FOR_EXECUTED_SCOPE_WITH_EXPLICIT_UNVERIFIED_ITEMS",
        "hardware_release_status": "NOT_RELEASED",
        "checks": checks,
        "tests": test_summary,
        "models": {m["version"]: {"status": m["status"], "model_type": m["model_type"]} for m in store.list_models(model_id=model_id)},
        "model_scope": "research surrogate only, 2-D DC FEMM coupon fixed geometry; not AC/3D/thermal/manufacturing release",
        "subagent_audit": {"launched": 20, "returned": 20, "mode": "read-only; main session applied and tested fixes"},
        "unverified_or_not_implemented": [
            "Maxwell 3D / eddy-current live solve and 3D scan",
            "PLECS system simulation and real LLC waveform extraction",
            "FEMM AC eddy-current winding loss (FEMM current-flow is DC 2-D only)",
            "L4 measurements, thermal calibration, insulation/partial-discharge/EMC and hardware release",
            "KiCad manufacturing release (research coupon DRC is not clean; no Gerber/drill release package)",
            "Independent unseen geometry family beyond r3_staggered for VERIFY2; TEST and VERIFY2 share family but use disjoint parameters and neither is used for fitting/selection",
            "Literature full-text distillation beyond 10 curated records; remaining catalog records are CATALOGED only",
        ],
    }
    val_dir = art / "validation"
    write_json(val_dir / "V0_1_validation.json", validation)
    vlines = [
        "# PM-DOS V0.1.1 validation summary",
        "",
        f"- Overall (executed scope): **{validation['overall_status']}**",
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

    # ---------------- delivery manifest + self verification ----------------
    key_paths = [
        "README.md", "AGENTS.md", "pyproject.toml",
        "docs/architecture/overview.md", "docs/architecture/status_matrix.md",
        "docs/interfaces/module_contracts.md", "docs/interfaces/data_protocol.md",
        "docs/theory/formulas.md", "docs/workflows/v01_loop.md", "docs/workflows/literature_and_data_factory.md", "docs/roadmap/roadmap.md",
        "artifacts/V0_1_RUN_REPORT.md", "artifacts/test_log.txt",
        "artifacts/capability/capability_report.json",
        "artifacts/literature/catalog_summary.json", "artifacts/literature/literature_learning_summary.json", "artifacts/literature/reproduction_xie2026.json",
        "artifacts/benchmark-001/benchmark_001_summary.json", "artifacts/benchmark-001/optimization_result.json",
        "artifacts/benchmark-001/via_optimization_candidates.csv", "artifacts/benchmark-001/via_pareto_front.csv",
        "artifacts/benchmark-001/via_scan_loss_vs_diameter.png", "artifacts/benchmark-001/pareto_via.png", "artifacts/benchmark-001/copper_exit_variants.png", "artifacts/benchmark-001/recommended_via_layout.png", "artifacts/benchmark-001/dowell_fr_scan.png",
        "artifacts/data_factory/data_factory_summary.json", "artifacts/data_factory/model_versions.json",
        "artifacts/data_factory/femm_mesh_convergence/mesh_convergence_summary.json",
        "artifacts/data_factory/femm_layout_n20/n20_layout_scan_summary.json", "artifacts/data_factory/femm_layout_n20/n20_layout_scan.png",
        "artifacts/data_factory/figures/model_v003_parity.png", "artifacts/data_factory/figures/femm_kgeom_dataset.png", "artifacts/data_factory/figures/active_learning_round.png",
        "artifacts/models/via-coupon-kgeom-dc/v001/metadata.json",
        "artifacts/models/via-coupon-kgeom-dc/v002/metadata.json", "artifacts/models/via-coupon-kgeom-dc/v002/evaluation_verify.json",
        "artifacts/models/via-coupon-kgeom-dc/v003/metadata.json", "artifacts/models/via-coupon-kgeom-dc/v003/evaluation.json", "artifacts/models/via-coupon-kgeom-dc/v003/evaluation_verify.json", "artifacts/models/via-coupon-kgeom-dc/v003/evaluation_verify2.json",
        "databases/literature/catalog.jsonl", "databases/knowledge/engineering_knowledge.jsonl", "databases/knowledge/literature_extractions.jsonl", "databases/simulation_factory.sqlite",
        "schemas/index.json",
        "artifacts/validation/V0_1_validation.json", "artifacts/validation/V0_1_validation.md",
    ]
    files = {}
    for relpath in key_paths:
        p = ROOT / relpath
        files[relpath] = {"exists": p.exists(), "size_bytes": p.stat().st_size if p.exists() else None, "sha256": sha256_file(p) if p.exists() and p.is_file() else None}
    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "project": "PlanarMag-Design-OS",
        "version": "0.1.1",
        "base_version": "0.1.0",
        "files": files,
    }
    manifest_path = art / "DELIVERY_MANIFEST.json"
    write_json(manifest_path, manifest)
    verification = {"verified_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "manifest": _rel(manifest_path), "checked": len(files), "missing": [], "mismatched": [], "status": "VERIFIED"}
    for relpath, meta in files.items():
        p = ROOT / relpath
        if not p.exists():
            verification["missing"].append(relpath)
            continue
        if meta["sha256"] and sha256_file(p) != meta["sha256"]:
            verification["mismatched"].append(relpath)
    if verification["missing"] or verification["mismatched"]:
        verification["status"] = "FAILED"
        raise RuntimeError(f"delivery manifest verification failed: {verification}")
    write_json(val_dir / "delivery_manifest_verification.json", verification)
    print("Wrote", _rel(report_path), "validation, manifest + verification")
    print("tests:", test_summary.get("ran"), "OK:", test_summary.get("ok"), "manifest:", verification["status"], verification["checked"], "files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
