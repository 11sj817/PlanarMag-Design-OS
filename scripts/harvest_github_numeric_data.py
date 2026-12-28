#!/usr/bin/env python
"""Harvest small, permissively licensed public numeric reference data from GitHub.

Outputs (all under ``datasets/external/``):

* ``mkf_winding_loss_reference_v013.json`` -- planar/foil winding ``R_ac/R_dc`` reference
  points pinned in OpenMagnetics/MKF ``tests/TestWindingLosses.cpp`` (2D OMFEM values quoted
  by the test source), parsed line by line from the fetched source.
* ``mkf_sources/TestWindingLosses.h`` -- verbatim copy (<300 KB) of the MKF test header that
  defines the foil fixture configuration.
* ``mas_examples/*.json`` -- small wire/material/schema JSON files from PSMA/MAS (Apache-2.0),
  each wrapped in a PM-DOS provenance wrapper: the upstream JSON object is preserved unchanged
  as ``records[0]`` and the top-level fields carry source_url / commit / license / retrieved_at /
  upstream_sha256 / upstream_canonical_sha256 / usage (datasets/SCHEMA.md provenance contract).
* ``licenses/MKF-LICENSE.md``, ``licenses/MAS-LICENSE.md`` -- upstream license texts.
* ``README.md``, ``manifest_v013.json`` -- provenance, limitations and per-file hashes; the
  manifest itself carries top-level internal/source_url/usage/license provenance fields.

Policy
------
* Only MIT / Apache-2.0 / BSD-2-Clause sources are copied. GPL / unlicensed repositories are
  recorded in the research notes but never fetched or copied by this script.
* Every upstream file is read at a pinned commit via ``raw.githubusercontent.com``.
* Numbers in the MKF dataset are parsed from the fetched test source; none are typed by hand.
  If a parser expectation fails, the script aborts instead of writing partial data.
* Fixture JSONs (``tests/testData/*.json``) are downloaded to a temporary directory, parsed
  only for geometry/condition metadata and deleted. Their ``outputs`` are MKF snapshots and
  are never used as reference values.
* No token is read, printed or stored (all sources are public).

Usage
-----
    python scripts/harvest_github_numeric_data.py
    python -m unittest tests.test_external_datasets -v      # offline, read-only checks
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "datasets" / "external"
PROJECT_REPO_URL = "https://github.com/11sj817/PlanarMag-Design-OS"
WRAPPER_SCHEMA_VERSION = "pmdos-external-provenance-wrapper-v013"
DOC_REF = "docs/research/github_femm_loss_sources.md"

MKF = {
    "repo": "OpenMagnetics/MKF",
    "commit": "77c5c1149ac61f7981189b4bdfab683e1567d0b4",
    "license": "MIT",
    "license_path": "LICENSE.md",
    "copyright": "Copyright (c) 2023-2026 OpenMagnetics",
}
MAS = {
    "repo": "Power-Supply-Manufacturers-Association/MAS",
    "commit": "943e049fd51f17c55aaf1052dff1176b2cd43d5f",
    "license": "Apache-2.0",
    "license_path": "LICENSE.md",
}
FBW_NOTE = (
    "该仓库公开数据是矩阵变压器的 Ansys SolidLoss / LCR 扫频（对象不是平面箔片 coupon），"
    "本轮已由 MKF 参考表 + MAS 样例满足需求，且未实际下载，故不收录。"
)

# MAS files chosen for datasets/external/mas_examples/ (all < 200 KB).
MAS_FILES = [
    {
        "local": "mas_examples/foil_0.02_0.0001.json",
        "source_path": "samples/magnetic/wire/foil/foil_0.02_0.0001.json",
        "purpose": (
            "MAS foil wire sample: type=foil, conductingHeight nominal 0.02 m (foil width), "
            "conductingWidth nominal 0.0001 m (foil thickness), tolerances, bare coating."
        ),
    },
    {
        "local": "mas_examples/planar_wire_schema.json",
        "source_path": "schemas/magnetic/wire/planar.json",
        "purpose": (
            "MAS JSON Schema for wire type 'planar' (no planar wire sample JSON exists in MAS "
            "at the pinned commit): conductingWidth/conductingHeight/outerWidth/outerHeight, "
            "required conductingHeight."
        ),
    },
    {
        "local": "mas_examples/copper_wire_material.json",
        "source_path": "samples/magnetic/wire/material/copper.json",
        "purpose": (
            "MAS copper wire material sample: resistivity 1.678e-8 ohm*m at 20 C, temperature "
            "coefficient 0.004041 /K, relative permeability 0.999994, thermal conductivity table."
        ),
    },
    {
        "local": "mas_examples/rectangular_0.0014_0.004.json",
        "source_path": "samples/magnetic/wire/rectangular/rectangular_0.0014_0.004.json",
        "purpose": (
            "MAS rectangular wire sample (1.4 mm x 4 mm nominal, enamelled grade 1); MAS docs "
            "allow 'rectangular' for flat/PCB-trace conductors, so it complements foil/planar."
        ),
    },
]


# --------------------------------------------------------------------------------------
# Generic helpers
# --------------------------------------------------------------------------------------
def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def raw_url(repo: str, commit: str, path: str) -> str:
    return f"https://raw.githubusercontent.com/{repo}/{commit}/{path}"


def blob_url(repo: str, commit: str, path: str) -> str:
    return f"https://github.com/{repo}/blob/{commit}/{path}"


def fetch(url: str, timeout: int = 120) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "pmdos-harvest/0.1.3"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (pinned https URL)
        return resp.read()


def write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def write_json_atomic(path: Path, obj: Any) -> None:
    text = json.dumps(obj, indent=2, ensure_ascii=False) + "\n"
    write_bytes_atomic(path, text.encode("utf-8"))


def write_text_atomic(path: Path, text: str) -> None:
    write_bytes_atomic(path, text.encode("utf-8"))


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict):
        for key in ("nominal", "value"):
            if isinstance(value.get(key), (int, float)):
                return float(value[key])
    return None


# --------------------------------------------------------------------------------------
# Minimal C++ test-source parsing (no compilation, pure text extraction)
# --------------------------------------------------------------------------------------
_NUM = r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"
_CALL_RE = re.compile(r"(runJsonBasedAcToDcVsOmfemTest|runAcToDcVsOmfemTest)\s*\(")
_PAIR_RE = re.compile(r"\{\s*(" + _NUM + r")\s*,\s*(" + _NUM + r")\s*\}")


def _test_case_blocks(lines: list[str]) -> list[dict[str, Any]]:
    starts: list[tuple[int, str]] = []
    for i, ln in enumerate(lines, 1):
        m = re.match(r'\s*TEST_CASE\(\s*"([^"]+)"', ln)
        if m:
            starts.append((i, m.group(1)))
    blocks: list[dict[str, Any]] = []
    for idx, (start, name) in enumerate(starts):
        end = starts[idx + 1][0] - 1 if idx + 1 < len(starts) else len(lines)
        blocks.append({"name": name, "start": start, "end": end})
    return blocks


def _balanced(text: str, open_idx: int, opener: str, closer: str) -> tuple[str, int]:
    depth = 0
    in_str = False
    i = open_idx
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return text[open_idx + 1 : i], i
        i += 1
    raise ValueError(f"unbalanced {opener}{closer} starting at index {open_idx}")


def _split_top_level_with_spans(s: str) -> list[tuple[str, int]]:
    parts: list[tuple[int, int]] = []
    depth = 0
    in_str = False
    start = 0
    for i, ch in enumerate(s):
        if in_str:
            if ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append((start, i))
            start = i + 1
    parts.append((start, len(s)))
    out: list[tuple[str, int]] = []
    for a, b in parts:
        raw = s[a:b]
        stripped = raw.strip()
        lead = len(raw) - len(raw.lstrip())
        out.append((stripped, a + lead))
    return out


def _leading_comments(block_text: str, start_line: int) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for i, ln in enumerate(block_text.splitlines()[1:], start=1):
        s = ln.strip()
        if s.startswith("//"):
            out.append((start_line + i, s))
        else:
            break
    return out


def _case_comments(all_lines: list[str], block: dict[str, Any]) -> list[tuple[int, str]]:
    """Comments attached to a TEST_CASE: inside the block right after the TEST_CASE line,
    or (if none there) the contiguous // lines immediately above the TEST_CASE."""
    block_text = "\n".join(all_lines[block["start"] - 1 : block["end"]])
    inner = _leading_comments(block_text, block["start"])
    if inner:
        return inner
    out: list[tuple[int, str]] = []
    i = block["start"] - 2  # 0-based index of the line just above TEST_CASE
    while i >= 0 and all_lines[i].strip().startswith("//"):
        out.append((i + 1, all_lines[i].strip()))
        i -= 1
    out.reverse()
    return out


def _compress_lines(lines: list[int]) -> list[list[int]]:
    if not lines:
        return []
    lines = sorted(set(lines))
    ranges: list[list[int]] = [[lines[0], lines[0]]]
    for ln in lines[1:]:
        if ln == ranges[-1][1] + 1:
            ranges[-1][1] = ln
        else:
            ranges.append([ln, ln])
    return ranges


def _parse_vs_omfem_call(block_text: str, start_line: int) -> dict[str, Any]:
    matches = list(_CALL_RE.finditer(block_text))
    if len(matches) != 1:
        raise ValueError(f"expected exactly one *AcToDcVsOmfemTest call, found {len(matches)}")
    m = matches[0]
    body, end_idx = _balanced(block_text, m.end() - 1, "(", ")")
    args = _split_top_level_with_spans(body)
    texts = [a for a, _ in args]
    json_call = m.group(1) == "runJsonBasedAcToDcVsOmfemTest"
    if json_call:
        if len(texts) != 7:
            raise ValueError(f"runJsonBasedAcToDcVsOmfemTest expects 7 args, got {len(texts)}")
        fm = re.fullmatch(r'"([^"]+)"', texts[0])
        if not fm:
            raise ValueError(f"fixture literal not parsed: {texts[0]!r}")
        fixture = fm.group(1)
        temperature = float(texts[1])
        table_idx, tol_expr, fringing_arg = 2, texts[3], texts[4]
    else:
        if len(texts) != 6:
            raise ValueError(f"runAcToDcVsOmfemTest expects 6 args, got {len(texts)}")
        fixture = None
        temperature = None
        table_idx, tol_expr, fringing_arg = 1, texts[2], texts[3]
    table_text, table_rel = args[table_idx]
    if not (table_text.startswith("{{") and table_text.endswith("}}")):
        raise ValueError(f"table argument not recognised: {table_text[:60]!r}")
    table_abs = (m.end() - 1) + 1 + table_rel
    pairs: list[tuple[float, float, int]] = []
    for pm in _PAIR_RE.finditer(table_text):
        line = start_line + block_text[: table_abs + pm.start()].count("\n")
        pairs.append((float(pm.group(1)), float(pm.group(2)), line))
    if not pairs:
        raise ValueError("no {frequency, ratio} pairs parsed")
    call_start = start_line + block_text[: m.start()].count("\n")
    call_end = start_line + block_text[:end_idx].count("\n")
    return {
        "function": m.group(1),
        "fixture": fixture,
        "temperature_c": temperature,
        "tol_expr": tol_expr,
        "include_fringing": fringing_arg == "true",
        "pairs": pairs,
        "call_lines": [call_start, call_end],
        "table_lines": [pairs[0][2], pairs[-1][2]],
    }


