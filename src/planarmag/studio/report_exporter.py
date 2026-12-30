"""V1 Studio report exporter: Markdown/HTML/JSON/CSV/XLSX/DOCX/PDF.

Only writes under a caller-provided output directory.  Reports are research
records, never manufacturing releases; every export carries NOT_RELEASED.
"""
from __future__ import annotations

import csv
import html
import json
import math
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

HARDWARE = "NOT_RELEASED"


def _json_default(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    return str(value)


def _safe(value: Any, limit: int = 180) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        if not math.isfinite(value):
            return "NaN/Inf(不可用)"
        return f"{value:.6g}"
    text = str(value).replace("\n", " ").replace("|", "/")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=_json_default, allow_nan=False), encoding="utf-8")


def _collect_rows(design: dict[str, Any]) -> list[dict[str, Any]]:
    """Compact flat rows for CSV/XLSX/report tables."""
    rows: list[dict[str, Any]] = []
    theory = design.get("theory") or {}
    for rec in theory.get("records", []) or []:
        rows.append({
            "section": "theory",
            "name": rec.get("name") or rec.get("symbol"),
            "symbol": rec.get("symbol"),
            "value": rec.get("value"),
            "unit": rec.get("unit"),
            "status": rec.get("status"),
            "formula": rec.get("formula"),
            "note": rec.get("note") or "",
        })
    vias = design.get("vias") or {}
    for cand in (vias.get("candidates") or [])[:25]:
        rows.append({
            "section": "via_candidate",
            "name": cand.get("candidate_id"),
            "symbol": "R_eq/T/J",
            "value": cand.get("equivalent_resistance_ohm") if cand.get("equivalent_resistance_ohm") is not None else cand.get("r_eq_ohm"),
            "unit": "ohm",
            "status": cand.get("status") or cand.get("feasibility") or vias.get("status"),
            "formula": "array series/parallel + wall J",
            "note": json.dumps({k: cand.get(k) for k in ("type", "count", "finished_diameter_mm", "max_current_a", "max_j_a_mm2", "effective_area_mm2") if k in cand}, ensure_ascii=False),
        })
    terms = design.get("terminations") or {}
    for s in terms.get("schemes") or []:
        rows.append({
            "section": "termination",
            "name": s.get("id") or s.get("name"),
            "symbol": "R_dc/P/J",
            "value": (s.get("metrics") or {}).get("r_dc_ohm") if isinstance(s.get("metrics"), dict) else s.get("r_dc_ohm"),
            "unit": "ohm",
            "status": terms.get("status"),
            "formula": "parametric termination geometry + 1-D R",
            "note": _safe(s.get("name")),
        })
    losses = design.get("losses") or {}
    summ = losses.get("summary") or {}
    for key in ("f_r", "f_r_classical", "f_r_layer_resolved", "p_cu_w", "p_dc_w", "p_ac_w", "p_core_w"):
        if key in summ and summ.get(key) is not None:
            rows.append({"section": "loss", "name": key, "symbol": key, "value": summ.get(key), "unit": "", "status": losses.get("status"), "formula": "Dowell / Steinmetz", "note": ""})
    thermal = design.get("thermal") or {}
    for node, temp in (thermal.get("result") or {}).get("node_temperatures_c", {}).items() if isinstance((thermal.get("result") or {}).get("node_temperatures_c"), dict) else []:
        rows.append({"section": "thermal", "name": node, "symbol": "T", "value": temp, "unit": "degC", "status": thermal.get("status"), "formula": "lumped thermal network", "note": ""})
    opt = design.get("optimization") or {}
    for i, cand in enumerate((opt.get("pareto") or [])[:20]):
        obj = cand.get("objectives") or {}
        rows.append({"section": "pareto", "name": cand.get("id", f"candidate_{i}"), "symbol": "objectives", "value": obj.get("total_loss_w") or cand.get("total_loss_w"), "unit": "W", "status": "HIGH_FIDELITY_REVIEW_REQUIRED", "formula": "NSGA-II L0 evaluator", "note": _safe(json.dumps(obj, ensure_ascii=False))})
    return rows


