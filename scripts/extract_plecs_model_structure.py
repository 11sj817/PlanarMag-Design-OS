#!/usr/bin/env python
"""Read-only structural/parameter extraction for a native PLECS 4.7 text model.

Scope and honesty rules
-----------------------
* The input ``.plecs`` file and every sibling file are opened read-only.  This
  script never launches PLECS, never calls the XML-RPC interface, never runs a
  simulation and never writes into the model directory.
* Only native PLECS text files (``Plecs { ... }``) are parsed.  Component
  parameters and the ``InitializationCommands`` block are read as text and
  decoded strings are kept verbatim.  Simple arithmetic expressions (numeric
  constants and names defined in ``InitializationCommands`` with ``+ - * / **``)
  are evaluated deterministically; anything else stays unresolved.
* Large embedded texts (CScript C bodies, Scope GUI state blobs) are elided from
  the compact JSON and replaced by length/hash/preview metadata.

Default output: ``artifacts/plecs_llc16k_structure.json`` (schema v013).
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import sha256_file, write_json  # noqa: E402
from planarmag.solvers.plecs import adapter  # noqa: E402

SCHEMA_VERSION = "plecs_llc16k_structure_v013"
GENERATOR = "scripts/extract_plecs_model_structure.py"
MAX_JSON_BYTES = 200_000
DEFAULT_OUT = ROOT / "artifacts" / "plecs_llc16k_structure.json"
LARGE_TEXT_THRESHOLD = 300
MAX_RAW_HEAD_CHARS = 170
MAX_DEPTH = 64

_BLOCK_OPEN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*\{\s*$")
_LEAF_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s+(.*)$")
_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_INT_RE = re.compile(r"^[+-]?\d+$")

_BASE_COMPONENT_LEAVES = {"Type", "Name", "Show", "Position", "Direction", "Flipped", "LabelPosition"}
_ENCODED_SCOPE_FIELDS = {"State", "SavedViews", "HeaderState", "PlotPalettes"}


# ---------------------------------------------------------------------------
# Generic native PLECS text tree parser
# ---------------------------------------------------------------------------


@dataclass
class Leaf:
    key: str
    value: str
    line: int
    end_line: int
    chunks: list[tuple[int, str]] = field(default_factory=list)


@dataclass
class Node:
    name: str
    line: int
    end_line: int = 0
    closed: bool = False
    leaves: list[Leaf] = field(default_factory=list)
    children: list["Node"] = field(default_factory=list)

    def leaf(self, key: str) -> Leaf | None:
        for item in self.leaves:
            if item.key == key:
                return item
        return None

    def leaf_value(self, key: str, default: str | None = None) -> str | None:
        item = self.leaf(key)
        return item.value if item is not None else default

    def blocks(self, name: str) -> list["Node"]:
        return [child for child in self.children if child.name == name]


def _decode_escapes(body: str) -> str:
    """Decode PLECS string escapes (\\n, \\t, \\r, \\" and \\\\)."""
    out: list[str] = []
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch == "\\" and i + 1 < n:
            nxt = body[i + 1]
            if nxt == "n":
                out.append("\n")
            elif nxt == "t":
                out.append("\t")
            elif nxt == "r":
                out.append("\r")
            elif nxt == '"':
                out.append('"')
            elif nxt == "\\":
                out.append("\\")
            else:
                out.append("\\" + nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _split_quoted_literal(raw: str) -> tuple[str, bool, str]:
    """Split one leading double-quoted literal from ``raw``.

    Returns ``(decoded_body, terminated, leftover)``.  Only the first literal is
    decoded; anything after the closing quote is returned untouched.
    """
    if not raw.startswith('"'):
        return raw, False, ""
    i = 1
    n = len(raw)
    escaped = False
    while i < n:
        ch = raw[i]
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == '"':
            return _decode_escapes(raw[1:i]), True, raw[i + 1 :].strip()
        i += 1
    return _decode_escapes(raw[1:]), False, ""


def _inline_brace_balance(text: str) -> int:
    depth = 0
    in_quotes = False
    escaped = False
    for ch in text:
        if in_quotes:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_quotes = False
            continue
        if ch == '"':
            in_quotes = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
    return depth


def parse_plecs_tree(text: str) -> tuple[Node | None, dict[str, Any]]:
    """Parse a native PLECS text document into a block/leaf tree.

    Pure text parsing: no code is evaluated and no file is written.  Handles
    quoted-string continuation lines (every continuation line starts with a
    double quote) and single-line inline brace values such as
    ``Signals {"Resistor voltage"}``.
    """
    lines = text.splitlines()
    diag: dict[str, Any] = {
        "root_found": False,
        "complete": False,
        "errors": [],
        "warnings": [],
        "unparsed_lines": [],
        "trailing_lines": 0,
        "total_lines": len(lines),
    }

    start = None
    for idx, raw_line in enumerate(lines):
        stripped = raw_line.strip().lstrip("\ufeff")
        if not stripped:
            continue
        if re.match(r"^Plecs\s*\{\s*$", stripped):
            start = idx
        else:
            diag["errors"].append("root_block_not_found")
        break
    if start is None:
        if not diag["errors"]:
            diag["errors"].append("empty_text")
        return None, diag

    def record_unparsed(line_no: int, text_line: str, reason: str) -> None:
        if len(diag["unparsed_lines"]) < 200:
            diag["unparsed_lines"].append(
                {"line": line_no, "text": text_line.strip()[:120], "reason": reason}
            )
        else:
            diag["warnings"].append(f"unparsed_line_overflow_at_line_{line_no}")

    def parse_block(index: int, name: str, depth: int) -> tuple[Node, int]:
        node = Node(name=name, line=index + 1)
        index += 1
        last_leaf: Leaf | None = None
        while index < len(lines):
            raw_line = lines[index]
            stripped = raw_line.strip()
            line_no = index + 1
            if not stripped:
                index += 1
                continue
            if stripped == "}":
                node.closed = True
                node.end_line = line_no
                return node, index + 1
            opener = _BLOCK_OPEN_RE.match(stripped)
            if opener:
                if depth + 1 > MAX_DEPTH:
                    diag["errors"].append(f"nesting_too_deep_at_line_{line_no}")
                    record_unparsed(line_no, raw_line, "nesting_too_deep")
                    index += 1
                    continue
                child, index = parse_block(index, opener.group(1), depth + 1)
                node.children.append(child)
                last_leaf = None
                continue
            if stripped.startswith('"'):
                if last_leaf is None:
                    record_unparsed(line_no, raw_line, "stray_string_continuation")
                    index += 1
                    continue
                body, terminated, leftover = _split_quoted_literal(stripped)
                if not terminated:
                    diag["warnings"].append(f"unterminated_string_line_{line_no}")
                if leftover:
                    diag["warnings"].append(f"trailing_text_after_string_line_{line_no}")
                last_leaf.value += body
                last_leaf.chunks.append((line_no, body))
                last_leaf.end_line = line_no
                index += 1
                continue
            leaf_match = _LEAF_RE.match(stripped)
            if leaf_match:
                key, raw_val = leaf_match.group(1), leaf_match.group(2).strip()
                if raw_val.startswith('"'):
                    body, terminated, leftover = _split_quoted_literal(raw_val)
                    if not terminated:
                        diag["warnings"].append(f"unterminated_string_line_{line_no}")
                    if leftover:
                        # Keep any trailing text verbatim; it is not expected in native files.
                        diag["warnings"].append(f"trailing_text_after_string_line_{line_no}")
                        body = body + leftover
                    leaf = Leaf(key=key, value=body, line=line_no, end_line=line_no, chunks=[(line_no, body)])
                    last_leaf = leaf
                elif raw_val.startswith("{"):
                    buf = raw_val
                    balance = _inline_brace_balance(buf)
                    while balance > 0 and index + 1 < len(lines):
                        index += 1
                        nxt = lines[index].strip()
                        buf = buf + " " + nxt
                        balance += _inline_brace_balance(nxt)
                    if balance != 0:
                        diag["warnings"].append(f"unbalanced_inline_braces_line_{line_no}")
                    leaf = Leaf(key=key, value=buf, line=line_no, end_line=index + 1)
                    last_leaf = None
                else:
                    leaf = Leaf(key=key, value=raw_val, line=line_no, end_line=line_no)
                    last_leaf = None
                node.leaves.append(leaf)
                index += 1
                continue
            record_unparsed(line_no, raw_line, "unrecognized_statement")
            index += 1
        node.end_line = len(lines)
        diag["errors"].append(f"unterminated_block:{name}@{node.line}")
        return node, index

    root, next_index = parse_block(start, "Plecs", 0)
    diag["root_found"] = True
    diag["complete"] = bool(root.closed)
    trailing = [ln for ln in lines[next_index:] if ln.strip()]
    if trailing:
        diag["trailing_lines"] = len(trailing)
        diag["warnings"].append(f"trailing_content_after_root:{len(trailing)}_lines")
    return root, diag


# ---------------------------------------------------------------------------
# Safe arithmetic evaluation and value classification
# ---------------------------------------------------------------------------


def _parse_numeric_literal(text: str) -> int | float | None:
    s = text.strip()
    if not _NUMBER_RE.match(s):
        return None
    if _INT_RE.match(s):
        return int(s)
    value = float(s)
    return value if math.isfinite(value) else None


def eval_simple_arithmetic(expr: str, env: dict[str, Any]) -> float:
    """Evaluate ``+ - * / **`` over numeric constants and ``env`` names only.

    Raises ``ValueError`` for any other syntax (calls, attributes, subscripts,
    comparisons, strings, unknown names, non-finite results).  This is a small
    deterministic calculator, not a general PLECS expression engine.
    """
    text = expr.strip()
    if not text:
        raise ValueError("empty_expression")
    if len(text) > 200:
        raise ValueError("expression_too_long")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"syntax_error:{exc.msg}") from None
    nodes = 0

    def ev(node: ast.AST) -> float:
        nonlocal nodes
        nodes += 1
        if nodes > 64:
            raise ValueError("expression_too_large")
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise ValueError("non_numeric_constant")
            val = float(node.value)
            if not math.isfinite(val):
                raise ValueError("non_finite_constant")
            return val
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise ValueError(f"unknown_name:{node.id}")
            raw = env[node.id]
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise ValueError(f"non_numeric_name:{node.id}")
            val = float(raw)
            if not math.isfinite(val):
                raise ValueError(f"non_finite_name:{node.id}")
            return val
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            val = ev(node.operand)
            return val if isinstance(node.op, ast.UAdd) else -val
        if isinstance(node, ast.BinOp):
            left = ev(node.left)
            right = ev(node.right)
            if isinstance(node.op, ast.Add):
                out = left + right
            elif isinstance(node.op, ast.Sub):
                out = left - right
            elif isinstance(node.op, ast.Mult):
                out = left * right
            elif isinstance(node.op, ast.Div):
                if right == 0.0:
                    raise ValueError("division_by_zero")
                out = left / right
            elif isinstance(node.op, ast.Pow):
                if abs(right) > 64:
                    raise ValueError("exponent_too_large")
                out = left**right
            else:
                raise ValueError("unsupported_operator")
            if isinstance(out, complex) or not math.isfinite(out):
                raise ValueError("non_finite_result")
            return float(out)
        raise ValueError(f"unsupported_syntax:{type(node).__name__}")

    return ev(tree)


def _short_error(exc: Exception) -> str:
    return str(exc)[:120]


def classify_value(value: str, env: dict[str, Any]) -> dict[str, Any]:
    """Classify a parameter/expression string and resolve it when safe.

    ``kind`` is one of: ``empty``, ``numeric_literal``, ``arithmetic_evaluated``,
    ``vector_evaluated``, ``symbolic`` (e.g. ``inf``), ``text`` (non-numeric
    token/tag such as ``+`` or ``GH``), ``unresolved_expression``,
    ``unresolved_vector`` or ``large_text_omitted``.
    """
    info: dict[str, Any] = {"value": value, "kind": "text", "resolved": None}
    if len(value) > LARGE_TEXT_THRESHOLD:
        info.update(
            {
                "value": None,
                "kind": "large_text_omitted",
                "resolved": None,
                "value_chars": len(value),
                "value_sha256": hashlib.sha256(value.encode("utf-8")).hexdigest(),
                "value_preview": value[:120],
            }
        )
        return info
    s = value.strip()
    if not s:
        info["kind"] = "empty"
        return info
    number = _parse_numeric_literal(s)
    if number is not None:
        info.update({"kind": "numeric_literal", "resolved": number})
        return info
    if s.lower() in ("inf", "+inf", "-inf", "nan"):
        info["kind"] = "symbolic"
        return info
    if s.startswith("[") and s.endswith("]"):
        tokens = s[1:-1].split()
        if not tokens:
            info.update({"kind": "vector_evaluated", "resolved": []})
            return info
        values: list[float | int] = []
        try:
            for token in tokens:
                tok_num = _parse_numeric_literal(token)
                values.append(tok_num if tok_num is not None else eval_simple_arithmetic(token, env))
        except Exception as exc:  # noqa: BLE001 - reported as unresolved metadata
            info.update({"kind": "unresolved_vector", "resolved": None, "error": _short_error(exc)})
            return info
        info.update({"kind": "vector_evaluated", "resolved": values})
        return info
    try:
        resolved = eval_simple_arithmetic(s, env)
        info.update({"kind": "arithmetic_evaluated", "resolved": resolved})
        return info
    except Exception as exc:  # noqa: BLE001 - unresolved metadata, never fatal
        if _IDENT_RE.match(s) or not re.search(r"[0-9A-Za-z_]", s):
            # Plain tokens (Goto/From tags, polarity signs) are text, not failed math.
            info["kind"] = "text"
        else:
            info["kind"] = "unresolved_expression"
            info["error"] = _short_error(exc)
        return info


# ---------------------------------------------------------------------------
# InitializationCommands parsing
# ---------------------------------------------------------------------------


def _decoded_line_map(chunks: list[tuple[int, str]]) -> list[int]:
    """Map each decoded line (0-based) to the physical file line where it starts."""
    out: list[int] = []
    at_line_start = True
    for file_line, chunk in chunks:
        for ch in chunk:
            if at_line_start:
                out.append(file_line)
                at_line_start = False
            if ch == "\n":
                at_line_start = True
    return out


def parse_initialization_commands(leaf: Leaf | None) -> dict[str, Any]:
    """Parse the decoded ``InitializationCommands`` text into assignments/values."""
    base: dict[str, Any] = {
        "present": False,
        "source_field": "InitializationCommands",
        "assignment_count": 0,
        "unique_names": 0,
        "numeric_literal_count": 0,
        "arithmetic_evaluated_count": 0,
        "unresolved_count": 0,
        "comment_count": 0,
        "duplicate_names": [],
        "unparsed_statements": [],
        "unresolved": [],
        "comments": [],
        "parameters": [],
        "resolved_values": {},
    }
    if leaf is None:
        return base
    decoded = leaf.value
    chunks = leaf.chunks or [(leaf.line, decoded)]
    line_map = _decoded_line_map(chunks)
    decoded_lines = decoded.split("\n")
    env: dict[str, Any] = {}
    parameters: list[dict[str, Any]] = []
    comments: list[dict[str, Any]] = []
    unparsed: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    kind_counts: Counter[str] = Counter()

    for idx, decoded_line in enumerate(decoded_lines):
        file_line = line_map[idx] if idx < len(line_map) else leaf.line
        text = decoded_line.strip()
        if not text:
            continue
        if text.startswith("%"):
            comments.append({"file_line": file_line, "text": text})
            continue
        for piece in (part.strip() for part in text.split(";")):
            if not piece:
                continue
            if piece.startswith("%"):
                comments.append({"file_line": file_line, "text": piece})
                continue
            match = _ASSIGN_RE.match(piece)
            if not match:
                unparsed.append({"file_line": file_line, "text": piece[:160]})
                continue
            name, rhs = match.group(1), match.group(2).strip()
            number = _parse_numeric_literal(rhs)
            if number is not None:
                value: float | int | None = number
                kind = "numeric_literal"
                err = None
            else:
                try:
                    value = eval_simple_arithmetic(rhs, env)
                    kind = "arithmetic_evaluated"
                    err = None
                except Exception as exc:  # noqa: BLE001 - recorded, not fatal
                    value = None
                    kind = "unresolved"
                    err = _short_error(exc)
            if value is not None:
                env[name] = value
            kind_counts[kind] += 1
            entry: dict[str, Any] = {
                "name": name,
                "value": value,
                "kind": kind,
                "expr": rhs,
                "file_line": file_line,
            }
            if err:
                entry["error"] = err
                unresolved.append({"name": name, "expr": rhs, "file_line": file_line, "error": err})
            parameters.append(entry)

    name_counts = Counter(p["name"] for p in parameters)
    base.update(
        {
            "present": True,
            "file_lines": [leaf.line, leaf.end_line],
            "decoded_chars": len(decoded),
            "decoded_line_count": len(decoded_lines),
            "assignment_count": len(parameters),
            "unique_names": len(name_counts),
            "numeric_literal_count": kind_counts.get("numeric_literal", 0),
            "arithmetic_evaluated_count": kind_counts.get("arithmetic_evaluated", 0),
            "unresolved_count": kind_counts.get("unresolved", 0),
            "comment_count": len(comments),
            "duplicate_names": sorted(n for n, c in name_counts.items() if c > 1),
            "unparsed_statements": unparsed,
            "unresolved": unresolved,
            "comments": comments,
            "parameters": parameters,
            "resolved_values": env,
        }
    )
    return base


# ---------------------------------------------------------------------------
# Component / connection extraction helpers
# ---------------------------------------------------------------------------


def _parse_boolish(raw: str | None) -> bool | None:
    if raw is None:
        return None
    s = raw.strip().lower()
    if s in ("on", "true", "1", "yes"):
        return True
    if s in ("off", "false", "0", "no"):
        return False
    return None


def _parse_number_list(raw: str | None) -> list[float] | None:
    if raw is None:
        return None
    if not (raw.strip().startswith("[") and raw.strip().endswith("]")):
        return None
    tokens = re.findall(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", raw)
    if not tokens:
        return None
    return [float(tok) for tok in tokens]


def _parse_signals(raw: str | None) -> list[str]:
    if not raw:
        return []
    return re.findall(r'"([^"]*)"', raw)


def _terminal_value(raw: str | None) -> int | str | None:
    if raw is None:
        return None
    s = raw.strip()
    if _INT_RE.match(s):
        return int(s)
    return s


def _raw_head(lines: list[str], node: Node, max_lines: int = 3, max_chars: int = MAX_RAW_HEAD_CHARS) -> str:
    """Verbatim trimmed header lines of a block (no nested block lines)."""
    parts: list[str] = []
    for line_no in range(node.line + 1, min(node.end_line, len(lines)) + 1):
        text = lines[line_no - 1].strip()
        if not text:
            continue
        if text.endswith("{"):
            break
        parts.append(text)
        if len(parts) >= max_lines:
            break
    joined = " | ".join(parts)
    if len(joined) > max_chars:
        joined = joined[: max_chars - 3] + "..."
    return joined


def _build_parameter_entry(pnode: Node, env: dict[str, Any], lines: list[str]) -> dict[str, Any]:
    var_leaf = pnode.leaf("Variable")
    val_leaf = pnode.leaf("Value")
    if var_leaf is None or val_leaf is None:
        return {
            "name": var_leaf.value if var_leaf else None,
            "value": val_leaf.value if val_leaf else None,
            "kind": "incomplete_parameter",
            "resolved": None,
            "line": pnode.line,
            "param_line": pnode.line,
            "raw_value_line": None,
        }
    info = classify_value(val_leaf.value, env)
    entry: dict[str, Any] = {
        "name": var_leaf.value,
        "value": info["value"],
        "kind": info["kind"],
        "resolved": info["resolved"],
        "line": val_leaf.line,
        "param_line": pnode.line,
    }
    if info["kind"] == "large_text_omitted":
        entry["value_chars"] = info["value_chars"]
        entry["value_sha256"] = info["value_sha256"]
        entry["value_preview"] = info["value_preview"]
        entry["value_lines"] = [val_leaf.line, val_leaf.end_line]
        entry["raw_value_line"] = None
    else:
        raw_line = lines[val_leaf.line - 1].strip() if 0 < val_leaf.line <= len(lines) else None
        if raw_line is not None and len(raw_line) > 200:
            raw_line = raw_line[:197] + "..."
        entry["raw_value_line"] = raw_line
    if "error" in info:
        entry["error"] = info["error"]
    return entry


def _build_script_summary(node: Node, raw_params: dict[str, str], param_nodes: dict[str, Node], env: dict[str, Any]) -> dict[str, Any]:
    def resolve(raw: str | None) -> Any:
        if raw is None:
            return None
        number = _parse_numeric_literal(raw)
        if number is not None:
            return number
        info = classify_value(raw, env)
        return info["resolved"]

    outputs = resolve(raw_params.get("NumOutputs"))
    width_sum = None
    if isinstance(outputs, list) and all(isinstance(v, (int, float)) for v in outputs):
        width_sum = sum(int(v) for v in outputs)
    parameter_names = raw_params.get("Parameters", "").split()
    large_fields: dict[str, Any] = {}
    for key, value in raw_params.items():
        if len(value) > LARGE_TEXT_THRESHOLD:
            span = [param_nodes[key].line, param_nodes[key].end_line] if key in param_nodes else None
            large_fields[key] = {
                "chars": len(value),
                "sha256": hashlib.sha256(value.encode("utf-8")).hexdigest(),
                "value_lines": span,
            }
    return {
        "name": node.leaf_value("Name"),
        "line": node.line,
        "end_line": node.end_line,
        "num_inputs": resolve(raw_params.get("NumInputs")),
        "num_outputs": outputs,
        "num_outputs_width_sum": width_sum,
        "num_cont_states": resolve(raw_params.get("NumContStates")),
        "num_disc_states": resolve(raw_params.get("NumDiscStates")),
        "num_zc_signals": resolve(raw_params.get("NumZCSignals")),
        "direct_feedthrough": resolve(raw_params.get("DirectFeedthrough")),
        "ts_expr": raw_params.get("Ts"),
        "ts_resolved": resolve(raw_params.get("Ts")),
        "lang_standard": raw_params.get("LangStandard"),
        "gnu_extensions": raw_params.get("GnuExtensions"),
        "runtime_check": raw_params.get("RuntimeCheck"),
        "parameter_names": parameter_names,
        "parameter_count": len(parameter_names),
        "large_text_fields": large_fields,
        "note": "C script bodies omitted from JSON (metadata + SHA-256 only); not compiled or executed.",
    }


def _build_component(node: Node, index: int, env: dict[str, Any], lines: list[str]) -> dict[str, Any]:
    ctype = node.leaf_value("Type")
    name = node.leaf_value("Name")
    parameters = [_build_parameter_entry(child, env, lines) for child in node.blocks("Parameter")]
    comp: dict[str, Any] = {
        "index": index,
        "type": ctype,
        "name": name,
        "line": node.line,
        "end_line": node.end_line,
        "show": _parse_boolish(node.leaf_value("Show")),
        "position": _parse_number_list(node.leaf_value("Position")),
        "direction": node.leaf_value("Direction"),
        "flipped": _parse_boolish(node.leaf_value("Flipped")),
        "label_position": node.leaf_value("LabelPosition"),
        "parameters": parameters,
        "raw_head": _raw_head(lines, node),
    }

    probes: list[dict[str, Any]] = []
    axes: list[dict[str, Any]] = []
    other_blocks: Counter[str] = Counter()
    extra_leaves: dict[str, str] = {}
    encoded_state: dict[str, Any] = {}
    for leaf in node.leaves:
        if leaf.key in _BASE_COMPONENT_LEAVES:
            continue
        if ctype == "Scope" and leaf.key in _ENCODED_SCOPE_FIELDS:
            encoded_state[leaf.key] = {"chars": len(leaf.value), "lines": [leaf.line, leaf.end_line]}
        elif leaf.key in ("Location",) and ctype == "Scope":
            extra_leaves[leaf.key] = leaf.value
        else:
            extra_leaves[leaf.key] = leaf.value

    for child in node.children:
        if child.name == "Parameter":
            continue
        if child.name == "Probe":
            probes.append(
                {
                    "component": child.leaf_value("Component"),
                    "path": child.leaf_value("Path"),
                    "signals": _parse_signals(child.leaf_value("Signals")),
                    "line": child.line,
                }
            )
        elif child.name == "Axis" and ctype == "Scope":
            axes.append(
                {
                    "name": child.leaf_value("Name"),
                    "signals": _parse_signals(child.leaf_value("Signals")),
                    "line": child.line,
                }
            )
        elif child.name == "Fourier" and ctype == "Scope":
            other_blocks["Fourier"] += 1
        else:
            other_blocks[child.name] += 1

    if probes:
        comp["probes"] = probes
    if extra_leaves and ctype != "Scope":
        comp["extra"] = extra_leaves
    if other_blocks:
        comp["other_blocks"] = dict(sorted(other_blocks.items()))
    if ctype == "Scope":
        comp["scope"] = {
            "settings": extra_leaves,
            "axes": axes,
            "fourier_blocks": other_blocks.get("Fourier", 0),
            "encoded_state_fields": encoded_state,
            "note": "base64 GUI state blobs are not decoded or copied; only lengths/line spans kept.",
        }
    if ctype == "CScript":
        raw_params = {p.leaf_value("Variable"): p.leaf_value("Value", "") for p in node.blocks("Parameter")}
        param_nodes = {p.leaf_value("Variable"): p for p in node.blocks("Parameter") if p.leaf("Variable") is not None}
        comp["script"] = _build_script_summary(node, raw_params, param_nodes, env)
    return comp


def _collect_dsts(connection: Node) -> tuple[list[list[Any]], int, int]:
    """Return ``(dsts, branch_nodes, branch_depth)`` for one Connection block."""
    dsts: list[list[Any]] = []
    direct_comp = connection.leaf_value("DstComponent")
    if direct_comp is not None:
        dsts.append([direct_comp, _terminal_value(connection.leaf_value("DstTerminal"))])
    branch_nodes = 0
    max_depth = 0

    def walk(branch: Node, depth: int) -> None:
        nonlocal branch_nodes, max_depth
        branch_nodes += 1
        max_depth = max(max_depth, depth)
        comp = branch.leaf_value("DstComponent")
        if comp is not None:
            dsts.append([comp, _terminal_value(branch.leaf_value("DstTerminal"))])
        for child in branch.children:
            if child.name == "Branch":
                walk(child, depth + 1)

    for child in connection.children:
        if child.name == "Branch":
            walk(child, 1)
    return dsts, branch_nodes, max_depth


def _build_connection(node: Node, index: int, lines: list[str]) -> dict[str, Any]:
    dsts, branch_nodes, branch_depth = _collect_dsts(node)
    return {
        "index": index,
        "type": node.leaf_value("Type"),
        "line": node.line,
        "end_line": node.end_line,
        "src": [node.leaf_value("SrcComponent"), _terminal_value(node.leaf_value("SrcTerminal"))],
        "dsts": dsts,
        "branch_nodes": branch_nodes,
        "branch_depth": branch_depth,
        "raw_head": _raw_head(lines, node),
    }


# ---------------------------------------------------------------------------
# Sibling file scan (read-only metadata + hashes)
# ---------------------------------------------------------------------------


def _file_kind(name: str) -> str:
    suffix = Path(name).suffix.lower()
    return {
        ".plecs": "plecs_model",
        ".json": "json",
        ".c": "c_source",
        ".csv": "csv",
        ".md": "markdown",
    }.get(suffix, "other")


def scan_sibling_files(model_path: Path, model_sha256: str | None) -> dict[str, Any]:
    """Hash and classify files next to the model without modifying or copying them."""
    directory = model_path.parent
    out: dict[str, Any] = {
        "directory": str(directory),
        "scanned": False,
        "file_count": 0,
        "files": [],
        "recognized_references": {},
        "note": "Read-only metadata and SHA-256 only; sibling payloads are not copied or parsed except small JSON cross-reference fields.",
    }
    try:
        entries = sorted(directory.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out
    out["scanned"] = True
    for entry in entries:
        try:
            if not entry.is_file():
                continue
            size = entry.stat().st_size
            digest = sha256_file(entry)
        except OSError as exc:
            out["files"].append({"name": entry.name, "error": f"{type(exc).__name__}: {exc}"})
            continue
        info: dict[str, Any] = {
            "name": entry.name,
            "kind": _file_kind(entry.name),
            "size_bytes": size,
            "sha256": digest,
            "is_this_model": entry.name == model_path.name,
        }
        if entry.suffix.lower() == ".json" and size <= 64 * 1024:
            try:
                data = json.loads(entry.read_text(encoding="utf-8-sig"))
            except Exception as exc:  # noqa: BLE001 - recorded in output
                info["json_valid"] = False
                info["json_error"] = f"{type(exc).__name__}: {exc}"
            else:
                info["json_valid"] = True
                if isinstance(data, dict):
                    info["json_keys"] = list(data.keys())
                    ref = None
                    if entry.name == "engine.json" and isinstance(data.get("plecs"), str):
                        ref = data["plecs"]
                        out["recognized_references"]["engine.json"] = {
                            "reference_field": "plecs",
                            "referenced_model_sha256": ref,
                            "matches_model_sha256": bool(model_sha256 and ref == model_sha256),
                            "basecheck": data.get("basecheck"),
                            "count": data.get("count"),
                            "added_parameter_count": len(data.get("added") or {}),
                            "added_parameters": sorted((data.get("added") or {}).keys()),
                        }
                    elif entry.name == "三绕组映射.json" and isinstance(data.get("model"), str):
                        ref = data["model"]
                        out["recognized_references"]["三绕组映射.json"] = {
                            "reference_field": "model",
                            "referenced_model_sha256": ref,
                            "matches_model_sha256": bool(model_sha256 and ref == model_sha256),
                            "elements": data.get("elements"),
                            "max_abs_error_H": data.get("max_abs_error_H"),
                        }
                    elif isinstance(data.get("model"), str):
                        ref = data["model"]
                        out["recognized_references"][entry.name] = {
                            "reference_field": "model",
                            "referenced_model_sha256": ref,
                            "matches_model_sha256": bool(model_sha256 and ref == model_sha256),
                        }
                    elif isinstance(data.get("plecs"), str):
                        ref = data["plecs"]
                        out["recognized_references"][entry.name] = {
                            "reference_field": "plecs",
                            "referenced_model_sha256": ref,
                            "matches_model_sha256": bool(model_sha256 and ref == model_sha256),
                        }
        out["files"].append(info)
    out["file_count"] = len(out["files"])
    return out


# ---------------------------------------------------------------------------
# Result skeleton and main extraction entry point
# ---------------------------------------------------------------------------


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _empty_result(generated_at: str) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "generator": GENERATOR,
        "status": "MODEL_NOT_FOUND",
        "read_only": True,
        "executed": False,
        "simulation_executed": False,
        "model_modified": False,
        "errors": [],
        "warnings": [],
        "unparsed_lines": [],
        "source": {
            "path": None,
            "exists": False,
            "is_file": False,
            "size_bytes": None,
            "sha256": None,
            "sha256_before": None,
            "sha256_after": None,
            "size_after": None,
            "mtime_utc": None,
            "unchanged": None,
            "error": None,
        },
        "format": {
            "detected": None,
            "encoding": None,
            "line_endings": None,
            "total_lines": None,
            "root_block": None,
            "bytes_read": None,
        },
        "parser": {
            "header_parser_reused": "planarmag.solvers.plecs.adapter.inspect_plecs_header",
            "tree_parser": "native PLECS text brace/indent block parser with quoted-string continuation handling",
            "arithmetic_evaluator": "Python ast; numeric constants and InitializationCommands names with + - * / ** and unary +/-",
            "large_text_threshold_chars": LARGE_TEXT_THRESHOLD,
            "plecs_execution": "none; PLECS is never launched",
            "limits": [
                "native PLECS text format only; binary, compressed or other XML/JSON formats are not decoded",
                "expressions outside simple arithmetic are left unresolved",
                "CScript C bodies and Scope GUI state blobs are elided (lengths/hashes only)",
                "structure extraction only: no simulation, convergence or model-accuracy claim",
            ],
        },
        "header": {
            "reused_parser": "planarmag.solvers.plecs.adapter.inspect_plecs_header",
            "parsed": False,
            "is_native_plecs_text": False,
            "adapter_parsed": False,
            "adapter_is_native_plecs_text": False,
            "adapter_error": None,
            "adapter_missing_legacy_keys": [],
            "missing_legacy_keys": [],
            "fields": {},
            "field_lines": {},
            "elided_fields": {},
            "adapter_value_mismatches": [],
        },
        "initialization": parse_initialization_commands(None),
        "terminals": [],
        "schematic": {
            "view": {},
            "counts": {"components": 0, "connections": 0, "parameters": 0, "probes": 0, "scopes": 0, "scripts": 0},
            "components": [],
            "connections": [],
            "connection_summary": {
                "total": 0,
                "by_type": {},
                "with_branches": 0,
                "directed_edges": 0,
                "edges_by_type": {},
                "duplicate_component_names": [],
                "unresolved_component_refs": [],
            },
        },
        "model_summary": {
            "component_count": 0,
            "component_type_counts": {},
            "connection_count": 0,
            "connection_type_counts": {},
            "parameter_count": 0,
            "probe_count": 0,
            "scope_count": 0,
            "cscript_count": 0,
            "terminal_count": 0,
            "initialization_assignment_count": 0,
            "transformers": [],
        },
        "sibling_files": {
            "scanned": False,
            "file_count": 0,
            "files": [],
            "recognized_references": {},
        },
        "extraction": {
            "extracted_from_file": [],
            "derived_by_arithmetic": [],
            "not_extracted_or_elided": [],
        },
        "parse_diagnostics": {
            "root_found": False,
            "complete": False,
            "trailing_lines": 0,
        },
    }


def _detect_line_endings(raw: bytes) -> str:
    crlf = raw.count(b"\r\n")
    lf = raw.count(b"\n")
    if lf == 0:
        return "none"
    return "CRLF" if crlf == lf else ("mixed" if crlf else "LF")


def extract_plecs_structure(
    model_path: str | Path,
    *,
    scan_siblings: bool = True,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Read-only extraction of one native PLECS text model.

    Never writes to ``model_path`` or its directory.  Returns a JSON-serializable
    dictionary; failure states are reported in ``status``/``errors`` instead of
    raising for missing, unsupported or damaged inputs.
    """
    result = _empty_result(generated_at or _utc_now_iso())
    path = Path(model_path)
    source = result["source"]
    source["path"] = str(path)

    if not path.exists():
        result["status"] = "MODEL_NOT_FOUND"
        result["errors"].append("file_not_found")
        source["error"] = "file_not_found"
        return result
    source["exists"] = True
    if not path.is_file():
        result["status"] = "MODEL_NOT_FOUND"
        result["errors"].append("not_a_file")
        source["error"] = "not_a_file"
        return result
    source["is_file"] = True

    try:
        stat_before = path.stat()
        raw = path.read_bytes()
    except OSError as exc:
        result["status"] = "READ_FAILED"
        result["errors"].append(f"read_failed:{type(exc).__name__}: {exc}")
        source["error"] = f"{type(exc).__name__}: {exc}"
        return result

    sha_before = hashlib.sha256(raw).hexdigest()
    source.update(
        {
            "size_bytes": len(raw),
            "sha256": sha_before,
            "sha256_before": sha_before,
            "mtime_utc": datetime.fromtimestamp(stat_before.st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
        }
    )
    fmt = result["format"]
    fmt["bytes_read"] = len(raw)
    fmt["line_endings"] = _detect_line_endings(raw)

    # --- adapter header inspection (read-only, reused) ---
    header = result["header"]
    adapter_info: dict[str, Any] = {}
    try:
        adapter_info = adapter.inspect_plecs_header(path)
    except Exception as exc:  # noqa: BLE001 - recorded as adapter error
        header["adapter_error"] = f"{type(exc).__name__}: {exc}"
    else:
        header["adapter_parsed"] = bool(adapter_info.get("parsed"))
        header["adapter_is_native_plecs_text"] = bool(adapter_info.get("is_native_plecs_text"))
        header["adapter_missing_legacy_keys"] = list(adapter_info.get("missing_legacy_keys") or [])

    # --- format gate: native PLECS text only ---
    if b"\x00" in raw[:4096]:
        result["status"] = "UNSUPPORTED_FORMAT"
        result["errors"].append("binary_content_detected")
        fmt["detected"] = "binary_or_non_utf8"
        _finish_readonly_check(result, path)
        return result
    try:
        text = raw.decode("utf-8-sig")
        fmt["encoding"] = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    except UnicodeDecodeError as exc:
        result["status"] = "UNSUPPORTED_FORMAT"
        result["errors"].append(f"not_utf8_text:{exc.reason}")
        fmt["detected"] = "binary_or_non_utf8"
        _finish_readonly_check(result, path)
        return result

    root, diag = parse_plecs_tree(text)
    result["parse_diagnostics"] = {
        "root_found": diag["root_found"],
        "complete": diag["complete"],
        "trailing_lines": diag["trailing_lines"],
    }
    result["errors"].extend(diag["errors"])
    result["warnings"].extend(diag["warnings"])
    result["unparsed_lines"] = diag["unparsed_lines"]
    fmt["total_lines"] = diag["total_lines"]

    if root is None:
        result["status"] = "UNSUPPORTED_FORMAT"
        if not any(e.startswith("root_block_not_found") or e == "empty_text" for e in diag["errors"]):
            result["errors"].append("root_block_not_found")
        fmt["detected"] = "unrecognized_text_format"
        _finish_readonly_check(result, path)
        return result

    fmt["detected"] = "native_plecs_text"
    fmt["root_block"] = "Plecs"
    lines = text.splitlines()

    # --- header fields from the parsed tree (full decoded values) ---
    header_leaves = {leaf.key: leaf for leaf in root.leaves}
    fields: dict[str, str] = {}
    field_lines: dict[str, list[int]] = {}
    elided: dict[str, Any] = {}
    for leaf in root.leaves:
        field_lines[leaf.key] = [leaf.line, leaf.end_line]
        if len(leaf.value) > 200 or "\n" in leaf.value:
            elided[leaf.key] = {
                "start_line": leaf.line,
                "end_line": leaf.end_line,
                "decoded_chars": len(leaf.value),
                "reason": "multi-line or long header value elided from header; parsed separately when applicable",
            }
        else:
            fields[leaf.key] = leaf.value
    adapter_fields = adapter_info.get("header_fields") or {}
    mismatches = []
    for key, adapter_value in adapter_fields.items():
        full_leaf = header_leaves.get(key)
        if full_leaf is not None and full_leaf.value != adapter_value:
            mismatches.append(
                {
                    "key": key,
                    "adapter_chars": len(str(adapter_value)),
                    "full_chars": len(full_leaf.value),
                    "note": "adapter header regex keeps only the first physical line of a multi-line quoted string",
                }
            )
    header.update(
        {
            "parsed": True,
            "is_native_plecs_text": bool(root.closed),
            "missing_legacy_keys": [k for k in adapter.HEADER_KEYS if k not in header_leaves],
            "fields": fields,
            "field_lines": field_lines,
            "elided_fields": elided,
            "adapter_value_mismatches": mismatches,
        }
    )
    if adapter_info.get("model_hash_sha256") and adapter_info["model_hash_sha256"] != sha_before:
        result["warnings"].append("adapter_hash_differs_from_direct_hash")

    # --- InitializationCommands ---
    initialization = parse_initialization_commands(header_leaves.get("InitializationCommands"))
    result["initialization"] = initialization
    env: dict[str, Any] = dict(initialization["resolved_values"])

    # --- Terminals ---
    result["terminals"] = [
        {
            "type": term.leaf_value("Type"),
            "index": _terminal_value(term.leaf_value("Index")),
            "line": term.line,
            "end_line": term.end_line,
        }
        for term in root.blocks("Terminal")
    ]

    # --- Schematic ---
    schematic_nodes = root.blocks("Schematic")
    if schematic_nodes:
        sch = schematic_nodes[0]
        view = {}
        for key in ("Location", "ZoomFactor", "SliderPosition", "ShowBrowser", "BrowserWidth"):
            value = sch.leaf_value(key)
            if value is not None:
                view[key] = value
        component_nodes = sch.blocks("Component")
        connection_nodes = sch.blocks("Connection")
        components = [_build_component(node, i, env, lines) for i, node in enumerate(component_nodes)]
        connections = [_build_connection(node, i, lines) for i, node in enumerate(connection_nodes)]

        component_names = [c["name"] for c in components if isinstance(c["name"], str)]
        name_counts = Counter(component_names)
        names_set = set(component_names)
        unresolved_refs: set[str] = set()
        edges_by_type: Counter[str] = Counter()
        directed_edges = 0
        for conn in connections:
            ctype = str(conn["type"])
            src_name = conn["src"][0]
            if src_name not in names_set:
                unresolved_refs.add(str(src_name))
            for dst in conn["dsts"]:
                directed_edges += 1
                edges_by_type[ctype] += 1
                if dst[0] not in names_set:
                    unresolved_refs.add(str(dst[0]))

        type_counts = Counter(str(c["type"]) for c in components)
        conn_type_counts = Counter(str(c["type"]) for c in connections)
        all_parameters = [p for c in components for p in c["parameters"]]
        probe_count = sum(len(c.get("probes", [])) for c in components)
        scope_count = type_counts.get("Scope", 0)
        cscript_count = type_counts.get("CScript", 0)

        result["schematic"] = {
            "view": view,
            "counts": {
                "components": len(components),
                "connections": len(connections),
                "parameters": len(all_parameters),
                "probes": probe_count,
                "scopes": scope_count,
                "scripts": cscript_count,
            },
            "components": components,
            "connections": connections,
            "connection_summary": {
                "total": len(connections),
                "by_type": dict(sorted(conn_type_counts.items())),
                "with_branches": sum(1 for c in connections if c["branch_nodes"] > 0),
                "directed_edges": directed_edges,
                "edges_by_type": dict(sorted(edges_by_type.items())),
                "duplicate_component_names": sorted(n for n, cnt in name_counts.items() if cnt > 1),
                "unresolved_component_refs": sorted(unresolved_refs),
            },
        }

        # --- Derived transformer turns-ratio evaluation (clearly labelled arithmetic) ---
        transformers = []
        for comp in components:
            if comp["type"] != "Transformer":
                continue
            pmap = {p["name"]: p for p in comp["parameters"]}
            n_param = pmap.get("n", {})
            n_eval = n_param.get("resolved")
            transformers.append(
                {
                    "name": comp["name"],
                    "line": comp["line"],
                    "windings_expr": pmap.get("Windings", {}).get("value"),
                    "windings_evaluated": pmap.get("Windings", {}).get("resolved"),
                    "n_expr": n_param.get("value"),
                    "n_evaluated": n_eval if isinstance(n_eval, list) else None,
                    "n_kind": n_param.get("kind"),
                    "polarity": pmap.get("Polarity", {}).get("value"),
                    "lm_expr": pmap.get("Lm", {}).get("value"),
                    "im0_expr": pmap.get("im0", {}).get("value"),
                    "note": "n_evaluated is simple arithmetic over InitializationCommands values, not a simulation result.",
                }
            )

        result["model_summary"] = {
            "component_count": len(components),
            "component_type_counts": dict(sorted(type_counts.items())),
            "connection_count": len(connections),
            "connection_type_counts": dict(sorted(conn_type_counts.items())),
            "parameter_count": len(all_parameters),
            "probe_count": probe_count,
            "scope_count": scope_count,
            "cscript_count": cscript_count,
            "terminal_count": len(result["terminals"]),
            "initialization_assignment_count": initialization["assignment_count"],
            "transformers": transformers,
        }

        unresolved_params = [p for p in all_parameters if p.get("resolved") is None]
        elided_params = [p for p in all_parameters if p.get("kind") == "large_text_omitted"]
        result["extraction"] = {
            "extracted_from_file": [
                f"header fields ({len(header_leaves)} keys, {len(elided)} long/multi-line value elided)",
                f"InitializationCommands ({initialization['assignment_count']} assignments, {initialization['comment_count']} comments)",
                f"{len(components)} components with {len(all_parameters)} Parameter blocks and line/raw snippets",
                f"{len(connections)} connections resolving to {directed_edges} directed endpoints",
                f"{len(result['terminals'])} terminals; {probe_count} probe references; {scope_count} scopes; {cscript_count} CScript summary",
            ],
            "derived_by_arithmetic": [
                f"{initialization['arithmetic_evaluated_count']} InitializationCommands expressions evaluated with safe arithmetic over earlier definitions",
                f"{sum(1 for p in all_parameters if p.get('kind') in ('arithmetic_evaluated', 'vector_evaluated') and p.get('resolved') is not None)} component parameter expressions resolved to numbers/vectors",
                "transformer n vector evaluated element-wise (see model_summary.transformers)",
            ],
            "not_extracted_or_elided": [
                f"{len(elided_params)} large component parameter texts elided (> {LARGE_TEXT_THRESHOLD} chars; metadata + SHA-256 kept)",
                "Scope GUI state blobs (base64) not decoded",
                "connection wire routing Points and visual coordinates not copied",
                "sibling CSV/Markdown/C payloads hashed only, not parsed",
                "no PLECS run, compiled checksum, thermal network or electrical waveform is present",
            ]
            + ([f"{len(unresolved_params)} component parameters without numeric resolution (text/symbolic/unresolved)"] if unresolved_params else []),
        }

    # --- Sibling files (optional, read-only) ---
    if scan_siblings:
        result["sibling_files"] = scan_sibling_files(path, sha_before)

    # --- Final read-only integrity check ---
    _finish_readonly_check(result, path)

    if not root.closed or diag["unparsed_lines"] or result["errors"]:
        result["status"] = "PARTIAL" if (root.closed or root.leaves or root.children) else "PARSE_FAILED"
    else:
        result["status"] = "PARSED"
    return result


def _finish_readonly_check(result: dict[str, Any], path: Path) -> None:
    source = result["source"]
    try:
        sha_after = sha256_file(path)
        size_after = path.stat().st_size
    except OSError as exc:
        source["sha256_after"] = None
        source["size_after"] = None
        source["unchanged"] = False
        result["warnings"].append(f"post_parse_hash_failed:{type(exc).__name__}")
        return
    source["sha256_after"] = sha_after
    source["size_after"] = size_after
    unchanged = sha_after == source.get("sha256_before") and size_after == source.get("size_bytes")
    source["unchanged"] = bool(unchanged)
    if not unchanged:
        result["warnings"].append("source_file_changed_during_extraction")


# ---------------------------------------------------------------------------
# Output safety and CLI
# ---------------------------------------------------------------------------


def default_model_path() -> Path:
    """Resolve the sibling LLC16K.plecs exactly like the PLECS adapter does."""
    helper = getattr(adapter, "_default_sibling_model_path", None)
    if callable(helper):
        return Path(helper())
    return (
        ROOT.parent.parent
        / "100W半桥同步整流LLC"
        / "V1.6_样机验证"
        / "R1.6K_四层同板评审"
        / "04_PLECS"
        / "LLC16K.plecs"
    )


def ensure_safe_output_path(out_path: str | Path, model_path: str | Path) -> Path:
    """Refuse any output path inside the model directory (read-only shared folder)."""
    out = Path(out_path).resolve()
    model = Path(model_path).resolve()
    model_dir = model.parent
    if out == model:
        raise ValueError("output path equals the model file")
    try:
        out.relative_to(model_dir)
    except ValueError:
        return out
    raise ValueError(f"refusing to write inside the model directory: {model_dir}")


def serialize_artifact(result: dict[str, Any], indent: int = 1) -> str:
    return json.dumps(result, ensure_ascii=False, indent=indent) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", default=None, help="native .plecs model path (default: sibling LLC16K.plecs)")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output JSON path (must be outside the model directory)")
    parser.add_argument("--no-siblings", action="store_true", help="skip hashing/metadata scan of sibling files")
    parser.add_argument("--indent", type=int, default=1, help="JSON indent (default 1 keeps the artifact compact; 0 = single-line)")
    parser.add_argument("--quiet", action="store_true", help="suppress summary output")
    args = parser.parse_args(argv)

    model_path = Path(args.model) if args.model else default_model_path()
    out_path = Path(args.out)
    try:
        safe_out = ensure_safe_output_path(out_path, model_path)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 4

    result = extract_plecs_structure(model_path, scan_siblings=not args.no_siblings)
    payload = serialize_artifact(result, indent=max(0, int(args.indent)))
    nbytes = len(payload.encode("utf-8"))
    if nbytes > MAX_JSON_BYTES:
        print(f"ERROR: serialized artifact is {nbytes} bytes (> {MAX_JSON_BYTES} limit); not written", file=sys.stderr)
        return 5
    write_json(safe_out, result, indent=max(0, int(args.indent)))

    if not args.quiet:
        summary = result["model_summary"]
        print(f"status: {result['status']}")
        print(f"model: {result['source']['path']}")
        print(f"size_bytes: {result['source']['size_bytes']} sha256: {result['source']['sha256']}")
        print(f"source unchanged: {result['source']['unchanged']}; executed=False; read_only=True")
        print(f"components: {summary['component_count']} connections: {summary['connection_count']} "
              f"parameters: {summary['parameter_count']} init_assignments: {summary['initialization_assignment_count']}")
        print(f"wrote: {safe_out} ({nbytes} bytes)")
        if result["errors"]:
            print("errors: " + "; ".join(str(e) for e in result["errors"][:8]))
    if result["status"] == "PARSED":
        return 0
    if result["status"] == "MODEL_NOT_FOUND":
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
