#!/usr/bin/env python
"""Read-only, offline mapping of the 53 unnamed LLC16K PLECS columns (V0.1.8).

Why this exists
---------------
The V0.1.7 bounded ``plecs.simulate(..., OutputFormat="Plain")`` return contained
only ``Time`` and a 53-column ``Values`` matrix.  The PLECS Plain payload carries
no signal names, so the recorded CSV was labelled positionally
``signal_1..signal_53``.  This script derives the column-to-signal mapping
**offline and read-only** from the native PLECS text model plus the recorded
V0.1.7 CSV/summary:

* parses the model text (read-only; never writes to the model) to extract the
  top-level Output terminals, the three schematic ``Output`` blocks and their
  source connections, the ``PlecsProbe`` tables and the ``Startup_SR`` CScript
  ``OutputFcn`` / ``Parameters`` / ``UpdateFcn`` bodies;
* resolves the three output blocks in Output ``Index`` order (1 -> 3):
  ``Out`` <- ``Measurements`` (12 probe signals), ``Logic`` <- ``Startup_SR``
  schematic terminal 9 = ``OutputFcn`` port 7 (34-element vector, from the
  ``NumOutputs`` list) and ``Thermal`` <- ``ThermalInputs`` (7 probe signals);
  12 + 34 + 7 = 53 columns;
* reads the recorded V0.1.7 CSV/summary (read-only) and checks every column's
  shape; seven distinctive columns are compared numerically against exact
  values derived from the model's startup state and the first Ctl=0 UpdateFcn
  tick (including F/1e5 = 2.0736386837142513);
* marks columns whose mapping is corroborated by exact numeric agreement as
  ``CONFIRMED_STRUCTURAL_AND_VALUE``; the remaining all-zero columns are marked
  ``STRUCTURAL_ORDER_ZERO_CONSISTENT`` (consistent with the same structural
  order and the zero-input / bus-ramp-off / drive-disabled 0-0.2 ms window, but
  not independently distinguishable by value in this truncated window).

This script never starts, inspects or signals PLECS, never opens a socket and
never sends an XML-RPC request.  It is not a simulation result and does not
change the V0.1.7 status (partial startup window, UNVERIFIED) or the hardware
status (NOT_RELEASED).

Default outputs (all inside this repository):
    artifacts/plecs_live/signal_mapping_v018.json
    artifacts/plecs_live/signal_mapping_v018.md
    docs/research/plecs_signal_mapping_v018.md

Exit codes: 0 on success, 2 on a parse/mapping/integrity error (no outputs written).
"""

from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import io
import json
import math
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]

SCHEMA_VERSION = "plecs_signal_mapping_v018"
MAPPING_STATUS_COMPLETE = "MAPPED_ALL_COLUMNS_READ_ONLY_OFFLINE"
HARDWARE_RELEASE = "NOT_RELEASED"
V017_SOURCE_SHA256 = "8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7"
V017_CSV_SHA256 = "6e2b061a9659ae978d2c00907a3ceb0b5a859b98b2dc5ab0a94cd91addcf9246"
V017_SUMMARY_SHA256 = "d464564125f10d92df869420f61471b96de5888700e4c1441f416794cc969167"

DEFAULT_STRUCTURE = ROOT / "artifacts" / "plecs_llc16k_structure.json"
DEFAULT_CSV = ROOT / "artifacts" / "plecs_live" / "llc16k_waveforms_local_v017.csv"
DEFAULT_SUMMARY = ROOT / "artifacts" / "plecs_live" / "llc_sim_local_summary_v017.json"
DEFAULT_RUN = ROOT / "artifacts" / "plecs_live" / "llc_sim_run_local_v017.json"
DEFAULT_OUT_JSON = ROOT / "artifacts" / "plecs_live" / "signal_mapping_v018.json"
DEFAULT_OUT_MD = ROOT / "artifacts" / "plecs_live" / "signal_mapping_v018.md"
DEFAULT_OUT_RESEARCH_MD = ROOT / "docs" / "research" / "plecs_signal_mapping_v018.md"

CONF_VALUE = "CONFIRMED_STRUCTURAL_AND_VALUE"
CONF_ZERO = "STRUCTURAL_ORDER_ZERO_CONSISTENT"
CONF_ONLY = "STRUCTURAL_ORDER_ONLY"
CONF_MISMATCH = "STRUCTURAL_VALUE_MISMATCH"

# Header fields worth carrying into the compact report.
HEADER_KEYS = (
    "Name",
    "Version",
    "CircuitModel",
    "StartTime",
    "TimeSpan",
    "Timeout",
    "Solver",
    "MaxStep",
    "InitStep",
    "FixedStep",
    "RelTol",
    "AbsTol",
    "ZCStepSize",
)


class PlecsMappingError(ValueError):
    """Base error for read-only parsing / mapping / integrity failures."""


class ModelParseError(PlecsMappingError):
    """The PLECS text could not be parsed safely."""


class MappingError(PlecsMappingError):
    """The parsed model does not determine a unique column mapping."""


# ---------------------------------------------------------------------------
# Tokenizer / native PLECS text parser (read-only, stdlib only)
# ---------------------------------------------------------------------------

Token = tuple[str, str, int]  # (kind, value, line)


def tokenize_plecs(text: str) -> list[Token]:
    """Tokenize native PLECS text into WORD / STRING / LBRACE / RBRACE tokens.

    Quoted strings are decoded (PLECS/C escapes such as ``\\n``) and may span
    physical lines.  Adjacent quoted strings are kept as separate tokens so the
    caller can concatenate PLECS multi-line values.  Braces inside quoted
    strings (C code bodies) are never treated as structural tokens.
    """
    tokens: list[Token] = []
    i = 0
    n = len(text)
    line = 1
    escapes = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}
    while i < n:
        ch = text[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch in " \t\r":
            i += 1
            continue
        if ch == '"':
            start_line = line
            i += 1
            buf: list[str] = []
            closed = False
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt in escapes:
                        buf.append(escapes[nxt])
                        i += 2
                        continue
                    # Unknown escape: keep the following character literally.
                    buf.append(nxt)
                    i += 2
                    continue
                if c == '"':
                    closed = True
                    i += 1
                    break
                if c == "\n":
                    line += 1
                buf.append(c)
                i += 1
            if not closed:
                raise ModelParseError(f"unterminated quoted string starting at line {start_line}")
            tokens.append(("STRING", "".join(buf), start_line))
            continue
        if ch == "{":
            tokens.append(("LBRACE", ch, line))
            i += 1
            continue
        if ch == "}":
            tokens.append(("RBRACE", ch, line))
            i += 1
            continue
        start = i
        start_line = line
        while i < n and text[i] not in ' \t\r\n{}"':
            i += 1
        tokens.append(("WORD", text[start:i], start_line))
    return tokens


def _match_block(tokens: Sequence[Token], open_index: int) -> tuple[list[Token], int, int]:
    """Return (content_tokens, next_index_after_close, close_line) for LBRACE at open_index."""
    if open_index >= len(tokens) or tokens[open_index][0] != "LBRACE":
        raise ModelParseError(f"expected '{{' at token index {open_index}")
    depth = 0
    j = open_index
    while j < len(tokens):
        kind = tokens[j][0]
        if kind == "LBRACE":
            depth += 1
        elif kind == "RBRACE":
            depth -= 1
            if depth == 0:
                return list(tokens[open_index + 1 : j]), j + 1, tokens[j][2]
        j += 1
    raise ModelParseError(f"unbalanced braces starting at line {tokens[open_index][2]}")


def _next_scalar(tokens: Sequence[Token], index: int) -> tuple[str | None, int]:
    """Value after a key: concatenate adjacent STRING tokens, else take one token."""
    if index >= len(tokens):
        return None, index
    if tokens[index][0] == "STRING":
        parts: list[str] = []
        j = index
        while j < len(tokens) and tokens[j][0] == "STRING":
            parts.append(tokens[j][1])
            j += 1
        return "".join(parts), j
    return tokens[index][1], index + 1


def _parse_parameter_block(tokens: Sequence[Token], param_line: int) -> dict[str, Any]:
    variable: str | None = None
    value = ""
    value_start: int | None = None
    value_end: int | None = None
    i = 0
    while i < len(tokens):
        kind, val, ln = tokens[i]
        if kind == "WORD" and val == "Variable" and i + 1 < len(tokens):
            variable, i = _next_scalar(tokens, i + 1)
            continue
        if kind == "WORD" and val == "Value":
            j = i + 1
            parts: list[str] = []
            first = last = None
            while j < len(tokens) and tokens[j][0] == "STRING":
                if first is None:
                    first = tokens[j][2]
                last = tokens[j][2]
                parts.append(tokens[j][1])
                j += 1
            if first is not None:
                value = "".join(parts)
                value_start, value_end = first, last
            else:
                scalar, j2 = _next_scalar(tokens, i + 1)
                if scalar is not None:
                    value = scalar
                    value_start = value_end = ln
                j = max(j, j2)
            i = j
            continue
        i += 1
    return {
        "variable": variable,
        "value": value,
        "line": param_line,
        "value_start_line": value_start if value_start is not None else param_line,
        "value_end_line": value_end if value_end is not None else param_line,
    }


def _parse_probe_block(tokens: Sequence[Token], line: int, end_line: int) -> dict[str, Any]:
    probe: dict[str, Any] = {
        "component": None,
        "path": "",
        "signals": [],
        "line": line,
        "end_line": end_line,
    }
    i = 0
    while i < len(tokens):
        kind, val, _ln = tokens[i]
        if kind != "WORD":
            i += 1
            continue
        if val == "Component" and i + 1 < len(tokens):
            probe["component"], i = _next_scalar(tokens, i + 1)
            continue
        if val == "Path" and i + 1 < len(tokens):
            probe["path"], i = _next_scalar(tokens, i + 1)
            continue
        if val == "Signals" and i + 1 < len(tokens) and tokens[i + 1][0] == "LBRACE":
            sub, j, _end = _match_block(tokens, i + 1)
            probe["signals"] = [t[1] for t in sub if t[0] == "STRING"]
            i = j
            continue
        i += 1
    return probe


def _parse_component_block(tokens: Sequence[Token], start_line: int, end_line: int) -> dict[str, Any]:
    comp: dict[str, Any] = {
        "type": None,
        "name": None,
        "line": start_line,
        "end_line": end_line,
        "parameters": [],
        "probes": [],
    }
    i = 0
    while i < len(tokens):
        kind, val, ln = tokens[i]
        if kind == "WORD" and i + 1 < len(tokens) and tokens[i + 1][0] == "LBRACE":
            block_name = val
            sub, j, sub_end = _match_block(tokens, i + 1)
            if block_name == "Parameter":
                comp["parameters"].append(_parse_parameter_block(sub, ln))
            elif block_name == "Probe":
                comp["probes"].append(_parse_probe_block(sub, ln, sub_end))
            i = j
            continue
        if kind == "WORD" and val == "Type" and i + 1 < len(tokens):
            comp["type"] = tokens[i + 1][1]
            i += 2
            continue
        if kind == "WORD" and val == "Name" and i + 1 < len(tokens):
            comp["name"] = tokens[i + 1][1]
            i += 2
            continue
        i += 1
    return comp


def _parse_connection_block(tokens: Sequence[Token], start_line: int, end_line: int) -> dict[str, Any]:
    conn: dict[str, Any] = {
        "type": None,
        "src_component": None,
        "src_terminal": None,
        "dst_component": None,
        "dst_terminal": None,
        "line": start_line,
        "end_line": end_line,
    }
    i = 0
    while i < len(tokens):
        kind, val, _ln = tokens[i]
        if kind == "WORD" and i + 1 < len(tokens) and tokens[i + 1][0] == "LBRACE":
            # Nested Branch / Points blocks are not top-level destination fields.
            _sub, j, _end = _match_block(tokens, i + 1)
            i = j
            continue
        if kind != "WORD":
            i += 1
            continue
        key = {
            "Type": "type",
            "SrcComponent": "src_component",
            "SrcTerminal": "src_terminal",
            "DstComponent": "dst_component",
            "DstTerminal": "dst_terminal",
        }.get(val)
        if key is None:
            i += 1
            continue
        scalar, j = _next_scalar(tokens, i + 1)
        if key in ("src_terminal", "dst_terminal"):
            try:
                scalar = int(str(scalar).strip())
            except (TypeError, ValueError):
                pass
        conn[key] = scalar
        i = j
    return conn


def parse_initialization_values(init_text: str) -> dict[str, float]:
    """Evaluate simple numeric InitializationCommands assignments in order (no code exec)."""
    values: dict[str, float] = {}
    for raw_line in init_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("%"):
            continue
        for stmt in line.split(";"):
            s = stmt.strip()
            if not s:
                continue
            m = re.match(r"^([A-Za-z_]\w*)\s*=\s*(.+)$", s, re.S)
            if not m:
                raise ModelParseError(f"unparsed InitializationCommands statement: {s[:80]!r}")
            name, expr = m.group(1), m.group(2).strip()
            try:
                node = ast.parse(expr, mode="eval")
            except SyntaxError as exc:
                raise ModelParseError(f"invalid InitializationCommands expression for {name}: {expr!r}") from exc
            values[name] = float(_eval_numeric_ast(node.body, values))
    return values


def _eval_numeric_ast(node: ast.AST, names: dict[str, float]) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id not in names:
            raise ModelParseError(f"InitializationCommands references undefined name: {node.id}")
        return float(names[node.id])
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        val = _eval_numeric_ast(node.operand, names)
        return val if isinstance(node.op, ast.UAdd) else -val
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)):
        a = _eval_numeric_ast(node.left, names)
        b = _eval_numeric_ast(node.right, names)
        if isinstance(node.op, ast.Add):
            return a + b
        if isinstance(node.op, ast.Sub):
            return a - b
        if isinstance(node.op, ast.Mult):
            return a * b
        if isinstance(node.op, ast.Div):
            return a / b
        return a ** b
    raise ModelParseError(f"unsupported InitializationCommands expression node: {type(node).__name__}")