def _report_markdown(project: dict[str, Any], design: dict[str, Any], generated: str) -> str:
    lines = []
    lines.append(f"# PlanarMag Design OS V1 研究设计报告 — {project.get('name', project.get('id', '未命名项目'))}")
    lines.append("")
    lines.append(f"- 生成时间（UTC）：{generated}")
    lines.append(f"- 项目 ID：`{project.get('id', '—')}`；拓扑：`{project.get('topology', '—')}`")
    lines.append(f"- 硬件状态：**{HARDWARE}**（研究用途；制造、绝缘、热、实物加电均未放行）")
    lines.append("- 证据分层：L0/L1 解析与 Dowell、L2/L3 已有真实求解只读引用、L4 实测=0；AI/解析候选必须经高精度复核。")
    lines.append("")
    lines.append("## 1. 输入摘要")
    lines.append("")
    lines.append(f"- 输入/输出：{_safe(project.get('input_voltage_v'))} V → {_safe(project.get('output_voltage_v'))} V，{_safe(project.get('output_power_w'))} W，{_safe(project.get('frequency_hz'))} Hz")
    core = project.get("core") or {}
    lines.append(f"- 磁芯：{_safe(core.get('core_id') or core.get('shape'))} / 材料 {_safe(core.get('material'))}，Ae={_safe(core.get('ae_m2'))} m²，le={_safe(core.get('le_m'))} m，gap={_safe(core.get('gap_m'))} m，数据状态 {_safe(core.get('data_status'))}")
    winding = project.get("winding") or {}
    lines.append(f"- 绕组：层序 {_safe(winding.get('layer_sequence') or winding.get('sequence'))}，层数 {_safe(winding.get('layers') or winding.get('layer_count'))}，Np={_safe(winding.get('primary_turns') or winding.get('primary_turns_total'))}，Ns={_safe(winding.get('secondary_turns') or winding.get('secondary_turns_total'))}，铜厚 {_safe(winding.get('foil_thickness_m'))} m，铜宽 {_safe(winding.get('foil_width_m'))} m")
    lines.append("")
    lines.append("## 2. 分阶段结果与状态")
    lines.append("")
    stage_order = [("theory", "理论/L0–L1"), ("winding", "绕组拓扑"), ("geometry", "PCB 几何"), ("vias", "过孔设计"), ("terminations", "端接设计"), ("losses", "损耗"), ("thermal", "热"), ("optimization", "多目标优化")]
    for key, title in stage_order:
        item = design.get(key)
        if not item:
            lines.append(f"### {title}")
            lines.append("")
            lines.append("- 状态：`NOT_RUN`（本次未执行）")
            lines.append("")
            continue
        st = item.get("status") or ("OK" if item.get("ok") else "FAILED")
        lines.append(f"### {title}")
        lines.append("")
        lines.append(f"- 状态：`{_safe(st)}`；warnings：{len(item.get('warnings') or [])}")
        for w in (item.get("warnings") or [])[:5]:
            lines.append(f"  - WARN：{_safe(w, 240)}")
        if key == "theory":
            summ = item.get("summary") or {}
            lines.append("- 关键值：" + "；".join(f"{k}={_safe(summ.get(k))}" for k in ("turns_ratio", "b_pk_t", "lm_h", "r_dc_primary_ohm", "p_cu_w", "p_core_w", "efficiency_estimate") if summ.get(k) is not None))
            unv = [r for r in item.get("records", []) if r.get("status") == "UNVERIFIED"]
            lines.append(f"- 记录数：{len(item.get('records', []))}（UNVERIFIED {len(unv)} 项，不得作为已验证结论）")
        elif key == "winding":
            layers = item.get("layers") or []
            lines.append(f"- 层数：{len(layers)}；检查：{sum(1 for c in item.get('checks', []) if c.get('status') == 'PASS')} PASS / {sum(1 for c in item.get('checks', []) if c.get('status') == 'WARN')} WARN / {sum(1 for c in item.get('checks', []) if c.get('status') == 'FAIL')} FAIL")
            winding = project.get('winding') or {}
            lines.append(f"- {winding.get('sequence')}，原副边 {winding.get('primary_turns')} / {winding.get('secondary_turns')} 匝。")
        elif key == "geometry":
            geo = item.get("geometry") or {}
            lines.append(f"- 几何哈希：`{_safe(item.get('geometry_hash') or geo.get('hash'))}`；检查：{sum(1 for c in item.get('checks', []) if c.get('status') == 'PASS')} PASS / {sum(1 for c in item.get('checks', []) if c.get('status') in ('WARN', 'FAIL'))} WARN/FAIL")
            files = item.get("files") or {}
            lines.append("- 文件：" + "；".join(f"{k}=`{_safe(v, 160)}`" for k, v in files.items()))
        elif key == "vias":
            lines.append(f"- 候选数：{len(item.get('candidates') or [])}；selected：`{_safe((item.get('selected') or {}).get('candidate_id') if isinstance(item.get('selected'), dict) else item.get('selected'))}`；现有证据：{_safe((item.get('existing_evidence') or {}).get('status') if isinstance(item.get('existing_evidence'), dict) else '')}")
        elif key == "terminations":
            sel = item.get("selected")
            lines.append(f"- 方案数：{len(item.get('schemes') or [])}；selected：`{_safe(sel.get('id') if isinstance(sel, dict) else sel)}`")
        elif key == "losses":
            summary = item.get('summary') or {}
            if summary.get('layout_hash'):
                lines.append(f"- 布线 SHA-256 {summary['layout_hash']}")
                lines.append(f"- 原边每组 {project['vias']['primary_count']} 孔，副边共 {project['vias']['count']} 孔。")
                for field, label in [('p_dc_total_w', '绕组直流'), ('p_cu_w', '绕组交流'),
                                     ('p_via_w', '孔壁直流近似'), ('p_term_w', '引线与导轨直流近似'),
                                     ('conduction_loss_w', '导通损耗估计')]:
                    lines.append(f"- {label} {_safe(summary.get(field))} W")
                lines.append('- 平行支路假设均流，端接局部峰值和三维交流损耗待校验。')
            else:
                lines.append('- ' + _safe(json.dumps(summary, ensure_ascii=False), 600))
        elif key == "thermal":
            lines.append("- 结果：" + _safe(json.dumps(item.get("result") or {}, ensure_ascii=False), 600))
        elif key == "optimization":
            lines.append(f"- 算法：{_safe(item.get('algorithm'))}；非支配解：{len(item.get('pareto') or [])}；selected：`{_safe((item.get('selected') or {}).get('id') if isinstance(item.get('selected'), dict) else '')}`；高精度复核必需={item.get('high_fidelity_review_required')}")
            lines.append("- 候选仅基于解析评估，不能直接作为设计结论；需 FEMM/Maxwell/PLECS/热复核。")
        lines.append("")
    rows = _collect_rows(design)
    if rows:
        lines.append("## 3. 关键记录表（前 40 行）")
        lines.append("")
        lines.append("| 区段 | 名称 | 数值 | 单位 | 状态 |")
        lines.append("|---|---|---:|---|---|")
        for r in rows[:40]:
            lines.append(f"| {_safe(r.get('section'))} | {_safe(r.get('name'))} | {_safe(r.get('value'))} | {_safe(r.get('unit'))} | {_safe(r.get('status'))} |")
        lines.append("")
    lines.append("## 4. 限制与安全")
    lines.append("")
    for lim in [
        "本报告由 Studio 自动生成；解析/Dowell/集总热模型与代理模型不是 3D 场求解、实测或制造放行。",
        "现有真实 Maxwell/FEMM/PLECS 结果仅在各自模型/工况范围有效；独立 AC 功率闭合、PLECS 20+20 周期、细网格重复等已知缺口未因本报告消失。",
        "硬件、制造、绝缘、热、安规与加电均保持 NOT_RELEASED；任何样机需正式工程评审与低能量测试计划。",
    ]:
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)