def _resolve_tolerance(cpp_text: str, block_start_line: int, tol_expr: str) -> dict[str, Any]:
    ident = tol_expr.split("::")[-1]
    prefix = "\n".join(cpp_text.splitlines()[:block_start_line])
    ns_matches = list(re.finditer(r"^\s*namespace\s+(\w+)\s*\{", prefix, re.M))
    result: dict[str, Any] = {"expr": tol_expr, "identifier": ident, "relative": None, "namespace": None}
    if not ns_matches:
        return result
    ns = ns_matches[-1]
    result["namespace"] = ns.group(1)
    # Search the whole enclosing namespace segment (a constexpr may be declared after the TEST_CASE line,
    # as sixteenTurnsMaximumError is at line 1390 inside TestWindingLossesPlanar).
    rest = cpp_text[ns.end() :]
    nxt = re.search(r"^\s*namespace\s+\w+\s*\{", rest, re.M)
    seg = rest[: nxt.start()] if nxt else rest
    found = list(
        re.finditer(r"(?:constexpr\s+)?double\s+" + re.escape(ident) + r"\s*=\s*([0-9.]+)\s*;", seg)
    )
    if found:
        result["relative"] = float(found[-1].group(1))
    return result


def _find_initializer(block_text: str, marker: str) -> tuple[int, str]:
    idx = block_text.find(marker)
    if idx < 0:
        raise ValueError(f"declaration marker not found: {marker!r}")
    brace = block_text.find("{", idx + len(marker))
    if brace < 0:
        raise ValueError(f"initializer brace not found after {marker!r}")
    inner, _ = _balanced(block_text, brace, "{", "}")
    return brace, inner


def _line_at(block_text: str, start_line: int, index: int) -> int:
    return start_line + block_text[:index].count("\n")


