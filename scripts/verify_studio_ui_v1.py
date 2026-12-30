"""Parent-side real browser verification of Studio V1 UI using Playwright (headless Chromium)."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from planarmag.studio.server import create_server
from planarmag.studio.service import ROOT, StudioService

OUT = ROOT / "artifacts" / "v1_studio" / "ui_screenshots"
OUT.mkdir(parents=True, exist_ok=True)


def main() -> int:
    service = StudioService()
    httpd = create_server(service, "127.0.0.1", 0)
    port = httpd.server_address[1]
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    summary = {"url": f"http://127.0.0.1:{port}/", "checks": {}, "console_errors": [], "page_errors": []}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=r"C:\Program Files\Google\Chrome\Application\chrome.exe")
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            page.on("console", lambda msg: summary["console_errors"].append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda err: summary["page_errors"].append(str(err)))
            page.goto(summary["url"], wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(2500)
            summary["checks"]["title"] = page.title()
            summary["checks"]["hardware_badge"] = page.locator("#hardware-badge").inner_text()
            summary["checks"]["nav_count"] = page.locator("button.nav-item").count()
            page.screenshot(path=str(OUT / "01_home.png"), full_page=False)

            # Geometry
            page.click('button.nav-item[data-panel="geometry"]')
            page.click("#btn-geometry")
            page.wait_for_selector("#geometry-previews img", timeout=90000)
            page.wait_for_timeout(1200)
            summary["checks"]["geometry_images"] = page.locator("#geometry-previews img").count()
            summary["checks"]["geometry_result_chars"] = len(page.locator("#result-geometry").inner_text())
            page.screenshot(path=str(OUT / "02_geometry.png"), full_page=False)

            # Theory
            page.click('button.nav-item[data-panel="theory"]')
            page.click("#btn-theory-all")
            page.wait_for_function("document.querySelector('#result-theory').innerText.length > 100", timeout=60000)
            page.wait_for_timeout(800)
            summary["checks"]["theory_result_chars"] = len(page.locator("#result-theory").inner_text())
            page.screenshot(path=str(OUT / "03_theory.png"), full_page=False)

            # Optimize
            page.click('button.nav-item[data-panel="optimize"]')
            page.click("#btn-optimize")
            page.wait_for_function("document.querySelector('#result-optimize').innerText.length > 100", timeout=180000)
            page.wait_for_timeout(1000)
            summary["checks"]["opt_result_chars"] = len(page.locator("#result-optimize").inner_text())
            summary["checks"]["opt_svg_count"] = page.locator("#pareto-chart svg").count()
            page.screenshot(path=str(OUT / "04_optimize.png"), full_page=False)

            # Export report
            page.click('button.nav-item[data-panel="export"]')
            page.click("#btn-export-report")
            page.wait_for_function("(document.querySelector('#result-report')?.innerText || '').length > 80", timeout=180000)
            page.wait_for_timeout(800)
            export_text = page.locator("#result-report").inner_text()
            summary["checks"]["export_has_report_md"] = "report.md" in export_text or "REPORT" in export_text.upper() or "EXPORTED" in export_text
            summary["checks"]["export_text_sample"] = export_text[:500]
            page.screenshot(path=str(OUT / "05_export.png"), full_page=False)

            # L4 template (if QA module ready) - must not crash if 501/not implemented
            page.click('button.nav-item[data-panel="l4"]')
            page.click("#btn-l4-template")
            page.wait_for_timeout(1800)
            summary["checks"]["l4_text_sample"] = page.locator("#result-l4-template").inner_text()[:300]
            page.screenshot(path=str(OUT / "06_l4.png"), full_page=False)

            # Jobs page
            page.click('button.nav-item[data-panel="jobs"]')
            page.click("#btn-jobs-refresh")
            page.wait_for_timeout(1500)
            summary["checks"]["jobs_text_chars"] = len(page.locator("#jobs-list").inner_text()) if page.locator("#jobs-list").count() else len(page.locator("body").inner_text())
            page.screenshot(path=str(OUT / "07_jobs.png"), full_page=False)
            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
        service.close()
    summary["ok"] = not summary["console_errors"] and not summary["page_errors"] and summary["checks"].get("geometry_images", 0) >= 1
    (ROOT / "artifacts" / "v1_studio" / "logs" / "ui_parent_verify.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2)[:5000])
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