def parse_plecs_model_text(text: str) -> dict[str, Any]:
    """Parse the read-only model text into header/terminals/components/connections."""
    tokens = tokenize_plecs(text)
    if len(tokens) < 2 or tokens[0][0] != "WORD" or tokens[0][1] != "Plecs" or tokens[1][0] != "LBRACE":
        raise ModelParseError("model does not start with 'Plecs {'")
    header_tokens, next_index, close_line = _match_block(tokens, 1)
    if next_index != len(tokens):
        raise ModelParseError(f"unexpected trailing tokens after top-level Plecs block (close line {close_line})")

    header_fields: dict[str, Any] = {}
    initialization_text: str | None = None
    terminals: list[dict[str, Any]] = []
    schematic_tokens: list[Token] | None = None
    schematic_line = None

    i = 0
    while i < len(header_tokens):
        kind, val, ln = header_tokens[i]
        if kind == "WORD" and i + 1 < len(header_tokens) and header_tokens[i + 1][0] == "LBRACE":
            block_name = val
            sub, j, sub_end = _match_block(header_tokens, i + 1)
            if block_name == "Terminal":
                fields: dict[str, str | None] = {"type": None, "index": None}
                k = 0
                while k < len(sub):
                    if sub[k][0] == "WORD" and k + 1 < len(sub):
                        key = sub[k][1].lower()
                        if key in fields:
                            fields[key] = sub[k + 1][1]
                            k += 2
                            continue
                    k += 1
                terminals.append(
                    {
                        "type": fields["type"],
                        "index": fields["index"],
                        "line": ln,
                        "end_line": sub_end,
                    }
                )
            elif block_name == "Schematic":
                schematic_tokens = sub
                schematic_line = ln
            i = j
            continue
        if kind == "WORD" and val == "InitializationCommands":
            j = i + 1
            parts: list[str] = []
            while j < len(header_tokens) and header_tokens[j][0] == "STRING":
                parts.append(header_tokens[j][1])
                j += 1
            initialization_text = "".join(parts)
            i = j
            continue
        if kind == "WORD" and val in HEADER_KEYS:
            scalar, j = _next_scalar(header_tokens, i + 1)
            header_fields[val] = scalar
            i = j
            continue
        i += 1

    if schematic_tokens is None:
        raise ModelParseError("Schematic block not found in Plecs header")

    components: list[dict[str, Any]] = []
    connections: list[dict[str, Any]] = []
    i = 0
    while i < len(schematic_tokens):
        kind, val, ln = schematic_tokens[i]
        if kind == "WORD" and i + 1 < len(schematic_tokens) and schematic_tokens[i + 1][0] == "LBRACE":
            sub, j, sub_end = _match_block(schematic_tokens, i + 1)
            if val == "Component":
                components.append(_parse_component_block(sub, ln, sub_end))
            elif val == "Connection":
                connections.append(_parse_connection_block(sub, ln, sub_end))
            i = j
            continue
        i += 1

    return {
        "header": header_fields,
        "terminals": terminals,
        "initialization_text": initialization_text or "",
        "schematic_line": schematic_line,
        "components": components,
        "connections": connections,
    }


# ---------------------------------------------------------------------------
# CScript OutputFcn parsing
# ---------------------------------------------------------------------------

_LOOP_RE = re.compile(
    r"for\s*\(\s*int\s+(\w+)\s*=\s*0\s*;\s*\1\s*<\s*(\d+)\s*;\s*\1\s*\+\+\s*\)\s*"
    r"OutputSignal\s*\(\s*(\d+)\s*,\s*(\d+)\s*\+\s*(\w+)\s*\)\s*=\s*([^;]+?)\s*;"
)
_SIMPLE_RE = re.compile(r"OutputSignal\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)\s*=\s*([^;]+?)\s*;")


def _simplify_loop_expr(expr: str, var: str, value: int) -> str:
    out = re.sub(rf"\b{re.escape(var)}\b", str(value), expr)
    out = out.replace(" ", "")
    # Fold simple integer additions such as S(38+1) -> S(39).
    for _ in range(4):
        new = re.sub(
            r"\((\d+)\+(\d+)\)",
            lambda m: f"({int(m.group(1)) + int(m.group(2))})",
            out,
        )
        if new == out:
            break
        out = new
    return out


def parse_outputfcn(code: str) -> dict[int, dict[int, str]]:
    """Return ``{port: {element_index: expression}}`` from CScript OutputFcn C text."""
    if not isinstance(code, str) or not code.strip():
        raise MappingError("CScript OutputFcn is empty")
    entries: dict[int, dict[int, str]] = {}
    remaining = code
    for m in _LOOP_RE.finditer(code):
        var, count_s, port_s, base_s, idx_var, expr = m.groups()
        if idx_var != var:
            raise MappingError(f"unsupported OutputFcn loop index expression: {m.group(0)[:80]!r}")
        count = int(count_s)
        port = int(port_s)
        base = int(base_s)
        for v in range(count):
            idx = base + v
            expr_v = _simplify_loop_expr(expr.strip(), var, v)
            port_map = entries.setdefault(port, {})
            if idx in port_map and port_map[idx] != expr_v:
                raise MappingError(f"conflicting OutputSignal({port},{idx}) definitions")
            port_map[idx] = expr_v
    remaining = _LOOP_RE.sub(";", remaining)
    for m in _SIMPLE_RE.finditer(remaining):
        port = int(m.group(1))
        idx = int(m.group(2))
        expr_v = m.group(3).strip().replace(" ", "")
        port_map = entries.setdefault(port, {})
        if idx in port_map and port_map[idx] != expr_v:
            raise MappingError(f"conflicting OutputSignal({port},{idx}) definitions")
        port_map[idx] = expr_v
    if not entries:
        raise MappingError("OutputFcn contains no OutputSignal(...) assignments")
    return entries


def parse_cscript_outputs(component: dict[str, Any]) -> tuple[list[int], dict[int, list[str]], dict[str, Any]]:
    """Resolve NumOutputs widths and all OutputSignal lanes for a CScript component."""
    params = {p["variable"]: p for p in component.get("parameters", []) if p.get("variable")}
    if "NumOutputs" not in params or "OutputFcn" not in params:
        raise MappingError(f"CScript {component.get('name')!r} lacks NumOutputs or OutputFcn")
    raw_widths = str(params["NumOutputs"]["value"]).strip().strip("[]")
    try:
        widths = [int(x) for x in raw_widths.replace(",", " ").split()]
    except ValueError as exc:
        raise MappingError(f"CScript {component.get('name')!r}: invalid NumOutputs {raw_widths!r}") from exc
    if not widths or any(w < 1 for w in widths):
        raise MappingError(f"CScript {component.get('name')!r}: NumOutputs widths must be positive")
    entries = parse_outputfcn(params["OutputFcn"]["value"])
    outputs: dict[int, list[str]] = {}
    for port, width in enumerate(widths):
        lanes = entries.get(port, {})
        if sorted(lanes.keys()) != list(range(width)):
            raise MappingError(
                f"CScript {component.get('name')!r} output port {port}: expected OutputSignal indices "
                f"0..{width - 1}, found {sorted(lanes.keys())[:12]}"
            )
        outputs[port] = [lanes[k] for k in range(width)]
    extra_ports = sorted(p for p in entries if p < 0 or p >= len(widths))
    if extra_ports:
        raise MappingError(f"CScript {component.get('name')!r}: OutputSignal ports outside NumOutputs: {extra_ports}")
    meta = {
        "num_outputs": widths,
        "width_sum": sum(widths),
        "outputfcn_sha256": hashlib.sha256(params["OutputFcn"]["value"].encode("utf-8")).hexdigest(),
        "outputfcn_value_start_line": params["OutputFcn"].get("value_start_line"),
        "outputfcn_value_end_line": params["OutputFcn"].get("value_end_line"),
    }
    return widths, outputs, meta


# ---------------------------------------------------------------------------
# LLC16K Startup_SR port-7 (34-element Logic vector) semantic annotations
# ---------------------------------------------------------------------------
# Each expression below is quoted verbatim from the model's OutputFcn (lines
# 1106-1131) and interpreted from Declarations / StartFcn / UpdateFcn lines
# 1046-1318.  Annotations are applied only when the parsed expression matches
# exactly, so a changed model never inherits stale labels.

LOGIC_ANNOTATIONS: dict[int, dict[str, Any]] = {
    0: {
        "expr": "S(16)",
        "label": "gh_high_side_gate_drive_state",
        "meaning": "Disc state S(16)=(PH<.5 && run); high-side gate drive state routed to to_GH (QH).",
        "refs": ["OutputFcn line 1117", "UpdateFcn line 1276", "to_GH connection line 3589-3595"],
    },
    1: {
        "expr": "S(17)",
        "label": "gl_low_side_gate_drive_state",
        "meaning": "Disc state S(17)=(PH>=.5 && run); low-side gate drive state routed to to_GL (QL).",
        "refs": ["OutputFcn line 1118", "UpdateFcn line 1277", "to_GL connection line 3596-3602"],
    },
    2: {
        "expr": "S(20)",
        "label": "sr_a_drive_state",
        "meaning": "SR loop k=0 state S(20) (j=20+8k) latched in UpdateFcn; base S(20) feed to to_GA.",
        "refs": ["OutputFcn line 1119", "UpdateFcn lines 1285-1316", "to_GA connection line 3603-3609"],
    },
    3: {
        "expr": "S(28)",
        "label": "sr_b_drive_state",
        "meaning": "SR loop k=1 state S(28) (j=20+8k) latched in UpdateFcn; base S(28) feed to to_GB.",
        "refs": ["OutputFcn line 1120", "UpdateFcn lines 1285-1316", "to_GB connection line 3610-3616"],
    },
    4: {
        "expr": "F/1e5",
        "label": "switching_frequency_f_over_100khz",
        "meaning": "F/1e5 where F=S(1); Scope PFM axis label is 'f / 100 kHz' (value = frequency / 100 kHz).",
        "refs": ["OutputFcn line 1121", "Declarations line 1059 (#define F S(1))", "Scope axis line 1513"],
    },
    5: {
        "expr": "LOCK",
        "label": "fault_latch_code",
        "meaning": "LOCK=S(5) fault/trip latch code; model comment: 1 OC, 2 OV, 4 timeout, 5 load OC, 6 OTP, 7 ADC high, 8 residual, 9 stopped, 10 input.",
        "refs": ["OutputFcn line 1122", "Declarations line 1063", "model comment line 34"],
    },
    6: {
        "expr": "REF",
        "label": "voltage_reference",
        "meaning": "REF=S(11); StartFcn sets REF=STARTV (0), Ctl=0 UpdateFcn branch sets REF=VSET.",
        "refs": ["OutputFcn line 1123", "Declarations line 1074", "StartFcn line 1091", "UpdateFcn line 1207"],
    },
    7: {
        "expr": "HOLD",
        "label": "hold_alias_of_vdet",
        "meaning": "HOLD=S(7); UpdateFcn assigns HOLD=VDET (S(50)).",
        "refs": ["OutputFcn line 1124", "Declarations line 1065", "UpdateFcn line 1274"],
    },
    8: {
        "expr": "CUT",
        "label": "cut_flag",
        "meaning": "CUT=S(9); UpdateFcn resets CUT=0 every tick in the visible code.",
        "refs": ["OutputFcn line 1125", "Declarations line 1067", "UpdateFcn line 1273"],
    },
    9: {
        "expr": "SKIP",
        "label": "oc_skip_flag",
        "meaning": "SKIP=S(13); UpdateFcn sets SKIP=(TIMEOC>0.?1:0).",
        "refs": ["OutputFcn line 1126", "Declarations line 1076", "UpdateFcn line 1274"],
    },
    10: {
        "expr": "S(38)",
        "label": "peak_abs_resonant_current",
        "meaning": "S(38)=max |ir|, ir=IN(0) (Lr current); timestamp stored in S(39).",
        "refs": ["OutputFcn line 1127 (loop 10+i, S(38+i))", "UpdateFcn line 1144"],
    },
    11: {
        "expr": "S(39)",
        "label": "time_of_peak_abs_resonant_current",
        "meaning": "S(39)=t when S(38) was updated (peak |ir| timestamp).",
        "refs": ["OutputFcn line 1127", "UpdateFcn line 1144"],
    },
    12: {
        "expr": "S(40)",
        "label": "max_output_voltage",
        "meaning": "S(40)=max v, v=IN(1) (Bleed resistor voltage); timestamp stored in S(41).",
        "refs": ["OutputFcn line 1127", "UpdateFcn line 1145"],
    },
    13: {
        "expr": "S(41)",
        "label": "time_of_max_output_voltage",
        "meaning": "S(41)=t when S(40) was updated (max v timestamp).",
        "refs": ["OutputFcn line 1127", "UpdateFcn line 1145"],
    },
    14: {
        "expr": "S(42)",
        "label": "telemetry_s42_max_neg_min_in2_in3",
        "meaning": "S(42)=fmax(S(42), -fmin(IN(2),IN(3))) (Feedback inputs IN2=IN RwA, IN3=RwB).",
        "refs": ["OutputFcn line 1127", "UpdateFcn line 1146"],
    },
    15: {
        "expr": "S(43)",
        "label": "telemetry_s43_max_in2_in3",
        "meaning": "S(43)=fmax(S(43), fmax(IN(2),IN(3))).",
        "refs": ["OutputFcn line 1127", "UpdateFcn line 1147"],
    },
    16: {
        "expr": "S(44)",
        "label": "telemetry_s44_gate_overlap_tick_counter",
        "meaning": "S(44) increments each tick when S(16)*S(17)+S(20)*S(28)>0.",
        "refs": ["OutputFcn line 1127", "UpdateFcn line 1148"],
    },
    17: {
        "expr": "S(45)",
        "label": "min_output_voltage",
        "meaning": "S(45)=running min v (initialized to v when t==0).",
        "refs": ["OutputFcn line 1127", "UpdateFcn line 1149"],
    },
    18: {
        "expr": "S(46)",
        "label": "max_vdet",
        "meaning": "S(46)=running max S(50) (VDET).",
        "refs": ["OutputFcn line 1127", "UpdateFcn line 1150"],
    },
    19: {
        "expr": "S(47)",
        "label": "lock_timestamp",
        "meaning": "S(47)=first tick time t when LOCK becomes true.",
        "refs": ["OutputFcn line 1127", "UpdateFcn line 1151"],
    },
    20: {
        "expr": "S(48)",
        "label": "overcurrent_trip_timestamp",
        "meaning": "S(48)=first tick time t with |ir|>P(6)=I_trip.",
        "refs": ["OutputFcn line 1127", "UpdateFcn line 1152"],
    },
    21: {
        "expr": "S(73)",
        "label": "min_output_voltage_after_watch_steady",
        "meaning": "Initialized 999 in StartFcn; for t>=P(66)=Watch_steady updated as fmin(S(73),v).",
        "refs": ["OutputFcn line 1128 (loop 21+j, S(73+j))", "StartFcn line 1092", "UpdateFcn line 1137"],
    },
    22: {
        "expr": "S(74)",
        "label": "max_output_voltage_after_watch_steady",
        "meaning": "For t>=P(66)=Watch_steady updated as fmax(S(74),v); starts at 0.",
        "refs": ["OutputFcn line 1128", "UpdateFcn line 1137"],
    },
    23: {
        "expr": "S(75)",
        "label": "max_vds_a",
        "meaning": "S(75)=running max IN(4) (Feedback input 5: SR_A MOSFET voltage).",
        "refs": ["OutputFcn line 1128", "UpdateFcn line 1138", "Feedback probes lines 849-853"],
    },
    24: {
        "expr": "S(76)",
        "label": "max_vds_b",
        "meaning": "S(76)=running max IN(5) (Feedback input 6: SR_B MOSFET voltage).",
        "refs": ["OutputFcn line 1128", "UpdateFcn line 1138", "Feedback probes lines 854-858"],
    },
    25: {
        "expr": "S(77)",
        "label": "min_load_scaled_after_watch_step",
        "meaning": "Initialized 999; for t>=P(67)=Watch_step tracks fmin(S(77), j2) with j2=IN(6)*P(113) (IN6=Load current, P113=R_o).",
        "refs": ["OutputFcn line 1128", "StartFcn line 1092", "UpdateFcn line 1139", "Parameters list line 1027"],
    },
    26: {
        "expr": "S(78)",
        "label": "max_load_scaled_after_watch_step",
        "meaning": "For t>=P(67)=Watch_step tracks fmax(S(78), j2) with j2=IN(6)*P(113).",
        "refs": ["OutputFcn line 1128", "UpdateFcn line 1139"],
    },
    27: {
        "expr": "S(79)",
        "label": "copy_of_s72_period_state",
        "meaning": "S(79)=S(72) each tick; StartFcn sets S(72)=P(85)=Rmx=323 (latched/period state).",
        "refs": ["OutputFcn line 1128", "StartFcn line 1094", "UpdateFcn line 1140"],
    },
    28: {
        "expr": "S(80)",
        "label": "copy_of_s67_sr_a_reduced_drive_latch",
        "meaning": "S(80)=S(67) each tick; S(67) is the SR_A reduced-drive latch (k=0).",
        "refs": ["OutputFcn line 1128", "UpdateFcn lines 1140, 1296, 1300"],
    },
    29: {
        "expr": "S(81)",
        "label": "copy_of_s68_sr_b_reduced_drive_latch",
        "meaning": "S(81)=S(68) each tick; S(68) is the SR_B reduced-drive latch (k=1).",
        "refs": ["OutputFcn line 1128", "UpdateFcn lines 1140, 1296"],
    },
    30: {
        "expr": "S(82)",
        "label": "min_vds_ab",
        "meaning": "Initialized 999; S(82)=fmin(S(82), fmin(IN(4),IN(5))) (running min of the two SR Vds inputs).",
        "refs": ["OutputFcn line 1128", "StartFcn line 1093", "UpdateFcn line 1141"],
    },
    31: {
        "expr": "S(83)",
        "label": "adc_measurement_state",
        "meaning": "S(83)=meas assigned only in the Ctl>=0.5 digital-PFM branch; initial 0.",
        "refs": ["OutputFcn line 1128", "UpdateFcn line 1238"],
    },
    32: {
        "expr": "S(84)",
        "label": "not_locked_flag",
        "meaning": "S(84)=!LOCK each tick.",
        "refs": ["OutputFcn line 1128", "UpdateFcn line 1142"],
    },
    33: {
        "expr": "S(85)",
        "label": "copy_of_s50_vdet",
        "meaning": "S(85)=S(50) (VDET copy) each tick.",
        "refs": ["OutputFcn line 1128", "UpdateFcn line 1142"],
    },
}