def make_mas_provenance_wrapper(
    item: dict[str, str],
    raw_bytes: bytes,
    upstream: dict[str, Any],
    retrieved_at: str,
) -> tuple[bytes, dict[str, Any]]:
    """Wrap one verbatim MAS JSON object with PM-DOS provenance (datasets/SCHEMA.md).

    The wrapper is a validator-compatible JSON wrapper object: ``records`` holds exactly one
    element, the upstream JSON object unchanged, while the remaining top-level fields carry
    source_url / commit / license / retrieved_at / usage metadata that the record inherits.
    ``upstream_sha256`` hashes the raw downloaded bytes; ``upstream_canonical_sha256`` hashes
    ``records[0]`` canonically so tests can prove the payload was not altered offline.
    """
    url = raw_url(MAS["repo"], MAS["commit"], item["source_path"])
    canonical = json.dumps(
        upstream, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")
    upstream_sha = sha256_bytes(raw_bytes)
    canonical_sha = sha256_bytes(canonical)
    wrapper = {
        "schema_version": WRAPPER_SCHEMA_VERSION,
        "wrapper_note": (
            "PM-DOS provenance wrapper for a verbatim PSMA/MAS JSON file (datasets/SCHEMA.md provenance "
            "contract). records[0] is the upstream JSON object unchanged - delete every other top-level "
            "field to recover the upstream document. upstream_sha256 hashes the raw downloaded bytes "
            "(re-download from upstream_url to verify); upstream_canonical_sha256 hashes records[0] "
            "canonically so offline tests can prove the payload was not altered."
        ),
        "source_repo": MAS["repo"],
        "source_url": url,
        "upstream_url": blob_url(MAS["repo"], MAS["commit"], item["source_path"]),
        "source_path": item["source_path"],
        "commit": MAS["commit"],
        "license": MAS["license"],
        "license_file": "licenses/MAS-LICENSE.md",
        "usage": (
            "External reference data (field semantics / material constants); not an independent truth "
            f"source and not for hardware release: {item['purpose']}"
        ),
        "source_type": "external_reference_sample",
        "retrieved_at": retrieved_at,
        "upstream_bytes": len(raw_bytes),
        "upstream_sha256": upstream_sha,
        "upstream_canonical_sha256": canonical_sha,
        "status": "UNVERIFIED",
        "records": [upstream],
    }
    wrapper_bytes = (json.dumps(wrapper, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    meta = {
        "upstream_url": wrapper["upstream_url"],
        "upstream_sha256": upstream_sha,
        "upstream_bytes": len(raw_bytes),
        "upstream_canonical_sha256": canonical_sha,
    }
    return wrapper_bytes, meta


def _function_body(text: str, signature: str) -> tuple[str, int, int]:
    """Return (body_text, open_brace_line, close_brace_line) for a C++ function definition."""
    idx = text.find(signature)
    if idx < 0:
        raise ValueError(f"function signature not found: {signature!r}")
    brace = text.find("{", idx + len(signature) - 1)
    if brace < 0:
        raise ValueError(f"opening brace not found for {signature!r}")
    body, close_idx = _balanced(text, brace, "{", "}")
    open_line = 1 + text[:brace].count("\n")
    close_line = 1 + text[:close_idx].count("\n")
    return body, open_line, close_line


def _assert_body_tokens(
    body: str, open_brace_line: int, tokens: list[str], origin: str, *, require_unique: bool = False
) -> dict[str, int]:
    """Locate tokens inside a function body; braces line = line of '{', body starts right after it."""
    found: dict[str, int] = {}
    for token in tokens:
        idx = body.find(token)
        if idx < 0:
            raise ValueError(f"expected token not found in {origin}: {token!r}")
        if require_unique and body.find(token, idx + 1) >= 0:
            raise ValueError(f"expected token not unique in {origin}: {token!r}")
        found[token] = open_brace_line + body[:idx].count("\n")
    return found


# --------------------------------------------------------------------------------------
# MAS fixture summary (geometry / conditions only; outputs are ignored)
# --------------------------------------------------------------------------------------
def summarize_mas_fixture(j: dict[str, Any]) -> dict[str, Any]:
    mag = j.get("magnetic", {})
    core = mag.get("core", {}).get("functionalDescription", {})
    shape = core.get("shape") or {}
    material = core.get("material") or {}
    gapping = [
        {"type": g.get("type"), "length_m": g.get("length")} for g in (core.get("gapping") or [])
    ]
    coil = mag.get("coil", {})
    windings = []
    for w in coil.get("functionalDescription", []):
        wire = w.get("wire") or {}
        windings.append(
            {
                "name": w.get("name"),
                "numberTurns": w.get("numberTurns"),
                "numberParallels": w.get("numberParallels"),
                "wire": {
                    k: wire.get(k)
                    for k in ("type", "material", "name", "standard", "standardName")
                    if wire.get(k) is not None
                },
                "conducting_width_m": _num(wire.get("conductingWidth")),
                "conducting_height_m": _num(wire.get("conductingHeight")),
                "outer_width_m": _num(wire.get("outerWidth")),
                "outer_height_m": _num(wire.get("outerHeight")),
            }
        )
    turns = coil.get("turnsDescription") or []
    layers = coil.get("layersDescription") or []
    ops = (j.get("inputs") or {}).get("operatingPoints") or []
    op0 = ops[0] if ops else {}
    ambient = _num((op0.get("conditions") or {}).get("ambientTemperature"))
    first_turn = turns[0] if turns else {}
    return {
        "core": {
            "name": shape.get("name") if isinstance(shape, dict) else shape,
            "family": shape.get("family") if isinstance(shape, dict) else None,
            "material": material.get("name") if isinstance(material, dict) else material,
            "gapping": gapping,
        },
        "windings": windings,
        "n_layers": len(layers),
        "n_turns": len(turns),
        "first_turn_length_m": first_turn.get("length"),
        "first_turn_dimensions_m": first_turn.get("dimensions"),
        "first_turn_coordinates_m": first_turn.get("coordinates"),
        "ambient_temperature_c": ambient,
        "operating_points": [
            {
                "name": op.get("name"),
                "ambientTemperature": _num((op.get("conditions") or {}).get("ambientTemperature")),
                "excitations": [
                    {
                        "frequency_hz": e.get("frequency"),
                        "waveform_label": ((e.get("current") or {}).get("waveform") or {}).get("ancillaryLabel")
                        if isinstance((e.get("current") or {}).get("waveform"), dict)
                        else None,
                    }
                    for e in (op.get("excitationsPerWinding") or [])
                ],
            }
            for op in ops
        ],
        "has_outputs_snapshot": bool(j.get("outputs")),
    }


def _fmt_m(value: float | None, unit: str = "mm") -> str:
    if value is None:
        return "n/a"
    if unit == "mm":
        return f"{value * 1e3:g} mm"
    return f"{value * 1e6:g} um"


def format_fixture_geometry(summary: dict[str, Any]) -> str:
    core = summary["core"]
    gaps = (
        ", ".join(f"{g['type']} {_fmt_m(g['length_m'], 'um')}" for g in core["gapping"]) or "none"
    )
    parts = [f"core {core['name']} ({core['material']}); gapping: {gaps}"]
    for w in summary["windings"]:
        wire = w["wire"]
        std = " ".join(x for x in (wire.get("standard"), wire.get("standardName")) if x)
        parts.append(
            f"winding {w['name']}: {w['numberTurns']} turn(s) x {w['numberParallels']} parallel(s), "
            f"wire type {wire.get('type')} ({wire.get('material')}"
            f"{', ' + std if std else ''}; MAS conductingWidth {_fmt_m(w['conducting_width_m'])}, "
            f"conductingHeight {_fmt_m(w['conducting_height_m'])})"
        )
    dims = summary.get("first_turn_dimensions_m") or [None, None]
    parts.append(
        f"{summary['n_layers']} layer records, {summary['n_turns']} turn records; first turn "
        f"length {_fmt_m(summary.get('first_turn_length_m'))}, section {_fmt_m(dims[0])} x {_fmt_m(dims[1])}"
    )
    return "; ".join(parts)


# --------------------------------------------------------------------------------------
# MKF extraction
# --------------------------------------------------------------------------------------
def _make_point(
    *,
    case_id: str,
    test_case: str,
    wire_type: str,
    quantity: str,
    frequency_hz: float,
    ratio: float,
    geometry: str,
    conditions: str,
    source_line: int,
    source_kind: str,
    comment_ranges: list[list[int]],
    note: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    point: dict[str, Any] = {
        "case_id": case_id,
        "test_case": test_case,
        "wire_type": wire_type,
        "quantity": quantity,
        "frequency_hz": float(frequency_hz),
        "r_ac_over_r_dc": float(ratio),
        "geometry": geometry,
        "conditions": conditions,
        "source_file": "tests/TestWindingLosses.cpp",
        "source_line": int(source_line),
        "source_commit": MKF["commit"],
        "license": MKF["license"],
        "source_kind": source_kind,
        "comment_lines": comment_ranges,
        "note": note,
    }
    if extra:
        point.update(extra)
    return point


def _cond(
    temperature_c: float,
    *,
    fringing: bool,
    tolerance: dict[str, Any] | None,
    reference: str,
    extra: list[str] | None = None,
) -> str:
    parts = [
        f"temperature {temperature_c:g} C",
        "sinusoidal",
        f"include_fringing={str(fringing).lower()}",
    ]
    if extra:
        parts.extend(extra)
    tol = tolerance.get("relative") if tolerance else None
    if tol is not None:
        parts.append(f"test tolerance {tol * 100:g} % ({tolerance['identifier']})")
    else:
        parts.append("test tolerance n/a")
    parts.append(f"reference: {reference}")
    return "; ".join(parts)


def build_mkf_dataset(
    cpp_text: str,
    h_text: str,
    cpp_meta: dict[str, Any],
    h_meta: dict[str, Any],
    tmp_dir: Path,
) -> dict[str, Any]:
    lines = cpp_text.splitlines()
    blocks_list = _test_case_blocks(lines)
    blocks: dict[str, dict[str, Any]] = {}
    for b in blocks_list:
        if b["name"] in blocks:
            raise ValueError(f"duplicate TEST_CASE name: {b['name']}")
        blocks[b["name"]] = b

    fixtures_parsed: list[dict[str, Any]] = []

    def block_of(name: str) -> tuple[dict[str, Any], str, int]:
        if name not in blocks:
            raise ValueError(f"TEST_CASE not found: {name}")
        b = blocks[name]
        return b, "\n".join(lines[b["start"] - 1 : b["end"]]), b["start"]

    def load_fixture(fname: str) -> tuple[dict[str, Any], dict[str, Any]]:
        rel = f"tests/testData/{fname}"
        url = raw_url(MKF["repo"], MKF["commit"], rel)
        data = fetch(url)
        tmp_path = tmp_dir / fname
        tmp_path.write_bytes(data)
        try:
            parsed = json.loads(data.decode("utf-8"))
        finally:
            tmp_path.unlink(missing_ok=True)
        meta = {
            "path": rel,
            "source_url": url,
            "sha256": sha256_bytes(data),
            "size": len(data),
            "retained_copy": None,
            "use": "parsed for geometry/condition metadata only; outputs snapshot ignored; raw file deleted",
        }
        fixtures_parsed.append(meta)
        return summarize_mas_fixture(parsed), meta

    cases: list[dict[str, Any]] = []

    def add_case(
        *,
        case_id: str,
        test_case: str,
        wire_type: str,
        fixture: dict[str, Any] | None,
        geometry: dict[str, Any],
        geometry_summary: str,
        conditions: dict[str, Any],
        tolerance: dict[str, Any],
        reference: str,
        points: list[dict[str, Any]],
        provenance_extra: dict[str, Any] | None = None,
    ) -> None:
        b, bt, bstart = block_of(test_case)
        comments = _case_comments(lines, b)
        prov: dict[str, Any] = {
            "source_file": "tests/TestWindingLosses.cpp",
            "source_url": cpp_meta["source_url"],
            "source_sha256": cpp_meta["sha256"],
            "commit": MKF["commit"],
            "license": MKF["license"],
            "case_lines": [b["start"], b["end"]],
            "comment_lines": _compress_lines([ln for ln, _ in comments]),
            "source_comments": "\n".join(txt for _, txt in comments),
        }
        if provenance_extra:
            prov.update(provenance_extra)
        cases.append(
            {
                "case_id": case_id,
                "test_case": test_case,
                "wire_type": wire_type,
                "fixture": fixture,
                "geometry": geometry,
                "geometry_summary": geometry_summary,
                "conditions": conditions,
                "tolerance": tolerance,
                "reference": reference,
                "n_points": len(points),
                "provenance": prov,
                "points": points,
            }
        )

    def json_call_case(
        case_id: str,
        test_case: str,
        wire_type: str,
        reference: str,
        note: str,
        geometry_note: str | None = None,
    ) -> None:
        b, bt, bstart = block_of(test_case)
        call = _parse_vs_omfem_call(bt, bstart)
        if call["fixture"] is None:
            raise ValueError(f"{test_case}: expected a JSON fixture call")
        summary, fmeta = load_fixture(call["fixture"])
        comments = _case_comments(lines, b)
        comment_ranges = _compress_lines([ln for ln, _ in comments])
        tol = _resolve_tolerance(cpp_text, bstart, call["tol_expr"])
        if tol["relative"] is None:
            raise ValueError(f"{test_case}: tolerance {call['tol_expr']!r} not resolved")
        temp = float(call["temperature_c"])
        extra_cond = []
        amb = summary.get("ambient_temperature_c")
        if amb is not None and abs(amb - temp) > 1e-9:
            extra_cond.append(
                f"fixture ambientTemperature field is {amb:g} C but test passes {temp:g} C"
            )
        geom_summary = format_fixture_geometry(summary)
        if geometry_note:
            geom_summary = f"{geom_summary}; {geometry_note}"
        cond_text = _cond(
            temp,
            fringing=call["include_fringing"],
            tolerance=tol,
            reference=reference,
            extra=extra_cond,
        )
        points = [
            _make_point(
                case_id=case_id,
                test_case=test_case,
                wire_type=wire_type,
                quantity="winding",
                frequency_hz=freq,
                ratio=ratio,
                geometry=geom_summary,
                conditions=cond_text,
                source_line=line,
                source_kind="pinned_test_table",
                comment_ranges=comment_ranges,
                note=note,
                extra={"fixture_file": call["fixture"]},
            )
            for freq, ratio, line in call["pairs"]
        ]
        geometry = {
            "summary": geom_summary,
            "fixture_geometry": summary,
            "fixture_file": f"tests/testData/{call['fixture']}",
        }
        conditions = {
            "temperature_c": temp,
            "waveform": "sinusoidal",
            "include_fringing": call["include_fringing"],
            "fixture_ambient_temperature_c": amb,
            "tolerance": tol,
            "reference_solver": reference,
        }
        add_case(
            case_id=case_id,
            test_case=test_case,
            wire_type=wire_type,
            fixture=fmeta,
            geometry=geometry,
            geometry_summary=geom_summary,
            conditions=conditions,
            tolerance=tol,
            reference=reference,
            points=points,
            provenance_extra={"table_lines": call["table_lines"], "call_lines": call["call_lines"]},
        )

    # ---- Case 1: one-turn planar trace, fringing --------------------------------
    json_call_case(
        case_id="mkf_planar_one_turn_fringing",
        test_case="Test_Winding_Losses_One_Turn_Planar_Sinusoidal_Fringing",
        wire_type="planar",
        reference=(
            "2D OMFEM (per test comment): OMFEM-1588 build-efa5113 omfem_mas on the MAS exported by "
            "Debug_Martinez_Flat_Scorecard; ABT #2384 re-derived the pins from OMFEM a9e87fc field "
            "dumps, booking each element over its own length (L + 2*pi*u)/L. Comment also quotes "
            "equal-length OMFEM R_ac/R_dc 4.113..12.442..34.958 (older efa5113 pins 4.140..12.567..33.778)."
        ),
        note=(
            "Pinned reference (30 % band). Table values are own-length re-booked OMFEM field-dump "
            "references (ABT #2384); compare with PM-DOS only under the same length convention."
        ),
    )

    # ---- Cases 2-4: sixteen parallel planar traces -------------------------------
    json_call_case(
        case_id="mkf_planar_sixteen_turns_no_fringing",
        test_case="Test_Winding_Losses_Sixteen_Turns_Planar_Sinusoidal_No_Fringing",
        wire_type="planar",
        reference=(
            "2D OMFEM (per test comment): OMFEM-1588 build-efa5113 omfem_mas, 2D, each parallel its "
            "own body, on the MAS exported by Debug_Martinez_Flat_Scorecard at the fixture's own "
            "ambient temperature (22 C). Fixture has residual gaps only (no ground gap)."
        ),
        note="Pinned reference (35 % band, sixteenTurnsMaximumError). Fixture current is a 500 A-peak sine.",
    )
    json_call_case(
        case_id="mkf_planar_sixteen_turns_fringing_close",
        test_case="Test_Winding_Losses_Sixteen_Turns_Planar_Sinusoidal_Fringing_Close",
        wire_type="planar",
        reference=(
            "2D OMFEM (per test comment): OMFEM-1588 build-efa5113 omfem_mas, 2D, each parallel its "
            "own body, on the MAS exported by Debug_Martinez_Flat_Scorecard at the fixture's own "
            "ambient temperature (100 C); 3 mm subtractive gap + 5 um residual gaps."
        ),
        note="Pinned reference (30 % band). 16 parallel planar traces; Close variant (closer to the gap).",
    )
    json_call_case(
        case_id="mkf_planar_sixteen_turns_fringing_far",
        test_case="Test_Winding_Losses_Sixteen_Turns_Planar_Sinusoidal_Fringing_Far",
        wire_type="planar",
        reference=(
            "2D OMFEM (per test comment): OMFEM-1588 build-efa5113 omfem_mas, 2D, each parallel its "
            "own body, on the MAS exported by Debug_Martinez_Flat_Scorecard at the fixture's own "
            "ambient temperature (100 C); 3 mm subtractive gap + 5 um residual gaps."
        ),
        note="Pinned reference (30 % band). 16 parallel planar traces; Far variant.",
    )

    # ---- Case 5: WANG_STACKED planar stack (comment + INFO/CHECK pin) ------------
    tc = "Test_Winding_Losses_Wang_Stacked_Planar_Parallel_Stack_Vs_OMFEM"
    b, bt, bstart = block_of(tc)
    comments = _case_comments(lines, b)
    comment_ranges = _compress_lines([ln for ln, _ in comments])
    info_m = re.search(r'INFO\([^;]*OMFEM\s+([0-9]+(?:\.[0-9]+)?)"\);', bt)
    if not info_m:
        raise ValueError("Wang stacked: INFO OMFEM quote not found")
    omfem_ratio = float(info_m.group(1))
    bounds = re.findall(r"CHECK\(stacked ([<>]) ([0-9.]+) \* ([0-9.]+)\);", bt)
    if len(bounds) != 2 or any(abs(float(x[2]) - omfem_ratio) > 1e-9 for x in bounds):
        raise ValueError(f"Wang stacked: CHECK bounds do not bracket the quoted OMFEM ratio: {bounds}")
    lower_mult = float(next(mult for op, mult, _ in bounds if op == ">"))
    upper_mult = float(next(mult for op, mult, _ in bounds if op == "<"))
    freq_m = re.search(r"scale_time_to_frequency\(operatingPoint, (\d+), true\)", bt)
    temp_m = re.search(r"calculate_losses\(magnetic, operatingPoint, (\d+(?:\.\d+)?)\)", bt)
    if not freq_m or not temp_m:
        raise ValueError("Wang stacked: frequency/temperature tokens not found")
    wang_freq = float(freq_m.group(1))
    wang_temp = float(temp_m.group(1))
    wang_info_line = _line_at(bt, bstart, info_m.start())
    wang_comments_text = "\n".join(t for _, t in comments)
    if "16 stacked parallel planar traces" not in wang_comments_text:
        raise ValueError("Wang stacked: geometry comment changed")
    named_fixtures = sorted(set(re.findall(r'"([A-Za-z0-9_]+\.json)"', bt)))
    wang_geom = (
        "16 stacked parallel planar traces (20 x 0.209 mm, 0.1 mm slits) of one turn beside a 3 mm gap; "
        f"comment lines {comment_ranges}; fixture files named in the block: {', '.join(named_fixtures)}"
    )
    wang_ref = (
        f"2D OMFEM R_ac/R_dc quoted in test comment and INFO/CHECK (value {omfem_ratio:g} at {wang_freq:g} Hz)"
    )
    wang_cond = (
        f"temperature {wang_temp:g} C; sinusoidal; include_fringing=true; frequency {wang_freq:g} Hz; "
        f"CHECK bounds {lower_mult:g}x..{upper_mult:g}x of OMFEM {omfem_ratio:g}; reference: {wang_ref}"
    )
    wang_point = _make_point(
        case_id="mkf_planar_wang_stacked_16_traces_100khz",
        test_case=tc,
        wire_type="planar",
        quantity="winding",
        frequency_hz=wang_freq,
        ratio=omfem_ratio,
        geometry=wang_geom,
        conditions=wang_cond,
        source_line=wang_info_line,
        source_kind="test_info_pin_corroborated_by_check",
        comment_ranges=comment_ranges,
        note=(
            "Comment-only OMFEM quote (not a table): appears verbatim in the INFO string and in the "
            "CHECK bounds of the same block; 100 kHz value taken from the block's "
            "scale_time_to_frequency call."
        ),
    )
    add_case(
        case_id="mkf_planar_wang_stacked_16_traces_100khz",
        test_case=tc,
        wire_type="planar",
        fixture=None,
        geometry={"summary": wang_geom, "source": "leading comment of the TEST_CASE"},
        geometry_summary=wang_geom,
        conditions={"temperature_c": wang_temp, "frequency_hz": wang_freq, "reference_solver": wang_ref},
        tolerance={
            "expr": f"CHECK bounds {lower_mult:g}x .. {upper_mult:g}x OMFEM {omfem_ratio:g}",
            "relative": None,
            "identifier": "wang_stacked_band",
            "bounds_multiplier": {"lower": lower_mult, "upper": upper_mult},
        },
        reference=wang_ref,
        points=[wang_point],
    )

    # ---- Case 6: one-turn foil (config in TestWindingLosses.h) -------------------
    tc = "Test_Winding_Losses_One_Turn_Foil_Sinusoidal"
    b, bt, bstart = block_of(tc)
    call = _parse_vs_omfem_call(bt, bstart)
    comments = _case_comments(lines, b)
    comment_ranges = _compress_lines([ln for ln, _ in comments])
    tol = _resolve_tolerance(cpp_text, bstart, call["tol_expr"])
    if tol["relative"] is None:
        raise ValueError("one-turn foil: tolerance not resolved")
    cfg_body, cfg_line, cfg_end_line = _function_body(
        h_text, "inline TestConfig createOneTurnFoilSinusoidalConfig() {"
    )
    cfg_tokens = _assert_body_tokens(
        cfg_body,
        cfg_line,
        [
            "config.wireType = WireTypeClass::FOIL;",
            "config.temperature = 20;",
            "numberTurns({1});",
            "numberParallels({1});",
            "std::string shapeName = \"ETD 34/17/11\";",
            "wire.set_nominal_value_conducting_width(0.0001);",
            "wire.set_nominal_value_conducting_height(0.02);",
            "wire.set_number_conductors(1);",
            "wire.set_material(\"copper\");",
            "wire.set_type(WireType::FOIL);",
            "get_ground_gap(0.001)",
            "std::string coreMaterial = \"3C97\";",
        ],
        "tests/TestWindingLosses.h::createOneTurnFoilSinusoidalConfig",
        require_unique=True,
    )
    for tok in (
        "WaveformLabel waveform = WaveformLabel::SINUSOIDAL;",
        "double peakToPeak = 2 * 1.4142;",
        "double dutyCycle = 0.5;",
    ):
        if tok not in h_text:
            raise ValueError(f"TestConfig default token not found in TestWindingLosses.h: {tok!r}")
    foil_temp = 20.0
    foil_geom = (
        "core ETD 34/17/11 (3C97), 1 ground gap 1 mm (get_ground_gap(0.001)), 1 stack; "
        "1 turn x 1 parallel foil copper, conductingWidth 0.1 mm (thickness) x conductingHeight 20 mm "
        "(foil width), outer = conducting (no coating); fixture defined by "
        "tests/TestWindingLosses.h::createOneTurnFoilSinusoidalConfig() "
        f"(lines {cfg_line}-{cfg_end_line}, retained as mkf_sources/TestWindingLosses.h)"
    )
    foil_ref = (
        "2D OMFEM (per test comment): OMFEM-1588 build-efa5113 omfem_mas, 2D, on the MAS exported by "
        "Debug_Martinez_Flat_Scorecard at the config's 20 C; foil exported as a rectangular conductor of "
        "the same section (OMFEM cannot sweep FOIL); 1 mm ground gap beside the foil, fringing ON "
        "(test call overrides config includeFringing=false with true)."
    )
    foil_cond = _cond(
        foil_temp,
        fringing=call["include_fringing"],
        tolerance=tol,
        reference=foil_ref,
        extra=[
            "TestConfig defaults: sinusoidal, peakToPeak = 2*1.4142 A, dutyCycle 0.5, offset 0, "
            "magnetizingInductance 1e-3 H, mirroringDimension 1 (tests/TestWindingLosses.h lines 30-39)"
        ],
    )
    foil_points = [
        _make_point(
            case_id="mkf_foil_one_turn_gapped_fringing",
            test_case=tc,
            wire_type="foil",
            quantity="winding",
            frequency_hz=freq,
            ratio=ratio,
            geometry=foil_geom,
            conditions=foil_cond,
            source_line=line,
            source_kind="pinned_test_table",
            comment_ranges=comment_ranges,
            note="Pinned reference (30 % band) for 1 foil turn; test override includeFringing=true.",
            extra={"fixture_file": "config:createOneTurnFoilSinusoidalConfig"},
        )
        for freq, ratio, line in call["pairs"]
    ]
    add_case(
        case_id="mkf_foil_one_turn_gapped_fringing",
        test_case=tc,
        wire_type="foil",
        fixture=None,
        geometry={
            "summary": foil_geom,
            "config_symbol": "TestWindingLossesTestData::createOneTurnFoilSinusoidalConfig",
            "config_source_file": "tests/TestWindingLosses.h",
            "config_source_sha256": h_meta["sha256"],
            "config_lines": [cfg_line, cfg_end_line],
            "config_token_lines": {k: v for k, v in cfg_tokens.items()},
        },
        geometry_summary=foil_geom,
        conditions={"temperature_c": foil_temp, "include_fringing": call["include_fringing"], "tolerance": tol, "reference_solver": foil_ref},
        tolerance=tol,
        reference=foil_ref,
        points=foil_points,
        provenance_extra={"table_lines": call["table_lines"], "call_lines": call["call_lines"], "config_in": "tests/TestWindingLosses.h"},
    )

    # ---- Case 7: foil IH transformer (4-turn foil primary + litz secondary) ------
    tc = "Test_Winding_Losses_Foil_IH_Transformer_Vs_OMFEM"
    b, bt, bstart = block_of(tc)
    comments = _case_comments(lines, b)
    comment_ranges = _compress_lines([ln for ln, _ in comments])
    fm = re.search(r'get_test_data_path\(.*?"([^"]+\.json)"\)', bt)
    if not fm:
        raise ValueError("IH transformer: fixture name not found")
    ih_fixture = fm.group(1)
    summary, fmeta = load_fixture(ih_fixture)
    temp_m = re.search(r"double temperature = ([0-9.]+);", bt)
    if not temp_m:
        raise ValueError("IH transformer: temperature not found")
    ih_temp = float(temp_m.group(1))
    pin_m = re.search(
        r"CHECK_THAT\(foilFR, Catch::Matchers::WithinRel\(([0-9.]+), WindingLossesTestHelpers::maximumError\)\);",
        bt,
    )
    if not pin_m:
        raise ValueError("IH transformer: foilFR pin not found")
    ih_ratio = float(pin_m.group(1))
    ih_pin_line = _line_at(bt, bstart, pin_m.start())
    per_turn_m = re.search(r"\(per turn ([0-9.]+(?:\s*/\s*[0-9.]+)+)\)", bt)
    if not per_turn_m:
        raise ValueError("IH transformer: per-turn OMFEM list not found in comment")
    ih_per_turn = [float(x) for x in re.split(r"\s*/\s*", per_turn_m.group(1).strip())]
    if len(ih_per_turn) != 4:
        raise ValueError(f"IH transformer: expected 4 per-turn values, got {ih_per_turn}")
    ih_per_turn_line = _line_at(bt, bstart, per_turn_m.start())
    freq_m = re.search(r"clean sine \(operating point 1, (\d+) kHz, ([0-9.]+) C\)", "\n".join(t for _, t in comments))
    if not freq_m:
        raise ValueError("IH transformer: clean-sine frequency/temperature statement not found in comment")
    ih_freq = float(freq_m.group(1)) * 1e3
    ref_tol = _resolve_tolerance(cpp_text, bstart, "WindingLossesTestHelpers::maximumError")
    ih_ref = (
        "2D OMFEM (per test comment): OMFEM a9e87fc omfem_mas, 2D planar, litz secondary through its 2D "
        "litz model, on the MAS exported by Debug_Martinez_Flat_Scorecard (MF_OP=1, foil exported as a "
        "rectangular conductor of the same section); operating point 1 = clean sine, 40 kHz, 25 C."
    )
    ih_geom = format_fixture_geometry(summary) + (
        "; MAS foil convention: conductingHeight is foil width (33 mm), conductingWidth is foil thickness (0.4 mm); "
        f"fixture tests/testData/{ih_fixture}"
    )
    ih_cond_w = _cond(
        ih_temp,
        fringing=True,
        tolerance=ref_tol,
        reference=ih_ref,
        extra=["operating point index 1 ('Clean sine same RMS')", "source: comment line + CHECK pin"],
    )
    ih_points = [
        _make_point(
            case_id="mkf_foil_ih_transformer_40khz",
            test_case=tc,
            wire_type="foil",
            quantity="winding",
            frequency_hz=ih_freq,
            ratio=ih_ratio,
            geometry=ih_geom + "; winding Primary (foil, 4 turns x 1 parallel)",
            conditions=ih_cond_w,
            source_line=ih_pin_line,
            source_kind="test_check_pin",
            comment_ranges=comment_ranges,
            note="Foil primary winding R_ac/R_dc pinned in CHECK_THAT(foilFR, WithinRel(1.881, maximumError)); litz secondary (1.051) not collected (wire type litz).",
            extra={"fixture_file": ih_fixture, "winding": "Primary"},
        )
    ]
    for idx, val in enumerate(ih_per_turn):
        ih_points.append(
            _make_point(
                case_id="mkf_foil_ih_transformer_40khz",
                test_case=tc,
                wire_type="foil",
                quantity="per_turn",
                frequency_hz=ih_freq,
                ratio=val,
                geometry=ih_geom + f"; winding Primary (foil, 4 turns x 1 parallel), turn index {idx}",
                conditions=_cond(
                    ih_temp,
                    fringing=True,
                    tolerance=ref_tol,
                    reference=ih_ref,
                    extra=["operating point index 1 ('Clean sine same RMS')", "source: comment-only per-turn OMFEM list"],
                ),
                source_line=ih_per_turn_line,
                source_kind="test_comment_pin",
                comment_ranges=comment_ranges,
                note="Per-turn OMFEM R_ac/R_dc quoted in the TEST_CASE comment (no per-turn CHECK); order as listed (turn 0..3).",
                extra={"fixture_file": ih_fixture, "winding": "Primary", "turn_index": idx},
            )
        )
    add_case(
        case_id="mkf_foil_ih_transformer_40khz",
        test_case=tc,
        wire_type="foil",
        fixture=fmeta,
        geometry={"summary": ih_geom, "fixture_geometry": summary, "fixture_file": f"tests/testData/{ih_fixture}"},
        geometry_summary=ih_geom,
        conditions={
            "temperature_c": ih_temp,
            "frequency_hz": ih_freq,
            "operating_point_index": 1,
            "tolerance": ref_tol,
            "reference_solver": ih_ref,
        },
        tolerance=ref_tol,
        reference=ih_ref,
        points=ih_points,
        provenance_extra={"pin_lines": [ih_pin_line, ih_per_turn_line], "comment_per_turn": ih_per_turn},
    )

    # ---- E42 foil fixture tokens (shared by cases 8-11) --------------------------
    e42_build_body, e42_build_line, e42_build_end = _function_body(
        cpp_text, "static OpenMagnetics::Magnetic build_e42_flat_fixture(bool foil, bool gapped) {"
    )
    e42_build_tokens = _assert_body_tokens(
        e42_build_body,
        e42_build_line,
        [
            "numberTurns = {8};",
            "wire.set_nominal_value_conducting_width(0.0002);",
            "wire.set_nominal_value_conducting_height(0.02);",
            "wire.set_type(WireType::FOIL);",
            'std::string shapeName = "E 42/21/20";',
            "auto gapping = gapped ? OpenMagneticsTesting::get_ground_gap(0.001) : OpenMagneticsTesting::get_residual_gap();",
            'auto core = OpenMagneticsTesting::get_quick_core(shapeName, gapping, 1, "3C97");',
        ],
        "tests/TestWindingLosses.cpp::build_e42_flat_fixture",
    )
    e42_default_body, e42_default_line, e42_default_end = _function_body(
        cpp_text,
        "static std::pair<std::vector<double>, double> e42_foil_stack_default_resistance_factors(bool gapped, double frequency) {",
    )
    e42_default_tokens = _assert_body_tokens(
        e42_default_body,
        e42_default_line,
        [
            "create_quick_operating_point_only_current(frequency, 1e-3, 20, WaveformLabel::SINUSOIDAL, 2, 0.5, 0);",
            "settings.set_magnetic_field_mirroring_dimension(2);",
            "settings.set_magnetic_field_include_fringing(true);",
            "WindingLosses().calculate_losses(magnetic, inputs.get_operating_point(0), 20);",
        ],
        "tests/TestWindingLosses.cpp::e42_foil_stack_default_resistance_factors",
    )
    e42_tokens = {
        "build_e42_flat_fixture": {
            "function_lines": [e42_build_line, e42_build_end],
            "token_lines": e42_build_tokens,
        },
        "e42_foil_stack_default_resistance_factors": {
            "function_lines": [e42_default_line, e42_default_end],
            "token_lines": e42_default_tokens,
        },
    }
    e42_geom = (
        "E 42/21/20 core, 3C97, 1 stack; 8 foil turns x 1 parallel (8 foils 0.2 x 20 mm, spread and centred "
        "in the window) of copper foil 20 mm wide (conductingHeight) x 0.2 mm thick (conductingWidth), no "
        "coating, coil alignment SPREAD/CENTERED; gap: 1 mm ground gap when gapped=true else residual gaps "
        "only (build_e42_flat_fixture(true, gapped), lines 4714-4753). E42 foil stack default setup: "
        "2 A peak-to-peak sinusoid, 20 C, mirroring dimension 2, fringing on (lines 4811-4821)."
    )

    def e42_conditions(gapped: bool, freq: float, reference: str, extra: str | None = None) -> str:
        parts = [
            "temperature 20 C",
            "sinusoidal (2 A peak-to-peak)",
            "include_fringing=true",
            "mirroring dimension 2",
            f"gap={'1 mm ground gap' if gapped else 'residual gaps only'}",
            f"frequency {freq:g} Hz",
        ]
        if extra:
            parts.append(extra)
        parts.append(f"test tolerance 25 % (WithinRel 0.25)")
        parts.append(f"reference: {reference}")
        return "; ".join(parts)

    # ---- Case 8: E42 foil stack winding + innermost foil (tuple table) -----------
    tc = "Test_Winding_Losses_Foil_Width_Cells_E42_Foil_Stacks_Vs_OMFEM"
    b, bt, bstart = block_of(tc)
    comments = _case_comments(lines, b)
    comment_ranges = _compress_lines([ln for ln, _ in comments])
    brace, inner = _find_initializer(bt, "std::vector<std::tuple<bool, double, double, double>> omfem = ")
    rows = []
    for m in re.finditer(r"\{\s*(true|false)\s*,\s*([0-9.]+)\s*,\s*([0-9.]+)\s*,\s*([0-9.]+)\s*\}", inner):
        rows.append(
            (
                m.group(1) == "true",
                float(m.group(2)),
                float(m.group(3)),
                float(m.group(4)),
                _line_at(bt, bstart, brace + 1 + m.start()),
            )
        )
    if len(rows) != 6:
        raise ValueError(f"E42 stacks: expected 6 rows, got {len(rows)}")
    e42_ref = (
        "2D OMFEM (per test comment): OMFEM-1588 build-efa5113 omfem_mas, 2D, on the MAS "
        "Debug_Martinez_Flat_Scorecard exports (foil as a rectangular conductor of the same section); "
        "logged at .mkf-triage-runs/wlfem/fem (E42_FOIL_<GAP1MM|UNGAPPED>_<f>)."
    )
    stack_points: list[dict[str, Any]] = []
    for gapped, freq, winding_ratio, innermost_ratio, line in rows:
        stack_points.append(
            _make_point(
                case_id="mkf_foil_e42_stack_vs_omfem",
                test_case=tc,
                wire_type="foil",
                quantity="winding",
                frequency_hz=freq,
                ratio=winding_ratio,
                geometry=e42_geom,
                conditions=e42_conditions(gapped, freq, e42_ref, "quantity: whole winding R_ac/R_dc (tuple field 3)"),
                source_line=line,
                source_kind="test_literal_table",
                comment_ranges=comment_ranges,
                note="const std::vector<std::tuple<bool,double,double,double>> omfem: {gapped, frequency, OMFEM winding R_ac/R_dc, OMFEM F_R innermost (column-side) foil}.",
                extra={"gapped": gapped, "fixture_config": "E42_FOIL_GAP1MM" if gapped else "E42_FOIL_UNGAPPED"},
            )
        )
        stack_points.append(
            _make_point(
                case_id="mkf_foil_e42_stack_vs_omfem",
                test_case=tc,
                wire_type="foil",
                quantity="per_foil_innermost",
                frequency_hz=freq,
                ratio=innermost_ratio,
                geometry=e42_geom + "; foil index 0 (innermost / column-side foil)",
                conditions=e42_conditions(gapped, freq, e42_ref, "quantity: single-foil F_R of the innermost (column-side) foil (tuple field 4)"),
                source_line=line,
                source_kind="test_literal_table",
                comment_ranges=comment_ranges,
                note="Same tuple table: 4th field is OMFEM F_R of the innermost (column-side) foil.",
                extra={"gapped": gapped, "foil_index_from_column": 0, "fixture_config": "E42_FOIL_GAP1MM" if gapped else "E42_FOIL_UNGAPPED"},
            )
        )
    add_case(
        case_id="mkf_foil_e42_stack_vs_omfem",
        test_case=tc,
        wire_type="foil",
        fixture=None,
        geometry={"summary": e42_geom, "fixture_tokens": e42_tokens},
        geometry_summary=e42_geom,
        conditions={"temperature_c": 20.0, "waveform": "sinusoidal 2 A peak-to-peak", "include_fringing": True, "mirroring": 2, "tolerance": 0.25, "reference_solver": e42_ref},
        tolerance={"expr": "WithinRel(windingRatio, 0.25) and WithinRel(factors[0], 0.25)", "relative": 0.25, "identifier": "literal_0.25"},
        reference=e42_ref,
        points=stack_points,
        provenance_extra={"table_lines": [rows[0][4], rows[-1][4]]},
    )

    # ---- Case 9: E42 second foil from column (tuple table) -----------------------
    tc = "Test_Winding_Losses_Foil_Width_Cells_E42_Second_Foil_Vs_OMFEM"
    b, bt, bstart = block_of(tc)
    comments = _case_comments(lines, b)
    comment_ranges = _compress_lines([ln for ln, _ in comments])
    brace, inner = _find_initializer(bt, "std::vector<std::tuple<bool, double, double>> omfem = ")
    rows2 = []
    for m in re.finditer(r"\{\s*(true|false)\s*,\s*([0-9.]+)\s*,\s*([0-9.]+)\s*\}", inner):
        rows2.append(
            (
                m.group(1) == "true",
                float(m.group(2)),
                float(m.group(3)),
                _line_at(bt, bstart, brace + 1 + m.start()),
            )
        )
    if len(rows2) != 6:
        raise ValueError(f"E42 second foil: expected 6 rows, got {len(rows2)}")
    second_points = [
        _make_point(
            case_id="mkf_foil_e42_second_foil_vs_omfem",
            test_case=tc,
            wire_type="foil",
            quantity="per_foil_second_from_column",
            frequency_hz=freq,
            ratio=second_ratio,
            geometry=e42_geom + "; foil index 1 (second foil from the column)",
            conditions=e42_conditions(
                gapped,
                freq,
                e42_ref,
                "quantity: OMFEM F_R of the second foil from the column = P_cu_per_body over an eighth of the winding DC loss",
            ),
            source_line=line,
            source_kind="test_literal_table",
            comment_ranges=comment_ranges,
            note="const std::vector<std::tuple<bool,double,double>> omfem: {gapped, frequency, OMFEM F_R of the second foil from the column}.",
            extra={"gapped": gapped, "foil_index_from_column": 1},
        )
        for gapped, freq, second_ratio, line in rows2
    ]
    add_case(
        case_id="mkf_foil_e42_second_foil_vs_omfem",
        test_case=tc,
        wire_type="foil",
        fixture=None,
        geometry={"summary": e42_geom, "fixture_tokens": e42_tokens},
        geometry_summary=e42_geom,
        conditions={"temperature_c": 20.0, "waveform": "sinusoidal 2 A peak-to-peak", "include_fringing": True, "mirroring": 2, "tolerance": 0.25, "reference_solver": e42_ref},
        tolerance={"expr": "WithinRel(secondFactor, 0.25)", "relative": 0.25, "identifier": "literal_0.25"},
        reference=e42_ref,
        points=second_points,
        provenance_extra={"table_lines": [rows2[0][3], rows2[-1][3]]},
    )

    # ---- Case 10: E42 ungapped every foil (per-foil list table) ------------------
    tc = "Test_Winding_Losses_Foil_Width_Cells_E42_Ungapped_Every_Foil_Vs_OMFEM"
    b, bt, bstart = block_of(tc)
    comments = _case_comments(lines, b)
    comment_ranges = _compress_lines([ln for ln, _ in comments])
    brace, inner = _find_initializer(bt, "std::vector<std::pair<double, std::vector<double>>> omfem = ")
    rows3 = []
    for m in re.finditer(r"\{\s*([0-9.]+)\s*,\s*\{([^}]*)\}\s*\}", inner):
        vals = [float(x) for x in m.group(2).split(",") if x.strip()]
        rows3.append((float(m.group(1)), vals, _line_at(bt, bstart, brace + 1 + m.start())))
    if len(rows3) != 3 or any(len(v) != 8 for _, v, _ in rows3):
        raise ValueError(f"E42 every foil: expected 3 rows x 8 foils, got {[(f, len(v)) for f, v, _ in rows3]}")
    every_points = []
    for freq, vals, line in rows3:
        for idx, val in enumerate(vals):
            every_points.append(
                _make_point(
                    case_id="mkf_foil_e42_ungapped_every_foil_vs_omfem",
                    test_case=tc,
                    wire_type="foil",
                    quantity="per_foil_from_column",
                    frequency_hz=freq,
                    ratio=val,
                    geometry=e42_geom + f"; residual gaps only; foil index {idx} from the column",
                    conditions=e42_conditions(
                        False,
                        freq,
                        e42_ref,
                        "quantity: per-foil OMFEM F_R = P_cu_per_group / P_cu_dc_per_group",
                    ),
                    source_line=line,
                    source_kind="test_literal_table",
                    comment_ranges=comment_ranges,
                    note="std::vector<std::pair<double, std::vector<double>>> omfem: {frequency, 8 per-foil OMFEM R_ac/R_dc values from the column outward}.",
                    extra={"gapped": False, "foil_index_from_column": idx},
                )
            )
    add_case(
        case_id="mkf_foil_e42_ungapped_every_foil_vs_omfem",
        test_case=tc,
        wire_type="foil",
        fixture=None,
        geometry={"summary": e42_geom, "fixture_tokens": e42_tokens},
        geometry_summary=e42_geom,
        conditions={"temperature_c": 20.0, "waveform": "sinusoidal 2 A peak-to-peak", "include_fringing": True, "mirroring": 2, "tolerance": 0.30, "reference_solver": e42_ref},
        tolerance={"expr": "WithinRel(omfemFactors[foil], WindingLossesTestHelpers::maximumError)", "relative": 0.3, "identifier": "maximumError"},
        reference=e42_ref,
        points=every_points,
        provenance_extra={"table_lines": [rows3[0][2], rows3[-1][2]]},
    )

    # ---- Case 11: E42 foil stack 200 kHz earlier OMFEM ref2 comment pin ----------
    tc = "Test_Winding_Losses_Martinez_E42_Foil_Stack_Screens_The_Gap_Field"
    b, bt, bstart = block_of(tc)
    comments = _case_comments(lines, b)
    comment_ranges = _compress_lines([ln for ln, _ in comments])
    m = re.search(r"gap-side foil F_R = ([0-9.]+) and the outermost ([0-9.]+)", bt)
    if not m:
        raise ValueError("E42 ref2 comment pin not found")
    ref2_line = _line_at(bt, bstart, m.start())
    ref2_values = [("per_foil_gap_side", float(m.group(1)), 0), ("per_foil_outermost", float(m.group(2)), 7)]
    ref2_note = (
        "Comment-only OMFEM 2D quote from an earlier run (ref2/E42_FOIL_GAP1MM_200000.fem.json) on the "
        "same 8-foil 1 mm-gap fixture at 200 kHz; the test's CHECK only asserts the ratio >= 50. The "
        "later efa5113 table (case mkf_foil_e42_stack_vs_omfem, gapped=true, 200 kHz) supersedes these "
        "numbers for the same fixture (innermost 1371.298); keep both for audit, do not mix silently."
    )
    ref2_ref = "2D OMFEM ref2/E42_FOIL_GAP1MM_200000.fem.json (per test comment); 200 kHz; 8 foils 0.2 x 20 mm beside a 1 mm centre gap."
    ref2_geom = (
        "E 42/21/20 3C97 core; 8 foil turns x 1 parallel copper foil 0.2 mm x 20 mm, spread and centred, "
        "1 mm centre (ground) gap; per test comment (lines 4798-4804)"
    )
    ref2_points = [
        _make_point(
            case_id="mkf_foil_e42_stack_200khz_ref2_comment",
            test_case=tc,
            wire_type="foil",
            quantity=qty,
            frequency_hz=200000.0,
            ratio=val,
            geometry=ref2_geom + f"; foil index {idx} from the column",
            conditions=(
                "temperature 20 C (fixture helper default); sinusoidal 2 A peak-to-peak; include_fringing=true; "
                "mirroring dimension 2; gap=1 mm centre gap; frequency 200000 Hz; source: TEST_CASE comment only "
                f"(not a CHECK pin); reference: {ref2_ref}"
            ),
            source_line=ref2_line,
            source_kind="test_comment_pin",
            comment_ranges=comment_ranges,
            note=ref2_note,
            extra={"gapped": True, "foil_index_from_column": idx},
        )
        for qty, val, idx in ref2_values
    ]
    add_case(
        case_id="mkf_foil_e42_stack_200khz_ref2_comment",
        test_case=tc,
        wire_type="foil",
        fixture=None,
        geometry={"summary": ref2_geom, "source": "leading comment of the TEST_CASE"},
        geometry_summary=ref2_geom,
        conditions={"temperature_c": 20.0, "frequency_hz": 200000.0, "reference_solver": ref2_ref},
        tolerance={"expr": "n/a (comment-only values; CHECK asserts factors[0]/factors[7] >= 50)", "relative": None, "identifier": None},
        reference=ref2_ref,
        points=ref2_points,
    )

    dataset = {
        "schema_version": "external-mkf-winding-loss-reference-v013",
        "dataset_id": "mkf_winding_loss_reference_v013",
        "title": "MKF planar/foil winding-loss reference values (R_ac/R_dc pinned against 2D OMFEM in tests)",
        "description": (
            "Structured extraction of planar (PLANAR) and foil (FOIL) winding R_ac/R_dc reference values that "
            "OpenMagnetics/MKF pins in tests/TestWindingLosses.cpp at the commit below. Values are quoted by "
            "the MKF test source as 2D OMFEM results (or literal test tables derived from them). They were "
            "parsed line by line from the pinned source; PM-DOS did not run OMFEM or MKF."
        ),
        "generated_by": "scripts/harvest_github_numeric_data.py",
        "generated_at": None,  # filled by caller
        "retrieved_at": None,  # filled by caller (same instant as generated_at)
        "source_url": None,  # filled by caller with the pinned raw URL of tests/TestWindingLosses.cpp
        "source_type": "external_reference_pinned_test_source",
        "usage": (
            "External reference values for cross-checking planar/foil winding-loss models; not a PM-DOS "
            "solver result, not an L2 FEMM dataset, and not for direct training-set ingestion without review."
        ),
        "status": "UNVERIFIED",
        "doc_ref": DOC_REF,
        "license": {
            "spdx": MKF["license"],
            "copyright": MKF["copyright"],
            "license_file": "licenses/MKF-LICENSE.md",
            "upstream_license_path": MKF["license_path"],
            "upstream_license_url": raw_url(MKF["repo"], MKF["commit"], MKF["license_path"]),
        },
        "source": {
            "repository": MKF["repo"],
            "repository_url": f"https://github.com/{MKF['repo']}",
            "commit": MKF["commit"],
            "files": [
                cpp_meta,
                h_meta,
            ],
            "fixtures_parsed_not_retained": fixtures_parsed,
        },
        "units": {
            "frequency_hz": "Hz",
            "r_ac_over_r_dc": (
                "dimensionless; R_ac/R_dc = P_cu(total AC, including skin and proximity) / P_cu(DC of the same "
                "current). quantity='winding' is the whole winding; 'per_turn'/'per_foil_*' are single-turn/foil "
                "ratios as labelled."
            ),
            "temperature_c": "degrees Celsius",
        },
        "evidence_class": (
            "external_reference_2d_fem_pinned_in_MKF_test_source (not a PM-DOS solver run; not an L2 FEMM "
            "dataset; not to be mixed into training sets without explicit tier tagging and review)"
        ),
        "usage_limits": [
            "These are MKF test pins (2D OMFEM values quoted by MKF tests), not PM-DOS results. PM-DOS has not re-run OMFEM/MKF; OMFEM is not in the MKF repository.",
            "Test tolerances are wide (25-35 %), so pins are acceptance references rather than high-accuracy calibration data.",
            "Case mkf_planar_one_turn_fringing uses own-length re-booked OMFEM field-dump values (ABT #2384); equal-length OMFEM R_ac/R_dc in the same comment are 4.113/12.442/34.958 (older efa5113 pins 4.140/12.567/33.778). Match the length convention before comparing.",
            "OMFEM runs are different builds/commits across cases (efa5113, a9e87fc, ref2, f7a4ff9 in nearby tests); see each case's reference and source_comments.",
            "Foils are exported to OMFEM as rectangular conductors of the same section (OMFEM cannot sweep FOIL) per the test comments.",
            "Fixture JSON outputs are MKF snapshots ('tracks the model, not ground truth' per TestWindingLosses.cpp) and were ignored; fixture files were parsed for geometry metadata only and deleted.",
            "Material data: OMFEM references use the copper of the MKF internals/MAS exports; compare only after aligning resistivity/temperature coefficient (MAS copper 1.678e-8 ohm*m @20 C, alpha 0.004041 /K; PM-DOS 1.724e-8, 0.00393).",
            "R_ac/R_dc is independent of turn-length convention (per the test helper comment), but watts are not: do not derive watts by multiplying with PM-DOS DC resistance without checking the convention.",
        ],
        "cases": cases,
        "not_collected": [
            {
                "what": "Round, litz and rectangular wire OMFEM pins in the same file (e.g. Test_Winding_Losses_Twelve_Turns_Round_Sinusoidal, Test_Winding_Losses_Five_Turns_Rectangular_*, Test_Winding_Losses_Martinez_E42_Rect_Gap_Adjacent_Turn_Vs_OMFEM F_R=557.8936, toroid cases)",
                "why": "Out of the planar/foil wire-type scope of this dataset.",
            },
            {
                "what": "OMFEM power pins (W) such as the 16-turn parallel-stack P_cu 31.45 W / top sheet 11.89 W without residual gaps (Test_Winding_Losses_Parallel_Stack_Excludes_Perpendicular_Field_Collectively_Vs_OMFEM) and P_cu 21.232/51.039/118.54/245.59 W quoted in comments",
                "why": "Watts depend on the turn-length convention (OMFEM books 2 x core depth per turn, MKF the real mean turn length); not an R_ac/R_dc reference. Use only with the matching geometry/length model.",
            },
            {
                "what": "Litz secondary of the foil IH transformer (1.051 at 40 kHz)",
                "why": "Wire type litz; noted in the case comment, not collected as planar/foil data.",
            },
            {
                "what": "tests/testData/*.json fixture files and their outputs snapshots",
                "why": "Each fixture is 70-570 KB and outputs are MKF snapshots, not independent truth; only geometry/condition metadata was parsed.",
            },
        ],
    }
    return dataset


# --------------------------------------------------------------------------------------
# Output assembly: README + manifest
# --------------------------------------------------------------------------------------
def build_readme(
    *,
    generated_at: str,
    mkf_dataset: dict[str, Any],
    file_rows: list[dict[str, Any]],
) -> str:
    """Render README.md from extracted data and the non-README manifest rows (no self-hash inside)."""
    cases = mkf_dataset["cases"]
    n_points = sum(c["n_points"] for c in cases)
    lines: list[str] = []
    a = lines.append
    a("# datasets/external — 公开数值参考数据（v013）")
    a("")
    a("> 本目录只收录许可证清晰（MIT / Apache-2.0 / BSD-2-Clause）、固定 commit、可追溯的小型公开数据。")
    a("> 全部文件由 `scripts/harvest_github_numeric_data.py` 下载/解析/生成；不含 GPL、LGPL 或无许可证仓库的代码或数据。")
    a(f"> 生成时间（UTC）：`{generated_at}`；清单：`manifest_v013.json`；离线测试：`python -m unittest tests.test_external_datasets -v`；数据集校验：`python scripts/validate_datasets.py --root datasets/external --output <report.json>`（预期 exit 0，无 FAIL；WARN 说明见 §6）。")
    a("> 本版本（v013 修订）按 `datasets/SCHEMA.md` 为 4 个 MAS 样例加了 provenance 包装（上游对象原样保存在 `records[0]`），并为 `manifest_v013.json` 增加顶层来源/用途字段；详见 §3、§4。")
    a("")
    a("## 1. 来源与许可证")
    a("")
    a("| 仓库 | 固定 commit | 许可证 | 本目录保留的文件 | 用途 |")
    a("|---|---|---|---|---|")
    a(
        f"| [OpenMagnetics/MKF](https://github.com/OpenMagnetics/MKF) | `{MKF['commit']}` | MIT（© 2023-2026 OpenMagnetics，`licenses/MKF-LICENSE.md`） | "
        "`mkf_winding_loss_reference_v013.json`、`mkf_sources/TestWindingLosses.h`、`licenses/MKF-LICENSE.md` | 平面/箔片绕组 2D OMFEM `R_ac/R_dc` 测试钉值 + 箔片夹具配置源码 |"
    )
    a(
        f"| [Power-Supply-Manufacturers-Association/MAS](https://github.com/Power-Supply-Manufacturers-Association/MAS) | `{MAS['commit']}`（VERSION 3.2.0） | Apache-2.0（`licenses/MAS-LICENSE.md`） | "
        "`mas_examples/*.json`（4 个 provenance 包装，每个 < 4 KB）、`licenses/MAS-LICENSE.md` | 箔片/矩形导线与铜材料样例、planar 导线 schema（字段语义与材料常数对照） |"
    )
    a("")
    a("## 2. MKF 平面/箔片 `R_ac/R_dc` 参考表（`mkf_winding_loss_reference_v013.json`）")
    a("")
    a(
        f"数据从 `tests/TestWindingLosses.cpp`（commit `{MKF['commit']}`，MIT）**按行解析**得到：共 **{len(cases)} 组 / {n_points} 个点**，"
        "每个点都带 `geometry`、`conditions`、`wire_type`、`frequency_hz`、`r_ac_over_r_dc`、`source_file`、`source_line`、`source_commit`、"
        "`license`、`source_kind`、`comment_lines`。数值全部来自源码中的测试钉值/字面量/注释，没有手抄或推算。"
    )
    a("")
    a("| case_id | wire | 测试用例（TEST_CASE） | 点数 | 频率 (Hz) | 温度 / 容差 | 源码行（表/钉值） |")
    a("|---|---|---|---|---|---|---|")
    def _fmt_hz(x: float) -> str:
        return f"{x:,.0f}" if float(x).is_integer() else f"{x:g}"

    for c in cases:
        freqs = sorted({p["frequency_hz"] for p in c["points"]})
        f_txt = _fmt_hz(freqs[0]) if len(freqs) == 1 else f"{_fmt_hz(freqs[0])} – {_fmt_hz(freqs[-1])}"
        tol = c["tolerance"].get("relative")
        temp = c["conditions"].get("temperature_c")
        temp_txt = f"{temp:g} °C" if isinstance(temp, (int, float)) else "见注释"
        tol_txt = f"{tol * 100:g} %" if tol is not None else "见注释/CHECK"
        src_lines = sorted(
            c["provenance"].get("table_lines")
            or c["provenance"].get("pin_lines")
            or [min(p["source_line"] for p in c["points"]), max(p["source_line"] for p in c["points"])]
        )
        lines_txt = f"{src_lines[0]}" if src_lines[0] == src_lines[-1] else f"{src_lines[0]}–{src_lines[-1]}"
        a(
            f"| `{c['case_id']}` | {c['wire_type']} | `{c['test_case']}` | {c['n_points']} | {f_txt} | {temp_txt} / {tol_txt} | L{lines_txt} |"
        )
    a("")
    a("### 必读注意事项")
    a("")
    a("- **不是 PM-DOS 的求解结果。** 这些是 MKF 测试源码写明的 2D OMFEM 参考（或由 OMFEM 派生的测试字面量），本平台未运行 OMFEM/MKF，也未独立复现；它们是外部参考，**不是 PM-DOS L2 FEMM 数据集**，未经评审不得混入训练集。")
    a("- **单匝平面用例的长度口径（ABT #2384）。** `mkf_planar_one_turn_fringing` 的钉值是 OMFEM a9e87fc 场 dump 按每单元自身长度 `(L + 2πu)/L` 重新记账后的值；同一注释给出的等长度 OMFEM `R_ac/R_dc` 为 `4.113 … 12.442 … 34.958`（旧 efa5113 钉值 `4.140 … 12.567 … 33.778`）。与单长度模型比较前必须对齐口径。")
    a("- **钉值是测试通过带，不是高精度标定。** 容差 25 %（E42 箔片叠层/第二箔两组）、30 %（多数，含 E42 全箔片逐箔表与 1 匝/16 匝用例）、35 %（16 匝无边缘场 4 点表）；`Test_Winding_Losses_Wang_Stacked_Planar_Parallel_Stack_Vs_OMFEM` 为 `[0.8, 1.25] × OMFEM`；`mkf_foil_e42_stack_200khz_ref2_comment` 两条为仅注释引用（测试只断言比值 ≥ 50）。")
    a("- **OMFEM 不能直接扫 FOIL。** 相关测试注释说明箔片以“同截面矩形导体”导出到 OMFEM。")
    a("- **夹具 `outputs` 不是真值。** `tests/testData/*.json` 的 `outputs` 是 MKF 自身快照（源码注释：`snapshot — tracks the model, not ground truth`）。脚本只把 5 个夹具下载到临时目录、解析几何/工况字段后删除，未保留夹具文件，也未使用其 `outputs`。")
    a("- **`TestWindingLosses.cpp` 未保留副本。** 文件 445,329 B，超过 300 KB 上限；以 URL + commit + SHA-256 固定（`7292201f2950e07596b04201ae297a96a94267a7562a7f1b1d2a62bbc67c0ef9`）。`tests/TestWindingLosses.h`（76,903 B，SHA-256 `2c07b6096c5780fe394a98167428fa47f7456625cb966de45517fcae070be5e2`）保留为 `mkf_sources/TestWindingLosses.h`，因为 `createOneTurnFoilSinusoidalConfig()` 的几何/温度定义在其中。")
    a("- **注释口径的历史差异。** 同一 E42 箔片夹具在 200 kHz 有两次 OMFEM 记录：较早的 `ref2`（`mkf_foil_e42_stack_200khz_ref2_comment`，仅注释，gap-side 1970.5 / outermost 1.28）与较新的 efa5113 表（`mkf_foil_e42_stack_vs_omfem`，innermost 1371.298）；两组都保留并标注，不得静默混用。")
    a("- **材料常数需显式对齐。** MAS 铜样例为 `1.678e-8 Ω·m @ 20 °C`、`α = 0.004041 /K`；PM-DOS 内置为 `1.724e-8`、`3.93e-3 /K`。")
    a("")
    a("## 3. MAS 示例（`mas_examples/`，Apache-2.0，commit `" + MAS["commit"] + "`）")
    a("")
    a("| 原仓库路径 | 本地文件（provenance 包装） | 包装大小 (B) | 上游原始字节 (B) | 用途 |")
    a("|---|---|---|---|---|")
    for item in MAS_FILES:
        entry = next(f for f in file_rows if f["path"] == item["local"])
        a(
            f"| `{item['source_path']}` | `{item['local']}` | {entry['size']} | {entry['upstream_bytes']} | {item['purpose']} |"
        )
    a("")
    a("- **provenance 包装（`" + WRAPPER_SCHEMA_VERSION + "`）**：为满足 `datasets/SCHEMA.md` 的 provenance 契约（每条 JSON 记录需有来源、时间戳、许可/用途），同时不改动上游数据语义，4 个 MAS 文件均写成 JSON 包装对象：`records` 数组恰有 1 个元素，即上游 JSON 对象**原样**（字段/数值/嵌套结构不变）；顶层其余字段是 PM-DOS 添加的 `schema_version`、`wrapper_note`、`source_repo`、`source_url`（固定 commit 的 raw URL）、`upstream_url`（GitHub blob 链接）、`source_path`、`commit`、`license`、`license_file`、`usage`、`source_type`、`retrieved_at`、`upstream_bytes`、`upstream_sha256`（上游原始下载字节的 SHA-256，可重下载核对）、`upstream_canonical_sha256`（对 `records[0]` 规范化序列化后的 SHA-256，可离线复算证明载荷未被改动）、`status`。校验器将其识别为 wrapper 对象，`records[0]` 继承顶层 provenance；删除包装顶层字段即可还原上游文档。")
    a("- **未收录 `examples/09_planar_xfmr_er2510_3c94.json`**：499,422 B，超过单文件 200 KB 上限；它是 MAS 中唯一带 `planar` 实际绕组的完整示例，需要时请按 commit 自行获取。")
    a("- **MAS 在该 commit 没有 `planar` 导线的 JSON 样例**（只有 schema），因此收录 `schemas/magnetic/wire/planar.json` 作为 `planar_wire_schema.json`；`foil` 导线的实际样例为 `foil_0.02_0.0001.json`。")
    a("- **含 `outputs` 的 MAS 示例只是快照**：本次收录的 4 个文件（`records[0]` 内）均为输入侧样例/schema/材料，不含 `outputs`，不作为独立真值。")
    a("- **箔片字段方向**：MAS `foil` 样例中 `conductingHeight = 0.02 m` 是箔宽、`conductingWidth = 0.0001 m` 是箔厚（与 `docs/magnetic/wire.md` 的文字描述不一致，按样例与 MKF 消费代码读取）。")
    a("- **`rectangular_0.0014_0.004.json`**：MAS 文档允许 `rectangular` 表示平面磁性件的 PCB 走线；`copper_wire_material.json` 给出铜电阻率/温度系数/导热表，用作对照。")
    a("")
    a("## 4. 文件清单（`manifest_v013.json` 中除本 README 外的全部条目）")
    a("")
    a("| 文件 | 角色 | 大小 (B) | 许可证 | 源 commit | SHA-256（前 16 位） |")
    a("|---|---|---|---|---|---|")
    for f in file_rows:
        a(f"| `{f['path']}` | {f['role']} | {f['size']} | {f['license']} | `{f['commit']}` | `{f['sha256'][:16]}` |")
    a("")
    external_bytes = sum(f["size"] for f in file_rows)
    a(
        f"上表 {len(file_rows)} 个文件合计 {external_bytes} 字节；加上本 `README.md` 与 `manifest_v013.json` 后总计仍 < 2 MB"
        "（精确值见 `manifest_v013.json` 的 `file_count` / `total_bytes`；本 README 自身也在其中登记 SHA-256 与大小）。"
    )
    a("")
    a("- **`manifest_v013.json` 顶层 provenance**：带 `internal: true`、`source_type: \"internal\"`、`source_url: " + PROJECT_REPO_URL + "`、`generated_at`/`retrieved_at`、`usage`、`license`、`status: \"UNVERIFIED\"`，以满足 `datasets/SCHEMA.md` 对内部生成清单的来源/时间戳/用途要求（它不是外部测量记录，也不用于规避外部来源要求）；`files[]` 中每个第三方文件仍逐项记录 `source_url`/`commit`/`license`/`sha256`/`size`/`retrieved_at`/`provenance`，MAS 条目另含 `packaging`/`upstream_url`/`upstream_sha256`/`upstream_bytes`/`upstream_canonical_sha256`/`wrapper_records_path`。")
    a("- **`mkf_winding_loss_reference_v013.json` 顶层 provenance**：带 `source_url`（固定 commit 的 `TestWindingLosses.cpp` raw URL）、`generated_at`/`retrieved_at`、`source_type`、`usage`、`license`、`status: \"UNVERIFIED\"`；校验器把它当作以 `cases[]` 为记录数组的 wrapper。")
    a("")
    a("## 5. 未收录与未获取")
    a("")
    a(f"- **FBW-open（MIT，commit `252c7c85dabcaf6904393ac2c2ddeb6680109f31`）**：可选来源，本次未下载。{FBW_NOTE}")
    a("- **GPL / LGPL / 无许可证仓库（只记录，不复制）**：`power-design-toolkit`（GPL-3.0）、`HVplanar`（无许可证）、`femmpy`（GPL-3.0）、`py_magnetic_fem`（GPL-3.0）、`Planar_Inductor_Toolbox`（GPL-3.0）、`mutual_transformer`（LGPL-3.0）、`junyunPE/knowledge-aware-ANN-...`（无许可证）、`Sunidhi-Satika/Planar_Transformer`（无许可证）等；依据见 `docs/research/github_femm_loss_sources.md` 与 `docs/research/github_planar_sources.md`。")
    a("- **MKF 测试中未收录的数值**：圆线/利兹线/矩形线用例（含 E42 矩形线 gap-adjacent `F_R = 557.8936`）、仅有瓦数的 OMFEM 引脚（依赖匝长口径）、以及箔片 IH 变压器的利兹副边（1.051）。完整列表见 `mkf_winding_loss_reference_v013.json` 的 `not_collected`。")
    a("- **本目录不含任何求解器可执行文件或第三方代码依赖**；`TestWindingLosses.h` 仅作夹具定义出处留档，不被导入或编译。")
    a("")
    a("## 6. 复现与离线校验")
    a("")
    a("```powershell")
    a("python scripts/harvest_github_numeric_data.py")
    a("python -m unittest tests.test_external_datasets -v")
    a("python scripts/validate_datasets.py --root datasets/external --output <report.json>")
    a("```")
    a("")
    a("脚本仅访问 `raw.githubusercontent.com` 的固定 commit URL，不读取/输出任何令牌；下载的夹具 JSON 写入系统临时目录并在解析后立即删除。若网络或解析失败，脚本抛错退出且不改写数据文件（`manifest_v013.json` 仅在全部解析成功后原子写入）。离线测试只读本目录，不访问网络。")
    a("")
    a("**`scripts/validate_datasets.py` 预期结果**：`exit 0`、无 FAIL。仍需人工审阅的 WARN（按 `datasets/SCHEMA.md` §5 默认策略不构成失败）：")
    a("")
    a("- `unsupported_file_type`：`mkf_sources/TestWindingLosses.h` —— 为核对 `createOneTurnFoilSinusoidalConfig()` 等夹具定义而保留的 MIT 头文件原文（非 JSON 数据记录，校验器跳过并在 `skipped.other_files` 列出）。")
    a("- `absolute_path`（`posix_user_path`）：`mkf_winding_loss_reference_v013.json` 的 `cases[*].provenance.source_comments` 逐字保留了 MKF 测试注释，其中含上游作者工作目录（`/home/...`）；这些是上游公开源码引文，不是本机路径，为保持可回查性未做删改（校验器默认只 WARN；如需硬门禁可显式传 `--posix-path-severity fail` 并另加豁免规则）。")
    a("")
    a("## 7. 局限")
    a("")
    a("- 仅覆盖 MKF 测试源码中 `PLANAR` 与 `FOIL` 线型的 `R_ac/R_dc` 参考；测试期望的 OMFEM 版本/空气盒/网格设置以源码注释为准（本环境没有 OMFEM 可执行文件或日志可复核）。")
    a("- 源码注释中的工作目录路径（如 `/home/alf/OpenMagnetics/.mkf-triage-runs/...`）属于 MKF 作者环境，本平台不可访问，仅作为出处线索保留在 `source_comments`。")
    a("- 数值有效性与适用范围受 MKF 测试源码约束；引用到 PM-DOS 报告时请使用 `source_url`/`commit`/`source_line` 逐点回查。")
    a("")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output directory (default: datasets/external)")
    args = parser.parse_args(argv)
    out_dir: Path = args.out
    retrieved_at = utc_now()

    # ---- fetch pinned upstream files (in memory) -------------------------------------
    cpp_url = raw_url(MKF["repo"], MKF["commit"], "tests/TestWindingLosses.cpp")
    h_url = raw_url(MKF["repo"], MKF["commit"], "tests/TestWindingLosses.h")
    mkf_lic_url = raw_url(MKF["repo"], MKF["commit"], MKF["license_path"])
    mas_lic_url = raw_url(MAS["repo"], MAS["commit"], MAS["license_path"])
    cpp_bytes = fetch(cpp_url)
    h_bytes = fetch(h_url)
    mkf_lic_bytes = fetch(mkf_lic_url)
    mas_lic_bytes = fetch(mas_lic_url)
    if b"MIT License" not in mkf_lic_bytes or b"OpenMagnetics" not in mkf_lic_bytes:
        raise ValueError("MKF LICENSE.md does not look like the expected MIT text; aborting")
    if b"Apache License" not in mas_lic_bytes or b"Version 2.0" not in mas_lic_bytes:
        raise ValueError("MAS LICENSE.md does not look like the expected Apache-2.0 text; aborting")
    cpp_text = cpp_bytes.decode("utf-8")
    h_text = h_bytes.decode("utf-8")
    cpp_meta = {
        "path": "tests/TestWindingLosses.cpp",
        "source_url": cpp_url,
        "blob_url": blob_url(MKF["repo"], MKF["commit"], "tests/TestWindingLosses.cpp"),
        "sha256": sha256_bytes(cpp_bytes),
        "size": len(cpp_bytes),
        "retrieved_at": retrieved_at,
        "retained_copy": None,
        "note": "Exceeds the 300 KB retained-copy limit (445,329 B); pinned by URL/commit/SHA-256. Parsed by the harvest script.",
    }
    h_meta = {
        "path": "tests/TestWindingLosses.h",
        "source_url": h_url,
        "blob_url": blob_url(MKF["repo"], MKF["commit"], "tests/TestWindingLosses.h"),
        "sha256": sha256_bytes(h_bytes),
        "size": len(h_bytes),
        "retrieved_at": retrieved_at,
        "retained_copy": "mkf_sources/TestWindingLosses.h",
        "note": "Verbatim MIT-licensed test header (<300 KB); defines createOneTurnFoilSinusoidalConfig() and other fixtures.",
    }
    if len(cpp_bytes) > 300 * 1024:
        pass  # not retained, only referenced
    if len(h_bytes) > 300 * 1024:
        raise ValueError("TestWindingLosses.h exceeds 300 KB; refusing to retain it")

    mas_files: list[tuple[dict[str, Any], bytes, dict[str, Any]]] = []
    for item in MAS_FILES:
        url = raw_url(MAS["repo"], MAS["commit"], item["source_path"])
        raw = fetch(url)
        if len(raw) >= 200 * 1024:
            raise ValueError(f"MAS file {item['source_path']} is >= 200 KB; refusing to copy")
        upstream = json.loads(raw.decode("utf-8"))
        if not isinstance(upstream, dict):
            raise ValueError(f"MAS file {item['source_path']} is not a JSON object")
        wrapper_bytes, upstream_meta = make_mas_provenance_wrapper(item, raw, upstream, retrieved_at)
        if len(wrapper_bytes) >= 200 * 1024:
            raise ValueError(f"wrapped MAS file {item['source_path']} is >= 200 KB; refusing to copy")
        mas_files.append((item, wrapper_bytes, upstream_meta))

    with tempfile.TemporaryDirectory(prefix="pmdos_harvest_") as td:
        mkf_dataset = build_mkf_dataset(cpp_text, h_text, cpp_meta, h_meta, Path(td))
        leftovers = list(Path(td).iterdir())
    if leftovers:
        raise RuntimeError(f"temporary fixture files were not deleted: {leftovers}")
    mkf_dataset["generated_at"] = retrieved_at
    mkf_dataset["retrieved_at"] = retrieved_at
    mkf_dataset["source_url"] = cpp_url

    # ---- write data files -------------------------------------------------------------
    outputs: list[dict[str, Any]] = []

    def record(rel: str, data: bytes, **meta: Any) -> None:
        write_bytes_atomic(out_dir / rel, data)
        row = {
            "path": rel,
            "role": meta["role"],
            "dataset": meta["dataset"],
            "source_repo": meta["source_repo"],
            "source_path": meta["source_path"],
            "source_url": meta["source_url"],
            "commit": meta["commit"],
            "license": meta["license"],
            "sha256": sha256_bytes(data),
            "size": len(data),
            "retrieved_at": retrieved_at,
            "provenance": meta["provenance"],
        }
        row.update(meta.get("extra") or {})
        outputs.append(row)

    mkf_json_bytes = (json.dumps(mkf_dataset, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    record(
        "mkf_winding_loss_reference_v013.json",
        mkf_json_bytes,
        role="structured_data",
        dataset="mkf_winding_loss_reference_v013",
        source_repo=MKF["repo"],
        source_path="tests/TestWindingLosses.cpp",
        source_url=cpp_url,
        commit=MKF["commit"],
        license="MIT",
        provenance=(
            "Generated by scripts/harvest_github_numeric_data.py: planar/foil R_ac/R_dc points parsed line by line "
            "from tests/TestWindingLosses.cpp at the pinned commit (2D OMFEM values quoted by MKF tests); fixture "
            "geometry metadata parsed from temporary copies of tests/testData/*.json (deleted); no solver executed."
        ),
    )
    record(
        "mkf_sources/TestWindingLosses.h",
        h_bytes,
        role="verbatim_source_copy",
        dataset="mkf_winding_loss_reference_v013",
        source_repo=MKF["repo"],
        source_path="tests/TestWindingLosses.h",
        source_url=h_url,
        commit=MKF["commit"],
        license="MIT",
        provenance="Verbatim copy (<300 KB) of the MIT-licensed MKF test header defining createOneTurnFoilSinusoidalConfig; copyright notice in licenses/MKF-LICENSE.md.",
    )
    record(
        "licenses/MKF-LICENSE.md",
        mkf_lic_bytes,
        role="license_text",
        dataset="mkf_winding_loss_reference_v013",
        source_repo=MKF["repo"],
        source_path="LICENSE.md",
        source_url=mkf_lic_url,
        commit=MKF["commit"],
        license="MIT",
        provenance="Verbatim upstream MIT license text (Copyright (c) 2023-2026 OpenMagnetics).",
    )
    record(
        "licenses/MAS-LICENSE.md",
        mas_lic_bytes,
        role="license_text",
        dataset="mas_examples",
        source_repo=MAS["repo"],
        source_path="LICENSE.md",
        source_url=mas_lic_url,
        commit=MAS["commit"],
        license="Apache-2.0",
        provenance="Verbatim upstream Apache License 2.0 text for PSMA/MAS.",
    )
    for item, wrapper_bytes, upstream_meta in mas_files:
        url = raw_url(MAS["repo"], MAS["commit"], item["source_path"])
        record(
            item["local"],
            wrapper_bytes,
            role="mas_example" if item["local"].startswith("mas_examples/") else "mas_file",
            dataset="mas_examples",
            source_repo=MAS["repo"],
            source_path=item["source_path"],
            source_url=url,
            commit=MAS["commit"],
            license="Apache-2.0",
            provenance=(
                f"PM-DOS provenance wrapper ({WRAPPER_SCHEMA_VERSION}) around the verbatim PSMA/MAS JSON at "
                f"{MAS['commit']} (Apache-2.0): upstream object preserved unchanged as records[0]; "
                f"upstream_sha256 = raw download hash, upstream_canonical_sha256 = canonical hash of records[0]. "
                f"Purpose: {item['purpose']}"
            ),
            extra={
                "packaging": WRAPPER_SCHEMA_VERSION,
                "upstream_url": upstream_meta["upstream_url"],
                "upstream_sha256": upstream_meta["upstream_sha256"],
                "upstream_bytes": upstream_meta["upstream_bytes"],
                "upstream_canonical_sha256": upstream_meta["upstream_canonical_sha256"],
                "wrapper_records_path": "records[0]",
            },
        )

    # ---- manifest + README (README first so its hash can enter the manifest) -----------
    manifest: dict[str, Any] = {
        "schema_version": "external-datasets-manifest-v013",
        "manifest_id": "manifest_v013",
        "generated_at": retrieved_at,
        "retrieved_at": retrieved_at,
        "internal": True,
        "source_type": "internal",
        "source_url": PROJECT_REPO_URL,
        "usage": (
            "Internal provenance manifest indexing datasets/external; upstream files stay under their own "
            "licenses (MIT for OpenMagnetics/MKF, Apache-2.0 for PSMA/MAS); not an external measurement record."
        ),
        "license": "Project-Internal (this manifest only); listed upstream files: MIT (MKF), Apache-2.0 (MAS)",
        "status": "UNVERIFIED",
        "doc_ref": DOC_REF,
        "generator": "scripts/harvest_github_numeric_data.py",
        "policy": (
            "Only MIT / Apache-2.0 / BSD permissive sources are copied. GPL / LGPL / unlicensed repositories are "
            "recorded in docs/research only and never copied. Raw downloads are pinned to a commit; MAS examples are "
            "wrapped with provenance metadata (upstream object preserved as records[0]); fixture JSONs used for "
            "metadata are temporary and deleted."
        ),
        "license_summary": {"MIT": 3, "Apache-2.0": 5, "Project-Internal": 1},
        "file_count": 0,
        "total_bytes": 0,
        "files": [],
    }
    row_order = sorted(outputs, key=lambda r: r["path"])
    readme_text = build_readme(generated_at=retrieved_at, mkf_dataset=mkf_dataset, file_rows=row_order)
    readme_bytes = readme_text.encode("utf-8")
    readme_row = {
        "path": "README.md",
        "role": "documentation",
        "dataset": "external_overview",
        "source_repo": "generated",
        "source_path": "scripts/harvest_github_numeric_data.py",
        "source_url": "scripts/harvest_github_numeric_data.py",
        "commit": "generated",
        "license": "Project-Internal",
        "sha256": sha256_bytes(readme_bytes),
        "size": len(readme_bytes),
        "retrieved_at": retrieved_at,
        "provenance": "Generated by scripts/harvest_github_numeric_data.py from the extracted data and pinned commits listed above.",
    }
    all_files = sorted(outputs + [readme_row], key=lambda r: r["path"])
    manifest["files"] = all_files
    manifest["file_count"] = len(all_files)
    manifest["total_bytes"] = sum(r["size"] for r in all_files)
    lic_counts: dict[str, int] = {}
    for r in all_files:
        lic_counts[r["license"]] = lic_counts.get(r["license"], 0) + 1
    manifest["license_summary"] = lic_counts

    write_text_atomic(out_dir / "README.md", readme_text)
    write_json_atomic(out_dir / "manifest_v013.json", manifest)

    total = manifest["total_bytes"]
    if total >= 2 * 1024 * 1024:
        raise RuntimeError(f"datasets/external total size {total} B exceeds the 2 MB budget")
    print(f"[harvest] wrote {manifest['file_count']} files, {total} bytes to {out_dir}")
    print(f"[harvest] MKF dataset: {len(mkf_dataset['cases'])} cases, {sum(c['n_points'] for c in mkf_dataset['cases'])} points")
    for row in all_files:
        print(f"  {row['size']:>8} B  {row['sha256'][:12]}  {row['license']:<16} {row['path']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