def _write_xlsx(path: Path, project: dict[str, Any], design: dict[str, Any]) -> bool:
    try:
        from openpyxl import Workbook
    except Exception:
        return False
    wb = Workbook()
    ws = wb.active
    ws.title = "summary"
    ws.append(["key", "value"])
    for k in ("id", "name", "topology", "input_voltage_v", "output_voltage_v", "output_power_w", "frequency_hz", "hardware"):
        ws.append([k, project.get(k, HARDWARE if k == "hardware" else None)])
    for key in ("theory", "winding", "geometry", "vias", "terminations", "losses", "thermal", "optimization"):
        item = design.get(key)
        if item:
            ws.append([f"status.{key}", str(item.get("status") or "")])
    rows = _collect_rows(design)
    ws2 = wb.create_sheet("records")
    ws2.append(["section", "name", "symbol", "value", "unit", "status", "formula", "note"])
    for r in rows:
        ws2.append([r.get("section"), r.get("name"), r.get("symbol"), r.get("value"), r.get("unit"), r.get("status"), r.get("formula"), r.get("note")])
    wb.save(path)
    return True


def _write_docx(path: Path, project: dict[str, Any], design: dict[str, Any], markdown: str) -> bool:
    try:
        from docx import Document
    except Exception:
        return False
    doc = Document()
    doc.add_heading("PlanarMag Design OS V1 研究设计报告", level=0)
    doc.add_paragraph(f"项目：{project.get('name', project.get('id', ''))}")
    doc.add_paragraph(f"硬件状态：{HARDWARE}（研究用途，未放行）")
    for line in markdown.splitlines():
        if line.startswith("# "):
            continue
        if line.startswith("## "):
            doc.add_heading(line[3:], level=1)
        elif line.startswith("### "):
            doc.add_heading(line[4:], level=2)
        elif line.startswith("- ") or line.startswith("  - "):
            doc.add_paragraph(line.strip()[2:], style="List Bullet")
        elif line.startswith("|") or not line.strip():
            continue
        else:
            doc.add_paragraph(line.replace("**", "").replace("`", ""))
    doc.save(path)
    return True