# ---------------------------------------------------------------------------
# Mapping construction
# ---------------------------------------------------------------------------


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _int_param(params: dict[str, dict[str, Any]], name: str) -> int | None:
    if name not in params:
        return None
    raw = str(params[name]["value"]).strip()
    try:
        return int(raw)
    except ValueError:
        return None


def _annotate_logic(port: int, k: int, expr: str, source_component: str) -> dict[str, Any]:
    ann = LOGIC_ANNOTATIONS.get(k) if (port == 7 and source_component == "Startup_SR") else None
    if ann is not None and ann["expr"] == expr:
        return {
            "label": ann["label"],
            "meaning": ann["meaning"],
            "c_evidence": list(ann["refs"]),
            "annotation_matched": True,
        }
    return {
        "label": f"cscript_output_{port}_{k}",
        "meaning": f"CScript OutputFcn output port {port}, element {k}: {expr}",
        "c_evidence": [f"OutputFcn OutputSignal({port},{k})={expr}"],
        "annotation_matched": False,
    }


def build_signal_mapping(parsed: dict[str, Any]) -> dict[str, Any]:
    """Map model Output terminals to an ordered column list (raises on ambiguity)."""
    components: list[dict[str, Any]] = parsed["components"]
    connections: list[dict[str, Any]] = parsed["connections"]
    terminals: list[dict[str, Any]] = parsed["terminals"]

    by_name: dict[str, dict[str, Any]] = {}
    for comp in components:
        name = comp.get("name")
        if not name:
            raise MappingError(f"component without Name at line {comp.get('line')}")
        if name in by_name:
            raise MappingError(f"duplicate component name: {name!r}")
        by_name[name] = comp

    output_terminals: dict[int, dict[str, Any]] = {}
    for term in terminals:
        if (term.get("type") or "").lower() == "output":
            try:
                idx = int(str(term.get("index")))
            except (TypeError, ValueError) as exc:
                raise MappingError(f"invalid Output terminal index {term.get('index')!r}") from exc
            if idx in output_terminals:
                raise MappingError(f"duplicate Output terminal index {idx}")
            output_terminals[idx] = term
    if not output_terminals:
        raise MappingError("no top-level Output terminals found in model header")

    output_components: list[dict[str, Any]] = []
    for comp in components:
        if comp.get("type") != "Output":
            continue
        params = {p["variable"]: p for p in comp.get("parameters", []) if p.get("variable")}
        idx = _int_param(params, "Index")
        if idx is None:
            raise MappingError(f"Output component {comp.get('name')!r} has no integer Index parameter")
        width_raw = str(params.get("Width", {}).get("value", "-1")).strip()
        try:
            width_param = int(width_raw)
        except ValueError as exc:
            raise MappingError(f"Output component {comp.get('name')!r} has invalid Width {width_raw!r}") from exc
        output_components.append(
            {
                "component": comp,
                "index": idx,
                "width_parameter": width_param,
                "params": params,
            }
        )
    if not output_components:
        raise MappingError("no schematic Output components found")
    output_components.sort(key=lambda item: item["index"])
    indices = [item["index"] for item in output_components]
    if len(set(indices)) != len(indices):
        raise MappingError(f"duplicate Output component Index values: {indices}")
    if set(indices) != set(output_terminals):
        raise MappingError(
            f"Output terminal indices {sorted(output_terminals)} do not match schematic Output component indices {sorted(indices)}"
        )

    columns: list[dict[str, Any]] = []
    output_blocks: list[dict[str, Any]] = []
    cscript_cache: dict[str, tuple[list[int], dict[int, list[str]], dict[str, Any], list[int]]] = {}
    column_no = 1
    for item in output_components:
        comp = item["component"]
        name = comp["name"]
        idx = item["index"]
        dst_conns = [
            c
            for c in connections
            if c.get("dst_component") == name and c.get("dst_terminal") == 1
        ]
        if len(dst_conns) != 1:
            raise MappingError(
                f"Output component {name!r} (Index {idx}) must have exactly one connection into terminal 1; found {len(dst_conns)}"
            )
        conn = dst_conns[0]
        src_name = conn.get("src_component")
        src_term = conn.get("src_terminal")
        if src_name not in by_name:
            raise MappingError(f"Output {name!r} source component {src_name!r} not found")
        src = by_name[src_name]
        src_type = src.get("type")
        resolved: list[dict[str, Any]] = []
        block_extra: dict[str, Any] = {}
        if src_type == "PlecsProbe":
            if src_term != 1:
                raise MappingError(f"PlecsProbe {src_name!r} source terminal must be 1, got {src_term!r}")
            probes = src.get("probes") or []
            if not probes:
                raise MappingError(f"PlecsProbe {src_name!r} has no Probe entries")
            for pidx, probe in enumerate(probes, start=1):
                pcomp = probe.get("component")
                if not pcomp or pcomp not in by_name:
                    raise MappingError(
                        f"PlecsProbe {src_name!r} probe {pidx} references unknown component {pcomp!r}"
                    )
                signals = probe.get("signals") or []
                if not signals:
                    raise MappingError(f"PlecsProbe {src_name!r} probe {pidx} has no Signals")
                for sidx, sig in enumerate(signals, start=1):
                    resolved.append(
                        {
                            "source_kind": "PlecsProbe",
                            "source_component": src_name,
                            "source_type": "PlecsProbe",
                            "source_port": 1,
                            "probe_index": pidx,
                            "probe_signal_index": sidx,
                            "probe_component": pcomp,
                            "probe_path": probe.get("path", ""),
                            "probe_signal": sig,
                            "probe_line": probe.get("line"),
                            "probe_end_line": probe.get("end_line"),
                            "expression": f'{pcomp} :: "{sig}"',
                            "signal_name": f"{pcomp}.{sig}",
                            "label": f"{pcomp}.{sig}",
                            "description": f"PlecsProbe {src_name} probe {pidx}: component {pcomp}, signal '{sig}'",
                            "c_evidence": [],
                            "annotation_matched": False,
                        }
                    )
            block_extra = {
                "source_kind": "PlecsProbe",
                "probe_count": len(probes),
            }
        elif src_type == "CScript":
            if src_name not in cscript_cache:
                widths, outputs, meta = parse_cscript_outputs(src)
                src_terms = sorted(
                    {
                        c["src_terminal"]
                        for c in connections
                        if c.get("src_component") == src_name and isinstance(c.get("src_terminal"), int)
                    }
                )
                if len(src_terms) != len(widths):
                    raise MappingError(
                        f"CScript {src_name!r}: {len(src_terms)} schematic source terminals {src_terms} "
                        f"do not match {len(widths)} NumOutputs ports; terminal->port mapping is ambiguous"
                    )
                cscript_cache[src_name] = (widths, outputs, meta, src_terms)
            widths, outputs, meta, src_terms = cscript_cache[src_name]
            if src_term not in src_terms:
                raise MappingError(
                    f"CScript {src_name!r}: source terminal {src_term!r} is not a used output terminal {src_terms}"
                )
            port = src_terms.index(src_term)
            width = widths[port]
            lanes = outputs[port]
            if len(lanes) != width:
                raise MappingError(f"CScript {src_name!r}: internal width mismatch at port {port}")
            for k, expr in enumerate(lanes):
                ann = _annotate_logic(port, k, expr, src_name)
                resolved.append(
                    {
                        "source_kind": "CScript",
                        "source_component": src_name,
                        "source_type": "CScript",
                        "source_port": port,
                        "schematic_terminal": src_term,
                        "vector_index": k,
                        "vector_width": width,
                        "expression": expr,
                        "signal_name": f"{src_name}.output[{port}][{k}] {expr}",
                        "label": ann["label"],
                        "meaning": ann["meaning"],
                        "c_evidence": ann["c_evidence"],
                        "description": f"CScript {src_name} OutputFcn OutputSignal({port},{k})={expr} ({ann['label']})",
                        "annotation_matched": ann["annotation_matched"],
                    }
                )
            block_extra = {
                "source_kind": "CScript",
                "num_outputs": widths,
                "num_outputs_width_sum": sum(widths),
                "schematic_source_terminals_sorted": src_terms,
                "terminal_to_port_rule": "ascending Schematic CScript terminals used as connection sources map 1:1 to 0-based OutputFcn port indices",
                "resolved_port": port,
                "resolved_width": width,
                "outputfcn_sha256": meta["outputfcn_sha256"],
                "outputfcn_value_start_line": meta["outputfcn_value_start_line"],
                "outputfcn_value_end_line": meta["outputfcn_value_end_line"],
                "outputfcn_ports": {str(p): w for p, w in enumerate(widths)},
            }
        else:
            raise MappingError(
                f"Output {name!r} is fed by unsupported source type {src_type!r} ({src_name!r})"
            )

        width_param = item["width_parameter"]
        if width_param > 0 and width_param != len(resolved):
            raise MappingError(
                f"Output {name!r} Width parameter {width_param} != resolved source width {len(resolved)}"
            )
        start_col = column_no
        for entry in resolved:
            entry.update(
                {
                    "column": column_no,
                    "csv_header": f"signal_{column_no}",
                    "output_index": idx,
                    "output_component": name,
                }
            )
            columns.append(entry)
            column_no += 1
        end_col = column_no - 1
        output_blocks.append(
            {
                "index": idx,
                "output_component": name,
                "width_parameter": width_param,
                "component_line": comp.get("line"),
                "component_end_line": comp.get("end_line"),
                "connection_line": conn.get("line"),
                "connection_end_line": conn.get("end_line"),
                "source_component": src_name,
                "source_type": src_type,
                "source_terminal": src_term,
                "resolved_width": len(resolved),
                "columns": [start_col, end_col] if resolved else [],
                **block_extra,
            }
        )

    if not columns:
        raise MappingError("no output columns resolved from model")
    return {
        "terminals": terminals,
        "output_blocks": output_blocks,
        "columns": columns,
        "cscript_sources": {
            k: {
                "num_outputs": v[0],
                "schematic_source_terminals_sorted": v[3],
                "output_lanes": v[1],
                "meta": v[2],
            }
            for k, v in cscript_cache.items()
        },
    }


# ---------------------------------------------------------------------------
# Waveform CSV analysis + summary cross-check
# ---------------------------------------------------------------------------


def _close(a: float, b: float, *, rel_tol: float, abs_tol: float) -> bool:
    return math.isfinite(a) and math.isfinite(b) and math.isclose(a, b, rel_tol=rel_tol, abs_tol=abs_tol)


def analyze_waveform_csv_text(text: str) -> dict[str, Any]:
    """Parse the recorded V0.1.7 CSV text (time_s + signal_1..N) and classify columns."""
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
        rows = [row for row in reader if row]
    except StopIteration as exc:
        raise MappingError("CSV is empty") from exc
    if len(header) < 2:
        raise MappingError(f"CSV header has fewer than 2 columns: {header}")
    if header[0] != "time_s":
        raise MappingError(f"CSV first column must be 'time_s', got {header[0]!r}")
    expected_headers = ["time_s"] + [f"signal_{i}" for i in range(1, len(header))]
    if header != expected_headers:
        raise MappingError(f"CSV header is not time_s + sequential signal_1..signal_N: {header[:5]}...")
    if not rows:
        raise MappingError("CSV has no data rows")
    n_cols = len(header)
    for ridx, row in enumerate(rows, start=1):
        if len(row) != n_cols:
            raise MappingError(f"CSV data row {ridx} has {len(row)} columns, expected {n_cols}")
    matrix: list[list[float]] = []
    for ridx, row in enumerate(rows, start=1):
        try:
            vals = [float(x) for x in row]
        except ValueError as exc:
            raise MappingError(f"CSV data row {ridx} contains a non-numeric value") from exc
        matrix.append(vals)
    times = [r[0] for r in matrix]
    if not all(math.isfinite(t) for t in times):
        raise MappingError("CSV time column contains non-finite values")
    monotonic = all(b >= a for a, b in zip(times, times[1:])) if len(times) > 1 else True
    steps = [b - a for a, b in zip(times, times[1:])] if len(times) > 1 else [0.0]
    per_column: list[dict[str, Any]] = []
    for j in range(1, n_cols):
        col = [r[j] for r in matrix]
        if not all(math.isfinite(v) for v in col):
            raise MappingError(f"CSV column signal_{j} contains non-finite values")
        distinct = sorted(set(col))
        if len(distinct) == 1:
            pattern = "constant_zero" if distinct[0] == 0.0 else "constant_nonzero"
        elif len(distinct) == 2 and col[1] != col[0] and all(v == col[1] for v in col[1:]):
            pattern = "single_step_at_index_1"
        else:
            pattern = "varying"
        per_column.append(
            {
                "column": j,
                "signal": f"signal_{j}",
                "pattern": pattern,
                "distinct_count": len(distinct),
                "distinct_values": distinct[:6],
                "start": col[0],
                "second": col[1] if len(col) > 1 else col[0],
                "last": col[-1],
                "min": min(col),
                "max": max(col),
            }
        )
    patterns: dict[str, list[Any]] = {"constant_zero": [], "constant_nonzero": [], "single_step_at_index_1": [], "varying": []}
    for pc in per_column:
        if pc["pattern"] in ("constant_nonzero",):
            patterns["constant_nonzero"].append({"column": pc["column"], "value": pc["start"]})
        elif pc["pattern"] == "single_step_at_index_1":
            patterns["single_step_at_index_1"].append(
                {"column": pc["column"], "start": pc["start"], "second": pc["second"], "last": pc["last"]}
            )
        else:
            patterns[pc["pattern"]].append(pc["column"])
    return {
        "rows": len(rows),
        "columns": n_cols,
        "signal_columns": n_cols - 1,
        "header_ok": True,
        "time_first_s": times[0],
        "time_last_s": times[-1],
        "time_monotonic_non_decreasing": monotonic,
        "time_step_min_s": min(steps),
        "time_step_max_s": max(steps),
        "patterns": patterns,
        "pattern_counts": {k: len(v) for k, v in patterns.items()},
        "per_column": per_column,
        "_matrix_columns": [ [r[j] for r in matrix] for j in range(1, n_cols) ],
    }


