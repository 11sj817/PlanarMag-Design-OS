"""Offline content/asset checks for the PM-DOS Studio V1 single-page Chinese frontend.

No browser or live backend is required here.  These checks verify file existence,
panel/nav completeness, contract API coverage, no external http(s) resources,
XSS-safe DOM APIs (no innerHTML/eval), and JS syntax (via ``node --check`` when
Node.js is available, else a static delimiter check).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "planarmag" / "studio" / "static"
HTML_PATH = STATIC / "index.html"
CSS_PATH = STATIC / "style.css"
JS_PATH = STATIC / "app.js"

TITLE = "PlanarMag Design OS · V1 科研工作台"
HARDWARE_NOTICE = "研究用途 · 硬件 NOT_RELEASED"

NAV_PANELS = [
    ("project", "项目/参数"),
    ("cores", "磁芯库"),
    ("winding", "绕组设计"),
    ("geometry", "PCB 几何与层叠"),
    ("vias", "过孔设计"),
    ("terminations", "端接设计"),
    ("theory", "理论/损耗/热"),
    ("femm", "FEMM"),
    ("maxwell", "Maxwell"),
    ("plecs", "PLECS"),
    ("optimize", "优化"),
    ("dataml", "数据库/ML"),
    ("literature", "文献/基准"),
    ("l4", "L4 实验"),
    ("export", "报告/导出"),
    ("jobs", "任务日志"),
]

API_ENDPOINTS = [
    "/api/health",
    "/api/bootstrap",
    "/api/environment",
    "/api/project",
    "/api/cores",
    "/api/literature",
    "/api/benchmarks",
    "/api/existing",
    "/api/datasets",
    "/api/geometry/preview.svg",
    "/api/geometry/preview.png",
    "/api/design/theory",
    "/api/design/winding",
    "/api/design/geometry",
    "/api/design/vias",
    "/api/design/terminations",
    "/api/design/losses",
    "/api/design/thermal",
    "/api/design/all",
    "/api/jobs",
    "/api/optimize",
    "/api/models",
    "/api/models/train",
    "/api/export/report",
    "/api/export/kicad",
    "/api/l4/template",
    "/api/l4/import",
]

BOUND_BUTTON_IDS = [
    "btn-reload-project", "btn-save-project", "btn-design-all", "btn-env-refresh", "btn-load-bootstrap",
    "btn-cores", "btn-winding", "btn-geometry", "btn-geometry-preview", "btn-vias", "btn-terminations",
    "btn-theory", "btn-losses", "btn-thermal", "btn-theory-all",
    "btn-femm-refresh", "btn-femm-submit", "btn-maxwell-refresh", "btn-maxwell-submit",
    "btn-plecs-refresh", "btn-plecs-submit", "btn-optimize",
    "btn-datasets", "btn-models", "btn-train", "btn-lit-search", "btn-benchmarks",
    "btn-l4-template", "btn-l4-import", "btn-export-report", "btn-export-kicad",
    "btn-jobs-refresh", "btn-job-pause", "btn-job-resume", "btn-job-cancel", "btn-job-refresh",
]

REQUIRED_CONTAINER_IDS = [
    "project-form-fields", "result-project", "project-env", "result-cores", "result-winding",
    "geometry-previews", "result-geometry", "result-vias", "result-terminations", "result-theory",
    "result-losses", "result-thermal", "existing-femm", "existing-maxwell", "existing-plecs",
    "result-femm", "result-maxwell", "result-plecs", "pareto-chart", "pareto-detail", "result-optimize",
    "result-datasets", "result-models", "result-train", "result-literature", "result-benchmarks",
    "result-l4-template", "l4-record", "result-l4-import", "result-report", "result-kicad",
    "jobs-list", "job-detail", "job-logs", "job-progress-bar", "job-progress-fill", "job-progress-text",
    "global-banner", "backend-status",
]


class _HtmlCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.ids: dict[str, dict[str, str | None]] = {}
        self.nav_buttons: list[dict[str, str | None]] = []
        self.scripts: list[dict[str, str | None]] = []
        self.inline_scripts: list[str] = []
        self.links: list[dict[str, str | None]] = []
        self.text_parts: list[str] = []
        self._in_script = False
        self._script_has_src = False
        self._script_buf: list[str] = []
        self.open_tags: list[str] = []
        self.tag_errors: list[str] = []
        self._void = {"meta", "link", "input", "br", "hr", "img", "source", "area", "base", "col", "embed", "param", "track", "wbr"}

    def handle_starttag(self, tag, attrs):
        d = {k: v for k, v in attrs}
        self.tags.append((tag, d))
        if d.get("id"):
            self.ids.setdefault(str(d["id"]), d)
        classes = (d.get("class") or "").split()
        if tag == "button" and "nav-item" in classes:
            self.nav_buttons.append(d)
        if tag == "script":
            self.scripts.append(d)
            self._in_script = True
            self._script_has_src = bool(d.get("src"))
            self._script_buf = []
        if tag == "link":
            self.links.append(d)
        if tag not in self._void:
            self.open_tags.append(tag)

    def handle_startendtag(self, tag, attrs):
        d = {k: v for k, v in attrs}
        self.tags.append((tag, d))
        if d.get("id"):
            self.ids.setdefault(str(d["id"]), d)

    def handle_endtag(self, tag):
        if tag == "script":
            if self._in_script and not self._script_has_src:
                self.inline_scripts.append("".join(self._script_buf))
            self._in_script = False
            self._script_buf = []
        if tag in self._void:
            return
        if self.open_tags and self.open_tags[-1] == tag:
            self.open_tags.pop()
        elif tag in self.open_tags:
            # tolerate optional-close elements but record mismatch
            while self.open_tags and self.open_tags[-1] != tag:
                popped = self.open_tags.pop()
                if popped not in ("p", "li", "option"):
                    self.tag_errors.append(f"unclosed <{popped}> before </{tag}>")
            if self.open_tags:
                self.open_tags.pop()
        else:
            self.tag_errors.append(f"stray </{tag}>")

    def handle_data(self, data):
        if self._in_script:
            self._script_buf.append(data)
            return
        if data.strip():
            self.text_parts.append(data.strip())


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class FrontendAssetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = _read(HTML_PATH)
        cls.css = _read(CSS_PATH)
        cls.js = _read(JS_PATH)
        cls.parser = _HtmlCollector()
        cls.parser.feed(cls.html)
        cls.parser.close()
        cls.visible_text = " ".join(cls.parser.text_parts)

    # ---- files & basics ----
    def test_files_exist_and_nonempty(self):
        for path in (HTML_PATH, CSS_PATH, JS_PATH):
            self.assertTrue(path.is_file(), f"missing frontend asset: {path}")
            self.assertGreater(path.stat().st_size, 1500, f"asset too small: {path}")
        self.assertGreater(len(self.html.splitlines()), 100)
        self.assertGreater(len(self.js.splitlines()), 500)
        self.assertGreater(len(self.css.splitlines()), 150)

    def test_html_lang_charset_title_and_hardware_notice(self):
        self.assertIn('<html lang="zh-CN">', self.html)
        self.assertIn('charset="utf-8"', self.html.lower())
        self.assertIn('name="viewport"', self.html)
        self.assertEqual(self.html.count("<title>"), 1)
        self.assertIn(f"<title>{TITLE}</title>", self.html)
        self.assertIn("PlanarMag Design OS · V1 科研工作台", self.visible_text)
        self.assertGreaterEqual(self.html.count(HARDWARE_NOTICE), 2, "hardware notice must be persistent (header + footer/sidebar)")
        self.assertIn("NOT_RELEASED", self.js)
        self.assertIn("研究用途 · 硬件 NOT_RELEASED", self.visible_text)
        # Chinese UI labels present
        for label in ("项目/参数", "磁芯库", "绕组设计", "PCB 几何与层叠", "过孔设计", "端接设计", "理论/损耗/热",
                      "优化", "数据库/ML", "文献/基准", "L4 实验", "报告/导出", "任务日志", "保存项目", "运行全部设计"):
            self.assertIn(label, self.visible_text, f"missing Chinese label: {label}")

    def test_single_page_structure_and_balanced_tags(self):
        self.assertEqual(self.parser.tag_errors, [], f"HTML tag balance errors: {self.parser.tag_errors[:10]}")
        self.assertEqual(self.parser.open_tags, [], f"unclosed tags: {self.parser.open_tags}")
        self.assertEqual(self.html.count("<main"), 1)
        self.assertEqual(self.html.count("</main>"), 1)
        self.assertEqual(self.html.count("<body"), 1)
        # duplicate ids would break DOM lookups
        ids = re.findall(r'\bid="([^"]+)"', self.html)
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        self.assertEqual(duplicates, [], f"duplicate HTML ids: {duplicates}")

    # ---- navigation panels ----
    def test_all_sixteen_nav_panels_present(self):
        self.assertEqual(len(NAV_PANELS), 16)
        nav = [(b.get("data-panel"), None) for b in self.parser.nav_buttons]
        nav_names = [n[0] for n in nav]
        self.assertEqual(nav_names, [name for name, _ in NAV_PANELS], "nav buttons must exist in contract order")
        for name, label in NAV_PANELS:
            btn = next(b for b in self.parser.nav_buttons if b.get("data-panel") == name)
            # button label sits in the second span; verify via HTML source around the button
            pattern = re.compile(r'data-panel="' + re.escape(name) + r'"><span class="nav-glyph">[^<]*</span><span>' + re.escape(label) + r"</span>")
            self.assertRegex(self.html, pattern, f"nav button label mismatch for {name}: {label} / {btn}")
            panel = self.parser.ids.get(f"panel-{name}")
            self.assertIsNotNone(panel, f"missing panel section #panel-{name}")
            self.assertEqual(panel.get("data-title"), label)
            self.assertIn(label, self.visible_text)
        # exactly 16 panel sections
        panel_sections = [t for t in self.parser.tags if t[0] == "section" and "panel" in (t[1].get("class") or "").split()]
        self.assertEqual(len(panel_sections), 16)
        # no hidden nav items by default except inactive panels handled in CSS/JS
        self.assertIn(".panel.hidden", self.css)
        self.assertIn("panelExists", self.js)
        self.assertIn("switchPanel", self.js)

    def test_required_containers_exist_and_are_referenced(self):
        for cid in REQUIRED_CONTAINER_IDS:
            self.assertIn(cid, self.parser.ids, f"missing container id: {cid}")
            referenced = ("#" + cid) in self.js or ("'" + cid + "'") in self.js or ('"' + cid + '"') in self.js
            self.assertTrue(referenced, f"container #{cid} is not referenced by app.js")

    def test_all_action_buttons_exist_and_are_bound_in_js(self):
        for bid in BOUND_BUTTON_IDS:
            self.assertIn(bid, self.parser.ids, f"missing button id: {bid}")
            bound = ("'" + bid + "'") in self.js or ('"' + bid + '"') in self.js
            self.assertTrue(bound, f"button #{bid} is not bound in app.js")

    # ---- local-only assets / no external network references ----
    def test_no_external_resources_in_any_asset(self):
        for name, text in (("index.html", self.html), ("style.css", self.css), ("app.js", self.js)):
            hits = re.findall(r"https?://[^\s\"'<>)]*", text)
            self.assertEqual(hits, [], f"{name} contains external http(s) reference: {hits[:3]}")
            self.assertNotRegex(text, r'@import\s+', f"{name} must not use @import")
        self.assertNotIn("//cdn", self.html.lower())
        self.assertNotIn("cdn.", (self.html + self.css + self.js).lower())
        self.assertNotIn("@font-face", self.css)
        self.assertNotIn("fonts.googleapis", (self.html + self.css + self.js).lower())

    def test_asset_links_are_local_relative(self):
        hrefs = [l.get("href") for l in self.parser.links]
        self.assertIn("style.css", hrefs)
        for href in hrefs:
            self.assertNotIn("://", str(href))
            self.assertFalse(str(href).startswith("//"))
        self.assertEqual(len(self.parser.scripts), 1, "index.html should load a single local script")
        self.assertEqual(self.parser.scripts[0].get("src"), "app.js")
        self.assertIn("defer", self.parser.scripts[0])
        self.assertEqual(self.parser.inline_scripts, [], "index.html must not contain inline scripts")
        for tag, attrs in self.parser.tags:
            for k, v in attrs.items():
                if k.lower().startswith("on"):
                    self.fail(f"inline event handler attribute not allowed: <{tag} {k}=...>")
                if v and "javascript:" in str(v).lower():
                    self.fail(f"javascript: URL not allowed in <{tag}>")

    # ---- API coverage ----
    def test_api_endpoint_coverage_matches_contract(self):
        for ep in API_ENDPOINTS:
            self.assertIn(ep, self.js, f"app.js does not reference contract endpoint {ep}")
        # jobs sub-routes: detail/logs paths plus pause/resume/cancel via jobAction()
        self.assertIn("/api/jobs/", self.js)
        self.assertIn("/logs?after=", self.js)
        self.assertIn("/' + action", self.js)
        for action in ("pause", "resume", "cancel"):
            self.assertIn(f"jobAction('{action}')", self.js, f"app.js missing job action {action}")
            self.assertIn(f"'{action}'", self.js)
        self.assertIn("/api/cores", self.js)
        self.assertIn("?q=", self.js)
        self.assertIn("URLSearchParams", self.js)
        self.assertIn("encodeURIComponent", self.js)

    def test_real_fetch_calls_and_post_usage(self):
        self.assertIn("fetch(", self.js)
        self.assertIn("method: method", self.js)
        self.assertIn("method: 'POST'", self.js)
        self.assertIn("JSON.stringify(opts.body)", self.js)
        self.assertIn("async function api(", self.js)
        self.assertGreaterEqual(self.js.count("await api("), 15, "expected many real backend api() calls")
        self.assertGreaterEqual(len(re.findall(r"method:\s*'POST'", self.js)), 10)

    def test_loading_timeout_and_error_handling_present(self):
        for token in ("AbortController", "setTimeout", "请求超时", "无法连接后端", "后端未实现/不可用",
                      "beginLoading", "showError", "error-box", "spinner", "is-busy", "clearTimeout"):
            self.assertIn(token, self.js, f"missing loading/timeout/error handling token: {token}")
        for status in ("HTTP ' + resp.status", "404", "501", "503"):
            self.assertIn(status, self.js)
        # unimplemented/blocked/unverified statuses displayed honestly
        for token in ("NOT_IMPLEMENTED", "BLOCKED", "UNVERIFIED", "NOT_RELEASED", "SOLVED_UNVERIFIED", "PARTIAL"):
            self.assertIn(token, self.js, f"status token not handled/displayed: {token}")

    def test_xss_safe_rendering_no_innerhtml_or_eval(self):
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                    "Function(", "setTimeout(\"", "setTimeout('"):
            self.assertNotIn(bad, self.js, f"unsafe JS API found: {bad}")
        self.assertIn("textContent", self.js)
        self.assertIn("document.createTextNode", self.js)
        self.assertIn("createElementNS", self.js)
        self.assertNotIn("eval(", self.html)
        self.assertNotIn("eval(", self.css)

    def test_kicad_export_ui_honesty(self):
        # must mention DRC-not-release and not-for-fabrication semantics; no fabrication/Gerber claims
        self.assertIn("not_for_fabrication", self.js)
        self.assertIn("不构成制造放行", self.js + self.html)
        self.assertIn("DRC", self.js)
        self.assertIn("Gerber", self.html + self.js)
        self.assertNotIn("制造就绪", self.html + self.js)
        self.assertNotIn("fabrication ready", (self.html + self.js).lower())
        # report export shows only returned files
        self.assertIn("仅列出实际返回值", self.js)
        self.assertIn("不声称未列出的文件已生成", self.js)

    def test_optimization_ui_native_svg_no_external_chart_lib(self):
        for token in ("createElementNS", "SVG_NS", "viewBox", "Pareto", "chart-svg", "高精度复核"):
            self.assertIn(token, self.js)
        lowered = (self.html + self.js).lower()
        for lib in ("chart.js", "d3.min", "plotly", "echarts", "highcharts"):
            self.assertNotIn(lib, lowered)

    def test_project_form_fields_cover_key_parameters(self):
        for token in ("input_voltage_v", "output_voltage_v", "output_power_w", "frequency_hz", "winding.sequence",
                      "winding.foil_thickness_m", "core.material", "core.ae_m2", "core.gap_m", "vias.count",
                      "vias.finished_diameter_m", "vias.plating_m"):
            self.assertIn(token, self.js, f"project form missing key field {token}")
        for label in ("输入电压 Vin", "输出电压 Vout", "输出功率 Pout", "开关频率 f", "铜厚", "磁芯材料", "成品孔径"):
            self.assertIn(label, self.js, f"project form missing Chinese label {label}")
        self.assertIn("applyField", self.js)
        self.assertIn("renderProjectForm", self.js)
        self.assertIn("POST /api/project", self.html + self.js)

    def test_jobs_polling_and_controls(self):
        for token in ("startJobsPolling", "stopJobsPolling", "setInterval", "jobAction", "pause", "resume", "cancel",
                      "/api/jobs/", "/logs?after=", "jobAction('pause')", "jobAction('resume')", "jobAction('cancel')"):
            self.assertIn(token, self.js, f"jobs UI missing: {token}")
        self.assertIn('id="btn-job-pause"', self.html)
        self.assertIn('id="btn-job-resume"', self.html)
        self.assertIn('id="btn-job-cancel"', self.html)

    def test_solver_panels_submit_governed_jobs(self):
        for token in ("femm_sweep", "maxwell_case", "plecs_window", "allow_live", "submitSolverJob", "/api/existing",
                      "治理限制", "默认关闭"):
            self.assertIn(token, self.html + self.js, f"solver governance token missing: {token}")
        self.assertIn('id="femm-allow-live"', self.html)
        self.assertIn('id="maxwell-allow-live"', self.html)
        self.assertIn('id="plecs-allow-live"', self.html)
        self.assertIn('id="maxwell-stage"', self.html)

    # ---- CSS ----
    def test_css_brace_balance_and_responsive(self):
        self.assertEqual(self.css.count("{"), self.css.count("}"), "CSS braces unbalanced")
        self.assertGreaterEqual(self.css.count("@media"), 2, "responsive media queries required")
        for token in ("max-width", "grid-template-columns", ".sidebar", ".badge", ".preview-card", ".chart-svg",
                      ".progress-bar", ".result-card", ".table-wrap", ".hidden"):
            self.assertIn(token, self.css, f"CSS missing {token}")
        self.assertIn("prefers-reduced-motion", self.css)

    def test_visible_chinese_and_hardware_notice_in_every_panel_via_footer(self):
        # The persistent header/footer hardware notice is shown regardless of active panel.
        self.assertIn('id="hardware-badge"', self.html)
        self.assertIn("app-footer", self.html)
        self.assertIn("硬件 NOT_RELEASED", self.html)

    # ---- JS syntax ----
    def test_js_syntax_with_node_or_static_fallback(self):
        node = shutil.which("node")
        if node:
            env = dict(os.environ)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            proc = subprocess.run([node, "--check", str(JS_PATH)], capture_output=True, text=True, timeout=30, env=env)
            self.assertEqual(proc.returncode, 0, f"node --check failed:\n{proc.stdout}\n{proc.stderr}")
        else:
            self._static_js_balance_check(self.js)

    def _static_js_balance_check(self, src: str) -> None:
        """Fallback delimiter balance check ignoring strings, template literals and comments."""
        pairs = {")": "(", "]": "[", "}": "{"}
        stack: list[str] = []
        i = 0
        n = len(src)
        state = "code"
        template_depth = 0
        while i < n:
            ch = src[i]
            nxt = src[i + 1] if i + 1 < n else ""
            if state == "code":
                if ch == "/" and nxt == "/":
                    state = "line_comment"; i += 2; continue
                if ch == "/" and nxt == "*":
                    state = "block_comment"; i += 2; continue
                if ch in ("'", '"'):
                    state = ch; i += 1; continue
                if ch == "`":
                    state = "template"; template_depth += 1; i += 1; continue
                if ch in "([{":
                    stack.append(ch)
                elif ch in ")]}":
                    if not stack or stack[-1] != pairs[ch]:
                        raise AssertionError(f"unbalanced JS delimiter {ch!r} at offset {i}")
                    stack.pop()
                i += 1
            elif state == "line_comment":
                if ch == "\n":
                    state = "code"
                i += 1
            elif state == "block_comment":
                if ch == "*" and nxt == "/":
                    state = "code"; i += 2; continue
                i += 1
            elif state in ("'", '"'):
                if ch == "\\":
                    i += 2; continue
                if ch == state:
                    state = "code"
                i += 1
            elif state == "template":
                if ch == "\\":
                    i += 2; continue
                if ch == "`":
                    template_depth -= 1
                    if template_depth <= 0:
                        state = "code"; template_depth = 0
                i += 1
        if state != "code":
            raise AssertionError(f"unterminated JS literal/comment state: {state}")
        self.assertEqual(stack, [], f"unbalanced JS delimiters: {stack}")


if __name__ == "__main__":
    unittest.main()
