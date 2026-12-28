#!/usr/bin/env python3
"""Collect publicly verifiable Steinmetz parameters (dataset v013).

Every Steinmetz coefficient written by this script is parsed at run time from
one of three primary manufacturer sources fetched over HTTPS.  Nothing is
typed in from memory; the SHA-256 and byte size of each static source are
stored in every record that comes from it.  Downloads live in a temporary
directory that is deleted before the script exits.

Sources
-------
1. Ferroxcube, "Steinmetz coefficients" workbook
   ``FXCStainmetzCoefficients.xls`` (linked from the official Design Tool page
   https://www.ferroxcube.com/en-global/design_tool/index).  Sheet
   "Loss Coefficients" prints Cm, x, y and the quadratic temperature factor
   for each material and frequency band.
2. TDK Corporation, "Mn-Zn Ferrite - Material characteristics",
   ``ferrite_material_characteristics_en.pdf``, edition 20261123 (22 pages),
   p. 6/22: PC95 series, printed k / alpha / beta per temperature together with
   the formula Pcv[kW/m^3] = k * Freq.[kHz]^alpha * B[mT]^beta and the
   calculation range 100-300 kHz, 50-200 mT.
3. TDK Ferrite Magnetic Design Tool (official online tool,
   https://tools.tdk-electronics.tdk.com/mdt/): tables "Steinmetz coefficients
   for material N87" for power losses versus T (f = 100 kHz, B = 100 mT) and
   versus f (B = 100 mT, T = 100 C).  The tool prints P_vsin, alpha and beta
   but not k; k is derived with the tool's own formula (see notes per row).

SI convention (planarmag.analytical.core_loss):
    P_v [W/m^3] = k_SI * f_hz**alpha * b_pk_t**beta
    k_SI = k * p_scale * f_scale**(-alpha) * b_scale**(-beta)
with p_scale = W/m^3 per reported power unit, f_scale = Hz per reported
frequency unit and b_scale = T per reported flux-density unit.

Development-time dependencies (not needed to read the dataset or run tests):
requests, xlrd (.xls workbook), PyMuPDF (fitz, PDF text).

Usage:
    python scripts/collect_core_loss_parameters.py
    python scripts/collect_core_loss_parameters.py --out <path> --retrieved-at 2026-12-28
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "datasets" / "core_loss" / "steinmetz_parameters_v013.jsonl"

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
    "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
    "Referer": "https://product.tdk.com/",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "same-origin",
    "Sec-CH-UA": '"Chromium";v="131", "Not_A Brand";v="24"',
    "Sec-CH-UA-Mobile": "?0",
    "Sec-CH-UA-Platform": '"Windows"',
}

FERROXCUBE_URL = "https://www.ferroxcube.com/upload/media/design/FXCStainmetzCoefficients.xls"
FERROXCUBE_PAGE_URL = "https://www.ferroxcube.com/en-global/design_tool/index"
FERROXCUBE_MATERIALS = ("3C90", "3C94", "3C95", "3C96", "3C98", "3F3", "3F4", "3F36")

TDK_MATERIAL_CHAR_URL = (
    "https://product.tdk.com/system/files/dam/doc/product/ferrite/ferrite/"
    "ferrite-core/catalog/ferrite_material_characteristics_en.pdf"
)
TDK_EDITION = "20261123"
TDK_PC95_TEMPS_C = (25, 60, 80, 100, 120, 140)
# PC95 column of the p.4/22 overview table "Unit volume core loss Pcv [kW/m3]
# 100kHz, 200mT" (used only as an in-document cross-check, not as dataset data).
TDK_PC95_OVERVIEW_PCV_KW_M3 = {25: 350.0, 60: 300.0, 100: 280.0, 120: 330.0}

MDT_BASE = "https://tools.tdk-electronics.tdk.com/mdt/index.php/"
MDT_N87_ID = "135"


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------


def _request(
    session: requests.Session,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    data: dict[str, str] | None = None,
    timeout: int = 90,
    attempts: int = 3,
) -> requests.Response:
    last = ""
    for attempt in range(1, attempts + 1):
        try:
            resp = session.request(method, url, headers=headers, data=data, timeout=timeout)
            if resp.status_code == 200:
                return resp
            last = f"HTTP {resp.status_code}"
        except requests.RequestException as exc:  # pragma: no cover - network dependent
            last = f"{type(exc).__name__}: {exc}"
        if attempt < attempts:
            time.sleep(2.0 * attempt)
    raise RuntimeError(f"request failed for {url}: {last}")


def _download(tmpdir: str, name: str, url: str, headers: dict[str, str], magic: bytes) -> tuple[Path, str, int, str]:
    session = requests.Session()
    resp = _request(session, "GET", url, headers=headers)
    content = resp.content
    if not content.startswith(magic):
        raise RuntimeError(f"{url} did not return the expected binary format (got {content[:16]!r})")
    sha = hashlib.sha256(content).hexdigest()
    path = Path(tmpdir) / name
    path.write_bytes(content)
    return path, sha, len(content), resp.url


# ---------------------------------------------------------------------------
# 1. Ferroxcube workbook
# ---------------------------------------------------------------------------


def _tf(ct2: float, ct1: float, ct0: float, t_c: float) -> float:
    return ct2 * t_c * t_c - ct1 * t_c + ct0


def _ferroxcube_pv_kw_m3(row: dict[str, float], f_hz: float, b_t: float, t_c: float) -> float:
    """Vendor formula: Pv[mW/cm^3] = Cm*f[Hz]^x*B[T]^y*(ct2*T^2-ct1*T+ct0)/1000."""
    tf = _tf(row["ct2"], row["ct1"], row["ct0"], t_c)
    return row["Cm"] * f_hz ** row["x"] * b_t ** row["y"] * tf / 1000.0


def collect_ferroxcube(tmpdir: str, retrieved_at: str) -> list[dict[str, Any]]:
    import xlrd  # development-time dependency

    path, sha, size, _ = _download(tmpdir, "FXCStainmetzCoefficients.xls", FERROXCUBE_URL, BROWSER_HEADERS, b"\xd0\xcf\x11\xe0")

    wb = xlrd.open_workbook(str(path))
    sh = wb.sheet_by_name("Loss Coefficients")
    # Verify the unit convention used by the sheet's own calculation cells
    # (L2="Freq", P2=200000 Hz; L3="B", P3=0.15 T; L4="T", P4=100 degC).
    if (sh.cell_value(1, 11), sh.cell_value(1, 15), sh.cell_value(1, 17)) != ("Freq", 200000.0, "(Sine signal)"):
        raise RuntimeError("Ferroxcube workbook: unexpected frequency/signal header (layout or units changed)")
    if (sh.cell_value(2, 11), sh.cell_value(2, 15)) != ("B", 0.15):
        raise RuntimeError("Ferroxcube workbook: unexpected flux-density header (expected B in T)")
    if (sh.cell_value(3, 11), sh.cell_value(3, 15)) != ("T", 100.0):
        raise RuntimeError("Ferroxcube workbook: unexpected temperature header (expected T in degC)")
    if str(sh.cell_value(3, 5)).strip() != "(f in Hz, B in T, T in deg C)":
        raise RuntimeError("Ferroxcube workbook: unit note cell F4 changed")

    raw_rows: list[dict[str, Any]] = []
    status_by_material: dict[str, str] = {}
    for r in range(6, sh.nrows):
        material = str(sh.cell_value(r, 0)).strip()
        status = str(sh.cell_value(r, 1)).strip()
        if material and status:
            status_by_material[material] = status
        if material not in FERROXCUBE_MATERIALS:
            continue
        cm = sh.cell_value(r, 4)
        if not isinstance(cm, float):
            continue
        vals = [sh.cell_value(r, c) for c in range(2, 10)]
        if not all(isinstance(v, float) for v in vals):
            raise RuntimeError(f"Ferroxcube workbook row {r + 1}: non-numeric coefficient cell")
        fmin, fmax, cm, x, y, ct2, ct1, ct0 = vals
        raw_rows.append(
            {
                "row": r + 1,
                "material": material,
                "status": status_by_material.get(material, ""),
                "fmin": fmin,
                "fmax": fmax,
                "Cm": cm,
                "x": x,
                "y": y,
                "ct2": ct2,
                "ct1": ct1,
                "ct0": ct0,
            }
        )
    expected_rows = {
        "3C90": 1,
        "3C94": 3,
        "3C95": 3,
        "3C96": 3,
        "3C98": 3,
        "3F3": 3,
        "3F4": 2,
        "3F36": 3,
    }
    for material, count in expected_rows.items():
        got = sum(1 for row in raw_rows if row["material"] == material)
        if got != count:
            raise RuntimeError(f"Ferroxcube workbook: expected {count} rows for {material}, found {got}")

    by_key = {(row["material"], row["row"]): row for row in raw_rows}
    # In-document cross-checks against material specification data sheets
    # (used only to word the caveat note; values parsed from the row itself).
    r390 = by_key[("3C90", 7)]
    r395 = by_key[("3C95", 17)]
    r3f3_100 = by_key[("3F3", 46)]
    r3f3_300 = by_key[("3F3", 47)]
    spot_notes = {
        ("3C90", 7): (
            "Spot check vs Ferroxcube 3C90 material specification (2008-09-01, p.2): formula gives "
            f"{_ferroxcube_pv_kw_m3(r390, 1e5, 0.2, 100.0):.0f} kW/m^3 at 100 kHz/200 mT/100 C (datasheet approx. 450) and "
            f"{_ferroxcube_pv_kw_m3(r390, 1e5, 0.1, 100.0):.0f} kW/m^3 at 100 kHz/100 mT/100 C (datasheet <=80); "
            "these official coefficients are noticeably higher than the 2008 datasheet values - source-reported fit, not independently validated."
        ),
        ("3C95", 17): (
            "Spot check vs Ferroxcube 3C95 material specification (2015-10-02, p.2): formula gives "
            f"{_ferroxcube_pv_kw_m3(r395, 1e5, 0.2, 25.0):.0f} kW/m^3 at 100 kHz/200 mT/25 C (datasheet approx. 350) and "
            f"{_ferroxcube_pv_kw_m3(r395, 1e5, 0.2, 100.0):.0f} kW/m^3 at 100 kHz/200 mT/100 C (datasheet approx. 290)."
        ),
        ("3F3", 46): (
            "Spot check vs Ferroxcube 3F3 material specification (2008-09-01, p.2): formula gives "
            f"{_ferroxcube_pv_kw_m3(r3f3_100, 1e5, 0.1, 100.0):.1f} kW/m^3 at 100 kHz/100 mT/100 C (datasheet <=80) and "
            f"{_ferroxcube_pv_kw_m3(r3f3_300, 4e5, 0.05, 100.0):.1f} kW/m^3 at 400 kHz/50 mT/100 C (datasheet <=150)."
        ),
    }
    remark = (
        "Workbook remarks text box (quoted, not numeric data): coefficients show typical performance on a non-stressed "
        "toroid T25/15/10; standard shapes perform slightly worse; eddy currents are not considered; results above "
        "1000 mW/cm^3 are not reliable; 3F4/3F45/3F46 coefficients are reliable up to 50 mT or up to 1000 mW/cm^3."
    )
    source_title = (
        "Ferroxcube Steinmetz coefficients (FXCStainmetzCoefficients.xls, linked from Ferroxcube Design Tool page "
        f"{FERROXCUBE_PAGE_URL}; document properties: created 2012-04-27, modified 2019-12-19)"
    )

    records: list[dict[str, Any]] = []
    for row in raw_rows:
        material = row["material"]
        row_no = row["row"]
        temp_c = 100.0  # sheet's default calculation temperature cell P4 = 100
        # 12 significant digits remove binary rounding noise (e.g. 1.65-3.1+2.45 -> 1.0).
        tf100 = float(f"{_tf(row['ct2'], row['ct1'], row['ct0'], temp_c):.12g}")
        k_si = float(f"{row['Cm'] * tf100:.12g}")
        fmax_rule = (
            f"sheet applies freq >= Freq min and freq < Freq max; f_min_hz/f_max_hz store the printed bounds "
            f"({row['fmin']:g} / {row['fmax']:g} Hz) unmodified"
        )
        b_max = 0.05 if material == "3F4" else None
        parts = [
            "Ferroxcube official Steinmetz workbook, sheet 'Loss Coefficients'.",
            "Vendor formula: Pv[mW/cm^3] = Cm * f[Hz]^x * B[T]^y * (ct2*T_c^2 - ct1*T_c + ct0) / 1000 "
            "(sheet formula cells: E*freq^F*flux^G*(H*temp^2-I*temp+J)/1000; header P6 'Pv (mw/cc)'; input/output cells P2=200000 Hz, P3=0.15 T, P4=100 C).",
            "Because 1 mW/cm^3 = 1 kW/m^3 = 1000 W/m^3, in SI: Pv[W/m^3] = k_SI * f[Hz]^alpha * B[T]^beta with "
            "k_SI(T_c) = Cm * (ct2*T_c^2 - ct1*T_c + ct0).",
            f"This row is evaluated at temp_c=100 C (the sheet's default P4 = 100): temperature factor = {tf100:.9g}, k_SI = Cm * factor = {k_si:.9g} W/m^3/(Hz^alpha*T^beta). "
            "k_value_as_reported is the printed Cm column (the temperature-polynomial prefactor).",
            f"Material status in sheet: '{row['status']}'. {fmax_rule}.",
        ]
        if (material, row_no) in spot_notes:
            parts.append(spot_notes[(material, row_no)])
        else:
            parts.append("No separate material-datasheet spot check was performed for this row in v013.")
        if row["fmax"] - row["fmin"] <= 1.0:
            parts.append(
                f"The printed segment [{row['fmin']:.0f}, {row['fmax']:.0f}) Hz is a single-point/extension segment "
                "(freq max = freq min + 1, so only the stated frequency is inside the sheet's test)."
            )
        if row["y"] < row["x"]:
            parts.append(
                "beta < alpha: the classical Steinmetz formula can still be evaluated, but "
                "planarmag.analytical.core_loss.steinmetz_k_to_igse_ki / iGSE require beta >= alpha and reject this row."
            )
        parts.append(remark)
        notes = " ".join(parts)

        records.append(
            {
                "record_id": f"ferroxcube_{material.lower()}_row{row_no}",
                "material": material,
                "manufacturer": "Ferroxcube",
                "k_value_as_reported": row["Cm"],
                "f_unit_as_reported": "Hz",
                "b_unit_as_reported": "T",
                "p_unit_as_reported": "mW/cm^3",
                "alpha": row["x"],
                "beta": row["y"],
                "k_value_SI_per_m3_Hz_T": k_si,
                "f_min_hz": row["fmin"],
                "f_max_hz": row["fmax"],
                "b_max_t": b_max,
                "temp_c": temp_c,
                "waveform": "sinusoidal",
                "source_url": FERROXCUBE_URL,
                "source_title": source_title,
                "source_page_or_table": (
                    f"sheet 'Loss Coefficients', row {row_no}: A=Material '{material}', B=Status '{row['status']}', "
                    f"C=Freq min {row['fmin']!r} Hz, D=Freq max {row['fmax']!r} Hz, E=Cm {row['Cm']!r}, "
                    f"F=x_1 {row['x']!r}, G=y_1 {row['y']!r}, H=Ct2_1 {row['ct2']!r}, I=Ct1_1 {row['ct1']!r}, "
                    f"J=Ct_1 {row['ct0']!r}; formula cells O{row_no}/P{row_no}"
                ),
                "retrieved_at": retrieved_at,
                "verification_status": "PRIMARY_MANUFACTURER_FILE_READ",
                "source_type": "manufacturer_file",
                "usage_note": (
                    "Research-only typical sinusoidal Steinmetz fit for L0/L1 estimates (non-stressed toroid, eddy currents "
                    "not considered); not a guaranteed limit and not for hardware release; validate within the source domain "
                    "before any design use."
                ),
                "license_note": (
                    "Ferroxcube-published official workbook linked from ferroxcube.com; copyright remains with Ferroxcube; "
                    "values cited with provenance for internal research use only - confirm redistribution terms before reuse."
                ),
                "source_sha256": sha,
                "source_size_bytes": size,
                "vendor_material_status": row["status"],
                "vendor_formula": "Pv[mW/cm^3] = Cm * f[Hz]^x * B[T]^y * (ct2*T_c^2 - ct1*T_c + ct0) / 1000",
                "k_si_formula": "k_SI(T_c) = Cm * (ct2*T_c^2 - ct1*T_c + ct0)   [Pv in W/m^3, f in Hz, B in T]",
                "temperature_factor": {
                    "model": "ct2*T_c^2 - ct1*T_c + ct0",
                    "ct0": row["ct0"],
                    "ct1": row["ct1"],
                    "ct2": row["ct2"],
                    "value_at_temp_c": tf100,
                },
                "notes": notes,
            }
        )
    return records


# ---------------------------------------------------------------------------
# 2. TDK "Mn-Zn Ferrite - Material characteristics" (PC95 series)
# ---------------------------------------------------------------------------


def collect_tdk_pc95(tmpdir: str, retrieved_at: str) -> list[dict[str, Any]]:
    import fitz  # PyMuPDF, development-time dependency

    path, sha, size, _final_url = _download(
        tmpdir, "tdk_ferrite_material_characteristics_en.pdf", TDK_MATERIAL_CHAR_URL, BROWSER_HEADERS, b"%PDF"
    )
    doc = fitz.open(str(path))
    if len(doc) != 22:
        raise RuntimeError(f"TDK material characteristics PDF: expected 22 pages, got {len(doc)}")
    page_text = doc[5].get_text("text")
    page4_text = doc[3].get_text("text")
    if f"{TDK_EDITION} / ferrite_material_characteristics_en" not in page_text.replace("\n", " "):
        raise RuntimeError("TDK material characteristics PDF: edition marker 20261123 not found on p.6 (document updated?)")
    for needle in ("PC95 series for switching power supplies", "Steinmetz constant", "Test core: T20X5X10"):
        if needle not in page_text:
            raise RuntimeError(f"TDK PC95 page 6: expected text missing: {needle!r}")
    m = re.search(r"Calculation range:\s*(\d+)\D+(\d+)\s*\[kHz\],\s*(\d+)\D+(\d+)\s*\[mT\]", page_text)
    if not m:
        raise RuntimeError("TDK PC95 page 6: calculation range line not parsed")
    f_lo_khz, f_hi_khz, b_lo_mt, b_hi_mt = (int(g) for g in m.groups())
    if (f_lo_khz, f_hi_khz, b_lo_mt, b_hi_mt) != (100, 300, 50, 200):
        raise RuntimeError(f"TDK PC95 page 6: unexpected calculation range {f_lo_khz}-{f_hi_khz} kHz, {b_lo_mt}-{b_hi_mt} mT")
    for needle in ("Pcv: Core loss [kW/m3]", "Freq.: Frequency [kHz]", "B: Magnetic flux density [mT]"):
        if needle not in page_text.replace("\n", " "):
            raise RuntimeError(f"TDK PC95 page 6: unit declaration missing: {needle!r}")
    # Units are declared with the order kW/m3, kHz, mT; the formula itself is
    # printed as "Pcv = k x Freq.^alpha x B^beta" (the alpha/beta glyphs are
    # extracted on separate lines, so the numeric table below is parsed instead).
    if "Pcv = k" not in page_text.replace("\n", " "):
        raise RuntimeError("TDK PC95 page 6: printed formula not found")

    block = re.search(r"\nPC95\s*\nk\s*\n(.*?)(?:Material\s*\nConstans|\nPEL95\b)", page_text, flags=re.S)
    if not block:
        raise RuntimeError("TDK PC95 page 6: PC95 constant block not found")
    tokens = re.findall(r"\d+\.\d+E[-+]\d+|\d+\.\d+", block.group(1))
    if len(tokens) != 18:
        raise RuntimeError(f"TDK PC95 page 6: expected 18 constants after 'PC95 k', got {len(tokens)}")
    k_vals = [float(t) for t in tokens[0:6]]
    a_vals = [float(t) for t in tokens[6:12]]
    b_vals = [float(t) for t in tokens[12:18]]
    expected_k = [1.032e-06, 2.003e-07, 6.871e-08, 2.735e-08, 2.843e-08, 4.174e-08]
    expected_a = [1.587, 1.746, 1.836, 1.903, 1.907, 1.897]
    expected_b = [2.333, 2.455, 2.552, 2.664, 2.684, 2.653]
    if k_vals != expected_k or a_vals != expected_a or b_vals != expected_b:
        raise RuntimeError("TDK PC95 page 6: parsed constants differ from the values read on 2026-12-28; re-verify the PDF")

    # Cross-check only: the PC95 column of the p.4/22 overview table
    # ("Unit volume core loss Pcv [kW/m3] 100kHz, 200mT": 25 C 350, 60 C 300,
    # 100 C 280, 120 C 330) is quoted as text in the notes; it is not dataset data.
    flat_page4 = " ".join(page4_text.split())
    for temp_c, ref in TDK_PC95_OVERVIEW_PCV_KW_M3.items():
        if f"{temp_c}°C {ref:.0f} " not in flat_page4 + " ":
            raise RuntimeError(f"TDK material characteristics PDF p.4: PC95 overview reference {temp_c} C/{ref:.0f} not found")

    source_title = (
        "TDK Corporation, 'Mn-Zn Ferrite - Material characteristics' (ferrite_material_characteristics_en.pdf, "
        f"edition {TDK_EDITION}, November 2026, 22 pages)"
    )
    records: list[dict[str, Any]] = []
    for i, temp_c in enumerate(TDK_PC95_TEMPS_C):
        k_val, alpha, beta = k_vals[i], a_vals[i], b_vals[i]
        k_si = k_val * 1000.0 ** (1.0 + beta - alpha)
        p_check = k_val * (100.0 ** alpha) * (200.0 ** beta)  # kW/m^3 at 100 kHz, 200 mT
        text = [
            "TDK Corporation 'Mn-Zn Ferrite - Material characteristics', p. 6/22, 'PC95 series for switching power supplies - Steinmetz constant', "
            f"PC95 table column {temp_c} °C.",
            "Printed formula: Pcv[kW/m^3] = k * Freq.[kHz]^alpha * B[mT]^beta. Printed calculation range: 100-300 kHz, 50-200 mT; test core T20X5X10; "
            "TDK notes that outside the range the difference from measured values may increase and that calculated values are reference values only.",
            f"SI conversion: k_SI = k * 1000^(1 + beta - alpha) = {k_si:.9g} W/m^3/(Hz^alpha*T^beta) "
            "(P[W/m^3] = 1000*Pcv[kW/m^3], f[Hz] = 1000*Freq.[kHz], B[T] = B[mT]/1000).",
        ]
        if temp_c in TDK_PC95_OVERVIEW_PCV_KW_M3:
            ref = TDK_PC95_OVERVIEW_PCV_KW_M3[temp_c]
            rel = (p_check - ref) / ref * 100.0
            text.append(
                f"Cross-check: these constants give {p_check:.1f} kW/m^3 at 100 kHz/200 mT/{temp_c} C vs "
                f"{ref:.0f} kW/m^3 in the same document's p.4/22 overview table ({rel:+.1f}%) - reference fit, not an exact reproduction."
            )
        else:
            text.append(
                f"Cross-check: these constants give {p_check:.1f} kW/m^3 at 100 kHz/200 mT/{temp_c} C "
                f"(p.4/22 overview table lists no {temp_c} C value for PC95)."
            )
        records.append(
            {
                "record_id": f"tdk_pc95_{temp_c}c",
                "material": "PC95",
                "manufacturer": "TDK Corporation",
                "k_value_as_reported": k_val,
                "f_unit_as_reported": "kHz",
                "b_unit_as_reported": "mT",
                "p_unit_as_reported": "kW/m^3",
                "alpha": alpha,
                "beta": beta,
                "k_value_SI_per_m3_Hz_T": k_si,
                "f_min_hz": float(f_lo_khz * 1000),
                "f_max_hz": float(f_hi_khz * 1000),
                "b_max_t": b_hi_mt / 1000.0,
                "temp_c": float(temp_c),
                "waveform": "sinusoidal",
                "source_url": TDK_MATERIAL_CHAR_URL,
                "source_title": source_title,
                "source_page_or_table": (
                    f"p. 6/22, 'PC95 series for switching power supplies - Steinmetz constant', table row PC95, column {temp_c} °C "
                    f"(calculation range {f_lo_khz}-{f_hi_khz} kHz, {b_lo_mt}-{b_hi_mt} mT; test core T20X5X10)"
                ),
                "retrieved_at": retrieved_at,
                "verification_status": "PRIMARY_DATASHEET_READ",
                "source_type": "manufacturer_datasheet",
                "usage_note": (
                    "Research-only manufacturer reference values for sinusoidal core loss (L0/L1 estimates) within the printed "
                    "calculation range 100-300 kHz, 50-200 mT, 25-140 C; TDK states calculated values are reference values only; "
                    "not for hardware release."
                ),
                "license_note": (
                    "TDK Corporation material characteristics PDF; copyright remains with TDK Corporation; values cited with "
                    "provenance for internal research use only - confirm TDK terms before redistribution."
                ),
                "source_sha256": sha,
                "source_size_bytes": size,
                "source_edition": TDK_EDITION,
                "manufacturer_formula": "Pcv[kW/m^3] = k * Freq.[kHz]^alpha * B[mT]^beta",
                "k_si_formula": "k_SI = k * 1000^(1 + beta - alpha)",
                "calculation_range_hz": [float(f_lo_khz * 1000), float(f_hi_khz * 1000)],
                "calculation_range_b_t": [b_lo_mt / 1000.0, b_hi_mt / 1000.0],
                "test_core": "T20X5X10",
                "notes": " ".join(text),
            }
        )
    return records


# ---------------------------------------------------------------------------
# 3. TDK Ferrite Magnetic Design Tool (online) - N87
# ---------------------------------------------------------------------------


def _parse_mdt_tables(html: str) -> list[tuple[str, list[list[str]]]]:
    tables: list[tuple[str, list[list[str]]]] = []
    for m in re.finditer(r"<h4[^>]*>(.*?)</h4>\s*<table[^>]*>(.*?)</table>", html, flags=re.S | re.I):
        title = " ".join(re.sub(r"<[^>]+>", " ", m.group(1)).split())
        if "steinmetz coefficients" not in title.lower():
            continue
        rows: list[list[str]] = []
        for r in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(2), flags=re.S | re.I):
            cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, flags=re.S | re.I)
            cells = [" ".join(re.sub(r"<[^>]+>", " ", c).split()) for c in cells]
            if cells:
                rows.append(cells)
        tables.append((title, rows))
    return tables


def _mdt_query(page: str, form: str, extra: dict[str, str]) -> tuple[str, str, str, int]:
    session = requests.Session()
    url = MDT_BASE + page
    _request(session, "GET", url, headers=BROWSER_HEADERS, timeout=60)
    data = {
        f"{form}[cbMaterial]": MDT_N87_ID,
        f"{form}[rgParam]": "0",
        f"{form}[ok]": "",
    }
    for key, value in extra.items():
        data[f"{form}[{key}]"] = value
    resp = _request(session, "POST", url, headers=BROWSER_HEADERS, data=data, timeout=60)
    html = resp.text
    return url, html, hashlib.sha256(html.encode("utf-8")).hexdigest(), len(html.encode("utf-8"))


def _parse_n87_table(html: str, table_index: int, expected_title_fragment: str) -> tuple[str, list[tuple[float, float, float, float]]]:
    tables = _parse_mdt_tables(html)
    if len(tables) <= table_index:
        raise RuntimeError("TDK MDT: Steinmetz table not found in response")
    title, rows = tables[table_index]
    if expected_title_fragment not in title or "N87" not in title:
        raise RuntimeError(f"TDK MDT: unexpected table title {title!r}")
    header = [c.replace(" ", "") for c in rows[0]]
    if not ("Pvsin[kW/m3]" in header and "α[-]" in header and "β[-]" in header):
        raise RuntimeError(f"TDK MDT: unexpected header {rows[0]!r}")
    parsed: list[tuple[float, float, float, float]] = []
    for cells in rows[1:]:
        if len(cells) != 4:
            raise RuntimeError(f"TDK MDT: unexpected row {cells!r}")
        parsed.append(tuple(float(c) for c in cells))  # type: ignore[arg-type]
    return title, parsed


def collect_tdk_n87(retrieved_at: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []

    # --- Table A: power losses versus T at f = 100 kHz, B = 100 mT ---------
    url_t, html_t, sha_t, size_t = _mdt_query("pl_temp", "pv_temp", {"cbFirst": "100", "cbSecond": "100"})
    title_t, rows_t = _parse_n87_table(html_t, 0, "f = 100 kHz and B = 100 mT")
    if len(rows_t) != 9 or [r[0] for r in rows_t] != [40, 50, 60, 70, 80, 90, 100, 110, 120]:
        raise RuntimeError(f"TDK MDT pl_temp table: unexpected temperature rows {[r[0] for r in rows_t]}")
    f_b_khz, b_m_mt = 100.0, 100.0
    for t_c, pv, alpha, beta in rows_t:
        k_src = pv / (f_b_khz ** alpha * b_m_mt ** beta)  # kW/m^3 / (kHz^alpha * mT^beta)
        k_si = k_src * 1000.0 ** (1.0 + beta - alpha)
        notes = (
            "TDK Ferrite Magnetic Design Tool (official online MDT, page 'Power losses versus T'), "
            f"table '{title_t}', row T = {t_c:g} °C. "
            "MDT help formula: P_C = K_F * V_e * P_vsin * (f/f_b)^alpha * (B/B_m)^beta "
            "(P_vsin in kW/m^3, f_b in kHz, B_m in mT, T in °C). "
            "TDK MDT prints P_vsin, alpha and beta but not k, so k_value_as_reported is null; "
            f"k_src = P_vsin / (f_b^alpha * B_m^beta) = {k_src:.6g} kW/m^3/(kHz^alpha*mT^beta) and "
            f"k_SI = k_src * 1000^(1 + beta - alpha) = {k_si:.6g} W/m^3/(Hz^alpha*T^beta). "
            f"Local coefficients at the reference operating point f_b = {f_b_khz:g} kHz, B_m = {b_m_mt:g} mT, T = {t_c:g} °C; "
            "no validity range is published for these local exponents. "
            "Returned table covers T = 40-120 °C (the tool offers this N87 table at f = 100 kHz, B = 100 mT)."
        )
        if t_c == 100.0:
            notes += " This row is identical to the pl_freq row f = 100 kHz (50.7 / 1.8392 / 2.7726), which is stored once (here)."
        records.append(
            {
                "record_id": f"tdk_n87_mdt_ftemp_f100k_b100m_t{t_c:g}c",
                "material": "N87",
                "manufacturer": "TDK Electronics (EPCOS)",
                "k_value_as_reported": None,
                "f_unit_as_reported": "kHz",
                "b_unit_as_reported": "mT",
                "p_unit_as_reported": "kW/m^3",
                "alpha": alpha,
                "beta": beta,
                "k_value_SI_per_m3_Hz_T": k_si,
                "f_min_hz": None,
                "f_max_hz": None,
                "b_max_t": None,
                "temp_c": float(t_c),
                "waveform": "sinusoidal",
                "source_url": url_t,
                "source_title": (
                    "TDK Ferrite Magnetic Design Tool (online), 'Power losses versus T' - "
                    f"'{title_t}'"
                ),
                "source_page_or_table": (
                    f"table row T = {t_c:g} °C; POST query pl_temp: cbMaterial=135 (N87), rgParam=0 (Pl/V [kW/m3]), "
                    "cbFirst=100 (f in kHz), cbSecond=100 (B in mT), ok"
                ),
                "retrieved_at": retrieved_at,
                "verification_status": "PRIMARY_MANUFACTURER_TOOL_READ",
                "source_type": "manufacturer_tool",
                "usage_note": (
                    "Research-only local Steinmetz coefficients printed by the official TDK MDT at a reference operating point; "
                    "no validity range is published for the local exponents; not for hardware release; do not extrapolate away "
                    "from the reference point."
                ),
                "license_note": (
                    "Output table of TDK's official online Ferrite Magnetic Design Tool (footer: (c) 2026 TDK Electronics AG, "
                    "Terms of usage); values cited with provenance for internal research use only - confirm TDK terms before reuse."
                ),
                "reference_f_hz": f_b_khz * 1000.0,
                "reference_b_t": b_m_mt / 1000.0,
                "reference_pv_kw_per_m3": pv,
                "k_value_derived_source_units": k_src,
                "k_si_formula": "k_src = P_vsin/(f_b[kHz]^alpha * B_m[mT]^beta); k_SI = k_src * 1000^(1 + beta - alpha)",
                "manufacturer_tool_formula": "P_C = K_F * V_e * P_vsin * (f/f_b)^alpha * (B/B_m)^beta",
                "mdt_response_sha256": sha_t,
                "mdt_response_size_bytes": size_t,
                "notes": notes,
            }
        )

    # --- Table B: power losses versus f at B = 100 mT, T = 100 °C ----------
    url_f, html_f, sha_f, size_f = _mdt_query("pl_freq", "pv_freq", {"cbFirst": "100", "cbSecond": "100"})
    title_f, rows_f = _parse_n87_table(html_f, 0, "B = 100 mT and T = 100 °C")
    expected_f = [25, 50, 100, 200, 300, 500]
    if [r[0] for r in rows_f] != expected_f:
        raise RuntimeError(f"TDK MDT pl_freq table: unexpected frequency rows {[r[0] for r in rows_f]}")
    duplicate = [r for r in rows_f if r[0] == 100.0][0]
    anchor = [r for r in rows_t if r[0] == 100.0][0]
    if [round(v, 6) for v in duplicate[1:]] != [round(v, 6) for v in anchor[1:]]:
        raise RuntimeError("TDK MDT: pl_freq f=100 kHz row differs from pl_temp T=100 C row")
    for f_khz, pv, alpha, beta in rows_f:
        if f_khz == 100.0:
            continue  # identical to pl_temp T=100 C row, stored once
        f_b_khz, b_m_mt, t_c = f_khz, 100.0, 100.0
        k_src = pv / (f_b_khz ** alpha * b_m_mt ** beta)
        k_si = k_src * 1000.0 ** (1.0 + beta - alpha)
        notes = (
            "TDK Ferrite Magnetic Design Tool (official online MDT, page 'Power losses versus frequency'), "
            f"table '{title_f}', row f = {f_khz:g} kHz. "
            "MDT help formula: P_C = K_F * V_e * P_vsin * (f/f_b)^alpha * (B/B_m)^beta "
            "(P_vsin in kW/m^3, f_b in kHz, B_m in mT, T in °C). "
            "TDK MDT prints P_vsin, alpha and beta but not k, so k_value_as_reported is null; "
            f"k_src = P_vsin / (f_b^alpha * B_m^beta) = {k_src:.6g} kW/m^3/(kHz^alpha*mT^beta) and "
            f"k_SI = k_src * 1000^(1 + beta - alpha) = {k_si:.6g} W/m^3/(Hz^alpha*T^beta). "
            f"Local coefficients at the reference operating point f_b = {f_b_khz:g} kHz, B_m = {b_m_mt:g} mT, T = {t_c:g} °C; "
            "no validity range is published for these local exponents. "
            "Returned table covers f = 25-500 kHz at B = 100 mT, T = 100 °C (alpha is constant 1.8392 across these rows; beta varies with f)."
        )
        records.append(
            {
                "record_id": f"tdk_n87_mdt_ffreq_b100m_t100c_f{f_khz:g}k",
                "material": "N87",
                "manufacturer": "TDK Electronics (EPCOS)",
                "k_value_as_reported": None,
                "f_unit_as_reported": "kHz",
                "b_unit_as_reported": "mT",
                "p_unit_as_reported": "kW/m^3",
                "alpha": alpha,
                "beta": beta,
                "k_value_SI_per_m3_Hz_T": k_si,
                "f_min_hz": None,
                "f_max_hz": None,
                "b_max_t": None,
                "temp_c": float(t_c),
                "waveform": "sinusoidal",
                "source_url": url_f,
                "source_title": (
                    "TDK Ferrite Magnetic Design Tool (online), 'Power losses versus frequency' - "
                    f"'{title_f}'"
                ),
                "source_page_or_table": (
                    f"table row f = {f_khz:g} kHz; POST query pl_freq: cbMaterial=135 (N87), rgParam=0 (Pl/V [kW/m3]), "
                    "cbFirst=100 (B in mT), cbSecond=100 (T in degC), ok"
                ),
                "retrieved_at": retrieved_at,
                "verification_status": "PRIMARY_MANUFACTURER_TOOL_READ",
                "source_type": "manufacturer_tool",
                "usage_note": (
                    "Research-only local Steinmetz coefficients printed by the official TDK MDT at a reference operating point; "
                    "no validity range is published for the local exponents; not for hardware release; do not extrapolate away "
                    "from the reference point."
                ),
                "license_note": (
                    "Output table of TDK's official online Ferrite Magnetic Design Tool (footer: (c) 2026 TDK Electronics AG, "
                    "Terms of usage); values cited with provenance for internal research use only - confirm TDK terms before reuse."
                ),
                "reference_f_hz": f_b_khz * 1000.0,
                "reference_b_t": b_m_mt / 1000.0,
                "reference_pv_kw_per_m3": pv,
                "k_value_derived_source_units": k_src,
                "k_si_formula": "k_src = P_vsin/(f_b[kHz]^alpha * B_m[mT]^beta); k_SI = k_src * 1000^(1 + beta - alpha)",
                "manufacturer_tool_formula": "P_C = K_F * V_e * P_vsin * (f/f_b)^alpha * (B/B_m)^beta",
                "mdt_response_sha256": sha_f,
                "mdt_response_size_bytes": size_f,
                "notes": notes,
            }
        )
    return records


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        for rec in records:
            handle.write(json.dumps(rec, ensure_ascii=False, allow_nan=False) + "\n")
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output JSONL path")
    parser.add_argument("--retrieved-at", default=_dt.date.today().isoformat(), help="retrieval date YYYY-MM-DD")
    args = parser.parse_args(argv)

    records: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="pmdos_coreloss_") as tmpdir:
        records.extend(collect_ferroxcube(tmpdir, args.retrieved_at))
        records.extend(collect_tdk_pc95(tmpdir, args.retrieved_at))
        records.extend(collect_tdk_n87(args.retrieved_at))

    out_path = Path(args.out)
    write_jsonl(out_path, records)
    materials = sorted({r["material"] for r in records})
    print(f"wrote {len(records)} records to {out_path}")
    print("materials:", ", ".join(materials))
    for rec in records:
        print(
            f"  {rec['record_id']}: alpha={rec['alpha']} beta={rec['beta']} "
            f"k_SI={rec['k_value_SI_per_m3_Hz_T']:.9g}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