def _write_pdf(path: Path, project: dict[str, Any], design: dict[str, Any], markdown: str) -> bool:
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.pdfgen import canvas
    except Exception:
        return False
    try:
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        font = "STSong-Light"
    except Exception:
        font = "Helvetica"
    c = canvas.Canvas(str(path), pagesize=A4)
    width, height = A4
    x, y = 36, height - 44
    c.setFont(font, 13)
    c.drawString(x, y, "PlanarMag Design OS V1 研究设计报告")
    y -= 20
    c.setFont(font, 8)
    for raw in markdown.splitlines():
        text = raw.replace("**", "").replace("`", "")
        if not text.strip() or text.startswith("|"):
            continue
        if text.startswith("### "):
            text = "  " + text[4:]
        if y < 40:
            c.showPage()
            c.setFont(font, 8)
            y = height - 40
        # crude wrap for long lines
        while len(text) > 105:
            c.drawString(x, y, text[:105])
            text = text[105:]
            y -= 10
            if y < 40:
                c.showPage()
                c.setFont(font, 8)
                y = height - 40
        c.drawString(x, y, text)
        y -= 11
    c.save()
    return True


def export_report(project: dict[str, Any], design: dict[str, Any] | None = None, out_dir: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Export research report files under ``out_dir`` (default artifacts/v1_studio/reports)."""
    root = Path(__file__).resolve().parents[3]
    design = design or {}
    generated = datetime.now(timezone.utc).isoformat()
    project_id = str(project.get("id") or "project").replace("/", "_").replace("\\", "_")
    if out_dir is None:
        out_dir = root / "artifacts" / "v1_studio" / "reports" / f"{project_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    md = _report_markdown(project, design, generated)
    (out / "report.md").write_text(md, encoding="utf-8")
    files: dict[str, str] = {"md": str(out / "report.md")}
    # HTML
    rows = _collect_rows(design)
    body_rows = "".join(
        f"<tr><td>{html.escape(_safe(r.get('section')))}</td><td>{html.escape(_safe(r.get('name')))}</td><td>{html.escape(_safe(r.get('value')))}</td><td>{html.escape(_safe(r.get('unit')))}</td><td>{html.escape(_safe(r.get('status')))}</td></tr>"
        for r in rows[:80]
    )
    html_text = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>PM-DOS V1 报告</title>
<style>body{{font-family:system-ui,'Microsoft YaHei',sans-serif;max-width:1080px;margin:24px auto;padding:0 20px;color:#17212b}}h1{{color:#0b3d66}}.badge{{background:#fff0d6;color:#7a4a00;padding:4px 10px;border-radius:999px;font-size:12px}}table{{border-collapse:collapse;width:100%;font-size:12px}}td,th{{border:1px solid #d9e2ec;padding:5px 7px;text-align:left}}th{{background:#eef4fa}}pre{{white-space:pre-wrap;background:#f7f9fb;padding:14px;border-radius:8px}}</style></head>
<body><h1>PlanarMag Design OS V1 研究设计报告</h1><p class="badge">研究用途 · 硬件 NOT_RELEASED</p>
<p>项目：{html.escape(str(project.get('name', project.get('id', ''))))} · 生成：{html.escape(generated)}</p>
<h2>报告正文</h2><pre>{html.escape(md)}</pre>
<h2>关键记录（前 80 条）</h2><table><thead><tr><th>区段</th><th>名称</th><th>数值</th><th>单位</th><th>状态</th></tr></thead><tbody>{body_rows}</tbody></table></body></html>"""
    (out / "report.html").write_text(html_text, encoding="utf-8")
    files["html"] = str(out / "report.html")
    # JSON
    _write_json(out / "design_result.json", {"generated_utc": generated, "hardware": HARDWARE, "project": project, "design": design})
    files["json"] = str(out / "design_result.json")
    # CSV
    with (out / "records.csv").open("w", encoding="utf-8-sig", newline="") as f:
        fields = ["section", "name", "symbol", "value", "unit", "status", "formula", "note"]
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in fields})
    files["csv"] = str(out / "records.csv")
    # optional formats
    if _write_xlsx(out / "report.xlsx", project, design):
        files["xlsx"] = str(out / "report.xlsx")
    if _write_docx(out / "report.docx", project, design, md):
        files["docx"] = str(out / "report.docx")
    if _write_pdf(out / "report.pdf", project, design, md):
        files["pdf"] = str(out / "report.pdf")
    warnings = []
    for fmt in ("xlsx", "docx", "pdf"):
        if fmt not in files:
            warnings.append(f"optional exporter unavailable: {fmt}")
    return {"ok": True, "status": "EXPORTED", "hardware": HARDWARE, "generated_utc": generated, "out_dir": str(out), "files": files, "warnings": warnings}