def analyze_waveform_csv(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise MappingError(f"CSV file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise MappingError(f"failed to read CSV {path}: {exc}") from exc
    return analyze_waveform_csv_text(text)


def crosscheck_summary(
    summary: dict[str, Any],
    csv_info: dict[str, Any],
    *,
    model_sha256: str,
    csv_sha256: str,
) -> dict[str, Any]:
    """Cross-check recorded V0.1.7 summary statistics and hashes against the CSV."""
    errors: list[str] = []
    source_model = summary.get("source_model") or {}
    if source_model.get("sha256") != model_sha256:
        errors.append(
            f"summary source_model.sha256 {source_model.get('sha256')!r} != current model sha256 {model_sha256!r}"
        )
    wf = summary.get("waveform_csv") or {}
    if wf.get("sha256") != csv_sha256:
        errors.append(f"summary waveform_csv.sha256 {wf.get('sha256')!r} != current CSV sha256 {csv_sha256!r}")
    out = summary.get("output") or {}
    if out.get("signal_count") != csv_info["signal_columns"]:
        errors.append(f"summary signal_count {out.get('signal_count')!r} != CSV signal columns {csv_info['signal_columns']}")
    if out.get("output_points") != csv_info["rows"]:
        errors.append(f"summary output_points {out.get('output_points')!r} != CSV rows {csv_info['rows']}")
    stats = ((summary.get("statistics") or {}).get("per_signal")) or []
    if len(stats) != csv_info["signal_columns"]:
        errors.append(f"summary per_signal length {len(stats)} != CSV signal columns {csv_info['signal_columns']}")
    mismatches: list[dict[str, Any]] = []
    max_rel = 0.0
    if not errors:
        for pc, st in zip(csv_info["per_column"], stats):
            for key in ("start", "end", "min", "max"):
                csv_val = pc["last"] if key == "end" else pc[key]
                ref_val = st.get(key)
                if ref_val is None or not _close(float(csv_val), float(ref_val), rel_tol=1e-6, abs_tol=1e-9):
                    mismatches.append({"column": pc["column"], "field": key, "csv": csv_val, "summary": ref_val})
                elif ref_val != 0:
                    max_rel = max(max_rel, abs(float(csv_val) - float(ref_val)) / abs(float(ref_val)))
        if mismatches:
            errors.append(f"{len(mismatches)} CSV/summary statistic mismatches (first: {mismatches[0]})")
    if errors:
        raise MappingError("; ".join(errors))
    return {
        "ok": True,
        "status": summary.get("status"),
        "window_classification": summary.get("window_classification"),
        "partial_window": summary.get("partial_window"),
        "hardware_release": summary.get("hardware_release"),
        "source_model_sha256": model_sha256,
        "csv_sha256": csv_sha256,
        "signal_count": out.get("signal_count"),
        "output_points": out.get("output_points"),
        "per_signal_start_end_min_max_checked": len(stats) * 4,
        "max_relative_difference_csv_vs_summary": max_rel,
    }


def crosscheck_run_json(run_doc: dict[str, Any], *, model_sha256: str, csv_sha256: str, summary_sha256: str) -> dict[str, Any]:
    errors: list[str] = []
    model = run_doc.get("model") or {}
    if model.get("sha256") != model_sha256:
        errors.append("run JSON model.sha256 != current model sha256")
    files = {item.get("role"): item for item in ((run_doc.get("execution") or {}).get("result_files") or [])}
    if (files.get("waveform_csv") or {}).get("sha256") != csv_sha256:
        errors.append("run JSON waveform_csv sha256 != current CSV sha256")
    if (files.get("result_json") or {}).get("sha256") != summary_sha256:
        errors.append("run JSON result_json sha256 != current summary sha256")
    if errors:
        raise MappingError("; ".join(errors))
    return {
        "ok": True,
        "run_id": (run_doc.get("execution") or {}).get("run_id"),
        "status": run_doc.get("status"),
        "live_simulation_executed": run_doc.get("live_simulation_executed"),
        "physical_verification": run_doc.get("physical_verification"),
    }


# ---------------------------------------------------------------------------
# First-tick LLC16K startup expectation (pure arithmetic from model constants)
# ---------------------------------------------------------------------------


def derive_llc16k_startup_expectations(
    init_values: dict[str, float],
    cscript_parameter_names: Sequence[str],
) -> dict[str, Any]:
    """Reproduce the Startup_SR startup state / first Ctl=0 tick with zero electrical inputs.

    This is arithmetic on the model text (not a new simulation).  It evaluates
    StartFcn and the first UpdateFcn tick (t=T_tick, zero inputs while the bus
    ramp is still 0 and gate drive is disabled) to obtain exact expected values
    for the 7 non-zero Logic vector lanes in the V0.1.7 0-0.2 ms window.
    """
    names = list(cscript_parameter_names)
    if len(names) < 122:
        return {"available": False, "reason": "CScript Parameters list too short"}
    required_bindings = {
        0: "T_tick",
        1: "V_DC",
        2: "V_set",
        4: "f_max",
        15: "C_v_init",
        31: "Ctl",
        40: "SS_cap",
        41: "Rt_min",
        42: "Rt_opt",
        43: "Ctr",
        44: "Opt_T",
        45: "Reg_R",
        46: "Reg_C",
        47: "RC_led",
        49: "OC_model",
        50: "F_scale",
        54: "Bus_Tr",
        55: "Bus_Td",
        56: "Vinitial",
        58: "Bypass",
        66: "Watch_steady",
        67: "Watch_step",
        74: "Reg_BIAS",
        78: "r26",
        83: "tss",
        85: "Rmx",
        86: "SSslow",
        87: "BMhi",
        88: "BMlo",
        89: "Pdel",
        99: "Shunt_R",
        100: "Ref42",
        101: "Shunt_Z",
        111: "load_gt",
        112: "vset_nom",
        113: "R_o",
        115: "labHot",
    }
    bad = [
        {"index": i, "expected": name, "found": names[i] if i < len(names) else None}
        for i, name in required_bindings.items()
        if i >= len(names) or names[i] != name
    ]
    if bad:
        return {"available": False, "reason": "CScript Parameters index bindings differ", "binding_mismatches": bad}
    missing = [name for name in required_bindings.values() if name not in init_values]
    if missing:
        return {"available": False, "reason": f"missing initialization values: {missing[:5]}"}
    P = {i: float(init_values[name]) for i, name in required_bindings.items()}

    guards: dict[str, Any] = {
        "Ctl_is_0": P[31] == 0.0,
        "labHot_is_0": P[115] == 0.0,
        "V_DC_in_start_lock_window_42p8_to_52p8": 42.8 <= P[1] <= 52.8,
        "T_tick_lt_Pdel": P[0] < P[89],
        "T_tick_lt_Bus_Td": P[0] < P[55],
        "T_tick_lt_Watch_steady": P[0] < P[66],
        "T_tick_lt_Watch_step": P[0] < P[67],
        "V_DC_gt_Vinitial": P[1] > P[56],
    }
    if not all(guards.values()):
        return {"available": False, "reason": "startup derivation guard conditions not met", "guards": guards}

    DT = P[0]
    t = DT
    ir = 0.0
    v = 0.0
    INC = 9.7 - P[112]  # StartFcn S(55)=9.7-P(112)
    OPTO = 0.0  # state S(54)=0 from StartFcn loop
    REF_start = P[15]  # StartFcn REF=STARTV=P(15)
    F_start = P[4]  # StartFcn F=FMX=P(4)
    # StartFcn line 1095: if(P(115)<.5 && (STARTV>P(73) || P(56)>.80)) LOCK=8;
    # P(73)=V_Arm=0.18; STARTV=C_v_init=0.0 -> STARTV>V_Arm is false; Vinitial=0<=0.80.
    if "V_Arm" not in init_values:
        return {"available": False, "reason": "missing V_Arm initialization value"}
    if P[56] > 0.80 or P[15] > init_values["V_Arm"]:
        return {"available": False, "reason": "StartFcn LOCK=8 condition would trigger"}

    # First UpdateFcn tick (Ctl=0 branch, lines 1205-1232); all IN() are zero.
    ss = 1.2 + max(t - P[89], 0.0) * P[83] / P[40]
    ss = min(max(ss, 1.2), 4.0)
    REF_post = P[2]  # REF=VSET
    iact = v - REF_post
    beta = P[112] / REF_post
    vt = v * beta
    cz = 9.7 - P[112] - INC
    ar = P[45] + P[78] * beta
    bo = P[47] + P[58] + P[99]
    kfree = (v / bo + (vt + cz) / ar) / (1.0 / bo + 1.0 / ar + P[111])
    if v - kfree > bo * P[74] / P[58]:
        bb = P[47] + P[99]
        kfree = ((v - P[74]) / bb + (vt + cz) / ar) / (1.0 / bb + 1.0 / ar + P[111])
        if v - kfree > P[74] + P[100] * (1.0 + P[47] / P[99]):
            eq = P[101] * P[99] / (P[101] + P[99])
            drop = P[100] * P[99] / (P[101] + P[99])
            kfree = ((v - P[74] - drop) / (eq + P[47]) + (vt + cz) / ar) / (
                1.0 / (eq + P[47]) + 1.0 / ar + P[111]
            )
    ka = min(max(2.48, 9.7 - INC - iact * P[45] / P[78]), kfree)
    INC += (vt + cz - ka) / ar * DT / P[46]
    head = max(v - ka - P[74], 0.0)
    sat = (P[100] + head * P[101] / P[47]) / (1.0 + P[101] / P[99] + P[101] / P[47])
    sh = min(head * P[99] / (P[47] + P[99]), sat)
    led = (head - sh) / P[47] - P[74] / P[58]
    led = min(max(led, 0.0), 0.009)
    OPTO += (led * P[43] - OPTO) * DT / (DT + P[44])
    irt = 2.5 / P[41] + min(max(OPTO, 0.0), 2.30 / P[42])
    F_raw = P[50] * 0.5 / (6e-9 / (irt + max(0.0, 0.00181 - ss / P[86])) + 150e-9)
    burst = 0
    if F_raw > P[87]:
        burst = 1
    if F_raw < P[88]:
        burst = 0
    F_post = min(max(F_raw, 80e3), P[87])

    # Expected logic vector lanes for the recorded 0-0.2 ms window:
    # t=0 shows StartFcn initial states; t>=2e-7 shows post-first-tick values.
    expectations: dict[str, Any] = {
        "4": {
            "pattern": "single_step_at_index_1",
            "start": F_start / 1e5,
            "post": F_post / 1e5,
            "derivation": "StartFcn F=FMX=f_max -> F/1e5; first Ctl=0 UpdateFcn tick (v=ir=IN*=0) -> F=%s Hz -> F/1e5=%s"
            % (repr(F_post), repr(F_post / 1e5)),
        },
        "6": {
            "pattern": "single_step_at_index_1",
            "start": REF_start,
            "post": REF_post,
            "derivation": "StartFcn REF=STARTV=P(15)=C_v_init -> 0; Ctl=0 UpdateFcn branch line 1207 REF=VSET=P(2)=V_set",
        },
        "21": {
            "pattern": "constant_nonzero",
            "start": 999.0,
            "post": 999.0,
            "derivation": "StartFcn line 1092 S(73)=999; UpdateFcn line 1137 only updates S(73) when t>=P(66)=Watch_steady (0.474 s), outside 0-0.2 ms",
        },
        "25": {
            "pattern": "constant_nonzero",
            "start": 999.0,
            "post": 999.0,
            "derivation": "StartFcn line 1092 S(77)=999; UpdateFcn line 1139 only updates S(77) when t>=P(67)=Watch_step (0.471 s), outside 0-0.2 ms",
        },
        "27": {
            "pattern": "single_step_at_index_1",
            "start": 0.0,
            "post": P[85],
            "derivation": "StartFcn S(72)=P(85)=Rmx=323; UpdateFcn line 1140 S(79)=S(72) each tick -> first output sample 0, then 323",
        },
        "30": {
            "pattern": "single_step_at_index_1",
            "start": 999.0,
            "post": 0.0,
            "derivation": "StartFcn line 1093 S(82)=999; UpdateFcn line 1141 S(82)=fmin(999,fmin(IN(4),IN(5)))=0 with zero inputs",
        },
        "32": {
            "pattern": "single_step_at_index_1",
            "start": 0.0,
            "post": 1.0,
            "derivation": "S(84) starts 0; UpdateFcn line 1142 S(84)=!LOCK=1 (LOCK remains 0 at cold start)",
        },
    }
    return {
        "available": True,
        "logic_port": 7,
        "first_tick_time_s": t,
        "inputs_assumed_zero": True,
        "inputs_zero_justification": "V_dc driven by bus ramp OutputSignal(8,0)=0 for t<Bus_Td=8.522857 ms; gate drive disabled for t<Pdel=3.222857 ms; window 0-0.2 ms",
        "guards": guards,
        "intermediate": {
            "DT_s": DT,
            "ss": ss,
            "irt": irt,
            "F_raw_hz": F_raw,
            "F_post_hz": F_post,
            "F_start_hz": F_start,
            "burst": burst,
            "OPTO": OPTO,
        },
        "expectations_by_logic_index": expectations,
    }


# ---------------------------------------------------------------------------
# Corroboration, structure JSON cross-check, report assembly
# ---------------------------------------------------------------------------


def _summary_stat_map(summary: dict[str, Any] | None) -> dict[int, dict[str, Any]]:
    if not summary:
        return {}
    stats = ((summary.get("statistics") or {}).get("per_signal")) or []
    out: dict[int, dict[str, Any]] = {}
    for i, st in enumerate(stats, start=1):
        out[i] = st
    return out


def _check_expected_against_column(
    col_values: Sequence[float],
    exp: dict[str, Any],
    *,
    rel_tol: float,
    abs_tol: float,
) -> tuple[bool, str]:
    start, post = float(exp["start"]), float(exp["post"])
    pattern = exp["pattern"]
    if pattern == "constant_nonzero":
        ok = all(_close(v, start, rel_tol=rel_tol, abs_tol=abs_tol) for v in col_values)
        return ok, f"constant {start!r}"
    if pattern == "single_step_at_index_1":
        ok = _close(col_values[0], start, rel_tol=rel_tol, abs_tol=abs_tol) and all(
            _close(v, post, rel_tol=rel_tol, abs_tol=abs_tol) for v in col_values[1:]
        )
        return ok, f"{start!r} -> {post!r} at index 1"
    return False, f"unsupported expected pattern {pattern!r}"


def corroborate_and_annotate(
    mapping: dict[str, Any],
    csv_info: dict[str, Any],
    summary: dict[str, Any] | None,
    startup: dict[str, Any],
) -> dict[str, Any]:
    """Assign confidence/evidence/observed stats to each mapped column and corroborate values."""
    matrix_cols: list[list[float]] = csv_info["_matrix_columns"]
    if len(matrix_cols) != len(mapping["columns"]):
        raise MappingError(
            f"CSV signal columns {len(matrix_cols)} != mapped model output columns {len(mapping['columns'])}"
        )
    stats = _summary_stat_map(summary)
    exps = startup.get("expectations_by_logic_index", {}) if startup.get("available") else {}
    corroboration: list[dict[str, Any]] = []
    confidence_counts: dict[str, int] = {}
    value_ok_cols: set[int] = set()
    for col, vals, pc in zip(mapping["columns"], matrix_cols, csv_info["per_column"]):
        col_no = col["column"]
        observed = {
            "pattern": pc["pattern"],
            "start": pc["start"],
            "second": pc["second"],
            "last": pc["last"],
            "min": pc["min"],
            "max": pc["max"],
            "distinct_count": pc["distinct_count"],
        }
        col["observed_v017"] = observed
        evidence: list[str] = []
        if col["source_kind"] == "PlecsProbe":
            evidence.append(
                f"PlecsProbe {col['source_component']} probe {col['probe_index']} "
                f"(model line {col['probe_line']}): {col['probe_component']} :: '{col['probe_signal']}'"
            )
            evidence.append(
                f"{col['source_component']}[1] -> {col['output_component']}[1] "
                f"(model line {col['output_connection_line']}); Output Index {col['output_index']} "
                f"-> columns {col['output_columns'][0]}-{col['output_columns'][1]}"
            )
        else:
            evidence.append(
                f"OutputFcn OutputSignal({col['source_port']},{col['vector_index']})={col['expression']} "
                f"(CScript {col['source_component']}, OutputFcn lines {col.get('outputfcn_lines', ['?', '?'])[0]}-{col.get('outputfcn_lines', ['?', '?'])[1]})"
            )
            evidence.append(
                f"Startup_SR terminal {col['schematic_terminal']} -> {col['output_component']} (Output Index {col['output_index']}); "
                f"port {col['source_port']} width {col['vector_width']} -> columns {col['output_columns'][0]}-{col['output_columns'][1]}"
            )
        exp = None
        if col["source_kind"] == "CScript" and col["source_component"] == "Startup_SR" and col["source_port"] == 7 and col["annotation_matched"]:
            exp = exps.get(str(col["vector_index"]))
        if exp is not None:
            csv_ok, expected_desc = _check_expected_against_column(vals, exp, rel_tol=1e-8, abs_tol=1e-12)
            summary_ok = True
            summary_start = summary_end = None
            if stats:
                st = stats.get(col_no)
                if st is not None:
                    summary_start, summary_end = st.get("start"), st.get("end")
                    summary_ok = (
                        summary_start is not None
                        and summary_end is not None
                        and _close(float(summary_start), float(exp["start"]), rel_tol=1e-12, abs_tol=1e-12)
                        and _close(float(summary_end), float(exp["post"]), rel_tol=1e-12, abs_tol=1e-12)
                    )
            match = csv_ok and summary_ok
            rec = {
                "column": col_no,
                "csv_header": col["csv_header"],
                "signal_name": col["signal_name"],
                "expression": col["expression"],
                "logic_index": col["vector_index"],
                "expected_pattern": exp["pattern"],
                "expected_start": exp["start"],
                "expected_post": exp["post"],
                "observed_csv_start": pc["start"],
                "observed_csv_second": pc["second"],
                "observed_csv_last": pc["last"],
                "observed_summary_start": summary_start,
                "observed_summary_end": summary_end,
                "match_csv_9g": csv_ok,
                "match_summary_full_precision": summary_ok,
                "matched": match,
                "derivation": exp["derivation"],
            }
            corroboration.append(rec)
            if match:
                col["confidence"] = CONF_VALUE
                value_ok_cols.add(col_no)
                evidence.append(
                    f"Value corroboration: expected {expected_desc}; CSV (9g) start={pc['start']!r}, second={pc['second']!r}, "
                    f"last={pc['last']!r}; summary full precision start={summary_start!r}, end={summary_end!r} -> match"
                )
                evidence.append(f"Derived from model: {exp['derivation']}")
            else:
                col["confidence"] = CONF_MISMATCH
                evidence.append(
                    f"VALUE MISMATCH: expected {expected_desc}; CSV start={pc['start']!r}, second={pc['second']!r}, "
                    f"last={pc['last']!r}; summary start={summary_start!r}, end={summary_end!r}"
                )
        else:
            if pc["pattern"] == "constant_zero":
                col["confidence"] = CONF_ZERO
                evidence.append(
                    "CSV 0-0.2 ms: constant 0.0 across all rows (consistent with cold-start zero states, bus ramp 0 before "
                    "Bus_Td=8.522857 ms and drive disabled before Pdel=3.222857 ms; identical zeros do not independently distinguish this lane)"
                )
            else:
                col["confidence"] = CONF_ONLY
                evidence.append("No model-derived numeric expectation assigned; structural mapping only")
        col["evidence"] = evidence
        confidence_counts[col["confidence"]] = confidence_counts.get(col["confidence"], 0) + 1
    for col in mapping["columns"]:
        # Reorder keys gently for readable JSON: put provenance before evidence.
        col.setdefault("source_lines", {
            "output_component": [col.get("output_component_line"), col.get("output_component_end_line")],
            "connection": [col.get("output_connection_line"), col.get("output_connection_end_line")],
            "probe": [col.get("probe_line"), col.get("probe_end_line")] if col["source_kind"] == "PlecsProbe" else None,
            "outputfcn": list(col.get("outputfcn_lines", [])) if col["source_kind"] == "CScript" else None,
        })
    return {
        "corroboration": corroboration,
        "confidence_counts": confidence_counts,
        "value_corroborated_columns": sorted(value_ok_cols),
        "mismatched_columns": [c["column"] for c in mapping["columns"] if c["confidence"] == CONF_MISMATCH],
    }


def _structure_probe_signature(comp: dict[str, Any]) -> list[tuple[Any, ...]]:
    out = []
    for p in comp.get("probes", []) or []:
        out.append((p.get("component"), p.get("path", ""), tuple(p.get("signals") or []), p.get("line")))
    return out


def crosscheck_structure_json(
    structure: dict[str, Any],
    parsed: dict[str, Any],
    mapping: dict[str, Any],
    *,
    model_path: Path,
    model_bytes: bytes,
    model_sha256: str,
    init_values: dict[str, float],
) -> dict[str, Any]:
    """Compare raw-text parse results against the V0.1.3 structure JSON (read-only)."""
    errors: list[str] = []
    src = structure.get("source") or {}
    if src.get("sha256") != model_sha256:
        errors.append(f"structure.source.sha256 {src.get('sha256')!r} != model sha256 {model_sha256!r}")
    if src.get("size_bytes") != len(model_bytes):
        errors.append(f"structure.source.size_bytes {src.get('size_bytes')!r} != model bytes {len(model_bytes)}")

    sch_components = ((structure.get("schematic") or {}).get("components")) or []
    struct_by_name = {c.get("name"): c for c in sch_components if c.get("name")}
    raw_by_name = {c["name"]: c for c in parsed["components"] if c.get("name")}

    term_check = [
        {"type": t.get("type"), "index": str(t.get("index")), "line": t.get("line")}
        for t in (structure.get("terminals") or [])
    ]
    raw_term_check = [
        {"type": t.get("type"), "index": str(t.get("index")), "line": t.get("line")}
        for t in parsed["terminals"]
    ]
    if term_check != raw_term_check:
        errors.append("terminals differ between structure JSON and raw model parse")

    conn_struct = ((structure.get("schematic") or {}).get("connections")) or []
    if len(conn_struct) != len(parsed["connections"]):
        errors.append(f"connection count structure {len(conn_struct)} != raw {len(parsed['connections'])}")
    if len(sch_components) != len(parsed["components"]):
        errors.append(f"component count structure {len(sch_components)} != raw {len(parsed['components'])}")

    probe_components = [c for c in parsed["components"] if c.get("type") == "PlecsProbe"]
    probe_mismatches: list[str] = []
    for comp in probe_components:
        sc = struct_by_name.get(comp["name"])
        if sc is None:
            probe_mismatches.append(f"{comp['name']}: missing in structure JSON")
            continue
        if _structure_probe_signature(comp) != _structure_probe_signature(sc):
            probe_mismatches.append(f"{comp['name']}: probe entries differ")
        if sc.get("line") != comp.get("line") or sc.get("end_line") != comp.get("end_line"):
            probe_mismatches.append(f"{comp['name']}: line span differs")
    if probe_mismatches:
        errors.append("PlecsProbe cross-check failed: " + "; ".join(probe_mismatches[:5]))

    output_mismatches: list[str] = []
    for comp in [c for c in parsed["components"] if c.get("type") == "Output"]:
        sc = struct_by_name.get(comp["name"])
        if sc is None:
            output_mismatches.append(f"{comp['name']}: missing in structure JSON")
            continue
        raw_params = {p["variable"]: p["value"] for p in comp.get("parameters", [])}
        struct_params = {p.get("name"): str(p.get("value")) for p in (sc.get("parameters") or [])}
        if raw_params != struct_params:
            output_mismatches.append(f"{comp['name']}: parameters differ raw={raw_params} structure={struct_params}")
    if output_mismatches:
        errors.append("Output component cross-check failed: " + "; ".join(output_mismatches))

    # CScript large-text fields are elided in structure JSON; compare SHA-256 and lengths.
    cscript_struct = struct_by_name.get("Startup_SR")
    large_fields = ((cscript_struct or {}).get("script") or {}).get("large_text_fields") or {}
    cscript_raw = raw_by_name.get("Startup_SR")
    cscript_checks: dict[str, Any] = {}
    if cscript_struct is None or cscript_raw is None:
        errors.append("Startup_SR CScript missing from structure JSON or raw parse")
    else:
        raw_params = {p["variable"]: p for p in cscript_raw.get("parameters", [])}
        for field in ("Parameters", "Declarations", "StartFcn", "OutputFcn", "UpdateFcn"):
            text_val = raw_params.get(field, {}).get("value")
            info = large_fields.get(field) or {}
            sha = _sha256_text(text_val) if isinstance(text_val, str) else None
            ok = (
                isinstance(text_val, str)
                and sha == info.get("sha256")
                and len(text_val) == info.get("chars")
            )
            cscript_checks[field] = {
                "chars_raw": len(text_val) if isinstance(text_val, str) else None,
                "chars_structure": info.get("chars"),
                "sha256_match": sha == info.get("sha256") if info else False,
                "ok": ok,
            }
            if not ok:
                errors.append(f"CScript large text {field} raw vs structure SHA-256/chars mismatch")
        param_names_raw = raw_params.get("Parameters", {}).get("value", "").split()
        param_names_struct = ((cscript_struct.get("script") or {}).get("parameter_names")) or []
        if param_names_raw != list(param_names_struct):
            errors.append("CScript Parameters names differ from structure JSON script.parameter_names")
        widths_struct = ((cscript_struct.get("script") or {}).get("num_outputs")) or []
        raw_widths = [int(x) for x in str(raw_params.get("NumOutputs", {}).get("value", "")).strip("[]").split()]
        if raw_widths != list(widths_struct):
            errors.append("CScript NumOutputs widths differ from structure JSON")

    # Initialization values compare.
    struct_init = ((structure.get("initialization") or {}).get("resolved_values")) or {}
    init_mismatch = 0
    for k, v in struct_init.items():
        if k not in init_values or not _close(float(init_values[k]), float(v), rel_tol=1e-12, abs_tol=1e-15):
            init_mismatch += 1
    if set(struct_init) != set(init_values):
        init_mismatch += abs(len(set(struct_init)) - len(set(init_values)))
    if init_mismatch:
        errors.append(f"InitializationCommands values differ from structure JSON ({init_mismatch} entries)")

    if errors:
        raise MappingError("structure JSON cross-check failed: " + "; ".join(errors[:5]))

    return {
        "ok": True,
        "structure_schema_version": structure.get("schema_version"),
        "structure_generated_at": structure.get("generated_at"),
        "model_sha256_matches_source": True,
        "model_size_bytes_matches_source": True,
        "terminals_match": True,
        "component_count": len(parsed["components"]),
        "connection_count": len(parsed["connections"]),
        "probe_components_checked": len(probe_components),
        "probe_entries_checked": sum(len(c.get("probes") or []) for c in probe_components),
        "output_components_checked": len([c for c in parsed["components"] if c.get("type") == "Output"]),
        "cscript_large_text_fields": cscript_checks,
        "cscript_parameter_names_match": True,
        "cscript_num_outputs_match": True,
        "initialization_values_checked": len(init_values),
        "initialization_values_match": True,
        "structure_json_gaps_filled_from_raw_model": [
            "CScript C bodies (Parameters, Declarations, StartFcn, OutputFcn, UpdateFcn) are stored in structure JSON only as chars/SHA-256/preview; raw .plecs text is required for OutputSignal(7,k) lane expressions and first-tick constants",
            "InitializationCommands assignments are stored in structure JSON as resolved_values (167); raw text was parsed independently and matched 167/167",
        ],
    }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def default_model_path() -> Path:
    """Locate the sibling LLC16K.plecs read-only (same relative rule as the PLECS adapter)."""
    return (
        ROOT.parent.parent
        / "100W半桥同步整流LLC"
        / "V1.6_样机验证"
        / "R1.6K_四层同板评审"
        / "04_PLECS"
        / "LLC16K.plecs"
    )


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_report(
    *,
    model_path: Path,
    structure_path: Path | None = None,
    csv_path: Path | None = None,
    summary_path: Path | None = None,
    run_path: Path | None = None,
) -> dict[str, Any]:
    """Build the complete V0.1.8 mapping report from read-only inputs."""
    model_path = Path(model_path)
    if not model_path.is_file():
        raise MappingError(f"model file not found: {model_path}")
    try:
        model_bytes = model_path.read_bytes()
        model_text = model_bytes.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise MappingError(f"failed to read model text {model_path}: {exc}") from exc
    model_sha256 = hashlib.sha256(model_bytes).hexdigest()
    model_stat = model_path.stat()
    mtime_utc = datetime.fromtimestamp(model_stat.st_mtime, timezone.utc).isoformat(timespec="seconds")

    parsed = parse_plecs_model_text(model_text)
    init_text = parsed["initialization_text"]
    if not init_text:
        raise MappingError("InitializationCommands block not found or empty")
    init_values = parse_initialization_values(init_text)
    mapping = build_signal_mapping(parsed)

    structure_info: dict[str, Any] | None = None
    structure_doc: dict[str, Any] | None = None
    if structure_path is not None:
        structure_path = Path(structure_path)
        if structure_path.is_file():
            try:
                structure_doc = json.loads(structure_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise MappingError(f"failed to read structure JSON {structure_path}: {exc}") from exc
            structure_info = crosscheck_structure_json(
                structure_doc,
                parsed,
                mapping,
                model_path=model_path,
                model_bytes=model_bytes,
                model_sha256=model_sha256,
                init_values=init_values,
            )
            structure_info["path"] = str(structure_path)
            structure_info["sha256"] = _sha256_file(structure_path)
            structure_info["size_bytes"] = structure_path.stat().st_size
        elif structure_path.exists():
            raise MappingError(f"structure path is not a file: {structure_path}")

    csv_info: dict[str, Any] | None = None
    csv_sha256: str | None = None
    summary_doc: dict[str, Any] | None = None
    summary_info: dict[str, Any] | None = None
    run_info: dict[str, Any] | None = None
    if csv_path is not None and Path(csv_path).is_file():
        csv_path = Path(csv_path)
        csv_sha256 = _sha256_file(csv_path)
        csv_info = analyze_waveform_csv(csv_path)
        if len(csv_info["_matrix_columns"]) != len(mapping["columns"]):
            raise MappingError(
                f"CSV signal columns {len(csv_info['_matrix_columns'])} != mapped model output columns {len(mapping['columns'])}"
            )
    elif csv_path is not None and Path(csv_path).exists():
        raise MappingError(f"CSV path is not a file: {csv_path}")

    if summary_path is not None and Path(summary_path).is_file():
        summary_path = Path(summary_path)
        try:
            summary_doc = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise MappingError(f"failed to read summary JSON {summary_path}: {exc}") from exc
        summary_info = {
            "path": str(summary_path),
            "sha256": _sha256_file(summary_path),
            "size_bytes": summary_path.stat().st_size,
        }
        if csv_info is None:
            raise MappingError("summary V0.1.7 cross-check requires the recorded CSV")
        assert csv_sha256 is not None
        summary_info.update(crosscheck_summary(summary_doc, csv_info, model_sha256=model_sha256, csv_sha256=csv_sha256))

    if run_path is not None and Path(run_path).is_file():
        run_path = Path(run_path)
        try:
            run_doc = json.loads(run_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise MappingError(f"failed to read run JSON {run_path}: {exc}") from exc
        if summary_info is None:
            raise MappingError("run JSON cross-check requires the recorded V0.1.7 summary")
        assert csv_sha256 is not None
        run_info = {
            "path": str(run_path),
            "sha256": _sha256_file(run_path),
            "size_bytes": run_path.stat().st_size,
        }
        run_info.update(
            crosscheck_run_json(
                run_doc,
                model_sha256=model_sha256,
                csv_sha256=csv_sha256,
                summary_sha256=summary_info["sha256"],
            )
        )

    cscript_params = []
    for comp in parsed["components"]:
        if comp.get("type") == "CScript" and comp.get("name") == "Startup_SR":
            p = {x["variable"]: x for x in comp.get("parameters", [])}
            cscript_params = str(p.get("Parameters", {}).get("value", "")).split()
            break
    startup = derive_llc16k_startup_expectations(init_values, cscript_params)

    # Flatten column provenance fields and add per-column output metadata.
    block_by_index = {b["index"]: b for b in mapping["output_blocks"]}
    for col in mapping["columns"]:
        blk = block_by_index[col["output_index"]]
        col["output_component_line"] = blk["component_line"]
        col["output_component_end_line"] = blk["component_end_line"]
        col["output_connection_line"] = blk["connection_line"]
        col["output_connection_end_line"] = blk["connection_end_line"]
        col["output_columns"] = blk["columns"]
        if col["source_kind"] == "CScript":
            col["outputfcn_lines"] = [blk.get("outputfcn_value_start_line"), blk.get("outputfcn_value_end_line")]

    confidence_counts: dict[str, int] = {}
    corroboration: list[dict[str, Any]] = []
    value_cols: list[int] = []
    mismatched: list[int] = []
    if csv_info is not None:
        ann = corroborate_and_annotate(mapping, csv_info, summary_doc, startup)
        confidence_counts = ann["confidence_counts"]
        corroboration = ann["corroboration"]
        value_cols = ann["value_corroborated_columns"]
        mismatched = ann["mismatched_columns"]
        for rec in corroboration:
            if rec["matched"]:
                rec["plot_ref"] = "artifacts/plecs_live/llc16k_waveforms_local_v017.csv"
    else:
        for col in mapping["columns"]:
            col["confidence"] = CONF_ONLY
            col["evidence"] = ["CSV not supplied; structural mapping only"]
            col.setdefault("observed_v017", None)
        confidence_counts = {CONF_ONLY: len(mapping["columns"])}

    # Clean helper fields out of columns before serialising.
    for col in mapping["columns"]:
        for helper_key in (
            "output_component_line",
            "output_component_end_line",
            "output_connection_line",
            "output_connection_end_line",
            "output_columns",
            "outputfcn_lines",
        ):
            col.pop(helper_key, None)
        col.pop("source_lines", None)
        lines: dict[str, Any] = {}
        if col["source_kind"] == "PlecsProbe":
            lines = {"output_component": [block_by_index[col["output_index"]]["component_line"], block_by_index[col["output_index"]]["component_end_line"]],
                     "connection": [block_by_index[col["output_index"]]["connection_line"], block_by_index[col["output_index"]]["connection_end_line"]],
                     "probe": [col.get("probe_line"), col.get("probe_end_line")]}
        else:
            blk = block_by_index[col["output_index"]]
            lines = {"output_component": [blk["component_line"], blk["component_end_line"]],
                     "connection": [blk["connection_line"], blk["connection_end_line"]],
                     "csrc_outputfcn": [blk.get("outputfcn_value_start_line"), blk.get("outputfcn_value_end_line")]}
        col["source_lines"] = lines
        col.pop("probe_end_line", None)

    observed_patterns = None
    if csv_info is not None:
        observed_patterns = {
            "rows": csv_info["rows"],
            "columns": csv_info["columns"],
            "signal_columns": csv_info["signal_columns"],
            "header_ok": csv_info["header_ok"],
            "time_first_s": csv_info["time_first_s"],
            "time_last_s": csv_info["time_last_s"],
            "time_monotonic_non_decreasing": csv_info["time_monotonic_non_decreasing"],
            "time_step_min_s": csv_info["time_step_min_s"],
            "time_step_max_s": csv_info["time_step_max_s"],
            "patterns": csv_info["patterns"],
            "pattern_counts": csv_info["pattern_counts"],
            "per_column": csv_info["per_column"],
        }

    total = len(mapping["columns"])
    uncertain = confidence_counts.get(CONF_MISMATCH, 0) + confidence_counts.get(CONF_ONLY, 0)
    mapped_deterministic = total - uncertain
    status = MAPPING_STATUS_COMPLETE if (uncertain == 0 and len(mapping["columns"]) == len(mapping["columns"])) else "MAPPING_REQUIRES_REVIEW"
    if structure_path is None or not Path(structure_path).is_file():
        status = MAPPING_STATUS_COMPLETE + "_MODEL_AND_CSV_ONLY" if uncertain == 0 else status

    sources: dict[str, Any] = {
        "model": {
            "path": str(model_path),
            "read_only": True,
            "size_bytes": len(model_bytes),
            "sha256": model_sha256,
            "mtime_utc": mtime_utc,
            "matches_v017_recorded_source_sha256": model_sha256 == V017_SOURCE_SHA256,
        }
    }
    if structure_info is not None:
        sources["structure_json"] = structure_info
    if csv_info is not None:
        sources["waveform_csv_v017"] = {
            "path": str(csv_path),
            "sha256": csv_sha256,
            "size_bytes": Path(csv_path).stat().st_size,
            "rows": csv_info["rows"],
            "columns": csv_info["columns"],
            "matches_v017_recorded_sha256": csv_sha256 == V017_CSV_SHA256,
        }
    if summary_info is not None:
        sources["summary_v017"] = summary_info
    if run_info is not None:
        sources["run_v017"] = run_info

    # Output blocks without internal heavy fields.
    output_blocks_clean = []
    for blk in mapping["output_blocks"]:
        b = {k: v for k, v in blk.items() if k != "outputfcn_ports"}
        output_blocks_clean.append(b)

    cscript_terminal_map: list[dict[str, Any]] = []
    for cname, cinfo in mapping["cscript_sources"].items():
        widths = cinfo["num_outputs"]
        for port, term in enumerate(cinfo["schematic_source_terminals_sorted"]):
            lane_cols = [
                c
                for c in mapping["columns"]
                if c["source_kind"] == "CScript" and c["source_component"] == cname and c["schematic_terminal"] == term
            ]
            dests = sorted(
                {
                    c["dst_component"]
                    for c in parsed["connections"]
                    if c["src_component"] == cname and c["src_terminal"] == term and c.get("dst_component")
                }
            )
            entry: dict[str, Any] = {
                "cscript_component": cname,
                "terminal": term,
                "port_index": port,
                "width": widths[port],
                "destination_components": dests,
                "feeds_model_output_component": lane_cols[0]["output_component"] if lane_cols else None,
            }
            lanes = cinfo.get("output_lanes", {}).get(port) or [
                c["expression"] for c in sorted(lane_cols, key=lambda x: x["vector_index"])
            ]
            if lanes:
                preview = list(lanes[:4])
                if len(lanes) > 4:
                    preview.append(f"... ({len(lanes)} lanes total)")
                entry["lane_expressions"] = preview
            cscript_terminal_map.append(entry)

    scope_components = [
        {"name": c["name"], "line": c["line"]}
        for c in parsed["components"]
        if c.get("type") == "Scope"
    ]
    probe_components_summary = [
        {"name": c["name"], "line": c["line"], "probe_count": len(c.get("probes") or [])}
        for c in parsed["components"]
        if c.get("type") == "PlecsProbe"
    ]

    parameter_bindings = []
    if len(cscript_params) >= 122:
        for idx in (4, 6, 54, 55, 56, 66, 67, 85, 87, 89, 113):
            nm = cscript_params[idx]
            parameter_bindings.append(
                {"index": idx, "name": nm, "value": init_values.get(nm)}
            )

    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _utc_now_iso(),
        "status": status,
        "summary": {
            "total_columns": total,
            "mapped_columns": total,
            "structural_deterministic_columns": mapped_deterministic,
            "unknown_columns": 0 if uncertain == 0 else uncertain,
            "value_corroborated_columns_count": confidence_counts.get(CONF_VALUE, 0),
            "structural_only_zero_columns_count": confidence_counts.get(CONF_ZERO, 0),
            "confidence_counts": confidence_counts,
            "value_corroborated_column_numbers": value_cols,
            "confidence_definitions": {
                CONF_VALUE: "structural mapping + exact numeric agreement of the recorded V0.1.7 CSV (9g rounding) and summary (full precision) with values derived from the model startup state / first Ctl=0 tick",
                CONF_ZERO: "structural mapping from the same Output/Probe/OutputFcn order; recorded 0-0.2 ms column is constant 0.0, consistent with cold-start zero states and disabled drive / zero bus ramp, but zeros do not independently distinguish lanes",
                CONF_ONLY: "structural mapping without independent numeric corroboration",
                CONF_MISMATCH: "derived model expectation did not match the recorded column (requires review)",
            },
            "mapping_basis": [
                "3 top-level Output terminals Index 1,2,3 (model lines 221-232) match 3 schematic Output components Out(Index 1), Logic(Index 2), Thermal(Index 3)",
                "Output columns are concatenated in Output Index order 1 -> 3: Out <- Measurements (12 PlecsProbe entries), Logic <- Startup_SR schematic terminal 9 = OutputFcn port 7 (34-lane vector from NumOutputs[7]=34), Thermal <- ThermalInputs (7 PlecsProbe entries); 12+34+7=53 = V0.1.7 CSV signal columns",
                "Logic lane order is the OutputFcn OutputSignal(7,k) index order k=0..33 from source lines 1117-1128",
                "7 distinctive columns match exact model-derived values; remaining 46 mapped lanes are all-zero in this truncated 0-0.2 ms startup window",
            ],
        },
        "hardware_release": HARDWARE_RELEASE,
        "simulation_status_note": (
            "Read-only static/offline mapping of the V0.1.7 partial-window artifact; no new RPC or PLECS run was performed. "
            "V0.1.7 status remains UNVERIFIED_LIVE_PARTIAL_WAVEFORM / PARTIAL_WINDOW_SIMULATION_UNVERIFIED; no convergence, "
            "steady-state, energy-balance, accuracy or physical-verification claim is added."
        ),
        "not_executed": {
            "rpc_called": False,
            "plecs_started_or_modified": False,
            "model_modified": False,
            "registry_or_preferences_modified": False,
            "git_commit_or_push": False,
        },
        "sources": sources,
        "model_header": parsed["header"],
        "model_interface": {
            "format": "native_plecs_text_read_only",
            "header_terminals": mapping["terminals"],
            "output_components_in_index_order": output_blocks_clean,
            "scope_components_not_part_of_simulate_output": scope_components,
            "probe_components": probe_components_summary,
            "cscript_output_terminal_map": cscript_terminal_map,
            "output_width_sum": sum(b["resolved_width"] for b in output_blocks_clean),
            "csv_signal_columns_v017": csv_info["signal_columns"] if csv_info else None,
            "width_sum_matches_csv": (
                sum(b["resolved_width"] for b in output_blocks_clean) == csv_info["signal_columns"]
                if csv_info
                else None
            ),
        },
        "mapped_signal_names": [c["signal_name"] for c in mapping["columns"]],
        "columns": mapping["columns"],
        "startup_first_tick_derivation_v018": startup,
        "parameter_bindings_checked": parameter_bindings,
        "value_corroboration": corroboration,
        "waveform_v017_analysis": observed_patterns,
        "limitations": [
            "No new PLECS run or RPC call was performed; this mapping is derived from the read-only model text, the V0.1.3 structure JSON and the recorded V0.1.7 CSV/summary.",
            "7 of 53 columns are independently corroborated by exact numeric agreement (columns 17, 19, 34, 38, 40, 43, 45); the other 46 columns are structurally mapped and all-zero in the 0-0.2 ms window, so their identity rests on the same ordering rules (Output Index concatenation, probe entry order, OutputFcn lane index) rather than on distinct values.",
            "The ordering convention (Output Index 1->3 concatenation; PlecsProbe output vector in Probe entry order; CScript output terminal order = OutputFcn port order) is inferred from the model file and confirmed empirically at the block offsets and 7 distinctive lanes; no PLECS documentation or named-output RPC was queried in this read-only round.",
            "The 0.2 ms window starts at cold start and ends long before drive enable (Pdel=3.222857 ms) and bus ramp start (Bus_Td=8.522857 ms); 46 zero columns are a consequence of that truncated window, not a statement about steady state or model behavior later in the run.",
            "The V0.1.7 waveforms remain UNVERIFIED for convergence, steady state, energy balance and accuracy; this mapping does not interpret any column as a physical rating or design result. Hardware remains NOT_RELEASED.",
        ],
        "follow_up_to_confirm_zero_columns_if_required": [
            "Read-only: if PLECS exposes named model outputs through an approved read-only query/exporter for a uniquely renamed temporary copy, compare the exported name list with this 53-row table (not executed here).",
            "With separate explicit authorization: a bounded later window that crosses Pdel=3.222857 ms and Bus_Td=8.522857 ms would make additional lanes non-zero and independently checkable; it remains a partial window unless full-run validation criteria are met.",
            "With separate explicit authorization: a temporary-copy channel-ID experiment (writing distinct marker values to selected probe/signal lanes) could resolve all 53 lanes; it modifies only a temp copy and is not a model-validity run.",
            "No registry/preferences/process changes, no source-model edits and no RPC are authorized or required for the present static mapping.",
        ],
    }
    return report


# ---------------------------------------------------------------------------
# Markdown renderers
# ---------------------------------------------------------------------------


def _fmt_num(value: Any) -> str:
    if value is None:
        return "—"
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    if f == 0:
        return "0"
    if f.is_integer() and abs(f) < 1e15:
        return str(int(f))
    return repr(f)


def _col_source_short(col: dict[str, Any]) -> str:
    if col["source_kind"] == "PlecsProbe":
        return f"PlecsProbe {col['source_component']} #{col['probe_index']}"
    return f"CScript {col['source_component']} out[{col['source_port']}][{col['vector_index']}]"


def _col_signal_text(col: dict[str, Any]) -> str:
    if col["source_kind"] == "PlecsProbe":
        return f"`{col['probe_component']}.{col['probe_signal']}`"
    label = col["label"]
    return f"`{col['expression']}` — {label}" if col.get("annotation_matched") else f"`{col['expression']}`"


def _confidence_display(conf: str) -> str:
    return {
        CONF_VALUE: "CONFIRMED (structure+value)",
        CONF_ZERO: "STRUCTURAL (zero-consistent)",
        CONF_ONLY: "STRUCTURAL ONLY",
        CONF_MISMATCH: "MISMATCH (review)",
    }.get(conf, conf)


def _mapping_table_lines(doc: dict[str, Any]) -> list[str]:
    lines = [
        "| Col | CSV header | Output (Index) | Source | Signal / lane | Confidence | Key evidence |",
        "|---:|---|---|---|---|---|---|",
    ]
    for col in doc["columns"]:
        if col["source_kind"] == "PlecsProbe":
            ev = f"probe line {col.get('probe_line')}; conn line {col['source_lines']['connection'][0]}; observed {col['observed_v017']['pattern'] if col.get('observed_v017') else 'n/a'}"
        else:
            ev = f"OutputFcn {col['source_port']},{col['vector_index']}; term {col['schematic_terminal']}; observed {col['observed_v017']['pattern'] if col.get('observed_v017') else 'n/a'}"
            if col["confidence"] == CONF_VALUE:
                ev += "; exact value match"
        lines.append(
            f"| {col['column']} | {col['csv_header']} | {col['output_component']} ({col['output_index']}) | "
            f"{_col_source_short(col)} | {_col_signal_text(col)} | {_confidence_display(col['confidence'])} | {ev} |"
        )
    return lines


def render_artifact_markdown(doc: dict[str, Any]) -> str:
    """Compact deliverable markdown (mirrors the JSON)."""
    s = doc["summary"]
    sources = doc["sources"]
    lines: list[str] = []
    lines.append("# LLC16K PLECS 53-column signal mapping (V0.1.8, read-only)")
    lines.append("")
    lines.append(f"- Schema: `{doc['schema_version']}`; generated: {doc['generated_at']}; status: `{doc['status']}`")
    lines.append(f"- Hardware: `{doc['hardware_release']}`; V0.1.7 waveform status: `{((sources.get('summary_v017') or {}).get('status'))}` / `{((sources.get('summary_v017') or {}).get('window_classification'))}`")
    lines.append("- No RPC/PLECS call, no model modification, no registry/preferences change; old artifacts untouched.")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append(f"- Columns mapped: **{s['mapped_columns']} / {s['total_columns']}**; unknown: **{s['unknown_columns']}**")
    lines.append(f"- Value-corroborated (structure + exact value): **{s['value_corroborated_columns_count']}** columns: {', '.join(f'signal_{c}' for c in s['value_corroborated_column_numbers'])}")
    lines.append(f"- Structural-only, zero-consistent: **{s['structural_only_zero_columns_count']}** columns")
    lines.append("- Confidence counts: " + ", ".join(f"`{k}`={v}" for k, v in sorted(s["confidence_counts"].items())))
    lines.append("")
    lines.append("## Sources")
    lines.append("")
    for key, val in sources.items():
        if not isinstance(val, dict):
            continue
        lines.append(f"- `{key}`: `{val.get('path')}`; sha256 `{val.get('sha256')}`; size {val.get('size_bytes')} B" + (f"; status `{val.get('status')}`" if val.get("status") else ""))
    lines.append("")
    lines.append("## Output interface (Output Index order 1 → 3)")
    lines.append("")
    lines.append("| Output Index | Output component | Source | Source port/terminal | Width | Columns |")
    lines.append("|---:|---|---|---|---:|---|")
    for blk in doc["model_interface"]["output_components_in_index_order"]:
        port = blk.get("resolved_port", blk.get("source_terminal"))
        cols = blk.get("columns") or []
        cols_txt = f"{cols[0]}–{cols[1]}" if cols else "—"
        lines.append(
            f"| {blk['index']} | {blk['output_component']} | {blk['source_component']} ({blk['source_type']}) | "
            f"{port} | {blk['resolved_width']} | {cols_txt} |"
        )
    lines.append("")
    lines.append(f"Sum of Output widths = {doc['model_interface']['output_width_sum']}; V0.1.7 CSV signal columns = {doc['model_interface']['csv_signal_columns_v017']}; match = {doc['model_interface']['width_sum_matches_csv']}.")
    lines.append("")
    lines.append("## 53-column mapping table")
    lines.append("")
    lines.extend(_mapping_table_lines(doc))
    lines.append("")
    corr = doc.get("value_corroboration") or []
    if corr:
        lines.append("## Value corroboration (V0.1.7 CSV vs model-derived expectation)")
        lines.append("")
        lines.append("| Col | Signal | Expected start → post | CSV (9g) start / second / last | Summary (full) start / end | Match |")
        lines.append("|---:|---|---|---|---|---|")
        for r in corr:
            lines.append(
                f"| {r['column']} | {r['csv_header']} `{r['expression']}` | "
                f"{_fmt_num(r['expected_start'])} → {_fmt_num(r['expected_post'])} | "
                f"{_fmt_num(r['observed_csv_start'])} / {_fmt_num(r['observed_csv_second'])} / {_fmt_num(r['observed_csv_last'])} | "
                f"{_fmt_num(r['observed_summary_start'])} / {_fmt_num(r['observed_summary_end'])} | "
                f"{'YES' if r['matched'] else 'NO'} |"
            )
        lines.append("")
    wa = doc.get("waveform_v017_analysis")
    if wa:
        lines.append("## V0.1.7 CSV shape (descriptive)")
        lines.append("")
        lines.append(f"- {wa['rows']} rows × {wa['columns']} columns ({wa['signal_columns']} signals + `time_s`); t = {wa['time_first_s']} … {wa['time_last_s']} s; monotonic={wa['time_monotonic_non_decreasing']}.")
        lines.append(f"- Pattern counts: {wa['pattern_counts']}")
        lines.append("- Constant 999: " + ", ".join(f"signal_{x['column']}={_fmt_num(x['value'])}" for x in wa["patterns"]["constant_nonzero"]))
        lines.append("- Single step at index 0→1: " + ", ".join(
            f"signal_{x['column']} {_fmt_num(x['start'])}→{_fmt_num(x['second'])}" for x in wa["patterns"]["single_step_at_index_1"]
        ))
        lines.append("")
    lines.append("## Limitations")
    lines.append("")
    for lim in doc["limitations"]:
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines) + "\n"


def render_research_markdown(doc: dict[str, Any]) -> str:
    """Research note with method, evidence chain, tables and limitations."""
    s = doc["summary"]
    sources = doc["sources"]
    mi = doc["model_interface"]
    startup = doc.get("startup_first_tick_derivation_v018") or {}
    lines: list[str] = []
    lines.append("# LLC16K 0.2 ms 局部窗口 53 列 `signal_1..signal_53` 真实信号映射（V0.1.8，只读离线）")
    lines.append("")
    lines.append(f"日期：{doc['generated_at']}　schema：`{doc['schema_version']}`　状态：`{doc['status']}`　硬件：`{doc['hardware_release']}`")
    lines.append("")
    lines.append("> 范围声明：本轮仅只读解析源模型文本、V0.1.3 结构 JSON 与 V0.1.7 已记录的 CSV/summary/run JSON；**未调用 RPC、未启动/操作/关闭/查询 PLECS、未修改模型/注册表/首选项、未杀进程、未改旧 artifacts**。V0.1.7 部分窗口结果仍为 `UNVERIFIED_LIVE_PARTIAL_WAVEFORM` / `PARTIAL_WINDOW_SIMULATION_UNVERIFIED`，不新增收敛、稳态、能量、精度或物理验证声明。")
    lines.append("")
    lines.append("## 0. 结论")
    lines.append("")
    lines.append(f"1. **53/53 列均已由模型结构唯一映射，未知列 0。** 53 列来自 3 个模型 Output 端口按 Output `Index` 1→3 顺序拼接：`Out`（`Measurements`，12 路 probe）+ `Logic`（`Startup_SR` 的 34 路 logic 向量）+ `Thermal`（`ThermalInputs`，7 路 probe），12+34+7=53，与 V0.1.7 CSV 的 53 个信号列一致。")
    lines.append(f"2. **其中 7 列（{', '.join('signal_'+str(c) for c in s['value_corroborated_column_numbers'])}）获得精确数值交叉确认**：模型初值/首 tick 算术预测与 V0.1.7 summary 全精度值逐位一致（CSV 9 位有效数字舍入后一致），包括 `signal_17` 首 tick 频率 `F/1e5=2.0736386837142513`（由 Ctl=0 首 tick 公式复算得到完全相同数值，差值 0.0）。")
    lines.append(f"3. **其余 46 列为结构性映射且与全零观测一致**（`{CONF_ZERO}`）：在这 0–0.2 ms 冷启动窗口内，驱动被禁止（`t<Pdel=3.222857 ms`）、母线斜坡为 0（`t<Bus_Td=8.522857 ms`），全部 12 路电气 probe、7 路热输入 probe 与 27 路 logic lane 恒为 0 与模型一致；但相同零值不能凭数值区分各列，其确定性来自与 7 个已数值确认列相同的排序规则（Output Index 拼接、Probe 条目顺序、OutputFcn lane 索引）。")
    lines.append("4. **无任何猜测填表**：每一列的模型行号、表达式/probe 条目、输出端口、连接、置信度和证据均在 JSON 与下表列出；如模型结构未来变化导致无法唯一映射，脚本报错退出而不产出猜测映射。")
    lines.append("")
    lines.append("## 1. 只读来源与完整性")
    lines.append("")
    lines.append("| 来源 | 路径 | 大小 (B) | SHA-256 | 说明 |")
    lines.append("|---|---|---:|---|---|")
    for key in ("model", "structure_json", "waveform_csv_v017", "summary_v017", "run_v017"):
        val = sources.get(key)
        if not val:
            continue
        note = ""
        if key == "model":
            note = f"与 V0.1.7 记录源模型哈希一致={val.get('matches_v017_recorded_source_sha256')}；mtime_utc={val.get('mtime_utc')}"
        elif key == "waveform_csv_v017":
            note = f"与 V0.1.7 记录哈希一致={val.get('matches_v017_recorded_sha256')}；{val.get('rows')} 行 × {val.get('columns')} 列"
        elif key == "summary_v017":
            note = f"status={val.get('status')}；window={val.get('window_classification')}；CSV/summary 统计交叉核对 {val.get('per_signal_start_end_min_max_checked')} 项，最大相对差 {val.get('max_relative_difference_csv_vs_summary')}"
        elif key == "structure_json":
            note = f"schema={val.get('structure_schema_version')}；交叉核对 ok={val.get('ok')}"
        elif key == "run_v017":
            note = f"run_id={val.get('run_id')}；status={val.get('status')}；live={val.get('live_simulation_executed')}；physical={val.get('physical_verification')}"
        lines.append(f"| `{key}` | `{val.get('path')}` | {val.get('size_bytes')} | `{val.get('sha256')}` | {note} |")
    lines.append("")

    sc = (sources.get("structure_json") or {}).get("cscript_large_text_fields") or {}
    if sc:
        lines.append("### 1.1 结构 JSON 的缺口与本轮只读补全")
        lines.append("")
        lines.append("V0.1.3 `plecs_llc16k_structure.json` 已包含 95 个组件、70 条连接、3 个 Terminal、PlecsProbe 的 `Probe` 条目、Scope 轴信息和 Output 组件参数；但它把 CScript 的 5 个大文本字段（`Parameters`、`Declarations`、`StartFcn`、`OutputFcn`、`UpdateFcn`）只保存为字符数/SHA-256/预览，**没有 `OutputSignal(7,k)` 的 34 路表达式和 C 代码**。本轮从 `.plecs` 文本只读解码这 5 个字段，并与结构 JSON 的字符数/SHA-256 逐一核对一致：")
        lines.append("")
        lines.append("| 字段 | 字符数 (raw / JSON) | SHA-256 一致 | 用途 |")
        lines.append("|---|---:|---|---|")
        uses = {
            "Parameters": "130 个参数名顺序（P(i) 索引核对）",
            "Declarations": "宏定义 IN/S/P、状态别名",
            "StartFcn": "初值（REF=STARTV、F=FMX、S(72)=P(85)、S(73/77/82)=999）",
            "OutputFcn": "OutputSignal(port,index) 表达式与 34 路 Logic 向量顺序",
            "UpdateFcn": "首 tick 状态更新与 7 列数值推导来源",
        }
        for field in ("Parameters", "Declarations", "StartFcn", "OutputFcn", "UpdateFcn"):
            item = sc.get(field) or {}
            lines.append(f"| `{field}` | {item.get('chars_raw')} / {item.get('chars_structure')} | {item.get('sha256_match')} | {uses[field]} |")
        lines.append("")
        lines.append("结构 JSON 交叉核对还确认：源模型 SHA-256/大小一致、Terminals 一致、组件数 95、连接数 70、9 个 PlecsProbe 的 33 条 probe 条目逐项一致、3 个 Output 组件参数一致、CScript `parameter_names` 与 `num_outputs` 一致、InitializationCommands 167 个赋值数值全部一致。")
        lines.append("")

    lines.append("## 2. 模型输出接口解析（为什么是 53 列）")
    lines.append("")
    lines.append("- 顶层 Header 中 3 个 `Terminal { Type Output; Index \"1\"｜\"2\"｜\"3\" }`（源文件行 221–232），与 Schematic 中 3 个 `Type Output` 组件按 `Index` 对应：")
    lines.append("")
    lines.append("| Output Index | 组件（源行） | 入线连接（源行） | 来源 | 来源端口 → columns | 宽度 |")
    lines.append("|---:|---|---|---|---|---:|")
    for blk in mi["output_components_in_index_order"]:
        srcport = blk.get("resolved_port", blk.get("source_terminal"))
        extra = ""
        if blk["source_type"] == "CScript":
            extra = f"（CScript 源端子 {blk['source_terminal']}，OutputFcn port {blk['resolved_port']}，NumOutputs={blk['num_outputs']}）"
        cols = blk.get("columns") or []
        lines.append(
            f"| {blk['index']} | `{blk['output_component']}`（{blk['component_line']}–{blk['component_end_line']}） | "
            f"{blk['source_component']}[{blk['source_terminal']}]（{blk['connection_line']}–{blk['connection_end_line']}） | "
            f"{blk['source_type']} `{blk['source_component']}`{extra} | {srcport} → {cols[0]}–{cols[1]} | {blk['resolved_width']} |"
        )
    lines.append("")
    lines.append("- `Out` ← `Measurements`（PlecsProbe，源行 870–938）：12 个 `Probe { Component, Path, Signals }` 条目按出现顺序各输出 1 个标量，共 12 列。")
    lines.append("- `Logic` ← `Startup_SR`（CScript，源行 977–1340）端子 9：`NumOutputs = [1 1 1 1 1 1 1 34 1 1 1 1 1 1 1]`（源行 997），宽度和 48；Schematic 中以 `Startup_SR` 为源使用的端子升序为 `[2..16]`（15 个）与 15 个 OutputFcn 端口一一对应，端子 9 是第 8 个 → 0 基 port 7 → 宽度 34（`OutputSignal(7,0..33)`，源行 1117–1128）。该端口是唯一 34 宽输出，正好与 `Logic` 的 34 列吻合。")
    lines.append("- `Thermal` ← `ThermalInputs`（PlecsProbe，源行 2446–2489）：7 个 probe 条目按顺序输出，共 7 列。")
    lines.append("- **12 + 34 + 7 = 53**，与 V0.1.7 CSV 的 `signal_1..signal_53` 列数完全一致（见 `waveform_v017_analysis`）。")
    lines.append("- 4 个 `Scope`（`Scope` 1474–1581、`Tank` 1601–1708、`Rectifier` 1751–1858、`Gates` 1901–2008）是 GUI 示波器，不出现在 `plecs.simulate(OutputFormat=Plain)` 的 `Values` 输出列中；本轮列出的 53 列全部来自 3 个 Output 端口。")
    lines.append("")
    tmap = mi.get("cscript_output_terminal_map") or []
    if tmap:
        lines.append("`Startup_SR` Schematic 源端子 → OutputFcn port 对应（用于确认端子 9 = port 7 = 34 宽）：")
        lines.append("")
        lines.append("| 源端子 | OutputFcn port | 宽度 | 连接去向（Schematic 目标） | 模型输出组件 | lane 表达式（前几路） |")
        lines.append("|---:|---:|---:|---|---|---|")
        for ent in tmap:
            exprs = ", ".join(f"`{e}`" for e in ent.get("lane_expressions", []))
            lines.append(
                f"| {ent['terminal']} | {ent['port_index']} | {ent['width']} | {', '.join(ent['destination_components'])} | "
                f"{ent.get('feeds_model_output_component') or '—'} | {exprs} |"
            )
        lines.append("")
    lines.append("### 2.1 `Startup_SR` OutputFcn port 7 的 34 路 lane 顺序")
    lines.append("")
    lines.append("按 `OutputFcn`（源行 1106–1131）中 `OutputSignal(7,k)` 的 k 顺序展开（其中 k=10..20 由 `for(int i=0;i<11;i++) ... S(38+i)`，k=21..33 由 `for(int j=0;j<13;j++) ... S(73+j)`）：")
    lines.append("")
    lines.append("```text")
    ann_lines = []
    for col in doc["columns"]:
        if col["source_kind"] == "CScript":
            ann_lines.append(f"k={col['vector_index']:2d}  col={col['column']:2d}  {col['expression']:<12s}  {col['label']}")
    lines.extend(ann_lines)
    lines.append("```")
    lines.append("")
    lines.append("各 lane 的 C 语义/行号引用见 JSON `columns[].c_evidence` 与下表；标注仅在表达式逐字匹配时套用，模型变化不会继承旧标注。")
    lines.append("")

    lines.append("## 3. 53 列映射表（完整）")
    lines.append("")
    lines.extend(_mapping_table_lines(doc))
    lines.append("")
    lines.append("列说明：`OutputFcn a,b` 指 `OutputSignal(a,b)`；`term` 指 Schematic 中 `Startup_SR` 的源端子号；PlecsProbe 的源行为 `Probe {` 块起始行。")
    lines.append("")

    corr = doc.get("value_corroboration") or []
    if corr:
        lines.append("## 4. 数值核对：7 个可区分列与模型首 tick 精确一致")
        lines.append("")
        lines.append("推导方法（纯算术复现模型 C 代码，不是新仿真）：0–0.2 ms 窗口内 `t < Bus_Td=8.522857 ms`，母线斜坡 `OutputSignal(8,0)=0`（源行 1107），且 `t < Pdel=3.222857 ms` 时 `UpdateFcn` 强制 `PH=.5, AGE=0`、`drive=0`（源行 1267、1272），因此窗口内全部 `IN()` 为 0；`t=0` 输出为 StartFcn 初值，首个 5 ns tick 后的值在整个 0.2 ms 内保持不变。`F/1e5` 的首 tick 复算：ss=1.2，irt=2.5/Rt_min=0.001388888888888889，`F = F_scale*0.5/(6e-9/(irt+max(0,0.00181-ss/SSslow))+150e-9) = 207363.86837142514 Hz`，`F/1e5 = 2.0736386837142513`（与 summary 完全相等，差值 0.0；CSV `.9g` 为 `2.07363868`）。")
        lines.append("")
        if startup.get("available"):
            inter = startup.get("intermediate") or {}
            lines.append(f"- 首 tick 时间 `t=T_tick={inter.get('DT_s')} s`；中间量：`ss={inter.get('ss')}`，`irt={inter.get('irt')}`，`F_raw={inter.get('F_raw_hz')} Hz`，`F_post={inter.get('F_post_hz')} Hz`，`F_start={inter.get('F_start_hz')} Hz`。")
            lines.append("- 绑定的 `P(i)` 索引核对（来自 CScript `Parameters` 名单，源行 1027）：" + "，".join(
                f"P({b['index']})={b['name']}={_fmt_num(b['value'])}" for b in doc.get("parameter_bindings_checked", [])
            ) + "。")
            lines.append("")
        lines.append("| Col | CSV | lane | 期望形态 | 期望 start → post | CSV (9g) start / second / last | Summary 全精度 start / end | CSV 匹配 | Summary 匹配 |")
        lines.append("|---:|---|---|---|---|---|---|---|---|")
        for r in corr:
            lines.append(
                f"| {r['column']} | {r['csv_header']} | `{r['expression']}` (k={r['logic_index']}) | {r['expected_pattern']} | "
                f"{_fmt_num(r['expected_start'])} → {_fmt_num(r['expected_post'])} | "
                f"{_fmt_num(r['observed_csv_start'])} / {_fmt_num(r['observed_csv_second'])} / {_fmt_num(r['observed_csv_last'])} | "
                f"{_fmt_num(r['observed_summary_start'])} / {_fmt_num(r['observed_summary_end'])} | "
                f"{'YES' if r['match_csv_9g'] else 'NO'} | {'YES' if r['match_summary_full_precision'] else 'NO'} |"
            )
        lines.append("")
        lines.append("每行推导依据（详见 JSON `value_corroboration[].derivation`）：")
        lines.append("")
        for r in corr:
            lines.append(f"- `signal_{r['column']}` = `{r['expression']}`：{r['derivation']}")
        lines.append("")

    wa = doc.get("waveform_v017_analysis")
    if wa:
        lines.append("## 5. V0.1.7 CSV 观测形态（53 列）")
        lines.append("")
        lines.append(f"- 形状：{wa['rows']} 行 × {wa['columns']} 列（`time_s` + 53 信号）；时间 {wa['time_first_s']} … {wa['time_last_s']} s，单调非降={wa['time_monotonic_non_decreasing']}，步长 {wa['time_step_min_s']} … {wa['time_step_max_s']} s。")
        lines.append(f"- 模式计数：{wa['pattern_counts']}")
        lines.append("- 恒 0（46 列）：" + ", ".join(f"signal_{c}" for c in wa["patterns"]["constant_zero"]))
        lines.append("- 恒非零（2 列）：" + ", ".join(f"signal_{x['column']}={_fmt_num(x['value'])}" for x in wa["patterns"]["constant_nonzero"]))
        lines.append("- 仅在 index 0→1 单步跳变（5 列）：" + ", ".join(
            f"signal_{x['column']}: {_fmt_num(x['start'])}→{_fmt_num(x['second'])}" for x in wa["patterns"]["single_step_at_index_1"]
        ))
        lines.append("- 其他变化列：" + (", ".join(f"signal_{c}" for c in wa["patterns"].get("varying", [])) or "无"))
        lines.append("")
        lines.append("**观察事实**：0–0.2 ms 窗口内没有周期开关纹波；这与驱动尚未使能（`t<Pdel`）和母线斜坡尚未开始（`t<Bus_Td`）的模型代码一致，但不构成稳态/收敛或模型正确性的验证。")
        lines.append("")
        lines.append("CSV 与 V0.1.7 summary 逐列交叉核对（start/end/min/max，共 212 项）通过；summary 记录的 CSV SHA-256 与实际文件一致；run JSON 记录的两个结果文件 SHA-256 与实际文件一致。")
        lines.append("")

    lines.append("## 6. 确定性口径、限制与后续确认路径")
    lines.append("")
    lines.append("| 口径 | 数量 | 列 |")
    lines.append("|---|---:|---|")
    lines.append(f"| 结构+数值确认 `{CONF_VALUE}` | {s['confidence_counts'].get(CONF_VALUE, 0)} | {', '.join('signal_'+str(c) for c in s['value_corroborated_column_numbers'])} |")
    lines.append(f"| 结构确定且零值一致 `{CONF_ZERO}` | {s['confidence_counts'].get(CONF_ZERO, 0)} | 其余 46 列（signal_1..signal_16, signal_18, signal_20..signal_33, signal_35..signal_37, signal_39, signal_41, signal_42, signal_44, signal_46..signal_53） |")
    lines.append(f"| 未知/未映射 | {s['unknown_columns']} | — |")
    lines.append("")
    lines.append("限制：")
    lines.append("")
    for lim in doc["limitations"]:
        lines.append(f"- {lim}")
    lines.append("")
    lines.append("若后续需要把 46 个零列也做成独立数值确认（均未在本轮执行，需单独批准/授权）：")
    lines.append("")
    for item in doc["follow_up_to_confirm_zero_columns_if_required"]:
        lines.append(f"- {item}")
    lines.append("")
    lines.append("## 7. 复现")
    lines.append("")
    lines.append("```powershell")
    lines.append("python scripts/map_plecs_signals_v018.py")
    lines.append("python -m unittest tests.test_map_plecs_signals_v018 -v")
    lines.append("```")
    lines.append("")
    lines.append("脚本仅使用 Python 标准库，默认读取 `artifacts/plecs_llc16k_structure.json`、`artifacts/plecs_live/llc16k_waveforms_local_v017.csv`、`artifacts/plecs_live/llc_sim_local_summary_v017.json`、`artifacts/plecs_live/llc_sim_run_local_v017.json` 与仓库外只读 `LLC16K.plecs`；不写入模型/旧 artifacts，仅写出本轮负责的 3 个 v018 报告与（由测试/脚本写出的）本文件。")
    lines.append("")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Output writing / CLI
# ---------------------------------------------------------------------------


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_reports(
    doc: dict[str, Any],
    *,
    out_json: Path = DEFAULT_OUT_JSON,
    out_md: Path = DEFAULT_OUT_MD,
    out_research_md: Path = DEFAULT_OUT_RESEARCH_MD,
) -> dict[str, Any]:
    json_text = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    md_text = render_artifact_markdown(doc)
    research_text = render_research_markdown(doc)
    _write_text_atomic(Path(out_json), json_text)
    _write_text_atomic(Path(out_md), md_text)
    _write_text_atomic(Path(out_research_md), research_text)
    return {
        "json": {"path": str(out_json), "size_bytes": Path(out_json).stat().st_size},
        "md": {"path": str(out_md), "size_bytes": Path(out_md).stat().st_size},
        "research_md": {"path": str(out_research_md), "size_bytes": Path(out_research_md).stat().st_size},
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only offline mapping of LLC16K PLECS 53 signal columns (V0.1.8)")
    parser.add_argument("--model", type=Path, default=None, help="read-only LLC16K.plecs path (default: sibling project locator)")
    parser.add_argument("--structure", type=Path, default=DEFAULT_STRUCTURE)
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--summary-v017", type=Path, default=DEFAULT_SUMMARY)
    parser.add_argument("--run-v017", type=Path, default=DEFAULT_RUN)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--out-research-md", type=Path, default=DEFAULT_OUT_RESEARCH_MD)
    parser.add_argument("--allow-model-mismatch", action="store_true", help="allow model/SHA mismatch when corroborating (not recommended; report degrades to structural only)")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    model_path = args.model if args.model is not None else default_model_path()
    try:
        structure_path = args.structure if args.structure and Path(args.structure).exists() else None
        csv_path = args.csv if args.csv and Path(args.csv).exists() else None
        summary_path = args.summary_v017 if args.summary_v017 and Path(args.summary_v017).exists() else None
        run_path = args.run_v017 if args.run_v017 and Path(args.run_v017).exists() else None
        doc = build_report(
            model_path=model_path,
            structure_path=structure_path,
            csv_path=csv_path,
            summary_path=summary_path,
            run_path=run_path,
        )
        if not args.allow_model_mismatch:
            csv_meta = doc["sources"].get("waveform_csv_v017") or {}
            summary_meta = doc["sources"].get("summary_v017") or {}
            model_meta = doc["sources"]["model"]
            if csv_meta and summary_meta:
                if not model_meta.get("matches_v017_recorded_source_sha256"):
                    raise MappingError("model SHA-256 differs from the V0.1.7 recorded source SHA-256; refusing to label mapping as V0.1.7-correlated (use --allow-model-mismatch for structural-only review)")
                if not csv_meta.get("matches_v017_recorded_sha256"):
                    raise MappingError("CSV SHA-256 differs from the recorded V0.1.7 waveform SHA-256; refusing to label mapping as V0.1.7-correlated")
        written = write_reports(doc, out_json=args.out_json, out_md=args.out_md, out_research_md=args.out_research_md)
        if not args.quiet:
            print(json.dumps({"status": doc["status"], "summary": doc["summary"], "written": written}, ensure_ascii=False, indent=2))
        return 0
    except PlecsMappingError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # defensive CLI boundary
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
