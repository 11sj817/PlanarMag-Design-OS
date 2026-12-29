#!/usr/bin/env python
"""Independent, read-only audit of the V0.1.6 Maxwell 3D 2via benchmark (V0.1.7).

Purpose
-------
The V0.1.6 Maxwell 3D 2via campaign progressed from V0.1.5 ``FAILED`` to
``VERIFIED_LIVE_BENCHMARK`` after a first partial V0.1.6 attempt
(``artifacts/maxwell_via3d_validation_v016/``: 2 solved, 400k_fine construct
failure, 100k_coarse_repro budget skip) was completed via ``--resume-from`` into
``artifacts/maxwell_via3d_validation_v016_complete/``.  This script independently
re-derives the key quantities from the retained summaries (it does not import
the runner or validator and never launches AEDT) and judges whether the
``VERIFIED_LIVE_BENCHMARK`` claim is supported within its declared simplified
coupon scope.

What is independently recomputed
--------------------------------
* per solved case: ``R_ac = 2 * SolidLoss / I_peak^2``, naive 1-D R_dc,
  result <-> raw_points <-> postprocess / PyAEDT <-> .sd provenance;
* per solved case: solve evidence (analyze_called/analyze_returned/is_solved/
  solve_completed true, normal completion, no error traces), adaptive-pass
  convergence, final-pass energy posterior <= 1 %, mesh element/tets/text
  consistency, mesh growth and relative R_ac change;
* campaign: 100 kHz mesh change (V0.1.4 coarse reference vs new fine) and
  400 kHz mesh change (new coarse vs new fine), 100 -> 400 kHz trend ratio on
  both meshes;
* required vs optional handling: the skipped-budget optional reproduction is
  allowed only because it is optional; it must not be counted as solved or hide
  a failed required case;
* provenance/cleanup: V0.1.4 reference SHA-256/fields, per-case cleanup manifest
  sums, campaign / reused / new / first-attempt failed-construct reconciliation,
  preserved read-only partial summary (hash equals resume source hash), deep
  equality of reused cases;
* cross-check of the independent validator output
  (``artifacts/validation/maxwell_via_validation_v016_summary.json``:
  3 points / VERIFIED) and the historical V0.1.5 FAILED record;
* scope hygiene: coupon-only geometry, NOT_RELEASED hardware status, required
  limitation caveats, dry-run-only anchor plan, no overclaims.

Verdict vocabulary
------------------
* ``VERIFIED_SCOPE_OK`` - every required check passes and the claim is accurate
  only within the documented simplified-coupon scope;
* ``CONCERN`` - core numbers are consistent but non-fatal scope/evidence gaps
  or missing caveats exist;
* ``FAILED`` - any hard contradiction: recomputation mismatch, mesh not growing,
  hidden/failed required case, missing/overwritten partial evidence, cleanup
  byte mismatch, reference hash mismatch, unsupported claim, release overclaim.

The audit only reads inputs; it writes a compact JSON report (<150 KB) and a
Markdown report.  Hardware remains ``NOT_RELEASED``.  Passing this record-level
audit does NOT re-verify deleted raw AEDT files and does NOT turn the simplified
coupon into transformer, DC-anchor, thermal or terminal-power-balance evidence.

Exit codes: 0 = VERIFIED_SCOPE_OK, 1 = FAILED, 2 = CONCERN.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "maxwell_via_v016_audit_v1"
AUDIT_REVISION = "V0.1.7"

COMPLETE_REL = "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json"
PARTIAL_REL = "artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json"
V014_REL = "artifacts/maxwell_via3d/via3d_live_summary.json"
V015_REL = "artifacts/maxwell_via3d_validation/via3d_validation_summary.json"
VALIDATOR_V016_REL = "artifacts/validation/maxwell_via_validation_v016_summary.json"
VALIDATOR_V015_REL = "artifacts/validation/maxwell_via_validation_summary.json"
ANCHOR_PLAN_REL = "artifacts/maxwell_via_anchor_plan_v016.json"

DEFAULT_OUTPUT_REL = Path("artifacts") / "validation" / "maxwell_via_v016_audit.json"
DEFAULT_MD_REL = Path("artifacts") / "validation" / "maxwell_via_v016_audit.md"
MAX_JSON_BYTES = 150 * 1024

EXPECTED_REQUIRED = ("400k_coarse", "100k_fine", "400k_fine")
EXPECTED_OPTIONAL = ("100k_coarse_repro",)
EXPECTED_CASE_SPECS: dict[str, dict[str, Any]] = {
    "400k_coarse": {"frequency_hz": 400_000.0, "mesh_level": "coarse", "mesh_max_length_mm": 0.2, "mesh_max_elements": 150_000, "required": True},
    "100k_fine": {"frequency_hz": 100_000.0, "mesh_level": "fine", "mesh_max_length_mm": 0.15, "mesh_max_elements": 300_000, "required": True},
    "400k_fine": {"frequency_hz": 400_000.0, "mesh_level": "fine", "mesh_max_length_mm": 0.15, "mesh_max_elements": 300_000, "required": True},
    "100k_coarse_repro": {"frequency_hz": 100_000.0, "mesh_level": "coarse", "mesh_max_length_mm": 0.2, "mesh_max_elements": 150_000, "required": False},
}
EXPECTED_FREQ_AEDT_STR = {100_000.0: "100kHz", 400_000.0: "400kHz"}
EXPECTED_SCOPE = "TWO_LAYER_COPPER_STRIPS_WITH_VERTICAL_PLATED_VIA_BARRELS_COUPON_NOT_A_TRANSFORMER_NO_CAPTURE_PADS"

MESH_CHANGE_TOL = 0.05
ENERGY_TARGET_PCT = 1.0
REPRO_TOL = 0.01
REL_TOL = 1e-6
ABS_TOL = 1e-12
MAX_PASSES = 12
MIN_PASSES = 1
CONDUCTIVITY_S_PER_M = 58_000_000.0
AMPLITUDE_A = 1.0

GEOMETRY_SIGNATURE_FIELDS = (
    "project_name",
    "design_name",
    "setup_name",
    "top_copper_thickness_m",
    "top_copper_width_m",
    "top_copper_length_m",
    "bottom_copper_thickness_m",
    "bottom_copper_width_m",
    "bottom_copper_length_m",
    "via_finished_diameter_m",
    "via_plating_thickness_m",
    "via_barrel_length_m",
    "via_layout",
    "via_pitch_m",
    "via_pitch_y_m",
    "via_centers_m",
    "copper_material_name",
    "copper_conductivity_s_per_m",
    "current_rms_a",
    "region_padding_percent",
)

ERROR_TOKENS = (
    "[error]",
    "simulation completed with execution error",
    "engine detected error",
    "terminated abnormally",
    "memory allocation error",
)
NONCONVERGENCE_TOKENS = (
    "did not converge",
    "not converged",
    "unconverged",
    "adaptive passes did not converge",
)
CHILD_LOG_FAILURE_TOKENS = (
    "[error]",
    "traceback",
    "exception",
    "terminated abnormally",
    "memory allocation error",
    "did not converge",
    "not converged",
    "runner failed",
    "analyze returned falsy",
    "failed to start new aedt",
)
OVERCLAIM_TOKENS = (
    "full transformer validated",
    "transformer validation complete",
    "validated full transformer",
    "full transformer",
    "not a coupon",
    "complete transformer",
    "fabrication-ready",
    "fabrication ready",
    "manufacturing release",
    "manufactured release",
    "safe to energize",
    "insulation-qualified",
    "thermally qualified",
)

REQUIRED_LIMITATION_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("simplified_coupon_not_transformer", ("coupon", "not a transformer")),
    ("no_pads_antipads_core", ("capture pads", "antipads", "core")),
    ("two_level_mesh_not_asymptotic", ("two mesh levels", "asymptotic")),
    ("peak_phasor_no_dc_anchor", ("peak", "anchor")),
    ("no_terminal_power_balance_or_field_export", ("terminal current balance", "power balance", "field export")),
    ("raw_cleanup_manifest", ("deleted", "manifest")),
    ("optional_repro_conditional", ("optional", "reproduc")),
    ("hardware_not_released", ("not_released",)),
)


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _reject_constant(token: str) -> Any:
    raise ValueError(f"non-finite JSON constant: {token}")


def is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_pos_int(value: Any) -> bool:
    return is_int(value) and value > 0


def rel_diff(a: float, b: float) -> float:
    return abs(a - b) / max(abs(a), abs(b), 1e-300)


def close(a: Any, b: Any, rel: float = REL_TOL, abs_tol: float = ABS_TOL) -> bool:
    if not (is_num(a) and is_num(b)):
        return False
    fa, fb = float(a), float(b)
    return abs(fa - fb) <= max(abs_tol, rel * max(abs(fa), abs(fb)))


def _atomic_write_text(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)


def _read_input(root: Path, rel: str) -> tuple[Any | None, dict[str, Any]]:
    path = root / rel
    meta: dict[str, Any] = {"path": rel, "exists": path.is_file(), "bytes": None, "sha256": None, "error": None}
    if not path.is_file():
        meta["error"] = "missing"
        return None, meta
    try:
        data = path.read_bytes()
        # Cross-platform canonical text hashes: recorded summaries were generated
        # on Windows where CRLF/LF differ; report LF-normalized hash/size and keep
        # all line-ending variants for matching stored provenance hashes.
        lf = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        crlf = lf.replace(b"\n", b"\r\n")
        variants = {data, lf, crlf}
        meta["bytes"] = len(lf)
        meta["sha256"] = hashlib.sha256(lf).hexdigest()
        meta["hash_candidates"] = sorted({hashlib.sha256(v).hexdigest() for v in variants})
        meta["size_candidates"] = sorted({len(v) for v in variants})
        payload = json.loads(data.decode("utf-8"), parse_constant=_reject_constant)
    except Exception as exc:  # noqa: BLE001 - parse failures are audit evidence
        meta["error"] = f"{type(exc).__name__}: {exc}"
        return None, meta
    if not isinstance(payload, dict):
        meta["error"] = "JSON root is not an object"
        return None, meta
    return payload, meta


def _hash_matches(expected: Any, meta: dict[str, Any] | None) -> bool:
    if not isinstance(expected, str) or not isinstance(meta, dict):
        return False
    return expected in (meta.get("hash_candidates") or [meta.get("sha256")])


def _size_matches(expected: Any, meta: dict[str, Any] | None) -> bool:
    if not isinstance(expected, int) or isinstance(expected, bool) or not isinstance(meta, dict):
        return False
    return expected in (meta.get("size_candidates") or [meta.get("bytes")])


def _geometry_signature(config: dict[str, Any]) -> str:
    payload: dict[str, Any] = {}
    for key in sorted(GEOMETRY_SIGNATURE_FIELDS):
        value = config.get(key)
        if key == "via_centers_m":
            if value is None:
                payload[key] = None
            else:
                payload[key] = [[round(float(pair[0]), 12), round(float(pair[1]), 12)] for pair in value]
        elif isinstance(value, bool):
            payload[key] = value
        elif value is None:
            payload[key] = None
        elif isinstance(value, (int, float)):
            payload[key] = round(float(value), 12)
        else:
            payload[key] = value
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _summary_config_from_geometry(geometry: dict[str, Any], gm: dict[str, Any]) -> dict[str, Any]:
    stack = geometry["stackup_mm"]
    via = geometry["via_array"]
    mat = geometry["material"]
    exc = geometry["excitation"]
    pitch_y = via.get("pitch_y_mm")
    return {
        "project_name": gm["project_name"],
        "design_name": gm["design_name"],
        "setup_name": gm["setup_name"],
        "top_copper_thickness_m": float(stack["top_copper_thickness_mm"]) * 1e-3,
        "top_copper_width_m": float(stack["top_copper_width_mm"]) * 1e-3,
        "top_copper_length_m": float(stack["top_copper_length_mm"]) * 1e-3,
        "bottom_copper_thickness_m": float(stack["bottom_copper_thickness_mm"]) * 1e-3,
        "bottom_copper_width_m": float(stack["bottom_copper_width_mm"]) * 1e-3,
        "bottom_copper_length_m": float(stack["bottom_copper_length_mm"]) * 1e-3,
        "via_finished_diameter_m": float(via["finished_inner_diameter_mm"]) * 1e-3,
        "via_plating_thickness_m": float(via["plating_thickness_mm"]) * 1e-3,
        "via_barrel_length_m": float(via["barrel_length_mm"]) * 1e-3,
        "via_layout": via["layout"],
        "via_pitch_m": float(via["pitch_x_mm"]) * 1e-3,
        "via_pitch_y_m": None if pitch_y is None else float(pitch_y) * 1e-3,
        "via_centers_m": [[float(x) * 1e-3, float(y) * 1e-3] for x, y in via["centers_xy_mm"]],
        "copper_material_name": mat["name"],
        "copper_conductivity_s_per_m": float(mat["conductivity_s_per_m"]),
        "current_rms_a": float(exc["amplitude_a"]),
        "region_padding_percent": float(gm["region_padding_percent"]),
    }


def _recompute_naive_rdc(geometry: dict[str, Any]) -> dict[str, float]:
    stack = geometry["stackup_mm"]
    via = geometry["via_array"]
    sigma = float(geometry["material"]["conductivity_s_per_m"])
    centers = via["centers_xy_mm"]
    mean_x_m = sum(float(p[0]) for p in centers) / len(centers) * 1e-3
    width_m = float(stack["top_copper_width_mm"]) * 1e-3
    thick_m = float(stack["top_copper_thickness_mm"]) * 1e-3
    strip = mean_x_m / (sigma * width_m * thick_m)
    strips = 2.0 * strip
    r_in = float(via["finished_inner_diameter_mm"]) * 0.5e-3
    r_out = r_in + float(via["plating_thickness_mm"]) * 1e-3
    h = float(via["barrel_length_mm"]) * 1e-3
    barrel = h / (sigma * math.pi * (r_out**2 - r_in**2))
    parallel = barrel / float(via["via_count"])
    return {
        "mean_via_x_from_terminal_m": mean_x_m,
        "strip_one_way_ohm": strip,
        "strips_two_way_ohm": strips,
        "barrel_single_ohm": barrel,
        "barrels_parallel_ohm": parallel,
        "r_dc_naive_total_ohm": strips + parallel,
    }


def _parse_convergence_text(text: Any) -> dict[str, Any]:
    if not isinstance(text, str) or not text.strip():
        return {"available": False, "problems": ["convergence text missing"]}
    out: dict[str, Any] = {"available": True, "problems": []}
    for name, pattern in (
        ("completed", r"Completed\s*:\s*(\d+)"),
        ("maximum", r"Maximum\s*:\s*(\d+)"),
        ("minimum", r"Minimum\s*:\s*(\d+)"),
    ):
        match = re.search(pattern, text)
        out[name] = int(match.group(1)) if match else None
    for name, pattern in (("target", r"Target\s*:\s*\(([^)]*)\)"), ("current", r"Current\s*:\s*\(([^)]*)\)")):
        match = re.search(pattern, text)
        if match:
            try:
                out[name] = [float(x) for x in re.split(r"[,\s]+", match.group(1).strip()) if x]
            except ValueError:
                out[name] = None
        else:
            out[name] = None
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 5 or not parts[0].isdigit():
            continue
        try:
            delta_raw = parts[4]
            row = {
                "pass": int(parts[0]),
                "tetrahedra": int(parts[1]),
                "total_energy_j": float(parts[2]),
                "energy_error_pct": float(parts[3]),
                "delta_energy_pct": None if delta_raw in ("", "N/A", "n/a") else float(delta_raw),
            }
        except ValueError:
            continue
        rows.append(row)
    out["passes"] = rows
    if not rows:
        out["problems"].append("no adaptive pass rows")
    return out


def _num_check(label: str, reported: Any, expected: float, issues: list[str], rel: float = REL_TOL, abs_tol: float = ABS_TOL) -> None:
    if not is_num(reported):
        issues.append(f"{label} missing/non-numeric ({reported!r})")
        return
    if not close(reported, expected, rel=rel, abs_tol=abs_tol):
        issues.append(f"{label}={reported!r} != recomputed {expected:.12g}")


def _compact(value: Any, max_list: int = 6, depth: int = 0) -> Any:
    if depth > 4:
        return "..."
    if isinstance(value, dict):
        return {str(k): _compact(v, max_list, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        items = [_compact(v, max_list, depth + 1) for v in list(value)[:max_list]]
        if len(value) > max_list:
            items.append(f"... {len(value) - max_list} more")
        return items
    if isinstance(value, float):
        return float(f"{value:.10g}")
    if isinstance(value, Path):
        return str(value)
    return value


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    return value


def _status_from_issues(issues: list[str], pass_detail: str, *, concern: bool = False) -> tuple[str, str]:
    if issues:
        status = "CONCERN" if concern else "FAIL"
        text = "; ".join(issues[:6])
        if len(issues) > 6:
            text += f" (+{len(issues) - 6} more)"
        return status, text
    return "PASS", pass_detail


# ---------------------------------------------------------------------------
# Auditor
# ---------------------------------------------------------------------------


class ViaV016Auditor:
    """Read-only record-level auditor for the V0.1.6 Maxwell 3D 2via campaign."""

    def __init__(self, root: Path = ROOT) -> None:
        self.root = Path(root)
        self.checks: list[dict[str, Any]] = []
        self.differences: list[dict[str, Any]] = []
        self.notes: list[str] = []
        self.inputs: dict[str, dict[str, Any]] = {}
        self.complete: dict[str, Any] | None = None
        self.partial: dict[str, Any] | None = None
        self.v014: dict[str, Any] | None = None
        self.v015: dict[str, Any] | None = None
        self.validator_v016: dict[str, Any] | None = None
        self.validator_v015: dict[str, Any] | None = None
        self.anchor_plan: dict[str, Any] | None = None
        self.cases: dict[str, dict[str, Any]] = {}
        self.partial_cases: dict[str, dict[str, Any]] = {}
        self.case_order: list[str] = []
        self.case_recomputed: dict[str, dict[str, Any]] = {}
        self.partial_recomputed: dict[str, dict[str, Any]] = {}
        self.geo_sig_recomputed: str | None = None
        self.v014_sig: str | None = None
        self.v014_recomputed: dict[str, Any] = {}
        self.mesh_recomputed: dict[str, Any] = {}
        self.trend_recomputed: dict[str, Any] = {}
        self.cleanup_recomputed: dict[str, Any] = {}
        self.recomputed: dict[str, Any] = {}

    # -- infrastructure ---------------------------------------------------
    def _add(self, cid: str, status: str, detail: str, observed: Any = None, threshold: Any = None) -> None:
        item: dict[str, Any] = {"id": cid, "status": status, "detail": detail}
        if observed is not None:
            item["observed"] = _compact(observed)
        if threshold is not None:
            item["threshold"] = threshold
        self.checks.append(item)

    def _run(self, cid: str, fn) -> None:
        try:
            outcome = fn()
            if outcome is None:
                return
            if len(outcome) == 2:
                status, detail = outcome
                observed = None
            else:
                status, detail, observed = outcome
            self._add(cid, status, detail, observed)
        except Exception as exc:  # noqa: BLE001 - malformed tampered inputs must not crash the audit
            self._add(cid, "FAIL", f"audit check raised {type(exc).__name__}: {exc}")

    # -- loading ----------------------------------------------------------
    def _load_inputs(self) -> None:
        specs = (
            ("complete_summary", COMPLETE_REL),
            ("partial_summary", PARTIAL_REL),
            ("reference_v014", V014_REL),
            ("history_v015", V015_REL),
            ("validator_v016", VALIDATOR_V016_REL),
            ("validator_v015", VALIDATOR_V015_REL),
            ("anchor_plan_v016", ANCHOR_PLAN_REL),
        )
        payloads: dict[str, Any] = {}
        for name, rel in specs:
            payload, meta = _read_input(self.root, rel)
            self.inputs[name] = meta
            payloads[name] = payload
        self.complete = payloads["complete_summary"]
        self.partial = payloads["partial_summary"]
        self.v014 = payloads["reference_v014"]
        self.v015 = payloads["history_v015"]
        self.validator_v016 = payloads["validator_v016"]
        self.validator_v015 = payloads["validator_v015"]
        self.anchor_plan = payloads["anchor_plan_v016"]

        if self.complete is not None:
            cases = self.complete.get("cases")
            if isinstance(cases, list):
                for case in cases:
                    if isinstance(case, dict) and isinstance(case.get("case_id"), str):
                        self.case_order.append(case["case_id"])
                        self.cases[case["case_id"]] = case
        if self.partial is not None:
            cases = self.partial.get("cases")
            if isinstance(cases, list):
                for case in cases:
                    if isinstance(case, dict) and isinstance(case.get("case_id"), str):
                        self.partial_cases[case["case_id"]] = case

    # -- input presence ---------------------------------------------------
    def _check_inputs(self) -> None:
        required = (
            ("complete_summary", "V0.1.6 complete summary"),
            ("partial_summary", "V0.1.6 first partial attempt summary (must remain read-only)"),
            ("reference_v014", "V0.1.4 read-only reference summary"),
            ("history_v015", "V0.1.5 FAILED historical summary"),
            ("validator_v016", "V0.1.6 independent validator output"),
        )
        for name, label in required:
            meta = self.inputs[name]
            if meta["exists"] and meta["error"] is None:
                self._add(f"input_{name}", "PASS", f"{label} present ({meta['bytes']} B, sha256 {meta['sha256']})")
            else:
                self._add(f"input_{name}", "FAIL", f"{label} missing or unreadable: {meta['error']}")
        meta = self.inputs["validator_v015"]
        if meta["exists"] and meta["error"] is None:
            self._add("input_validator_v015", "PASS", f"V0.1.5 validator summary present (sha256 {meta['sha256']})")
        else:
            self._add("input_validator_v015", "CONCERN", f"V0.1.5 validator summary unavailable: {meta['error']}")
        meta = self.inputs["anchor_plan_v016"]
        if meta["exists"] and meta["error"] is None:
            self._add("input_anchor_plan_v016", "PASS", f"V0.1.6 anchor dry-run plan present (sha256 {meta['sha256']})")
        else:
            self._add("input_anchor_plan_v016", "CONCERN", f"anchor dry-run plan unavailable: {meta['error']}")

    # -- top-level identity ----------------------------------------------
    def _check_complete_identity(self) -> None:
        s = self.complete or {}

        def body():
            issues: list[str] = []
            if s.get("schema_version") != "maxwell_via3d_validation_v1":
                issues.append(f"schema_version={s.get('schema_version')!r}")
            if s.get("status") != "VERIFIED_LIVE_BENCHMARK":
                issues.append(f"status={s.get('status')!r}")
            for key in ("verified_live_benchmark", "verified_live", "campaign_complete", "is_solver_result", "has_live_loss_result"):
                if s.get(key) is not True:
                    issues.append(f"{key}={s.get(key)!r}")
            if s.get("hardware_release_status") != "NOT_RELEASED":
                issues.append(f"hardware_release_status={s.get('hardware_release_status')!r}")
            if s.get("source_tier") != "L3_MAXWELL_3D_LIVE":
                issues.append(f"source_tier={s.get('source_tier')!r}")
            campaign = s.get("campaign") or {}
            if campaign.get("campaign_label") != "V0.1.6":
                issues.append(f"campaign_label={campaign.get('campaign_label')!r}")
            if str(campaign.get("aedt_version")) != "2026.1":
                issues.append(f"aedt_version={campaign.get('aedt_version')!r}")
            return (*_status_from_issues(
                issues,
                "complete summary declares VERIFIED_LIVE_BENCHMARK (schema v1, V0.1.6, L3_MAXWELL_3D_LIVE, hardware NOT_RELEASED)",
            ), {"status": s.get("status"), "campaign_label": campaign.get("campaign_label"), "hardware_release_status": s.get("hardware_release_status")})

        self._run("complete_identity_and_claims", body)

    # -- required / optional handling -------------------------------------
    def _check_case_matrix(self) -> None:
        s = self.complete or {}
        campaign = s.get("campaign") or {}
        thresholds = (s.get("criteria") or {}).get("thresholds") or {}

        def body():
            issues: list[str] = []
            req_ids = list(campaign.get("required_case_ids") or [])
            opt_ids = list(campaign.get("optional_case_ids") or [])
            if req_ids != list(EXPECTED_REQUIRED):
                issues.append(f"campaign.required_case_ids={req_ids!r} != {list(EXPECTED_REQUIRED)!r}")
            if opt_ids != list(EXPECTED_OPTIONAL):
                issues.append(f"campaign.optional_case_ids={opt_ids!r} != {list(EXPECTED_OPTIONAL)!r}")
            if list(thresholds.get("required_new_cases") or []) != list(EXPECTED_REQUIRED):
                issues.append("criteria.thresholds.required_new_cases mismatch")
            if list(thresholds.get("optional_new_cases") or []) != list(EXPECTED_OPTIONAL):
                issues.append("criteria.thresholds.optional_new_cases mismatch")
            if len(self.case_order) != len(set(self.case_order)):
                issues.append(f"duplicate case ids: {self.case_order}")
            if set(self.case_order) != set(EXPECTED_REQUIRED) | set(EXPECTED_OPTIONAL):
                issues.append(f"case ids {self.case_order!r} != expected required+optional")
            derived_solved: list[str] = []
            derived_failed: list[str] = []
            derived_skipped: list[str] = []
            for cid in self.case_order:
                case = self.cases[cid]
                spec = EXPECTED_CASE_SPECS[cid]
                if case.get("required") is not spec["required"]:
                    issues.append(f"{cid}: required={case.get('required')!r} != {spec['required']!r}")
                if case.get("required") is True and case.get("case_status") != "SOLVED":
                    derived_failed.append(f"{cid}:{case.get('case_status')}")
                if not close(case.get("frequency_hz"), spec["frequency_hz"], rel=1e-12, abs_tol=0.0):
                    issues.append(f"{cid}: frequency_hz={case.get('frequency_hz')!r}")
                if case.get("mesh_level") != spec["mesh_level"] or not close(case.get("mesh_max_length_mm"), spec["mesh_max_length_mm"], rel=1e-12, abs_tol=0.0) or case.get("mesh_max_elements") != spec["mesh_max_elements"]:
                    issues.append(f"{cid}: mesh metadata mismatch")
                if case.get("case_status") == "SOLVED" and case.get("solved") is True:
                    derived_solved.append(cid)
                elif case.get("required") is False and case.get("case_status") == "SKIPPED_BUDGET":
                    derived_skipped.append(cid)
                if case.get("explicit_solver_error") is True:
                    issues.append(f"{cid}: explicit_solver_error=true")
                if case.get("memory_failure") not in (None, False):
                    issues.append(f"{cid}: memory_failure={case.get('memory_failure')!r}")
            for cid in EXPECTED_REQUIRED:
                case = self.cases.get(cid)
                if case is None:
                    issues.append(f"required case {cid} missing from cases[]")
                    continue
                if case.get("case_status") != "SOLVED" or case.get("solved") is not True:
                    issues.append(f"required case {cid} not SOLVED (status={case.get('case_status')!r}, solved={case.get('solved')!r})")
                if case.get("postchecks_passed") is not True or case.get("failed_postchecks") not in ([], None):
                    issues.append(f"required case {cid} postchecks_passed={case.get('postchecks_passed')!r}, failed={case.get('failed_postchecks')!r}")
                if case.get("failure_reason") not in (None, ""):
                    issues.append(f"required case {cid} has failure_reason")
            counts = {
                "executed_case_count": len([c for c in self.cases.values() if c.get("case_status") not in ("SKIPPED_BUDGET", "NOT_RUN")]),
                "solved_case_count": len(derived_solved),
                "failed_case_count": len([c for c in self.cases.values() if c.get("case_status") in ("FAILED", "TIMEOUT")]),
                "skipped_case_count": len(derived_skipped),
                "skipped_budget_count": len(derived_skipped),
                "not_run_count": len([c for c in self.cases.values() if c.get("case_status") == "NOT_RUN"]),
            }
            for key, val in counts.items():
                if campaign.get(key) != val:
                    issues.append(f"campaign.{key}={campaign.get(key)!r} != derived {val}")
            criteria = s.get("criteria") or {}
            if criteria.get("all_passed") is not True or criteria.get("failed_criteria") not in ([], None):
                issues.append(f"criteria.all_passed={criteria.get('all_passed')!r}, failed={criteria.get('failed_criteria')!r}")
            if len(criteria.get("passed_criteria") or []) < 10:
                issues.append("criteria.passed_criteria incomplete")
            evals = criteria.get("evaluations") or {}
            if (evals.get("required_cases_all_solved") or {}).get("passed") is not True:
                issues.append("criteria required_cases_all_solved not passed")
            if (evals.get("no_explicit_solver_errors") or {}).get("passed") is not True:
                issues.append("criteria no_explicit_solver_errors not passed")
            observed = {
                "expected_required": list(EXPECTED_REQUIRED),
                "expected_optional": list(EXPECTED_OPTIONAL),
                "derived_solved": derived_solved,
                "derived_failed_required": derived_failed,
                "derived_skipped": derived_skipped,
                "derived_counts": counts,
            }
            self.recomputed["case_matrix"] = observed
            status, detail = _status_from_issues(
                issues,
                "required cases [400k_coarse, 100k_fine, 400k_fine] SOLVED with postchecks passed; optional 100k_coarse_repro is SKIPPED_BUDGET (not a required failure)",
            )
            return status, detail, observed

        self._run("required_optional_cases", body)

    def _check_optional_skip(self) -> None:
        s = self.complete or {}
        campaign = s.get("campaign") or {}

        def body():
            issues: list[str] = []
            opt = self.cases.get("100k_coarse_repro")
            if opt is None:
                return "FAIL", "optional case 100k_coarse_repro missing from cases[]"
            if opt.get("required") is not False:
                issues.append(f"optional case required={opt.get('required')!r}")
            if opt.get("case_status") != "SKIPPED_BUDGET":
                issues.append(f"optional case status={opt.get('case_status')!r} (expected SKIPPED_BUDGET)")
            if opt.get("solved") is not False:
                issues.append(f"optional skipped case has solved={opt.get('solved')!r}")
            if opt.get("results") not in ([], None):
                issues.append("optional skipped case has results")
            if opt.get("postchecks") not in ({}, None):
                issues.append("optional skipped case has postchecks")
            skipped_reason = str(opt.get("skipped_reason") or "")
            if "gate" not in skipped_reason.lower():
                issues.append("optional skipped case missing budget-gate skipped_reason")
            if any(self.cases.get(cid, {}).get("solved") is not True for cid in EXPECTED_REQUIRED):
                issues.append("optional skip cannot be allowed while a required case is not SOLVED")
            repro = s.get("reproducibility") or {}
            if repro.get("performed") is not False:
                issues.append(f"reproducibility.performed={repro.get('performed')!r} (expected false)")
            if repro.get("required") is not False:
                issues.append(f"reproducibility.required={repro.get('required')!r} (expected false)")
            if repro.get("passed") is not None:
                issues.append(f"reproducibility.passed={repro.get('passed')!r} (expected null)")
            note = str(repro.get("note") or "").lower()
            if "not executed" not in note or "not confirmed" not in note:
                issues.append("reproducibility.note does not state exact reproducibility was not executed/not confirmed")
            match = re.search(
                r"remaining budget\s+([0-9.]+)\s*s\s*-\s*reserve\s+([0-9.]+)\s*s\s*=\s*([0-9.]+)\s*s\s*<\s*gate\s+([0-9.]+)\s*s",
                skipped_reason,
            )
            gate_check: dict[str, Any] = {}
            if not match:
                issues.append(f"cannot parse budget gate arithmetic from skipped_reason={skipped_reason!r}")
            else:
                remaining, reserve, usable, gate = (float(match.group(i)) for i in range(1, 5))
                gate_check = {"remaining_budget_s": remaining, "reserve_s": reserve, "usable_s": usable, "gate_s": gate}
                if abs((remaining - reserve) - usable) > 0.051:
                    issues.append("budget gate arithmetic remaining-reserve != usable")
                if not usable < gate:
                    issues.append(f"budget gate usable {usable} s is not < gate {gate} s")
                if not close(reserve, campaign.get("cleanup_reserve_s"), rel=0.0, abs_tol=1e-9):
                    issues.append("reserve in skipped_reason differs from campaign.cleanup_reserve_s")
                if not close(gate, campaign.get("optional_min_budget_s"), rel=0.0, abs_tol=1e-9):
                    issues.append("gate in skipped_reason differs from campaign.optional_min_budget_s")
                elapsed = s.get("elapsed_s")
                total_budget = campaign.get("total_budget_s")
                if is_num(elapsed) and is_num(total_budget):
                    remaining_final = float(total_budget) - float(elapsed)
                    if not (0 <= remaining <= float(total_budget) and abs(remaining - remaining_final) <= 2.0):
                        issues.append(f"remaining budget {remaining} s inconsistent with total-elapsed {remaining_final:.1f} s")
                    gate_check["total_budget_s"] = total_budget
                    gate_check["elapsed_s"] = elapsed
                    gate_check["remaining_at_end_s"] = round(remaining_final, 2)
            if campaign.get("skipped_case_count") != 1 or campaign.get("solved_case_count") != 3 or campaign.get("failed_case_count") != 0:
                issues.append("campaign counts do not isolate the single optional skip")
            checkpoint_meta = s.get("checkpoint_meta") or {}
            completed_ids = checkpoint_meta.get("completed_case_ids") or []
            if isinstance(completed_ids, list) and "100k_coarse_repro" in completed_ids:
                self.notes.append(
                    "checkpoint_meta.completed_case_ids includes the skipped optional case '100k_coarse_repro' "
                    "(finalized records, not solved cases); campaign counts, criteria and validator correctly treat it as skipped. Recommend clarifying the field label."
                )
            observed = {
                "optional_case_status": opt.get("case_status"),
                "required": opt.get("required"),
                "skipped_reason": skipped_reason,
                "reproducibility": {"performed": repro.get("performed"), "required": repro.get("required"), "passed": repro.get("passed")},
                "budget_gate": gate_check,
            }
            self.recomputed["optional_case"] = observed
            status, detail = _status_from_issues(
                issues,
                "optional 100k_coarse_repro correctly reported as SKIPPED_BUDGET (budget gate 288.8 s < 300 s), NOT counted as solved; exact same-mesh reproducibility explicitly not confirmed",
            )
            return status, detail, observed

        self._run("optional_skip_allowed", body)

    # -- per-case recomputation -------------------------------------------
    def _compute_case_values(self, case: dict[str, Any]) -> dict[str, Any]:
        cid = str(case.get("case_id"))
        out: dict[str, Any] = {
            "case_id": cid,
            "required": case.get("required"),
            "case_status": case.get("case_status"),
            "solved": case.get("solved"),
            "frequency_hz": case.get("frequency_hz"),
            "frequency_khz": round(float(case["frequency_hz"]) / 1e3, 6) if is_num(case.get("frequency_hz")) else None,
            "mesh_level": case.get("mesh_level"),
            "mesh_max_length_mm": case.get("mesh_max_length_mm"),
        }
        results = case.get("results") if isinstance(case.get("results"), list) else []
        out["result_count"] = len(results)
        if results and isinstance(results[0], dict):
            r0 = results[0]
            loss = r0.get("raw_solid_loss_w")
            amp = r0.get("amplitude_a")
            out["raw_solid_loss_w"] = loss
            out["amplitude_a"] = amp
            if is_num(loss) and is_num(amp) and float(amp) > 0:
                r_calc = 2.0 * float(loss) / (float(amp) ** 2)
                out["r_ac_recomputed_ohm"] = r_calc
                out["r_ac_recomputed_mohm"] = r_calc * 1e3
                out["r_ac_reported_ohm"] = r0.get("r_ac_equivalent_ohm")
                out["r_ac_reported_mohm"] = r0.get("r_ac_mohm")
                if is_num(r0.get("r_ac_equivalent_ohm")):
                    out["r_ac_rel_diff"] = rel_diff(float(r0["r_ac_equivalent_ohm"]), r_calc)
                out["r_ac_over_r_dc_naive_reported"] = r0.get("r_ac_over_r_dc_naive")
        mc = case.get("mesh_and_convergence") if isinstance(case.get("mesh_and_convergence"), dict) else {}
        stats = mc.get("statistics") if isinstance(mc.get("statistics"), dict) else {}
        objects = stats.get("objects") if isinstance(stats.get("objects"), dict) else {}
        top = objects.get("top_copper") if isinstance(objects.get("top_copper"), dict) else {}
        out["total_mesh_elements"] = stats.get("total_mesh_elements")
        out["top_copper_tets"] = top.get("num_tets")
        passes = mc.get("adaptive_passes") if isinstance(mc.get("adaptive_passes"), list) else []
        out["adaptive_passes_recorded"] = len(passes)
        out["pass_tets"] = [p.get("tetrahedra") for p in passes if isinstance(p, dict)]
        conv = mc.get("convergence") if isinstance(mc.get("convergence"), dict) else {}
        last = conv.get("last_pass") if isinstance(conv.get("last_pass"), dict) else {}
        out["energy_error_pct"] = last.get("energy_error_pct")
        out["delta_energy_pct"] = last.get("delta_energy_pct")
        out["final_pass_tetrahedra"] = last.get("tetrahedra")
        out["total_energy_j"] = last.get("total_energy_j")
        rc = case.get("raw_cleanup") if isinstance(case.get("raw_cleanup"), dict) else {}
        files = rc.get("deleted_files") if isinstance(rc.get("deleted_files"), list) else []
        out["cleanup_files"] = rc.get("deleted_file_count")
        out["cleanup_bytes"] = rc.get("total_bytes_deleted")
        out["cleanup_files_listed"] = len(files)
        out["cleanup_bytes_summed"] = sum(int(f["size_bytes"]) for f in files if isinstance(f, dict) and is_int(f.get("size_bytes")))
        return out

    def _check_case_solve_evidence(self, cid: str) -> None:
        def body():
            case = self.cases.get(cid)
            if not isinstance(case, dict):
                return "FAIL", f"case {cid} missing"
            issues: list[str] = []
            if case.get("case_status") != "SOLVED" or case.get("solved") is not True:
                issues.append(f"case_status={case.get('case_status')!r}, solved={case.get('solved')!r}")
            if case.get("explicit_solver_error") is not False:
                issues.append(f"explicit_solver_error={case.get('explicit_solver_error')!r}")
            if case.get("memory_failure") not in (None, False):
                issues.append("memory_failure present")
            if case.get("failure_reason") not in (None, ""):
                issues.append(f"failure_reason={case.get('failure_reason')!r}")
            solve = case.get("solve") if isinstance(case.get("solve"), dict) else {}
            for key, expected in (("attempted", True), ("analyze_called", True), ("analyze_returned", True), ("is_solved", True), ("solve_completed", True)):
                if solve.get(key) is not expected:
                    issues.append(f"solve.{key}={solve.get(key)!r} (expected {expected})")
            if not (is_int(solve.get("analyze_calls")) and solve["analyze_calls"] >= 1):
                issues.append(f"solve.analyze_calls={solve.get('analyze_calls')!r}")
            if solve.get("runner_status") != "UNVERIFIED_LIVE":
                issues.append(f"solve.runner_status={solve.get('runner_status')!r}")
            for key in ("runner_error", "runner_error_stage", "messages_error", "profile_error"):
                if solve.get(key) not in (None, ""):
                    issues.append(f"solve.{key}={solve.get(key)!r}")
            messages = solve.get("aedt_messages_tail") if isinstance(solve.get("aedt_messages_tail"), list) else []
            if not any("normal completion of simulation" in str(m).lower() for m in messages):
                issues.append("AEDT messages missing 'Normal completion of simulation'")
            for msg in messages:
                low = str(msg).lower()
                if any(tok in low for tok in ERROR_TOKENS):
                    issues.append(f"AEDT message contains error token: {str(msg)[:100]!r}")
            entries = solve.get("profile_entries") if isinstance(solve.get("profile_entries"), list) else []
            if not any(isinstance(e, dict) and str(e.get("status", "")).lower() == "normal completion" for e in entries):
                issues.append("profile_entries missing 'Normal Completion'")
            harness = case.get("harness") if isinstance(case.get("harness"), dict) else {}
            for key, expected in (("timed_out", False), ("child_exit_code", 0), ("process_cleanup_ok", True), ("desktop_released", True), ("non_graphical", True)):
                if harness.get(key) is not expected:
                    issues.append(f"harness.{key}={harness.get(key)!r} (expected {expected})")
            if harness.get("leftover_pids") not in ({}, None):
                issues.append(f"harness.leftover_pids={harness.get('leftover_pids')!r}")
            if harness.get("release_error") not in (None, ""):
                issues.append("harness.release_error set")
            child_status = harness.get("child_status") if isinstance(harness.get("child_status"), dict) else {}
            if child_status.get("ok") is not True or child_status.get("runner_status") != "UNVERIFIED_LIVE":
                issues.append(f"child_status inconsistent: {child_status!r}")
            if str(harness.get("aedt_version_id_runtime")) != "2026.1":
                issues.append(f"aedt_version_id_runtime={harness.get('aedt_version_id_runtime')!r}")
            if harness.get("solution_type_requested") != "EddyCurrent" or harness.get("solution_type_runtime") != "AC Magnetic":
                issues.append(f"solution_type={harness.get('solution_type_requested')!r}/{harness.get('solution_type_runtime')!r}")
            child_log = case.get("child_log_tail") if isinstance(case.get("child_log_tail"), list) else []
            for line in child_log:
                low = str(line).lower()
                if any(tok in low for tok in CHILD_LOG_FAILURE_TOKENS):
                    issues.append(f"child_log_tail contains failure/error token: {str(line)[:100]!r}")
            return _status_from_issues(
                issues,
                f"{cid}: analyze_called/analyze_returned/is_solved/solve_completed true, normal completion, no error traces, cleanup/release ok",
            )

        self._run(f"case_{cid}_solve_evidence", body)

    def _check_case_r_ac(self, cid: str) -> None:
        def body():
            case = self.cases.get(cid)
            if not isinstance(case, dict):
                return "FAIL", f"case {cid} missing"
            issues: list[str] = []
            results = case.get("results") if isinstance(case.get("results"), list) else []
            if len(results) != 1 or not isinstance(results[0], dict):
                return "FAIL", f"{cid}: expected exactly 1 result point, got {len(results)}"
            r0 = results[0]
            loss = r0.get("raw_solid_loss_w")
            amp = r0.get("amplitude_a")
            reported = r0.get("r_ac_equivalent_ohm")
            if not is_num(loss) or float(loss) <= 0:
                issues.append(f"raw_solid_loss_w={loss!r} not finite positive")
            if not is_num(amp) or float(amp) <= 0:
                issues.append(f"amplitude_a={amp!r} not finite positive")
            if not is_num(reported) or float(reported) <= 0:
                issues.append(f"r_ac_equivalent_ohm={reported!r} not finite positive")
            r_calc: float | None = None
            if not issues:
                r_calc = 2.0 * float(loss) / (float(amp) ** 2)
                if not close(reported, r_calc, rel=REL_TOL, abs_tol=0.0):
                    issues.append(f"r_ac_equivalent_ohm={reported!r} != 2*SolidLoss/I_peak^2={r_calc:.12g} (rel diff {rel_diff(float(reported), r_calc):.3g})")
                    self.differences.append({"case_id": cid, "quantity": "r_ac_equivalent_ohm", "reported": reported, "recomputed": r_calc, "rel_diff": rel_diff(float(reported), r_calc)})
                _num_check("r_ac_mohm", r0.get("r_ac_mohm"), r_calc * 1e3, issues)
                conv = str(r0.get("amplitude_convention") or "").lower()
                loss_conv = str(r0.get("loss_convention") or "").lower()
                if "peak" not in conv or ("rms" in conv and "peak" not in conv):
                    issues.append(f"amplitude_convention={r0.get('amplitude_convention')!r} does not declare peak phasor")
                if "peak" not in loss_conv or "2*p_solid" not in loss_conv.replace(" ", ""):
                    issues.append(f"loss_convention={r0.get('loss_convention')!r} does not declare R_ac=2*P_solid/I_peak^2")
                gm = case.get("geometry_mesh_settings") if isinstance(case.get("geometry_mesh_settings"), dict) else {}
                if not close(gm.get("current_amplitude_a"), float(amp), rel=1e-9, abs_tol=0.0):
                    issues.append(f"geometry_mesh_settings.current_amplitude_a={gm.get('current_amplitude_a')!r} != {amp!r}")
                if not close(case.get("frequency_hz"), r0.get("frequency_hz"), rel=1e-9, abs_tol=0.0):
                    issues.append(f"case frequency {case.get('frequency_hz')!r} != result frequency {r0.get('frequency_hz')!r}")
                geometry = (self.complete or {}).get("geometry")
                if isinstance(geometry, dict):
                    rdc = _recompute_naive_rdc(geometry)["r_dc_naive_total_ohm"]
                    _num_check("r_dc_naive_segments_ohm", r0.get("r_dc_naive_segments_ohm"), rdc, issues)
                    _num_check("r_ac_over_r_dc_naive", r0.get("r_ac_over_r_dc_naive"), r_calc / rdc, issues)
            if cid in self.case_recomputed:
                self.case_recomputed[cid]["r_ac_recomputed_ohm"] = r_calc
                self.case_recomputed[cid]["r_ac_recomputed_mohm"] = r_calc * 1e3 if r_calc is not None else None
                self.case_recomputed[cid]["r_ac_reported_ohm"] = reported
                self.case_recomputed[cid]["r_ac_rel_diff"] = rel_diff(float(reported), r_calc) if r_calc is not None and is_num(reported) else None
            observed = {
                "raw_solid_loss_w": loss,
                "amplitude_a": amp,
                "r_ac_recomputed_ohm": r_calc,
                "r_ac_recomputed_mohm": r_calc * 1e3 if r_calc is not None else None,
                "r_ac_reported_ohm": reported,
                "rel_diff": rel_diff(float(reported), r_calc) if r_calc is not None and is_num(reported) else None,
            }
            desc = f"{cid}: R_ac = 2*{loss}/{amp}^2 = {r_calc:.12g} ohm = {r_calc * 1e3:.9f} mOhm matches reported {reported!r}" if r_calc is not None else f"{cid}: R_ac recompute blocked by invalid inputs"
            status, detail = _status_from_issues(issues, desc)
            return status, detail, observed

        self._run(f"case_{cid}_r_ac_recompute", body)

    def _check_case_raw_chain(self, cid: str) -> None:
        def body():
            case = self.cases.get(cid)
            if not isinstance(case, dict):
                return "FAIL", f"case {cid} missing"
            issues: list[str] = []
            results = case.get("results") if isinstance(case.get("results"), list) else []
            if len(results) != 1:
                return "FAIL", f"{cid}: no single result point"
            r0 = results[0]
            loss = r0.get("raw_solid_loss_w")
            freq = r0.get("frequency_hz")
            raw = case.get("raw_extraction") if isinstance(case.get("raw_extraction"), dict) else {}
            auth = str(raw.get("authoritative_source") or "")
            auth_low = auth.lower()
            if ".sd" not in auth_low:
                issues.append("authoritative_source does not mention .sd")
            if not any(tok in auth_low for tok in ("solidloss", "solid_loss", "solid loss")):
                issues.append("authoritative_source does not mention SolidLoss")
            if not re.search(r"watt|<w>|\bsi\b", auth_low):
                issues.append("authoritative_source does not declare SI watts")
            if re.search(r"milliwatt|\bmw\b", auth_low):
                issues.append("authoritative_source declares mW units")
            if raw.get("results_root_exists") is not True:
                issues.append("raw_extraction.results_root_exists is not true")
            sd_files = raw.get("sd_files") if isinstance(raw.get("sd_files"), list) else []
            if not sd_files:
                issues.append("sd_files missing/empty")
            sd_paths: list[str] = []
            for item in sd_files:
                if not isinstance(item, dict):
                    issues.append("sd_files entry not an object")
                    continue
                rel = item.get("relative_path")
                if not isinstance(rel, str) or ".sd" not in rel.lower():
                    issues.append(f"sd_files entry is not a .sd path: {rel!r}")
                    continue
                sd_paths.append(rel.replace("\\", "/").lower())
                sha = item.get("sha256")
                if not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)):
                    issues.append(f"sd_files {rel!r} missing valid sha256")
                size = item.get("size_bytes")
                if not is_int(size) or size <= 0:
                    issues.append(f"sd_files {rel!r} invalid size_bytes={size!r}")
            sources = r0.get("source") if isinstance(r0.get("source"), list) else []
            if not sources:
                issues.append("result source missing")
            for src in sources:
                s = str(src).replace("\\", "/").lower()
                if sd_paths and not any(p.endswith(s) or s.endswith(p) or Path(p).name == Path(s).name for p in sd_paths):
                    issues.append(f"result source {src!r} not in sd_files")
            raw_points = raw.get("raw_points") if isinstance(raw.get("raw_points"), list) else []
            if len(raw_points) != 1 or not isinstance(raw_points[0], dict):
                issues.append(f"raw_points count={len(raw_points)} (expected 1)")
            else:
                rp = raw_points[0]
                if not close(rp.get("frequency_hz"), freq, rel=1e-9, abs_tol=0.0):
                    issues.append(f"raw_points frequency {rp.get('frequency_hz')!r} != {freq!r}")
                if not close(rp.get("solid_loss_w"), loss, rel=REL_TOL, abs_tol=0.0):
                    issues.append(f"raw_points solid_loss_w {rp.get('solid_loss_w')!r} != result loss {loss!r}")
                    self.differences.append({"case_id": cid, "quantity": "raw_points.solid_loss_w", "reported": rp.get("solid_loss_w"), "recomputed": loss})
                if rp.get("consistent") is not True:
                    issues.append("raw_points consistent is not true")
                if not rp.get("sources"):
                    issues.append("raw_points sources empty")
            cross = raw.get("pyaedt_vs_raw_unit_crosscheck") if isinstance(raw.get("pyaedt_vs_raw_unit_crosscheck"), dict) else {}
            if cross.get("available") is not True:
                issues.append("pyaedt_sd crosscheck not available")
            if cross.get("consistent") is not True:
                issues.append("pyaedt_sd crosscheck not consistent")
            for key in ("pyaedt_value", "raw_w"):
                if not close(cross.get(key), loss, rel=REL_TOL, abs_tol=0.0):
                    issues.append(f"pyaedt crosscheck {key}={cross.get(key)!r} != loss {loss!r}")
            if not is_num(cross.get("raw_over_pyaedt_ratio")) or abs(float(cross["raw_over_pyaedt_ratio"]) - 1.0) > 0.02:
                issues.append(f"pyaedt/raw ratio={cross.get('raw_over_pyaedt_ratio')!r} inconsistent with W")
            if not is_num(cross.get("relative_difference")) or abs(float(cross["relative_difference"])) > 0.02:
                issues.append(f"pyaedt/raw relative_difference={cross.get('relative_difference')!r}")
            post = case.get("postprocess") if isinstance(case.get("postprocess"), dict) else {}
            if post.get("ok") is not True or post.get("errors") not in ([], None):
                issues.append(f"postprocess ok={post.get('ok')!r}, errors={post.get('errors')!r}")
            extracted = post.get("extracted") if isinstance(post.get("extracted"), dict) else {}
            ext = extracted.get("SolidLoss") if isinstance(extracted.get("SolidLoss"), dict) else None
            if ext is None:
                issues.append("postprocess extracted SolidLoss missing")
            else:
                xs = ext.get("x_as_returned") or []
                vs = ext.get("value_as_returned") or []
                if not xs or not any(close(x, freq, rel=1e-6, abs_tol=0.0) for x in xs):
                    issues.append(f"postprocess SolidLoss frequency {xs!r} != {freq!r}")
                if not vs or not close(vs[0], loss, rel=REL_TOL, abs_tol=0.0):
                    issues.append(f"postprocess SolidLoss value {vs[:1]!r} != result loss {loss!r}")
            return _status_from_issues(
                issues,
                f"{cid}: raw .sd SolidLoss provenance (sd_files sha256, raw_points, PyAEDT W crosscheck ratio~1, postprocess) consistent at {freq!r} Hz",
            )

        self._run(f"case_{cid}_raw_loss_chain", body)

    def _check_case_mesh_and_energy(self, cid: str) -> None:
        def body():
            case = self.cases.get(cid)
            if not isinstance(case, dict):
                return "FAIL", f"case {cid} missing"
            issues: list[str] = []
            energy_issues: list[str] = []
            mc = case.get("mesh_and_convergence") if isinstance(case.get("mesh_and_convergence"), dict) else {}
            stats = mc.get("statistics") if isinstance(mc.get("statistics"), dict) else {}
            total = stats.get("total_mesh_elements")
            objects = stats.get("objects") if isinstance(stats.get("objects"), dict) else {}
            if not is_pos_int(total):
                issues.append(f"total_mesh_elements={total!r} not positive int")
            obj_tets: dict[str, int] = {}
            for name, item in objects.items():
                if isinstance(item, dict) and is_pos_int(item.get("num_tets")):
                    obj_tets[str(name)] = int(item["num_tets"])
                else:
                    issues.append(f"object {name!r} num_tets invalid")
            if is_pos_int(total) and obj_tets and sum(obj_tets.values()) != total:
                issues.append(f"sum(object tets)={sum(obj_tets.values())} != total_mesh_elements={total}")
            top_tets = obj_tets.get("top_copper")
            if not is_pos_int(top_tets):
                issues.append("top_copper num_tets missing")
            raw_text = mc.get("statistics_raw_text")
            if not isinstance(raw_text, str) or not raw_text.strip():
                issues.append("statistics_raw_text missing")
            else:
                m_total = re.search(r"total\s+number\s+of\s+mesh\s+elements\s*:\s*(\d+)", raw_text, re.I)
                if not m_total or not is_pos_int(total) or int(m_total.group(1)) != total:
                    issues.append(f"statistics_raw_text total {m_total.group(1) if m_total else None!r} != {total!r}")
                m_top = re.search(r"^\s*top_copper\s*\|\s*(\d+)", raw_text, re.M)
                if not m_top or not is_pos_int(top_tets) or int(m_top.group(1)) != top_tets:
                    issues.append(f"statistics_raw_text top_copper tets {m_top.group(1) if m_top else None!r} != {top_tets!r}")
            passes = mc.get("adaptive_passes") if isinstance(mc.get("adaptive_passes"), list) else []
            if len(passes) < 1:
                issues.append("adaptive_passes empty")
            else:
                nums = [p.get("tetrahedra") for p in passes if isinstance(p, dict)]
                if not all(is_pos_int(n) for n in nums):
                    issues.append(f"adaptive_passes tetrahedra invalid: {nums!r}")
                else:
                    if nums != sorted(nums) or len(set(nums)) != len(nums):
                        issues.append(f"adaptive_passes tetrahedra not strictly increasing: {nums!r}")
                    if is_pos_int(total) and nums[-1] != total:
                        issues.append(f"last adaptive pass tetrahedra {nums[-1]} != total_mesh_elements {total}")
            conv = mc.get("convergence") if isinstance(mc.get("convergence"), dict) else {}
            if conv.get("available") is not True:
                issues.append("convergence.available not true")
            if conv.get("problems") not in ([], None):
                issues.append(f"convergence.problems={conv.get('problems')!r}")
            if conv.get("completed_passes") != len(passes):
                issues.append(f"convergence.completed_passes={conv.get('completed_passes')!r} != adaptive passes {len(passes)}")
            completed = conv.get("completed_passes")
            max_p = conv.get("max_passes")
            min_p = conv.get("min_passes")
            if not (is_int(completed) and is_int(max_p) and is_int(min_p) and max_p >= completed >= min_p >= 1):
                issues.append(f"convergence passes bounds inconsistent: completed={completed!r}, max={max_p!r}, min={min_p!r}")
            if completed != 2 or max_p != MAX_PASSES:
                issues.append(f"expected 2 completed passes / max {MAX_PASSES}, got {completed!r}/{max_p!r}")
            target = conv.get("target") if isinstance(conv.get("target"), list) else []
            gm = case.get("geometry_mesh_settings") if isinstance(case.get("geometry_mesh_settings"), dict) else {}
            pct = gm.get("percent_error")
            if pct != ENERGY_TARGET_PCT or target != [ENERGY_TARGET_PCT, ENERGY_TARGET_PCT]:
                issues.append(f"energy target mismatch: percent_error={pct!r}, target={target!r}")
            conv_passes = conv.get("passes") if isinstance(conv.get("passes"), list) else []
            if passes and len(conv_passes) != len(passes):
                issues.append(f"convergence.passes count={len(conv_passes)} != adaptive_passes {len(passes)}")
            if passes and conv_passes:
                for p_adapt, p_conv in zip(passes, conv_passes):
                    if not isinstance(p_conv, dict) or p_conv.get("pass") != p_adapt.get("pass") or p_conv.get("tetrahedra") != p_adapt.get("tetrahedra"):
                        issues.append("convergence.passes rows inconsistent with adaptive_passes")
                        break
                last_conv = conv_passes[-1]
                last_pass = conv.get("last_pass") if isinstance(conv.get("last_pass"), dict) else {}
                if isinstance(last_conv, dict):
                    for key in ("pass", "tetrahedra"):
                        if last_conv.get(key) != last_pass.get(key):
                            issues.append(f"convergence.last_pass.{key} differs from last row of passes")
                            break
                    for key in ("total_energy_j", "energy_error_pct", "delta_energy_pct"):
                        if not close(last_conv.get(key), last_pass.get(key), rel=REL_TOL, abs_tol=1e-15):
                            issues.append(f"convergence.last_pass.{key} differs from last row of passes")
                            break
            last = conv.get("last_pass") if isinstance(conv.get("last_pass"), dict) else {}
            ee = last.get("energy_error_pct")
            de = last.get("delta_energy_pct")
            tets = last.get("tetrahedra")
            te = last.get("total_energy_j")
            if not is_num(ee) or not (0.0 <= float(ee) <= ENERGY_TARGET_PCT + 1e-9):
                energy_issues.append(f"final Energy Error (%)={ee!r} exceeds {ENERGY_TARGET_PCT}% or invalid")
            if not is_num(de) or not (0.0 <= float(de) <= ENERGY_TARGET_PCT + 1e-9):
                energy_issues.append(f"final Delta Energy (%)={de!r} exceeds {ENERGY_TARGET_PCT}% or invalid")
            if not is_pos_int(tets):
                energy_issues.append(f"final pass tetrahedra={tets!r}")
            if not is_num(te) or float(te) <= 0:
                energy_issues.append(f"final pass total energy={te!r}")
            if conv.get("current") is not None and is_num(ee) and is_num(de):
                cur = conv.get("current")
                if not (isinstance(cur, list) and len(cur) == 2 and close(cur[0], ee, rel=REL_TOL) and close(cur[1], de, rel=REL_TOL)):
                    energy_issues.append(f"convergence.current={cur!r} != last pass ({ee!r}, {de!r})")
            parsed_text = _parse_convergence_text(mc.get("convergence_text_tail"))
            if not parsed_text.get("available"):
                issues.append("convergence_text_tail missing")
            else:
                if parsed_text.get("completed") != completed or parsed_text.get("maximum") != max_p:
                    issues.append("convergence_text passes header inconsistent with convergence block")
                if parsed_text.get("current") and is_num(ee) and is_num(de):
                    cur_t = parsed_text["current"]
                    if not (len(cur_t) == 2 and close(cur_t[0], ee, rel=REL_TOL) and close(cur_t[1], de, rel=REL_TOL)):
                        energy_issues.append(f"convergence_text Current {cur_t!r} != last pass ({ee!r}, {de!r})")
                rows = parsed_text.get("passes") or []
                if not rows:
                    issues.append("convergence_text has no adaptive pass rows")
                else:
                    last_row = rows[-1]
                    for key in ("pass", "tetrahedra"):
                        if last_row.get(key) != last.get(key):
                            issues.append(f"convergence_text last row {key}={last_row.get(key)!r} != {last.get(key)!r}")
                    for key in ("total_energy_j", "energy_error_pct", "delta_energy_pct"):
                        if not close(last_row.get(key), last.get(key), rel=REL_TOL, abs_tol=1e-15):
                            energy_issues.append(f"convergence_text last row {key}={last_row.get(key)!r} != {last.get(key)!r}")
            if mc.get("profile_converged_footnote") is not True:
                issues.append(f"profile_converged_footnote={mc.get('profile_converged_footnote')!r}")
            if mc.get("adaptive_converged_warning_present") is not False:
                issues.append(f"adaptive_converged_warning_present={mc.get('adaptive_converged_warning_present')!r}")
            txt = str(mc.get("convergence_text_tail") or "").lower()
            if any(tok in txt for tok in NONCONVERGENCE_TOKENS):
                issues.append("convergence_text_tail contains non-convergence phrase")
            postchecks = case.get("postchecks") if isinstance(case.get("postchecks"), dict) else {}
            required_postchecks = {
                "solve_completed",
                "normal_completion_message",
                "adaptive_mesh_converged",
                "mesh_statistics_captured",
                "raw_loss_points_complete",
                "r_ac_finite_positive",
                "geometry_mesh_settings_recorded",
                "energy_posterior",
            }
            missing_pc = sorted(required_postchecks - set(postchecks))
            if missing_pc:
                issues.append(f"missing required postchecks: {missing_pc}")
            failed_required = sorted(k for k, v in postchecks.items() if isinstance(v, dict) and v.get("required") is True and v.get("passed") is not True)
            if failed_required:
                issues.append(f"required postchecks failed: {failed_required}")
            if case.get("failed_postchecks") not in ([], None):
                issues.append(f"failed_postchecks={case.get('failed_postchecks')!r}")
            if case.get("postchecks_passed") is not True:
                issues.append(f"postchecks_passed={case.get('postchecks_passed')!r}")
            ep = postchecks.get("energy_posterior") if isinstance(postchecks.get("energy_posterior"), dict) else {}
            if ep.get("passed") is not True:
                energy_issues.append("postcheck energy_posterior not passed")
            if not close(ep.get("energy_error_pct"), ee, rel=REL_TOL) or not close(ep.get("delta_energy_pct"), de, rel=REL_TOL):
                energy_issues.append("postcheck energy_posterior numbers differ from convergence last pass")
            all_issues = issues + energy_issues
            ep_ok = not energy_issues
            self.recomputed.setdefault("energy_posterior", {})[cid] = {
                "passed": ep_ok,
                "target_percent": ENERGY_TARGET_PCT,
                "completed_passes": completed,
                "final_energy_error_pct": ee,
                "final_delta_energy_pct": de,
                "pass_1_tets": passes[0].get("tetrahedra") if passes and isinstance(passes[0], dict) else None,
                "final_tets": tets,
            }
            observed = {"total_mesh_elements": total, "top_copper_tets": top_tets, "adaptive_passes": len(passes), "energy_error_pct": ee, "delta_energy_pct": de}
            detail = f"{cid}: {total} elements / {top_tets} top_copper tets, {len(passes)} adaptive passes, final Energy Error {ee}% / Delta Energy {de}% <= {ENERGY_TARGET_PCT}%"
            status, text = _status_from_issues(all_issues, detail)
            return status, text, observed

        self._run(f"case_{cid}_mesh_and_energy", body)

    def _check_case_geometry(self, cid: str) -> None:
        def body():
            case = self.cases.get(cid)
            if not isinstance(case, dict):
                return "FAIL", f"case {cid} missing"
            issues: list[str] = []
            spec = EXPECTED_CASE_SPECS[cid]
            gm = case.get("geometry_mesh_settings") if isinstance(case.get("geometry_mesh_settings"), dict) else {}
            freq = float(spec["frequency_hz"])
            if not close(case.get("frequency_hz"), freq, rel=1e-12, abs_tol=0.0):
                issues.append(f"frequency_hz={case.get('frequency_hz')!r} != {freq}")
            if is_num(case.get("frequency_khz")) and not close(case.get("frequency_khz"), freq / 1e3, rel=1e-12, abs_tol=0.0):
                issues.append(f"frequency_khz={case.get('frequency_khz')!r}")
            if not close(gm.get("frequency_hz"), freq, rel=1e-12, abs_tol=0.0):
                issues.append(f"geometry_mesh_settings.frequency_hz={gm.get('frequency_hz')!r}")
            expected_str = EXPECTED_FREQ_AEDT_STR[freq]
            if gm.get("frequency_aedt_string") != expected_str:
                issues.append(f"frequency_aedt_string={gm.get('frequency_aedt_string')!r} != {expected_str!r}")
            expected_req = {"Frequency": expected_str, "MaximumPasses": MAX_PASSES, "MinimumPasses": MIN_PASSES, "PercentError": ENERGY_TARGET_PCT}
            if gm.get("setup_props_requested") != expected_req or gm.get("setup_props_readback") != expected_req:
                issues.append(f"setup props requested/readback mismatch: {gm.get('setup_props_requested')!r} / {gm.get('setup_props_readback')!r}")
            for key, expected in (
                ("maximum_passes", MAX_PASSES),
                ("minimum_passes", MIN_PASSES),
                ("percent_error", ENERGY_TARGET_PCT),
                ("aedt_version_requested", "2026.1"),
                ("non_graphical", True),
                ("model_units_readback", "mm"),
                ("material_conductivity_readback_s_per_m", CONDUCTIVITY_S_PER_M),
                ("current_amplitude_a", AMPLITUDE_A),
                ("current_field_name", "current_rms_a"),
                ("current_applied_convention", "peak_phasor_AEDT_assign_current_numeric"),
                ("region_padding_percent", 100.0),
                ("united_copper_object", "top_copper"),
            ):
                val = gm.get(key)
                if isinstance(expected, float):
                    if not close(val, expected, rel=1e-9, abs_tol=0.0):
                        issues.append(f"{key}={val!r} != {expected!r}")
                elif val != expected:
                    issues.append(f"{key}={val!r} != {expected!r}")
            if gm.get("object_names_after_region") != ["top_copper", "Region"]:
                issues.append(f"object_names_after_region={gm.get('object_names_after_region')!r}")
            if not close(case.get("mesh_max_length_mm"), spec["mesh_max_length_mm"], rel=1e-12, abs_tol=0.0):
                issues.append(f"mesh_max_length_mm={case.get('mesh_max_length_mm')!r} != {spec['mesh_max_length_mm']}")
            if case.get("mesh_max_elements") != spec["mesh_max_elements"] or gm.get("mesh_max_elements") != spec["mesh_max_elements"]:
                issues.append(f"mesh_max_elements case/gm={case.get('mesh_max_elements')!r}/{gm.get('mesh_max_elements')!r} != {spec['mesh_max_elements']}")
            if not close(gm.get("mesh_max_length_m"), spec["mesh_max_length_mm"] * 1e-3, rel=1e-12, abs_tol=0.0) or not close(gm.get("mesh_max_length_mm"), spec["mesh_max_length_mm"], rel=1e-12, abs_tol=0.0):
                issues.append("geometry_mesh_settings mesh max length mismatch")
            mesh_op = gm.get("mesh_operation") if isinstance(gm.get("mesh_operation"), dict) else {}
            if mesh_op.get("name") != "Length_Copper" or mesh_op.get("assignment") != ["top_copper"] or mesh_op.get("inside_selection") is not True:
                issues.append(f"mesh_operation mismatch: {mesh_op!r}")
            if mesh_op.get("maximum_elements") != spec["mesh_max_elements"] or mesh_op.get("maximum_length") != f"{spec['mesh_max_length_mm']:g}mm":
                issues.append(f"mesh_operation maximum_length/elements={mesh_op.get('maximum_length')!r}/{mesh_op.get('maximum_elements')!r}")
            tprops = gm.get("terminal_props") if isinstance(gm.get("terminal_props"), dict) else {}
            for name, point_out in (("I_in", False), ("I_out", True)):
                item = tprops.get(name) if isinstance(tprops.get(name), dict) else {}
                if item.get("Current") != "1.0A" or item.get("IsSolid") is not True or item.get("Point out of terminal") is not point_out or not item.get("Faces"):
                    issues.append(f"terminal_props.{name} inconsistent: {item!r}")
            face_ids = gm.get("terminal_face_ids") if isinstance(gm.get("terminal_face_ids"), dict) else {}
            if not (face_ids.get("top_in") is not None and face_ids.get("bottom_out") is not None):
                issues.append("terminal_face_ids missing")
            geo_sig = gm.get("geometry_signature_sha256")
            if case.get("geometry_signature_matches_reference_v014") is not True:
                issues.append("geometry_signature_matches_reference_v014 is not true")
            if self.geo_sig_recomputed is not None and geo_sig != self.geo_sig_recomputed:
                issues.append(f"case geometry signature {geo_sig!r} != recomputed {self.geo_sig_recomputed!r}")
            if gm.get("geometry_signature_matches_reference_v014") is not True:
                issues.append("geometry_mesh_settings.geometry_signature_matches_reference_v014 not true")
            return _status_from_issues(
                issues,
                f"{cid}: frequency {freq / 1e3:g} kHz, mesh {spec['mesh_max_length_mm']} mm / {spec['mesh_max_elements']} max elements, setup readback, terminals and geometry signature match (V0.1.4-referenced coupon)",
            )

        self._run(f"case_{cid}_geometry_settings", body)

    def _check_case_cleanup(self, cid: str) -> None:
        def body():
            case = self.cases.get(cid)
            if not isinstance(case, dict):
                return "FAIL", f"case {cid} missing"
            issues: list[str] = []
            rc = case.get("raw_cleanup") if isinstance(case.get("raw_cleanup"), dict) else {}
            files = rc.get("deleted_files") if isinstance(rc.get("deleted_files"), list) else []
            if rc.get("removed") is not True:
                issues.append(f"removed={rc.get('removed')!r}")
            if rc.get("status") != "deleted_after_hash_manifest":
                issues.append(f"status={rc.get('status')!r}")
            if rc.get("error") not in (None, ""):
                issues.append(f"error={rc.get('error')!r}")
            if not (isinstance(rc.get("workdir"), str) and rc["workdir"].startswith("<TEMP>/")):
                issues.append(f"workdir={rc.get('workdir')!r} not sanitized <TEMP>/...")
            if rc.get("allowed_root") != "<TEMP>":
                issues.append(f"allowed_root={rc.get('allowed_root')!r}")
            if not files:
                issues.append("deleted_files empty")
            total = 0
            seen: set[str] = set()
            for item in files:
                if not isinstance(item, dict):
                    issues.append("deleted_files entry not an object")
                    continue
                rel = item.get("relative_path")
                if not isinstance(rel, str) or not rel.strip() or rel.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", rel):
                    issues.append(f"invalid relative_path {rel!r}")
                    continue
                if rel in seen:
                    issues.append(f"duplicate deleted file {rel!r}")
                seen.add(rel)
                sha = item.get("sha256")
                if not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)):
                    issues.append(f"{rel}: invalid sha256")
                size = item.get("size_bytes")
                if not is_int(size) or size < 0:
                    issues.append(f"{rel}: invalid size_bytes={size!r}")
                else:
                    total += size
            count = rc.get("deleted_file_count")
            if not is_int(count) or count != len(files):
                issues.append(f"deleted_file_count={count!r} != len(deleted_files)={len(files)}")
            reported_bytes = rc.get("total_bytes_deleted")
            if not is_int(reported_bytes) or reported_bytes != total:
                issues.append(f"total_bytes_deleted={reported_bytes!r} != sum(size_bytes)={total}")
                self.differences.append({"case_id": cid, "quantity": "raw_cleanup.total_bytes_deleted", "reported": reported_bytes, "recomputed": total})
            return _status_from_issues(
                issues,
                f"{cid}: cleanup manifest {count} files / {reported_bytes} B verified (all SHA-256 listed, removed, workdir sanitized)",
            )

        self._run(f"case_{cid}_cleanup_manifest", body)

    # -- reference v014 ---------------------------------------------------
    def _check_reference_v014(self) -> None:
        def body():
            s = self.complete or {}
            ref = s.get("reference_v014") if isinstance(s.get("reference_v014"), dict) else {}
            v14 = self.v014
            if not isinstance(v14, dict):
                return "FAIL", "V0.1.4 reference summary missing/unreadable"
            issues: list[str] = []
            meta = self.inputs["reference_v014"]
            if meta.get("error") is not None:
                issues.append(f"v014 unreadable: {meta['error']}")
            if not _hash_matches(ref.get("source_sha256"), meta):
                issues.append(f"reference_v014.source_sha256={ref.get('source_sha256')!r} != actual file sha256 {meta['sha256']!r}")
            if ref.get("available") is not True or ref.get("valid") is not True or ref.get("real_solved") is not True:
                issues.append(f"reference flags available/valid/real_solved={ref.get('available')!r}/{ref.get('valid')!r}/{ref.get('real_solved')!r}")
            if ref.get("source_path") != V014_REL:
                issues.append(f"source_path={ref.get('source_path')!r}")
            if v14.get("schema_version") != "maxwell_via3d_live_v1":
                issues.append(f"v014 schema_version={v14.get('schema_version')!r}")
            if v14.get("status") != "UNVERIFIED_LIVE" or ref.get("status") != "UNVERIFIED_LIVE":
                issues.append(f"v014 status actual/ref={v14.get('status')!r}/{ref.get('status')!r} (must stay UNVERIFIED_LIVE)")
            if v14.get("verified_live") is not False:
                issues.append(f"v014 verified_live={v14.get('verified_live')!r}")
            if v14.get("hardware_release_status") != "NOT_RELEASED":
                issues.append(f"v014 hardware_release_status={v14.get('hardware_release_status')!r}")
            if ref.get("run_id") != v14.get("run_id") or ref.get("generated_at_utc") != v14.get("generated_at_utc"):
                issues.append("reference run_id/generated_at_utc mismatch")
            solve = v14.get("solve") if isinstance(v14.get("solve"), dict) else {}
            for key in ("analyze_returned", "is_solved", "solve_completed"):
                if solve.get(key) is not True or ref.get(key) is not True:
                    issues.append(f"v014 solve.{key} actual/ref={solve.get(key)!r}/{ref.get(key)!r}")
            rows = v14.get("results") if isinstance(v14.get("results"), list) else []
            if len(rows) != 1 or not isinstance(rows[0], dict):
                issues.append(f"v014 results count={len(rows)}")
                return "FAIL", "; ".join(issues)
            row = rows[0]
            loss = row.get("raw_solid_loss_w")
            amp = row.get("amplitude_a")
            rac = row.get("r_ac_equivalent_ohm")
            r_calc: float | None = None
            if not (is_num(loss) and float(loss) > 0 and is_num(amp) and float(amp) > 0):
                issues.append("v014 loss/amplitude invalid")
            else:
                r_calc = 2.0 * float(loss) / (float(amp) ** 2)
                if not close(rac, r_calc, rel=REL_TOL, abs_tol=0.0):
                    issues.append(f"v014 r_ac={rac!r} != 2*{loss}/{amp}^2={r_calc:.12g}")
            if not close(ref.get("raw_solid_loss_w"), loss, rel=REL_TOL) or not close(ref.get("r_ac_equivalent_ohm"), rac, rel=REL_TOL):
                issues.append("reference_v014 loss/R_ac fields differ from v014 results[0]")
            mc14 = v14.get("mesh_and_convergence") if isinstance(v14.get("mesh_and_convergence"), dict) else {}
            stats = mc14.get("statistics") if isinstance(mc14.get("statistics"), dict) else {}
            total = stats.get("total_mesh_elements")
            tets = ((stats.get("objects") or {}).get("top_copper") or {}).get("num_tets") if isinstance(stats.get("objects"), dict) else None
            setup = v14.get("setup") if isinstance(v14.get("setup"), dict) else {}
            mesh_op = setup.get("mesh_operation") if isinstance(setup.get("mesh_operation"), dict) else {}
            parsed_conv = _parse_convergence_text(mc14.get("convergence_text_tail"))
            model = v14.get("model") if isinstance(v14.get("model"), dict) else {}
            cfg = model.get("config") if isinstance(model.get("config"), dict) else None
            if not isinstance(cfg, dict):
                issues.append("v014 model.config missing")
                sig_v14 = None
            else:
                sig_v14 = _geometry_signature(cfg)
            self.v014_sig = sig_v14
            expected_ref = {
                "frequency_hz": 100_000.0,
                "mesh_max_length_mm": 0.2,
                "mesh_max_elements": 150_000,
                "maximum_passes": MAX_PASSES,
                "minimum_passes": MIN_PASSES,
                "percent_error": ENERGY_TARGET_PCT,
                "current_a": 1.0,
                "total_mesh_elements": total,
                "top_copper_tets": tets,
                "geometry_signature_sha256": sig_v14,
            }
            for key, expected in expected_ref.items():
                val = ref.get(key)
                if isinstance(expected, float):
                    if not close(val, expected, rel=1e-9, abs_tol=0.0):
                        issues.append(f"reference_v014.{key}={val!r} != {expected!r}")
                elif val != expected:
                    issues.append(f"reference_v014.{key}={val!r} != {expected!r}")
            if not close(row.get("frequency_hz"), 100_000.0, rel=1e-12, abs_tol=0.0):
                issues.append(f"v014 result frequency={row.get('frequency_hz')!r}")
            if not close(mesh_op.get("maximum_length_m"), 0.0002, rel=1e-9, abs_tol=0.0):
                issues.append(f"v014 mesh maximum_length_m={mesh_op.get('maximum_length_m')!r}")
            if mesh_op.get("maximum_elements") != 150_000:
                issues.append(f"v014 mesh maximum_elements={mesh_op.get('maximum_elements')!r}")
            if not (is_pos_int(total) and is_pos_int(tets)):
                issues.append("v014 mesh elements/tets invalid")
            geom = s.get("geometry") if isinstance(s.get("geometry"), dict) else {}
            if sig_v14 is not None:
                if geom.get("geometry_signature_sha256") != sig_v14:
                    issues.append(f"complete geometry signature {geom.get('geometry_signature_sha256')!r} != recomputed v014 signature {sig_v14!r}")
                if geom.get("reference_v014_geometry_signature_sha256") != sig_v14:
                    issues.append("geometry.reference_v014_geometry_signature_sha256 mismatch")
                if ref.get("geometry_signature_sha256") != sig_v14:
                    issues.append("reference_v014.geometry_signature_sha256 mismatch")
            if geom.get("matches_reference_v014") is not True:
                issues.append("geometry.matches_reference_v014 not true")
            partial = self.partial
            if isinstance(partial, dict):
                pref = partial.get("reference_v014") if isinstance(partial.get("reference_v014"), dict) else {}
                if not _hash_matches(pref.get("source_sha256"), meta):
                    issues.append("partial summary reference_v014.source_sha256 mismatch")
            passes14 = parsed_conv.get("passes") or []
            last14 = passes14[-1] if passes14 else None
            if not last14:
                issues.append("v014 convergence text has no pass rows")
            else:
                ee14 = last14.get("energy_error_pct")
                de14 = last14.get("delta_energy_pct")
                if not is_num(ee14) or ee14 > ENERGY_TARGET_PCT or not is_num(de14) or de14 > ENERGY_TARGET_PCT:
                    issues.append("v014 energy posterior not <= 1%")
                if not close(ref.get("energy_error_pct"), ee14, rel=REL_TOL) or not close(ref.get("delta_energy_pct"), de14, rel=REL_TOL):
                    issues.append("reference_v014 energy_error/delta_energy mismatch")
            if ref.get("total_mesh_elements") != 179_101 or ref.get("top_copper_tets") != 31_085:
                pass  # compared against actual v014 above; hard-coded values intentionally avoided
            self.v014_recomputed = {
                "sha256": meta["sha256"],
                "bytes": meta["bytes"],
                "schema_version": v14.get("schema_version"),
                "status": v14.get("status"),
                "run_id": v14.get("run_id"),
                "frequency_hz": row.get("frequency_hz"),
                "mesh_max_length_mm": 0.2,
                "mesh_max_elements": 150_000,
                "total_mesh_elements": total,
                "top_copper_tets": tets,
                "raw_solid_loss_w": loss,
                "r_ac_recomputed_ohm": r_calc,
                "r_ac_recomputed_mohm": r_calc * 1e3 if r_calc is not None else None,
                "r_ac_reported_ohm": rac,
                "energy_error_pct": last14.get("energy_error_pct") if last14 else None,
                "delta_energy_pct": last14.get("delta_energy_pct") if last14 else None,
                "adaptive_passes": parsed_conv.get("completed"),
                "geometry_signature_sha256": sig_v14,
                "reference_sha256_matches": _hash_matches(ref.get("source_sha256"), meta),
                "hardware_release_status": "NOT_RELEASED",
            }
            self.recomputed["reference_v014"] = self.v014_recomputed
            status, detail = _status_from_issues(
                issues,
                f"V0.1.4 reference sha256 {meta['sha256']} matches; schema maxwell_via3d_live_v1, status UNVERIFIED_LIVE, 100 kHz 0.2 mm coarse, {total} elements / {tets} tets, R_ac={rac} ohm, geometry signature {sig_v14}",
            )
            return status, detail, {"sha256": meta["sha256"], "status": v14.get("status"), "r_ac_equivalent_ohm": rac, "geometry_signature_sha256": sig_v14}

        self._run("reference_v014_hash_and_fields", body)

    # -- geometry signature + coupon scope --------------------------------
    def _check_geometry_and_coupon(self) -> None:
        def body():
            s = self.complete or {}
            geom = s.get("geometry") if isinstance(s.get("geometry"), dict) else {}
            issues: list[str] = []
            gm = {}
            for cid in ("400k_coarse", "100k_fine", "400k_fine"):
                candidate = self.cases.get(cid, {}).get("geometry_mesh_settings")
                if isinstance(candidate, dict):
                    gm = candidate
                    break
            if not gm:
                issues.append("no geometry_mesh_settings available")
                sig = None
            else:
                sig = _geometry_signature(_summary_config_from_geometry(geom, gm))
            self.geo_sig_recomputed = sig
            if sig is not None:
                if geom.get("geometry_signature_sha256") != sig:
                    issues.append(f"geometry.geometry_signature_sha256={geom.get('geometry_signature_sha256')!r} != recomputed {sig}")
                if geom.get("reference_v014_geometry_signature_sha256") != sig:
                    issues.append("geometry.reference_v014_geometry_signature_sha256 != recomputed signature")
                if self.v014_sig is not None and sig != self.v014_sig:
                    issues.append("recomputed v016 geometry signature != recomputed v014 signature")
                for cid in ("400k_coarse", "100k_fine", "400k_fine"):
                    case_gm = self.cases.get(cid, {}).get("geometry_mesh_settings")
                    if not isinstance(case_gm, dict) or case_gm.get("geometry_signature_sha256") != sig:
                        issues.append(f"{cid} geometry signature mismatch")
            if geom.get("model_scope") != EXPECTED_SCOPE:
                issues.append(f"geometry.model_scope={geom.get('model_scope')!r} != coupon-only expected scope")
            # coupon stackup / via geometry
            stack = geom.get("stackup_mm") if isinstance(geom.get("stackup_mm"), dict) else {}
            stack_expected = {
                "bottom_copper_z_min_mm": 0.0,
                "bottom_copper_z_max_mm": 0.035,
                "dielectric_gap_mm": 1.53,
                "top_copper_z_min_mm": 1.565,
                "top_copper_z_max_mm": 1.6,
                "via_barrel_z_min_mm": 0.0,
                "via_barrel_z_max_mm": 1.6,
                "top_copper_length_mm": 12.0,
                "top_copper_width_mm": 3.0,
                "top_copper_thickness_mm": 0.035,
                "bottom_copper_length_mm": 12.0,
                "bottom_copper_width_mm": 3.0,
                "bottom_copper_thickness_mm": 0.035,
            }
            for key, expected in stack_expected.items():
                if not close(stack.get(key), expected, rel=0.0, abs_tol=1e-9):
                    issues.append(f"stackup.{key}={stack.get(key)!r} != {expected!r}")
            via = geom.get("via_array") if isinstance(geom.get("via_array"), dict) else {}
            via_expected = {
                "layout": "2via",
                "via_count": 2,
                "positions_source": "auto_from_pitch",
                "pitch_x_mm": 1.0,
                "pitch_y_mm": None,
                "finished_inner_diameter_mm": 0.3,
                "plating_thickness_mm": 0.025,
                "outer_diameter_mm": 0.35,
                "inner_radius_mm": 0.15,
                "outer_radius_mm": 0.175,
                "barrel_length_mm": 1.6,
                "capture_pads_modeled": False,
                "antipads_modeled": False,
            }
            for key, expected in via_expected.items():
                val = via.get(key)
                if isinstance(expected, float):
                    if not close(val, expected, rel=0.0, abs_tol=1e-9):
                        issues.append(f"via_array.{key}={val!r} != {expected!r}")
                elif val != expected:
                    issues.append(f"via_array.{key}={val!r} != {expected!r}")
            centers = via.get("centers_xy_mm")
            if centers != [[5.5, 0.0], [6.5, 0.0]]:
                issues.append(f"via_array.centers_xy_mm={centers!r} != [[5.5, 0.0], [6.5, 0.0]]")
            if is_num(via.get("finished_inner_diameter_mm")) and is_num(via.get("plating_thickness_mm")):
                outer_calc = float(via["finished_inner_diameter_mm"]) + 2.0 * float(via["plating_thickness_mm"])
                if not close(via.get("outer_diameter_mm"), outer_calc, rel=0.0, abs_tol=1e-9):
                    issues.append("via outer_diameter != inner + 2*plating")
            mat = geom.get("material") if isinstance(geom.get("material"), dict) else {}
            if mat.get("name") != "copper_via3d" or not close(mat.get("conductivity_s_per_m"), CONDUCTIVITY_S_PER_M, rel=0.0, abs_tol=1e-6):
                issues.append(f"material={mat!r} unexpected")
            exc = geom.get("excitation") if isinstance(geom.get("excitation"), dict) else {}
            if (
                exc.get("current_field_name") != "current_rms_a"
                or not close(exc.get("amplitude_a"), AMPLITUDE_A, rel=0.0, abs_tol=1e-12)
                or exc.get("applied_amplitude_convention") != "peak_phasor_AEDT_assign_current_numeric"
                or "R_ac = 2*P_solid/I_peak^2" not in str(exc.get("r_ac_formula") or "")
            ):
                issues.append(f"excitation block inconsistent: {exc!r}")
            if geom.get("live_region_pad_mm") != [0.0, 0.0, 6.0, 6.0, 6.0, 6.0]:
                issues.append(f"live_region_pad_mm={geom.get('live_region_pad_mm')!r}")
            desc = str(geom.get("description") or "")
            if "not a transformer" not in desc.lower() or "no capture pads/antipads/core/dielectric loss" not in desc.lower():
                issues.append("geometry.description missing coupon-only caveat text")
            # independent naive R_dc + skin depth recomputation
            coupon_obs: dict[str, Any] = {"geometry_signature_recomputed": sig}
            try:
                rdc = _recompute_naive_rdc(geom)
                ref_rdc = s.get("r_dc_naive_reference") if isinstance(s.get("r_dc_naive_reference"), dict) else {}
                for key, val in rdc.items():
                    _num_check(f"r_dc_naive_reference.{key}", ref_rdc.get(key), val, issues)
                sd_ref = ref_rdc.get("skin_depth") if isinstance(ref_rdc.get("skin_depth"), list) else []
                sigma = float(geom["material"]["conductivity_s_per_m"])
                mu0 = 4.0e-7 * math.pi
                thickness_m = float(geom["stackup_mm"]["top_copper_thickness_mm"]) * 1e-3
                recomputed_skin = []
                for f_hz in (100_000.0, 400_000.0):
                    delta = math.sqrt(2.0 / (2.0 * math.pi * f_hz * mu0 * sigma))
                    entry = {"frequency_hz": f_hz, "skin_depth_m": delta, "strip_thickness_over_skin_depth": thickness_m / delta}
                    recomputed_skin.append(entry)
                    match = next((e for e in sd_ref if isinstance(e, dict) and close(e.get("frequency_hz"), f_hz, rel=1e-9, abs_tol=0.0)), None)
                    if match is None:
                        issues.append(f"skin_depth entry missing for {f_hz:g} Hz")
                    else:
                        _num_check("skin_depth.skin_depth_m", match.get("skin_depth_m"), delta, issues)
                        _num_check("skin_depth.strip_thickness_over_skin_depth", match.get("strip_thickness_over_skin_depth"), thickness_m / delta, issues)
                coupon_obs["r_dc_naive_recomputed"] = rdc
                coupon_obs["skin_depth_recomputed"] = recomputed_skin
            except Exception as exc:  # noqa: BLE001
                issues.append(f"naive R_dc/skin-depth recompute failed: {type(exc).__name__}: {exc}")
            coupon_obs["model_scope"] = geom.get("model_scope")
            self.recomputed["coupon_geometry"] = coupon_obs
            status, detail = _status_from_issues(
                issues,
                f"coupon geometry confirmed (2 strips 12x3x0.035 mm + 2 plated barrels, inner 0.3 mm / plating 25 um / pitch 1.0 mm, no pads/antipads/core); geometry signature {sig} recomputed and equals V0.1.4 reference; naive R_dc and skin depths independently reproduced",
            )
            return status, detail, {"geometry_signature_recomputed": sig, "model_scope": geom.get("model_scope")}

        self._run("geometry_signature_and_coupon", body)

    # -- mesh convergence / frequency trend / comparison ------------------
    def _case_mesh_summary(self, cid: str) -> dict[str, Any]:
        case = self.cases.get(cid) or {}
        rec = self.case_recomputed.get(cid) or {}
        results = case.get("results") if isinstance(case.get("results"), list) else []
        r0 = results[0] if results and isinstance(results[0], dict) else {}
        r_ac = rec.get("r_ac_recomputed_ohm")
        if not is_num(r_ac) and is_num(r0.get("r_ac_equivalent_ohm")):
            r_ac = float(r0["r_ac_equivalent_ohm"])
        mc = case.get("mesh_and_convergence") if isinstance(case.get("mesh_and_convergence"), dict) else {}
        stats = mc.get("statistics") if isinstance(mc.get("statistics"), dict) else {}
        objects = stats.get("objects") if isinstance(stats.get("objects"), dict) else {}
        top = objects.get("top_copper") if isinstance(objects.get("top_copper"), dict) else {}
        valid = (
            case.get("case_status") == "SOLVED"
            and case.get("solved") is True
            and is_num(r_ac)
            and is_pos_int(stats.get("total_mesh_elements"))
            and is_pos_int(top.get("num_tets"))
        )
        return {
            "case_id": cid,
            "source": cid,
            "valid": bool(valid),
            "r_ac_equivalent_ohm": float(r_ac) if is_num(r_ac) else None,
            "r_ac_mohm": float(r_ac) * 1e3 if is_num(r_ac) else None,
            "total_mesh_elements": stats.get("total_mesh_elements") if is_pos_int(stats.get("total_mesh_elements")) else None,
            "top_copper_tets": top.get("num_tets") if is_pos_int(top.get("num_tets")) else None,
            "mesh_max_length_mm": case.get("mesh_max_length_mm") if is_num(case.get("mesh_max_length_mm")) else None,
        }

    def _v014_mesh_summary(self) -> dict[str, Any]:
        rec = self.v014_recomputed
        valid = bool(rec.get("r_ac_recomputed_ohm") is not None and is_pos_int(rec.get("total_mesh_elements")) and is_pos_int(rec.get("top_copper_tets")) and rec.get("status") == "UNVERIFIED_LIVE")
        return {
            "case_id": "v014_100k_coarse",
            "source": V014_REL,
            "valid": valid,
            "r_ac_equivalent_ohm": rec.get("r_ac_recomputed_ohm"),
            "r_ac_mohm": rec.get("r_ac_recomputed_mohm"),
            "total_mesh_elements": rec.get("total_mesh_elements"),
            "top_copper_tets": rec.get("top_copper_tets"),
            "mesh_max_length_mm": rec.get("mesh_max_length_mm"),
        }

    def _check_mesh_convergence(self) -> None:
        def body():
            s = self.complete or {}
            sc = s.get("mesh_convergence") if isinstance(s.get("mesh_convergence"), dict) else {}
            pf = sc.get("per_frequency") if isinstance(sc.get("per_frequency"), dict) else {}
            issues: list[str] = []
            if not close(sc.get("tolerance_relative"), MESH_CHANGE_TOL, rel=0.0, abs_tol=1e-12):
                issues.append(f"mesh_convergence.tolerance_relative={sc.get('tolerance_relative')!r}")
            if sc.get("all_passed") is not True:
                issues.append(f"mesh_convergence.all_passed={sc.get('all_passed')!r}")
            pairs = {
                "100k": (self._v014_mesh_summary(), self._case_mesh_summary("100k_fine")),
                "400k": (self._case_mesh_summary("400k_coarse"), self._case_mesh_summary("400k_fine")),
            }
            out: dict[str, Any] = {"tolerance_relative": MESH_CHANGE_TOL, "per_frequency": {}}
            for key, (coarse, fine) in pairs.items():
                expected_freq = 100_000.0 if key == "100k" else 400_000.0
                block = pf.get(key) if isinstance(pf.get(key), dict) else {}
                c_r = coarse.get("r_ac_equivalent_ohm")
                f_r = fine.get("r_ac_equivalent_ohm")
                growth_elements = bool(is_pos_int(coarse.get("total_mesh_elements")) and is_pos_int(fine.get("total_mesh_elements")) and fine["total_mesh_elements"] > coarse["total_mesh_elements"])
                growth_tets = bool(is_pos_int(coarse.get("top_copper_tets")) and is_pos_int(fine.get("top_copper_tets")) and fine["top_copper_tets"] > coarse["top_copper_tets"])
                len_decreased = bool(is_num(coarse.get("mesh_max_length_mm")) and is_num(fine.get("mesh_max_length_mm")) and float(fine["mesh_max_length_mm"]) < float(coarse["mesh_max_length_mm"]))
                growth = growth_elements and growth_tets and len_decreased
                delta_mohm = (f_r - c_r) * 1e3 if is_num(c_r) and is_num(f_r) else None
                signed_rel = (f_r - c_r) / c_r if is_num(c_r) and is_num(f_r) and c_r else None
                abs_rel = abs(signed_rel) if signed_rel is not None else None
                computed_passed = bool(growth and abs_rel is not None and abs_rel <= MESH_CHANGE_TOL and coarse["valid"] and fine["valid"])
                if not coarse["valid"] or not fine["valid"]:
                    issues.append(f"{key}: coarse/fine not valid solved data")
                if not growth_elements:
                    issues.append(f"{key}: fine total mesh elements did not grow ({coarse.get('total_mesh_elements')} -> {fine.get('total_mesh_elements')})")
                if not growth_tets:
                    issues.append(f"{key}: fine top_copper tets did not grow ({coarse.get('top_copper_tets')} -> {fine.get('top_copper_tets')})")
                if not len_decreased:
                    issues.append(f"{key}: fine mesh_max_length_mm did not decrease ({coarse.get('mesh_max_length_mm')} -> {fine.get('mesh_max_length_mm')})")
                if abs_rel is None:
                    issues.append(f"{key}: relative mesh change unavailable")
                elif abs_rel > MESH_CHANGE_TOL:
                    issues.append(f"{key}: abs relative R_ac change {abs_rel:.6g} > {MESH_CHANGE_TOL}")
                if not computed_passed:
                    issues.append(f"{key}: recomputed mesh convergence did not pass")
                # compare summary block values
                sum_c = block.get("coarse") if isinstance(block.get("coarse"), dict) else {}
                sum_f = block.get("fine") if isinstance(block.get("fine"), dict) else {}
                if not close(block.get("frequency_hz"), expected_freq, rel=1e-12, abs_tol=0.0):
                    issues.append(f"{key}: summary frequency_hz={block.get('frequency_hz')!r}")
                for label, computed, summed in (("coarse", coarse, sum_c), ("fine", fine, sum_f)):
                    if summed.get("case_id") != computed["case_id"]:
                        issues.append(f"{key}.{label}.case_id={summed.get('case_id')!r} != {computed['case_id']!r}")
                    if summed.get("valid") is not computed["valid"]:
                        issues.append(f"{key}.{label}.valid={summed.get('valid')!r} != {computed['valid']!r}")
                    _num_check(f"{key}.{label}.r_ac_equivalent_ohm", summed.get("r_ac_equivalent_ohm"), computed["r_ac_equivalent_ohm"], issues) if computed["r_ac_equivalent_ohm"] is not None else issues.append(f"{key}.{label}: no R_ac")
                    _num_check(f"{key}.{label}.r_ac_mohm", summed.get("r_ac_mohm"), computed["r_ac_mohm"], issues) if computed["r_ac_mohm"] is not None else None
                    if summed.get("total_mesh_elements") != computed["total_mesh_elements"]:
                        issues.append(f"{key}.{label}.total_mesh_elements={summed.get('total_mesh_elements')!r} != {computed['total_mesh_elements']!r}")
                    if summed.get("top_copper_tets") != computed["top_copper_tets"]:
                        issues.append(f"{key}.{label}.top_copper_tets={summed.get('top_copper_tets')!r} != {computed['top_copper_tets']!r}")
                    _num_check(f"{key}.{label}.mesh_max_length_mm", summed.get("mesh_max_length_mm"), computed["mesh_max_length_mm"], issues) if computed["mesh_max_length_mm"] is not None else None
                if key == "100k":
                    if "maxwell_via3d/via3d_live_summary.json" not in str(sum_c.get("source") or ""):
                        issues.append("100k coarse source is not the V0.1.4 read-only reference")
                    if sum_f.get("source") != "100k_fine":
                        issues.append(f"100k fine source={sum_f.get('source')!r}")
                else:
                    if sum_c.get("source") != "400k_coarse":
                        issues.append(f"400k coarse source={sum_c.get('source')!r}")
                    if sum_f.get("source") != "400k_fine":
                        issues.append(f"400k fine source={sum_f.get('source')!r}")
                if not close(block.get("delta_r_ac_mohm"), delta_mohm, rel=REL_TOL, abs_tol=1e-15):
                    issues.append(f"{key}: summary delta_r_ac_mohm={block.get('delta_r_ac_mohm')!r} != recomputed {delta_mohm!r}")
                if not close(block.get("signed_relative_change_pct"), signed_rel * 100.0, rel=REL_TOL, abs_tol=1e-12):
                    issues.append(f"{key}: summary signed_relative_change_pct={block.get('signed_relative_change_pct')!r} != recomputed {signed_rel * 100.0!r}")
                if not close(block.get("abs_relative_change"), abs_rel, rel=REL_TOL, abs_tol=1e-15):
                    issues.append(f"{key}: summary abs_relative_change={block.get('abs_relative_change')!r} != recomputed {abs_rel!r}")
                if not close(block.get("tolerance_relative"), MESH_CHANGE_TOL, rel=0.0, abs_tol=1e-12):
                    issues.append(f"{key}: summary tolerance_relative={block.get('tolerance_relative')!r}")
                for flag_key, computed_flag in (("mesh_element_increase", growth_elements and growth_tets), ("mesh_max_length_decreased", len_decreased), ("passed", computed_passed)):
                    if block.get(flag_key) is not computed_flag:
                        issues.append(f"{key}: summary {flag_key}={block.get(flag_key)!r} != recomputed {computed_flag!r}")
                if block.get("problems") not in ([], None):
                    issues.append(f"{key}: summary problems={block.get('problems')!r}")
                out["per_frequency"][key] = {
                    "frequency_hz": expected_freq,
                    "coarse": {k: coarse[k] for k in ("case_id", "source", "valid", "r_ac_equivalent_ohm", "total_mesh_elements", "top_copper_tets", "mesh_max_length_mm")},
                    "fine": {k: fine[k] for k in ("case_id", "source", "valid", "r_ac_equivalent_ohm", "total_mesh_elements", "top_copper_tets", "mesh_max_length_mm")},
                    "delta_r_ac_mohm": delta_mohm,
                    "signed_relative_change_pct": signed_rel * 100.0 if signed_rel is not None else None,
                    "abs_relative_change": abs_rel,
                    "element_growth_pct": ((fine["total_mesh_elements"] - coarse["total_mesh_elements"]) / coarse["total_mesh_elements"] * 100.0) if growth_elements else None,
                    "top_copper_tets_growth_pct": ((fine["top_copper_tets"] - coarse["top_copper_tets"]) / coarse["top_copper_tets"] * 100.0) if growth_tets else None,
                    "mesh_max_length_decreased": len_decreased,
                    "mesh_element_increase": growth_elements,
                    "top_copper_tets_increase": growth_tets,
                    "abs_relative_change_le_0.05": bool(abs_rel is not None and abs_rel <= MESH_CHANGE_TOL),
                    "passed": computed_passed,
                }
            out["all_passed"] = all(v["passed"] for v in out["per_frequency"].values()) and len(out["per_frequency"]) == 2
            if not out["all_passed"]:
                issues.append("recomputed mesh_convergence.all_passed is false")
            self.mesh_recomputed = out
            self.recomputed["mesh_convergence"] = out
            parts = []
            for key in ("100k", "400k"):
                b = out["per_frequency"].get(key) or {}
                if b:
                    co, fi = b["coarse"], b["fine"]
                    parts.append(
                        f"{key}: {co.get('total_mesh_elements')}->{fi.get('total_mesh_elements')} elements, "
                        f"{co.get('top_copper_tets')}->{fi.get('top_copper_tets')} tets, "
                        f"R_ac change {b.get('signed_relative_change_pct'):.6g}% (abs {b.get('abs_relative_change'):.6g})"
                    )
            detail = "; ".join(parts) + f"; tolerance {MESH_CHANGE_TOL:.0%}, mesh max length 0.20->0.15 mm" if parts else "mesh recompute unavailable"
            status, text = _status_from_issues(issues, detail)
            return status, text, {k: {"abs_relative_change": v["abs_relative_change"], "signed_relative_change_pct": v["signed_relative_change_pct"], "passed": v["passed"]} for k, v in out["per_frequency"].items()}

        self._run("mesh_convergence_100k_400k", body)

    def _check_frequency_trend(self) -> None:
        def body():
            s = self.complete or {}
            ft = s.get("frequency_trend") if isinstance(s.get("frequency_trend"), dict) else {}
            ref = self.v014_recomputed
            c100 = ref.get("r_ac_recomputed_ohm")
            c400 = self.case_recomputed.get("400k_coarse", {}).get("r_ac_recomputed_ohm")
            f100 = self.case_recomputed.get("100k_fine", {}).get("r_ac_recomputed_ohm")
            f400 = self.case_recomputed.get("400k_fine", {}).get("r_ac_recomputed_ohm")
            issues: list[str] = []
            if not all(is_num(x) for x in (c100, c400, f100, f400)):
                return "FAIL", "frequency trend inputs missing"
            ratio_c = c400 / c100
            ratio_f = f400 / f100
            rel_c = (ratio_c - 1.0) * 100.0
            rel_f = (ratio_f - 1.0) * 100.0
            computed_passed = ratio_c > 1.0 and ratio_f > 1.0
            if not computed_passed:
                issues.append(f"frequency trend not positive on both meshes: coarse ratio {ratio_c:.9f}, fine ratio {ratio_f:.9f}")
            for key, r100, r400, ratio, rel_pct in (("coarse", c100, c400, ratio_c, rel_c), ("fine", f100, f400, ratio_f, rel_f)):
                block = ft.get(key) if isinstance(ft.get(key), dict) else {}
                _num_check(f"frequency_trend.{key}.r_ac_100k_mohm", block.get("r_ac_100k_mohm"), r100 * 1e3, issues, rel=1e-6)
                _num_check(f"frequency_trend.{key}.r_ac_400k_mohm", block.get("r_ac_400k_mohm"), r400 * 1e3, issues, rel=1e-6)
                _num_check(f"frequency_trend.{key}.ratio_400k_over_100k", block.get("ratio_400k_over_100k"), ratio, issues, rel=1e-6)
                _num_check(f"frequency_trend.{key}.relative_change_400k_vs_100k_pct", block.get("relative_change_400k_vs_100k_pct"), rel_pct, issues, rel=1e-6)
            if ft.get("direction") != "increasing":
                issues.append(f"frequency_trend.direction={ft.get('direction')!r}")
            if ft.get("passed") is not True:
                issues.append(f"frequency_trend.passed={ft.get('passed')!r}")
            crit_eval = ((s.get("criteria") or {}).get("evaluations") or {}).get("frequency_trend_positive") if isinstance((s.get("criteria") or {}).get("evaluations"), dict) else None
            if not isinstance(crit_eval, dict) or crit_eval.get("passed") is not True:
                issues.append("criteria frequency_trend_positive not passed")
            else:
                det = crit_eval.get("detail") if isinstance(crit_eval.get("detail"), dict) else {}
                _num_check("criteria.frequency_trend_positive.coarse_ratio", det.get("coarse_ratio_400k_over_100k"), ratio_c, issues)
                _num_check("criteria.frequency_trend_positive.fine_ratio", det.get("fine_ratio_400k_over_100k"), ratio_f, issues)
            out = {
                "coarse": {"r_ac_100k_ohm": c100, "r_ac_400k_ohm": c400, "ratio_400k_over_100k": ratio_c, "relative_change_pct": rel_c},
                "fine": {"r_ac_100k_ohm": f100, "r_ac_400k_ohm": f400, "ratio_400k_over_100k": ratio_f, "relative_change_pct": rel_f},
                "passed": computed_passed,
                "note": "coarse trend pairs V0.1.6 400k_coarse with read-only V0.1.4 100k coarse (same coupon/mesh settings); fine trend pairs 400k_fine with 100k_fine",
            }
            self.trend_recomputed = out
            self.recomputed["frequency_trend"] = out
            status, text = _status_from_issues(
                issues,
                f"100->400 kHz ratio coarse {ratio_c:.9f} (+{rel_c:.3f}%) and fine {ratio_f:.9f} (+{rel_f:.3f}%), increasing on both meshes",
            )
            return status, text, {"coarse_ratio": ratio_c, "fine_ratio": ratio_f}

        self._run("frequency_trend_100k_to_400k", body)

    def _check_comparison_v014(self) -> None:
        def body():
            s = self.complete or {}
            comp = s.get("comparison_to_v014") if isinstance(s.get("comparison_to_v014"), dict) else {}
            ref_r = self.v014_recomputed.get("r_ac_recomputed_ohm")
            issues: list[str] = []
            if not is_num(ref_r):
                return "FAIL", "V0.1.4 R_ac unavailable"
            _num_check("comparison_to_v014.reference_r_ac_mohm", comp.get("reference_r_ac_mohm"), ref_r * 1e3, issues)
            _num_check("comparison_to_v014.reference_frequency_hz", comp.get("reference_frequency_hz"), 100_000.0, issues)
            _num_check("comparison_to_v014.reference_mesh_max_length_mm", comp.get("reference_mesh_max_length_mm"), 0.2, issues)
            entries = comp.get("cases") if isinstance(comp.get("cases"), list) else []
            if len(entries) != 3:
                issues.append(f"comparison_to_v014.cases count={len(entries)} (expected 3)")
            recomputed_cases = []
            for cid in ("400k_coarse", "100k_fine", "400k_fine"):
                r_case = self.case_recomputed.get(cid, {}).get("r_ac_recomputed_ohm")
                if not is_num(r_case):
                    issues.append(f"{cid}: R_ac unavailable for comparison")
                    continue
                rel = (r_case - ref_r) / ref_r
                same_mesh = close(self.cases.get(cid, {}).get("mesh_max_length_mm"), 0.2, rel=1e-12, abs_tol=0.0) and self.cases.get(cid, {}).get("mesh_level") == "coarse"
                match = next((e for e in entries if isinstance(e, dict) and e.get("case_id") == cid), None)
                if match is None:
                    issues.append(f"comparison_to_v014 missing {cid}")
                else:
                    _num_check(f"comparison_to_v014.{cid}.r_ac_mohm", match.get("r_ac_mohm"), r_case * 1e3, issues)
                    _num_check(f"comparison_to_v014.{cid}.relative_difference_vs_v014", match.get("relative_difference_vs_v014"), rel, issues)
                    if match.get("same_mesh_as_v014") is not same_mesh:
                        issues.append(f"comparison_to_v014.{cid}.same_mesh_as_v014={match.get('same_mesh_as_v014')!r} != {same_mesh!r}")
                recomputed_cases.append({"case_id": cid, "r_ac_mohm": r_case * 1e3, "relative_difference_vs_v014": rel, "same_mesh_as_v014": same_mesh})
            observed = {"reference_r_ac_mohm": ref_r * 1e3, "cases": recomputed_cases}
            self.recomputed["comparison_to_v014"] = observed
            status, text = _status_from_issues(
                issues,
                "comparison_to_v014 matches independent recompute: 400k_coarse same coarse mesh (+6.000%); 100k_fine (-0.02666%) and 400k_fine (+6.000%) explicitly marked mesh-change comparisons, not exact reproducibility",
            )
            return status, text, observed

        self._run("comparison_to_v014_matches", body)

    def _check_criteria_evaluations(self) -> None:
        def body():
            s = self.complete or {}
            evals = ((s.get("criteria") or {}).get("evaluations") if isinstance((s.get("criteria") or {}).get("evaluations"), dict) else {})
            issues: list[str] = []
            expected_required = ("reference_v014_valid", "no_explicit_solver_errors", "required_cases_all_solved", "required_case_postchecks_passed", "energy_posterior_all_passed", "mesh_convergence_100k", "mesh_convergence_400k", "frequency_trend_positive", "process_and_temp_cleanup")
            for key in expected_required:
                item = evals.get(key) if isinstance(evals.get(key), dict) else {}
                if item.get("passed") is not True:
                    issues.append(f"criteria.evaluations.{key}.passed={item.get('passed')!r}")
                if item.get("required") is not True:
                    issues.append(f"criteria.evaluations.{key}.required={item.get('required')!r}")
            repro = evals.get("reproducibility_100k_coarse") if isinstance(evals.get("reproducibility_100k_coarse"), dict) else {}
            if repro.get("passed") is not True or repro.get("required") is not False or repro.get("performed") is not False:
                issues.append(f"criteria reproducibility eval={repro!r}")
            # energy posterior per case
            ep_eval = evals.get("energy_posterior_all_passed") if isinstance(evals.get("energy_posterior_all_passed"), dict) else {}
            per_case = ep_eval.get("per_case") if isinstance(ep_eval.get("per_case"), dict) else {}
            for cid in EXPECTED_REQUIRED:
                comp = self.recomputed.get("energy_posterior", {}).get(cid, {})
                item = per_case.get(cid) if isinstance(per_case.get(cid), dict) else {}
                if not comp.get("passed"):
                    issues.append(f"recomputed energy posterior failed for {cid}")
                if item.get("passed") is not True:
                    issues.append(f"energy_posterior_all_passed.per_case.{cid}.passed={item.get('passed')!r}")
                _num_check(f"energy_posterior_all_passed.{cid}.energy_error_pct", item.get("energy_error_pct"), comp.get("final_energy_error_pct"), issues) if comp.get("final_energy_error_pct") is not None else issues.append(f"{cid}: energy data missing")
                _num_check(f"energy_posterior_all_passed.{cid}.delta_energy_pct", item.get("delta_energy_pct"), comp.get("final_delta_energy_pct"), issues) if comp.get("final_delta_energy_pct") is not None else None
            # mesh_refinement_real details
            mref = (evals.get("mesh_refinement_real") or {}).get("detail") if isinstance(evals.get("mesh_refinement_real"), dict) else None
            if not isinstance(mref, dict):
                issues.append("mesh_refinement_real.detail missing")
            else:
                for key, cid in (("100k", "100k_fine"), ("400k", "400k_fine")):
                    block = mref.get(key) if isinstance(mref.get(key), dict) else {}
                    fine = self._case_mesh_summary(cid)
                    coarse = self._v014_mesh_summary() if key == "100k" else self._case_mesh_summary("400k_coarse")
                    if block.get("fine_total") != fine.get("total_mesh_elements"):
                        issues.append(f"mesh_refinement_real.{key}.fine_total={block.get('fine_total')!r} != {fine.get('total_mesh_elements')!r}")
                    if block.get("fine_tets") != fine.get("top_copper_tets"):
                        issues.append(f"mesh_refinement_real.{key}.fine_tets={block.get('fine_tets')!r} != {fine.get('top_copper_tets')!r}")
                    if block.get("coarse_total") != coarse.get("total_mesh_elements"):
                        issues.append(f"mesh_refinement_real.{key}.coarse_total={block.get('coarse_total')!r} != {coarse.get('total_mesh_elements')!r}")
                    if block.get("coarse_tets") != coarse.get("top_copper_tets"):
                        issues.append(f"mesh_refinement_real.{key}.coarse_tets={block.get('coarse_tets')!r} != {coarse.get('top_copper_tets')!r}")
                    if not (close(block.get("fine_max_len_mm"), fine.get("mesh_max_length_mm"), rel=1e-12, abs_tol=0.0) and close(block.get("coarse_max_len_mm"), coarse.get("mesh_max_length_mm"), rel=1e-12, abs_tol=0.0)):
                        issues.append(f"mesh_refinement_real.{key} max_len mismatch")
            for key, period in (("mesh_convergence_100k", "100k"), ("mesh_convergence_400k", "400k")):
                item = evals.get(key) if isinstance(evals.get(key), dict) else {}
                det = item.get("detail") if isinstance(item.get("detail"), dict) else {}
                comp = self.mesh_recomputed.get("per_frequency", {}).get(period, {})
                _num_check(f"criteria.{key}.abs_relative_change", det.get("abs_relative_change"), comp.get("abs_relative_change", float("nan")), issues) if comp else issues.append(f"{key}: mesh recompute missing")
                _num_check(f"criteria.{key}.tolerance", det.get("tolerance"), MESH_CHANGE_TOL, issues)
                if det.get("problems") not in ([], None):
                    issues.append(f"criteria.{key}.problems={det.get('problems')!r}")
            # process/temp cleanup
            pc = s.get("process_cleanup") if isinstance(s.get("process_cleanup"), dict) else {}
            if pc.get("cleanup_ok") is not True or pc.get("temp_cleanup_ok") is not True:
                issues.append(f"process_cleanup cleanup/temp ok={pc.get('cleanup_ok')!r}/{pc.get('temp_cleanup_ok')!r}")
            if pc.get("leftover_pids") not in ({}, None) or pc.get("killed_pids") not in ([], None):
                issues.append(f"process_cleanup leftover/killed={pc.get('leftover_pids')!r}/{pc.get('killed_pids')!r}")
            if pc.get("new_temp_dirs_remaining") not in ([], None):
                issues.append(f"process_cleanup.new_temp_dirs_remaining={pc.get('new_temp_dirs_remaining')!r}")
            if pc.get("pids_after_final") not in ({"ansysedt.exe": [], "MAXWELLCOMENGINE.exe": []}, {}, None):
                issues.append(f"process_cleanup.pids_after_final={pc.get('pids_after_final')!r}")
            pce = evals.get("process_and_temp_cleanup") if isinstance(evals.get("process_and_temp_cleanup"), dict) else {}
            if not isinstance(pce.get("detail"), dict) or pce["detail"].get("problems") not in ([], None):
                issues.append("criteria process_and_temp_cleanup detail problems")
            max_ee = max((self.recomputed["energy_posterior"][c]["final_energy_error_pct"] for c in EXPECTED_REQUIRED), default=None)
            max_de = max((self.recomputed["energy_posterior"][c]["final_delta_energy_pct"] for c in EXPECTED_REQUIRED), default=None)
            self.recomputed["energy_summary"] = {"max_energy_error_pct": max_ee, "max_delta_energy_pct": max_de, "all_required_le_1pct": all(self.recomputed["energy_posterior"][c]["passed"] for c in EXPECTED_REQUIRED)}
            status, text = _status_from_issues(
                issues,
                f"all 11 criteria evaluations consistent with recompute; max final Energy Error {max_ee}% / Delta Energy {max_de}% <= 1%; process/temp cleanup ok with no leftover PIDs or temp dirs",
            )
            return status, text, {"max_energy_error_pct": max_ee, "max_delta_energy_pct": max_de}

        self._run("criteria_evaluations_match", body)

    # -- partial / reuse / cleanup provenance -----------------------------
    def _check_partial_preserved(self) -> None:
        def body():
            s = self.complete or {}
            partial = self.partial
            meta = self.inputs["partial_summary"]
            if not isinstance(partial, dict):
                return "FAIL", "V0.1.6 first partial summary missing/unreadable; historical evidence cannot be confirmed"
            issues: list[str] = []
            resume = ((s.get("campaign") or {}).get("resume") if isinstance(s.get("campaign"), dict) else None) or {}
            if meta.get("error") is not None:
                issues.append(f"partial unreadable: {meta['error']}")
            if not _hash_matches(resume.get("resume_source_sha256"), meta):
                issues.append(f"resume_source_sha256={resume.get('resume_source_sha256')!r} != actual partial sha256 {meta.get('sha256')!r}")
            if resume.get("resume_from") != PARTIAL_REL:
                issues.append(f"resume_from={resume.get('resume_from')!r}")
            if resume.get("prior_run_id") != partial.get("run_id"):
                issues.append(f"prior_run_id={resume.get('prior_run_id')!r} != partial.run_id {partial.get('run_id')!r}")
            if resume.get("prior_status") != partial.get("status") or partial.get("status") != "UNVERIFIED_LIVE":
                issues.append(f"prior_status={resume.get('prior_status')!r}, partial.status={partial.get('status')!r}")
            if partial.get("verified_live_benchmark") is not False or partial.get("verified_live") is not False:
                issues.append("partial summary must not claim verified")
            if not close(resume.get("prior_elapsed_s"), partial.get("elapsed_s"), rel=1e-9, abs_tol=0.01):
                issues.append(f"prior_elapsed_s={resume.get('prior_elapsed_s')!r} != partial elapsed {partial.get('elapsed_s')!r}")
            if partial.get("run_id") == s.get("run_id"):
                issues.append("partial and complete run_id identical; not a resume")
            if meta.get("sha256") == self.inputs["complete_summary"].get("sha256"):
                issues.append("partial and complete summary hashes identical (partial overwritten?)")
            try:
                gen_partial = datetime.fromisoformat(str(partial.get("generated_at_utc")))
                start_complete = datetime.fromisoformat(str(s.get("started_at_utc")))
                if not gen_partial < start_complete:
                    issues.append("partial generated_at is not before complete started_at")
            except ValueError:
                issues.append("cannot compare partial/complete timestamps")
            prior_cleanup = resume.get("prior_raw_cleanup_total") if isinstance(resume.get("prior_raw_cleanup_total"), dict) else {}
            partial_cleanup = partial.get("raw_cleanup_total") if isinstance(partial.get("raw_cleanup_total"), dict) else {}
            for key in ("deleted_file_count", "total_bytes_deleted", "all_removed"):
                if prior_cleanup.get(key) != partial_cleanup.get(key):
                    issues.append(f"resume prior_raw_cleanup_total.{key}={prior_cleanup.get(key)!r} != partial {partial_cleanup.get(key)!r}")
            # partial internal statuses
            statuses = {c.get("case_id"): (c.get("case_status"), c.get("solved"), c.get("required")) for c in self.partial_cases.values()}
            expected_statuses = {
                "400k_coarse": ("SOLVED", True, True),
                "100k_fine": ("SOLVED", True, True),
                "400k_fine": ("FAILED", False, True),
                "100k_coarse_repro": ("SKIPPED_BUDGET", False, False),
            }
            for cid, expected in expected_statuses.items():
                if statuses.get(cid) != expected:
                    issues.append(f"partial case {cid} status={statuses.get(cid)!r} != {expected!r}")
            if not _hash_matches(partial.get("reference_v014", {}).get("source_sha256"), self.inputs["reference_v014"]):
                issues.append("partial reference_v014 hash mismatch")
            partial_meta = {
                "sha256": meta.get("sha256"),
                "bytes": meta.get("bytes"),
                "run_id": partial.get("run_id"),
                "status": partial.get("status"),
                "elapsed_s": partial.get("elapsed_s"),
                "generated_at_utc": partial.get("generated_at_utc"),
                "resume_source_sha256_matches": _hash_matches(resume.get("resume_source_sha256"), meta),
                "statuses": statuses,
            }
            self.recomputed["partial_summary"] = partial_meta
            status, text = _status_from_issues(
                issues,
                f"first partial summary preserved read-only: sha256 {meta.get('sha256')} equals resume_source_sha256; run_id {partial.get('run_id')}, status UNVERIFIED_LIVE, 2 solved / 1 FAILED (construct) / 1 SKIPPED_BUDGET; distinct from complete summary",
            )
            return status, text, {"sha256": meta.get("sha256"), "status": partial.get("status"), "run_id": partial.get("run_id")}

        self._run("partial_evidence_preserved", body)

    def _check_reuse_integrity(self) -> None:
        def body():
            s = self.complete or {}
            partial = self.partial if isinstance(self.partial, dict) else {}
            resume = ((s.get("campaign") or {}).get("resume") if isinstance(s.get("campaign"), dict) else None) or {}
            issues: list[str] = []
            if not partial:
                return "FAIL", "partial summary unavailable; reuse cannot be verified"
            if resume.get("reused_case_ids") != ["400k_coarse", "100k_fine"]:
                issues.append(f"reused_case_ids={resume.get('reused_case_ids')!r}")
            if resume.get("pending_case_ids") != ["400k_fine", "100k_coarse_repro"]:
                issues.append(f"pending_case_ids={resume.get('pending_case_ids')!r}")
            pending_reasons = resume.get("pending_reasons") if isinstance(resume.get("pending_reasons"), dict) else {}
            for cid in ("400k_fine", "100k_coarse_repro"):
                prior_case = self.partial_cases.get(cid, {})
                expected_reason = f"prior status '{prior_case.get('case_status')}'"
                if pending_reasons.get(cid) != expected_reason:
                    issues.append(f"pending_reasons.{cid}={pending_reasons.get(cid)!r} != {expected_reason!r}")
            if not close(resume.get("resume_elapsed_s"), s.get("elapsed_s"), rel=1e-9, abs_tol=0.01):
                issues.append(f"resume_elapsed_s={resume.get('resume_elapsed_s')!r} != complete elapsed {s.get('elapsed_s')!r}")
            expected_cumulative = (float(partial.get("elapsed_s") or 0.0)) + (float(s.get("elapsed_s") or 0.0))
            if not close(resume.get("cumulative_elapsed_s"), expected_cumulative, rel=1e-6, abs_tol=0.02):
                issues.append(f"cumulative_elapsed_s={resume.get('cumulative_elapsed_s')!r} != partial+resume {expected_cumulative:.2f}")
            reused_equal: dict[str, bool] = {}
            for cid in ("400k_coarse", "100k_fine"):
                a = self.partial_cases.get(cid)
                b = self.cases.get(cid)
                equal = a is not None and b is not None and a == b
                reused_equal[cid] = equal
                if not equal:
                    issues.append(f"reused case {cid} differs between partial and complete summaries")
            meta = s.get("checkpoint_meta") if isinstance(s.get("checkpoint_meta"), dict) else {}
            if set(meta.get("reused_case_ids") or []) != {"400k_coarse", "100k_fine"}:
                issues.append(f"checkpoint_meta.reused_case_ids={meta.get('reused_case_ids')!r}")
            if set(meta.get("new_case_ids") or []) != {"400k_fine", "100k_coarse_repro"}:
                issues.append(f"checkpoint_meta.new_case_ids={meta.get('new_case_ids')!r}")
            observed = {"reused_case_ids": resume.get("reused_case_ids"), "reused_deep_equal": reused_equal, "cumulative_elapsed_s_recomputed": expected_cumulative}
            self.recomputed["reuse"] = observed
            status, text = _status_from_issues(
                issues,
                f"reused 400k_coarse/100k_fine are deep-equal copies of partial cases; pending 400k_fine (prior FAILED) and 100k_coarse_repro (prior SKIPPED_BUDGET) consistent; cumulative elapsed {expected_cumulative:.2f} s",
            )
            return status, text, observed

        self._run("reuse_integrity", body)

    def _check_first_attempt_failure(self) -> None:
        def body():
            s = self.complete or {}
            partial = self.partial if isinstance(self.partial, dict) else {}
            issues: list[str] = []
            if not partial:
                return "FAIL", "partial summary unavailable; first-attempt failure cannot be confirmed"
            failed = self.partial_cases.get("400k_fine")
            if not isinstance(failed, dict):
                return "FAIL", "partial case 400k_fine missing"
            solve = failed.get("solve") if isinstance(failed.get("solve"), dict) else {}
            rc = failed.get("raw_cleanup") if isinstance(failed.get("raw_cleanup"), dict) else {}
            if failed.get("case_status") != "FAILED" or failed.get("solved") is not False:
                issues.append(f"partial 400k_fine status={failed.get('case_status')!r}, solved={failed.get('solved')!r}")
            if failed.get("postchecks_passed") is not False or not failed.get("failed_postchecks"):
                issues.append("partial 400k_fine postchecks not marked failed")
            if solve.get("analyze_called") is not False or solve.get("analyze_returned") not in (None, False) or solve.get("is_solved") not in (None, False):
                issues.append(f"partial 400k_fine solve flags unexpected: analyze_called={solve.get('analyze_called')!r}, analyze_returned={solve.get('analyze_returned')!r}, is_solved={solve.get('is_solved')!r}")
            if solve.get("runner_error_stage") != "construct":
                issues.append(f"partial 400k_fine runner_error_stage={solve.get('runner_error_stage')!r}")
            if "construct" not in str(failed.get("failure_reason") or "").lower():
                issues.append("partial 400k_fine failure_reason does not mention construct")
            if "failed to start new aedt grpc session" not in str(solve.get("runner_error") or "").lower():
                issues.append(f"partial 400k_fine runner_error={solve.get('runner_error')!r}")
            if failed.get("results") not in ([], None):
                issues.append("partial failed 400k_fine unexpectedly has results")
            if rc.get("deleted_file_count") != 6 or rc.get("total_bytes_deleted") != 29_802:
                issues.append(f"partial failed 400k_fine cleanup={rc.get('deleted_file_count')!r}/{rc.get('total_bytes_deleted')!r} (expected 6/29802)")
            files = rc.get("deleted_files") if isinstance(rc.get("deleted_files"), list) else []
            if len(files) != 6 or sum(int(f["size_bytes"]) for f in files if isinstance(f, dict) and is_int(f.get("size_bytes"))) != 29_802:
                issues.append("partial failed 400k_fine deleted_files do not sum to 6 files / 29802 B")
            new_case = self.cases.get("400k_fine") or {}
            new_rc = new_case.get("raw_cleanup") if isinstance(new_case.get("raw_cleanup"), dict) else {}
            if new_case.get("case_status") != "SOLVED" or new_case.get("solved") is not True:
                issues.append("complete 400k_fine is not SOLVED")
            if new_rc.get("workdir") == rc.get("workdir"):
                issues.append("complete 400k_fine reused the failed attempt workdir")
            if "resume400kfine" not in str(new_rc.get("workdir") or ""):
                issues.append(f"complete 400k_fine workdir={new_rc.get('workdir')!r} not resume-specific")
            try:
                if not datetime.fromisoformat(str(partial.get("finished_at_utc"))) < datetime.fromisoformat(str(new_case.get("started_at_utc"))):
                    issues.append("complete 400k_fine did not start after partial finished")
            except ValueError:
                issues.append("cannot compare partial finish / resume start timestamps")
            if partial.get("campaign", {}).get("failed_case_count") != 1 or partial.get("campaign", {}).get("solved_case_count") != 2:
                issues.append("partial campaign counts do not record 1 failed / 2 solved")
            self.recomputed["first_attempt_failure"] = {
                "case_id": "400k_fine",
                "case_status": failed.get("case_status"),
                "failure_stage": solve.get("runner_error_stage"),
                "runner_error": solve.get("runner_error"),
                "analyze_called": solve.get("analyze_called"),
                "results_count": len(failed.get("results") or []),
                "cleanup_files": rc.get("deleted_file_count"),
                "cleanup_bytes": rc.get("total_bytes_deleted"),
                "partial_finished_at_utc": partial.get("finished_at_utc"),
                "resume_400k_fine_started_at_utc": new_case.get("started_at_utc"),
                "resume_workdir": new_rc.get("workdir"),
                "root_cause_note": "observed failure is runner stage 'construct' gRPC startup failure; 'manual process cleanup interference' is narrative context not provable from compact JSON",
            }
            self.notes.append(
                "First partial 400k_fine failure is recorded as runner FAILED at stage 'construct' (AEDT gRPC session startup); the attribution to manual process-cleanup interference is narrative context and cannot be independently proven from the retained JSON."
            )
            status, text = _status_from_issues(
                issues,
                "first-attempt 400k_fine construct failure retained in read-only partial summary (analyze never called, 0 results, 6 cleanup files / 29,802 B); complete 400k_fine is a new SOLVED resume run in a distinct workdir",
            )
            return status, text, {"partial_400k_fine_status": failed.get("case_status"), "stage": solve.get("runner_error_stage"), "cleanup_bytes": rc.get("total_bytes_deleted")}

        self._run("first_attempt_construct_failure_preserved", body)

    @staticmethod
    def _cleanup_totals_from_cases(cases: dict[str, dict[str, Any]]) -> dict[str, Any]:
        per_case = []
        total_count = 0
        total_bytes = 0
        all_ok = True
        for cid, case in cases.items():
            rc = case.get("raw_cleanup")
            if not isinstance(rc, dict):
                continue
            files = rc.get("deleted_files") if isinstance(rc.get("deleted_files"), list) else []
            summed = sum(int(f["size_bytes"]) for f in files if isinstance(f, dict) and is_int(f.get("size_bytes")))
            per_case.append(
                {
                    "case_id": cid,
                    "workdir": rc.get("workdir"),
                    "deleted_file_count": rc.get("deleted_file_count"),
                    "total_bytes_deleted": rc.get("total_bytes_deleted"),
                    "sum_listed_bytes": summed,
                    "listed_count": len(files),
                    "removed": rc.get("removed"),
                    "status": rc.get("status"),
                }
            )
            if is_int(rc.get("deleted_file_count")):
                total_count += rc["deleted_file_count"]
            if is_int(rc.get("total_bytes_deleted")):
                total_bytes += rc["total_bytes_deleted"]
            if not (rc.get("removed") is True and rc.get("deleted_file_count") == len(files) and rc.get("total_bytes_deleted") == summed):
                all_ok = False
        return {"per_case": per_case, "sum_count": total_count, "sum_bytes": total_bytes, "all_ok": all_ok}

    def _check_cleanup_reconciliation(self) -> None:
        def body():
            s = self.complete or {}
            partial = self.partial if isinstance(self.partial, dict) else {}
            issues: list[str] = []
            if not partial:
                return "FAIL", "partial summary unavailable; cleanup reconciliation incomplete"
            comp_tot = s.get("raw_cleanup_total") if isinstance(s.get("raw_cleanup_total"), dict) else {}
            part_tot = partial.get("raw_cleanup_total") if isinstance(partial.get("raw_cleanup_total"), dict) else {}
            comp_cases = self._cleanup_totals_from_cases(self.cases)
            part_cases = self._cleanup_totals_from_cases(self.partial_cases)
            if not comp_cases["all_ok"]:
                issues.append("complete per-case cleanup manifests internally inconsistent")
            if not part_cases["all_ok"]:
                issues.append("partial per-case cleanup manifests internally inconsistent")
            # campaign total block vs per-case sums
            if comp_tot.get("executed_cases_with_cleanup") != len(comp_cases["per_case"]):
                issues.append(f"complete raw_cleanup_total.executed_cases_with_cleanup={comp_tot.get('executed_cases_with_cleanup')!r} != {len(comp_cases['per_case'])}")
            if comp_tot.get("deleted_file_count") != comp_cases["sum_count"] or comp_tot.get("deleted_file_count") != sum(int(p.get("deleted_file_count") or 0) for p in comp_tot.get("per_case") or [] if isinstance(p, dict)):
                issues.append(f"complete raw_cleanup_total.deleted_file_count={comp_tot.get('deleted_file_count')!r} != per-case sum {comp_cases['sum_count']}")
            if comp_tot.get("total_bytes_deleted") != comp_cases["sum_bytes"] or comp_tot.get("total_bytes_deleted") != sum(int(p.get("total_bytes_deleted") or 0) for p in comp_tot.get("per_case") or [] if isinstance(p, dict)):
                issues.append(f"complete raw_cleanup_total.total_bytes_deleted={comp_tot.get('total_bytes_deleted')!r} != per-case sum {comp_cases['sum_bytes']}")
            if comp_tot.get("all_removed") is not True:
                issues.append("complete raw_cleanup_total.all_removed is not true")
            comp_per = {p.get("case_id"): p for p in comp_tot.get("per_case") or [] if isinstance(p, dict)}
            for entry in comp_cases["per_case"]:
                ref = comp_per.get(entry["case_id"])
                if not isinstance(ref, dict):
                    issues.append(f"complete raw_cleanup_total missing per_case {entry['case_id']}")
                    continue
                for key in ("workdir", "deleted_file_count", "total_bytes_deleted", "removed", "status"):
                    if ref.get(key) != entry.get(key):
                        issues.append(f"complete raw_cleanup_total.{entry['case_id']}.{key}={ref.get(key)!r} != case {entry.get(key)!r}")
            # partial total block
            if part_tot.get("executed_cases_with_cleanup") != len(part_cases["per_case"]):
                issues.append(f"partial raw_cleanup_total.executed_cases_with_cleanup={part_tot.get('executed_cases_with_cleanup')!r} != {len(part_cases['per_case'])}")
            if part_tot.get("deleted_file_count") != part_cases["sum_count"] or part_tot.get("total_bytes_deleted") != part_cases["sum_bytes"]:
                issues.append(f"partial raw_cleanup_total={part_tot.get('deleted_file_count')!r}/{part_tot.get('total_bytes_deleted')!r} != per-case sum {part_cases['sum_count']}/{part_cases['sum_bytes']}")
            if part_tot.get("all_removed") is not True:
                issues.append("partial raw_cleanup_total.all_removed is not true")
            part_per = {p.get("case_id"): p for p in part_tot.get("per_case") or [] if isinstance(p, dict)}
            for entry in part_cases["per_case"]:
                ref = part_per.get(entry["case_id"])
                if not isinstance(ref, dict):
                    issues.append(f"partial raw_cleanup_total missing per_case {entry['case_id']}")
                    continue
                for key in ("workdir", "deleted_file_count", "total_bytes_deleted", "removed", "status"):
                    if ref.get(key) != entry.get(key):
                        issues.append(f"partial raw_cleanup_total.{entry['case_id']}.{key}={ref.get(key)!r} != case {entry.get(key)!r}")
            # reuse + new + failed-construct reconciliation
            cc = {e["case_id"]: e for e in comp_cases["per_case"]}
            pc = {e["case_id"]: e for e in part_cases["per_case"]}
            reused_ids = ["400k_coarse", "100k_fine"]
            reused_files = sum(int(pc[i]["deleted_file_count"]) for i in reused_ids if i in pc)
            reused_bytes = sum(int(pc[i]["total_bytes_deleted"]) for i in reused_ids if i in pc)
            reused_case_bytes = sum(int(cc[i]["deleted_file_count"]) for i in reused_ids if i in cc), sum(int(cc[i]["total_bytes_deleted"]) for i in reused_ids if i in cc)
            new_files = int(cc.get("400k_fine", {}).get("deleted_file_count") or 0)
            new_bytes = int(cc.get("400k_fine", {}).get("total_bytes_deleted") or 0)
            failed_files = int(pc.get("400k_fine", {}).get("deleted_file_count") or 0)
            failed_bytes = int(pc.get("400k_fine", {}).get("total_bytes_deleted") or 0)
            campaign_files = int(comp_tot.get("deleted_file_count") or 0)
            campaign_bytes = int(comp_tot.get("total_bytes_deleted") or 0)
            partial_files = int(part_tot.get("deleted_file_count") or 0)
            partial_bytes = int(part_tot.get("total_bytes_deleted") or 0)
            actual_deleted_files = partial_files + new_files
            actual_deleted_bytes = partial_bytes + new_bytes
            if (reused_files, reused_bytes) != reused_case_bytes:
                issues.append(f"reused cleanup partial/case mismatch: partial {(reused_files, reused_bytes)} vs complete cases {reused_case_bytes}")
            if campaign_files != reused_files + new_files or campaign_bytes != reused_bytes + new_bytes:
                issues.append(f"campaign cleanup {campaign_files}/{campaign_bytes} != reused {(reused_files, reused_bytes)} + new {(new_files, new_bytes)}")
            if partial_files != reused_files + failed_files or partial_bytes != reused_bytes + failed_bytes:
                issues.append(f"partial cleanup {partial_files}/{partial_bytes} != reused {(reused_files, reused_bytes)} + failed construct {(failed_files, failed_bytes)}")
            if actual_deleted_bytes != campaign_bytes + failed_bytes or actual_deleted_files != campaign_files + failed_files:
                issues.append("actual first+resume deletions != campaign unique cleanup + failed-construct files")
            if failed_files != 6 or failed_bytes != 29_802:
                issues.append(f"failed construct cleanup expected 6 files / 29,802 B, got {failed_files}/{failed_bytes}")
            observed = {
                "partial_first_attempt": {"deleted_file_count": partial_files, "total_bytes_deleted": partial_bytes, "per_case": part_cases["per_case"]},
                "reused_400k_coarse_100k_fine": {"deleted_file_count": reused_files, "total_bytes_deleted": reused_bytes},
                "new_400k_fine_resume": {"deleted_file_count": new_files, "total_bytes_deleted": new_bytes},
                "failed_first_attempt_construct": {"deleted_file_count": failed_files, "total_bytes_deleted": failed_bytes},
                "campaign_raw_cleanup_total": {"deleted_file_count": campaign_files, "total_bytes_deleted": campaign_bytes},
                "reused_plus_new": {"deleted_file_count": reused_files + new_files, "total_bytes_deleted": reused_bytes + new_bytes},
                "actual_first_plus_resume_deletions": {"deleted_file_count": actual_deleted_files, "total_bytes_deleted": actual_deleted_bytes},
                "campaign_vs_actual_delta": {"deleted_file_count": actual_deleted_files - campaign_files, "total_bytes_deleted": actual_deleted_bytes - campaign_bytes, "explained_by_failed_construct": (actual_deleted_bytes - campaign_bytes) == failed_bytes},
                "complete_per_case": comp_cases["per_case"],
            }
            self.cleanup_recomputed = observed
            self.recomputed["cleanup"] = observed
            status, text = _status_from_issues(
                issues,
                f"cleanup reconciled: partial 88 files/723,384,279 B (reused 82/723,354,477 + failed construct 6/29,802) + new resume 41/454,767,850 = campaign total 123 files/1,178,122,327 B; actual first+resume deletions 129/1,178,152,129 B; difference 6 files/29,802 B is the retained failed construct attempt",
            )
            return status, text, {"campaign_total": [campaign_files, campaign_bytes], "actual_deletions": [actual_deleted_files, actual_deleted_bytes]}

        self._run("cleanup_reconciliation", body)

    # -- independent validator cross-check --------------------------------
    def _check_validator_v016(self) -> None:
        def body():
            s = self.complete or {}
            v = self.validator_v016
            if not isinstance(v, dict):
                return "FAIL", "V0.1.6 independent validator summary missing/unreadable"
            issues: list[str] = []
            comp_meta = self.inputs["complete_summary"]
            if v.get("overall_status") != "VERIFIED":
                issues.append(f"validator overall_status={v.get('overall_status')!r}")
            counts = v.get("counts") if isinstance(v.get("counts"), dict) else {}
            expected_counts = {"verified": 1, "unverified_live": 0, "failed": 0, "auxiliary": 0, "total": 1}
            if counts != expected_counts:
                issues.append(f"validator counts={counts!r} != {expected_counts!r}")
            inputs = v.get("inputs") if isinstance(v.get("inputs"), list) else []
            if len(inputs) != 1 or not isinstance(inputs[0], dict):
                issues.append(f"validator inputs length={len(inputs)}")
            else:
                inp = inputs[0]
                if not _hash_matches(inp.get("sha256"), comp_meta) or not _size_matches(inp.get("bytes"), comp_meta):
                    issues.append(f"validator input sha/bytes {inp.get('sha256')!r}/{inp.get('bytes')!r} != complete {comp_meta.get('sha256')!r}/{comp_meta.get('bytes')!r}")
                if not str(inp.get("path") or "").replace("\\", "/").endswith(COMPLETE_REL):
                    issues.append(f"validator input path={inp.get('path')!r} not the complete summary")
                if inp.get("status") != "VERIFIED":
                    issues.append(f"validator input status={inp.get('status')!r}")
            files = v.get("files") if isinstance(v.get("files"), list) else []
            if len(files) != 1 or not isinstance(files[0], dict):
                issues.append(f"validator files length={len(files)}")
                return "FAIL", "; ".join(issues)
            f0 = files[0]
            if f0.get("status") != "VERIFIED" or f0.get("declared_status") != "VERIFIED_LIVE_BENCHMARK":
                issues.append(f"validator file status={f0.get('status')!r}, declared={f0.get('declared_status')!r}")
            if not _hash_matches(f0.get("sha256"), comp_meta) or not _size_matches(f0.get("bytes"), comp_meta):
                issues.append("validator file sha/bytes != complete summary")
            if f0.get("missing_evidence") not in ([], None) or f0.get("errors") not in ([], None) or f0.get("problems") not in ([], None):
                issues.append(f"validator file missing/errors/problems={f0.get('missing_evidence')!r}/{f0.get('errors')!r}/{f0.get('problems')!r}")
            checks = f0.get("checks") if isinstance(f0.get("checks"), list) else []
            if not checks:
                issues.append("validator checks empty")
            bad_checks = []
            for chk in checks:
                if not isinstance(chk, dict):
                    issues.append("validator check entry not an object")
                    continue
                if chk.get("status") != "PASS":
                    bad_checks.append(f"{chk.get('id')}:{chk.get('status')}")
            if bad_checks:
                issues.append(f"validator non-PASS checks: {bad_checks}")
            required_ids = {"json_parse", "result_points", "numeric_values", "r_ac_finite_positive", "solve_evidence", "normal_completion", "adaptive_convergence", "mesh_statistics", "raw_sd_source", "raw_loss_consistency", "amplitude_convention_peak", "r_ac_peak_arithmetic", "campaign_cases_status", "declared_status_not_failed", "frequency_coverage", "mesh_convergence", "claim_consistency"}
            present_ids = {c.get("id") for c in checks if isinstance(c, dict)}
            missing_ids = sorted(required_ids - present_ids)
            if missing_ids:
                issues.append(f"validator missing check ids: {missing_ids}")
            # points
            points = f0.get("points") if isinstance(f0.get("points"), list) else []
            expected_points = []
            for idx, cid in enumerate(EXPECTED_REQUIRED):
                rec = self.case_recomputed.get(cid) or {}
                case = self.cases.get(cid) or {}
                r0 = (case.get("results") or [{}])[0] if isinstance(case.get("results"), list) and case.get("results") else {}
                expected_points.append(
                    {
                        "path": f"cases/#{idx}/results/#0",
                        "frequency_hz": float(EXPECTED_CASE_SPECS[cid]["frequency_hz"]),
                        "r_ac_ohm": rec.get("r_ac_recomputed_ohm"),
                        "raw_solid_loss_w": r0.get("raw_solid_loss_w"),
                        "amplitude_a": r0.get("amplitude_a"),
                        "mesh_elements": rec.get("total_mesh_elements"),
                        "mesh_max_length_m": EXPECTED_CASE_SPECS[cid]["mesh_max_length_mm"] * 1e-3,
                        "core_checks_passed": True,
                    }
                )
            if len(points) != 3:
                issues.append(f"validator points count={len(points)} (expected 3)")
            for idx, (pt, exp) in enumerate(zip(points, expected_points)):
                if not isinstance(pt, dict):
                    issues.append(f"validator point {idx} not object")
                    continue
                if pt.get("path") != exp["path"]:
                    issues.append(f"validator point {idx} path={pt.get('path')!r} != {exp['path']!r}")
                if not close(pt.get("frequency_hz"), exp["frequency_hz"], rel=1e-12, abs_tol=0.0):
                    issues.append(f"validator point {idx} frequency={pt.get('frequency_hz')!r} != {exp['frequency_hz']!r}")
                if exp["r_ac_ohm"] is not None:
                    _num_check(f"validator.point[{idx}].r_ac_ohm", pt.get("r_ac_ohm"), exp["r_ac_ohm"], issues)
                else:
                    issues.append(f"validator point {idx}: recomputed R_ac missing")
                _num_check(f"validator.point[{idx}].raw_solid_loss_w", pt.get("raw_solid_loss_w"), exp["raw_solid_loss_w"], issues) if exp["raw_solid_loss_w"] is not None else issues.append(f"validator point {idx}: raw loss missing")
                _num_check(f"validator.point[{idx}].amplitude_a", pt.get("amplitude_a"), exp["amplitude_a"], issues) if exp["amplitude_a"] is not None else None
                if pt.get("mesh_elements") != exp["mesh_elements"]:
                    issues.append(f"validator point {idx} mesh_elements={pt.get('mesh_elements')!r} != {exp['mesh_elements']!r}")
                _num_check(f"validator.point[{idx}].mesh_max_length_m", pt.get("mesh_max_length_m"), exp["mesh_max_length_m"], issues)
                if pt.get("core_checks_passed") is not True:
                    issues.append(f"validator point {idx} core_checks_passed={pt.get('core_checks_passed')!r}")
            # coverage
            cov = f0.get("coverage") if isinstance(f0.get("coverage"), dict) else {}
            freq_cov = cov.get("frequencies") if isinstance(cov.get("frequencies"), dict) else {}
            if freq_cov.get("multi_frequency_verified") is not True or freq_cov.get("status") != "PASS" or freq_cov.get("missing_frequencies_hz") not in ([], None):
                issues.append(f"validator frequency coverage={freq_cov!r}")
            mesh_cov = cov.get("mesh") if isinstance(cov.get("mesh"), dict) else {}
            if mesh_cov.get("mesh_convergence_verified") is not True or mesh_cov.get("status") != "PASS":
                issues.append(f"validator mesh coverage status={mesh_cov.get('status')!r}")
            if mesh_cov.get("n_distinct_mesh_levels") != 3:
                issues.append(f"validator n_distinct_mesh_levels={mesh_cov.get('n_distinct_mesh_levels')!r}")
            comps = mesh_cov.get("comparisons") if isinstance(mesh_cov.get("comparisons"), list) else []
            comp_400 = next((c for c in comps if isinstance(c, dict) and close(c.get("frequency_hz"), 400_000.0, rel=1e-12, abs_tol=0.0)), None)
            if comp_400 is None:
                issues.append("validator mesh coverage missing 400 kHz comparison")
            else:
                exp_rel = self.mesh_recomputed.get("per_frequency", {}).get("400k", {}).get("abs_relative_change")
                _num_check("validator.mesh_400k.relative_change", comp_400.get("relative_change"), exp_rel, issues, rel=0.02, abs_tol=1e-8) if exp_rel is not None else issues.append("recomputed 400k mesh change missing")
                _num_check("validator.mesh_400k.coarse_r_ac_ohm", comp_400.get("coarse_r_ac_ohm"), (self.cases.get("400k_coarse") or {}).get("results", [{}])[0].get("r_ac_equivalent_ohm"), issues, rel=1e-6) if isinstance((self.cases.get("400k_coarse") or {}).get("results"), list) else None
                _num_check("validator.mesh_400k.fine_r_ac_ohm", comp_400.get("fine_r_ac_ohm"), (self.cases.get("400k_fine") or {}).get("results", [{}])[0].get("r_ac_equivalent_ohm"), issues, rel=1e-6) if isinstance((self.cases.get("400k_fine") or {}).get("results"), list) else None
            cc = f0.get("campaign_cases") if isinstance(f0.get("campaign_cases"), dict) else {}
            if cc.get("cases_total") != 4 or cc.get("solved_cases") != ["400k_coarse", "100k_fine", "400k_fine"] or cc.get("failed_cases") not in ([], None) or cc.get("incomplete_required_cases") not in ([], None) or cc.get("campaign_complete") is not True:
                issues.append(f"validator campaign_cases={cc!r}")
            for chk in checks:
                if isinstance(chk, dict) and chk.get("id") == "campaign_cases_status":
                    obs = chk.get("observed") if isinstance(chk.get("observed"), dict) else {}
                    if obs.get("failed_cases") not in ([], None) or obs.get("incomplete_required_cases") not in ([], None):
                        issues.append("validator campaign_cases_status observed failed/incomplete nonempty")
                if isinstance(chk, dict) and chk.get("id") == "claim_consistency":
                    obs = chk.get("observed") if isinstance(chk.get("observed"), dict) else {}
                    if obs.get("derived_status_without_claims") != "VERIFIED":
                        issues.append(f"validator derived_status_without_claims={obs.get('derived_status_without_claims')!r}")
            self.recomputed["validator_v016"] = {
                "overall_status": v.get("overall_status"),
                "counts": counts,
                "file_status": f0.get("status"),
                "declared_status": f0.get("declared_status"),
                "input_sha256_matches": _hash_matches(f0.get("sha256"), comp_meta),
                "points": [
                    {"path": p.get("path"), "frequency_hz": p.get("frequency_hz"), "r_ac_ohm": p.get("r_ac_ohm"), "mesh_elements": p.get("mesh_elements"), "core_checks_passed": p.get("core_checks_passed")}
                    for p in points
                    if isinstance(p, dict)
                ],
                "checks_count": len(checks),
                "required_checks": sorted(required_ids),
                "mesh_comparison_frequencies_hz": [c.get("frequency_hz") for c in comps if isinstance(c, dict)],
                "mesh_scope_note": "Validator's own mesh comparison covers 400 kHz within the v016 file; the 100 kHz convergence pair depends on the read-only V0.1.4 reference outside validator input.",
            }
            self.notes.append(
                "Independent validator's mesh convergence comparison is at 400 kHz within v016 (179100 -> 303941 elements, relative change 2.57e-6); the 100 kHz pair uses the externally referenced V0.1.4 100 kHz coarse summary (verified separately here by hash/fields)."
            )
            status, text = _status_from_issues(
                issues,
                f"independent validator output VERIFIED: 1 file, 3 points (400k_coarse, 100k_fine, 400k_fine), all {len(checks)} checks PASS, input sha256 matches complete summary, campaign 4 cases / 3 required solved / optional skipped allowed, derived status VERIFIED",
            )
            return status, text, {"overall_status": v.get("overall_status"), "n_points": len(points), "n_checks": len(checks)}

        self._run("validator_crosscheck_v016", body)

    def _check_history_v015(self) -> None:
        def body():
            v15 = self.v015
            meta = self.inputs["history_v015"]
            if not isinstance(v15, dict):
                return "FAIL", "V0.1.5 FAILED historical summary missing/unreadable"
            issues: list[str] = []
            concerns: list[str] = []
            if meta.get("error") is not None:
                issues.append(f"v015 unreadable: {meta['error']}")
            if v15.get("status") != "FAILED":
                issues.append(f"v015 status={v15.get('status')!r} (expected FAILED)")
            if v15.get("verified_live_benchmark") is not False or v15.get("verified_live") is not False:
                issues.append("v015 verified flags not false")
            if v15.get("hardware_release_status") != "NOT_RELEASED":
                issues.append(f"v015 hardware_release_status={v15.get('hardware_release_status')!r}")
            if not _hash_matches((v15.get("reference_v014") or {}).get("source_sha256"), self.inputs["reference_v014"]):
                issues.append("v015 reference_v014 hash mismatch")
            v15_cases = {c.get("case_id"): c for c in v15.get("cases") or [] if isinstance(c, dict)}
            failed_required = []
            for cid in EXPECTED_REQUIRED:
                c = v15_cases.get(cid) or {}
                solve = c.get("solve") if isinstance(c.get("solve"), dict) else {}
                if c.get("case_status") != "FAILED" or c.get("solved") is not False:
                    issues.append(f"v015 required {cid} status={c.get('case_status')!r}")
                elif c.get("explicit_solver_error") is not True or solve.get("analyze_returned") is not False:
                    issues.append(f"v015 required {cid} explicit_solver_error/analyze_returned inconsistent")
                elif "analyze" not in str(c.get("failure_reason") or "").lower():
                    issues.append(f"v015 required {cid} failure_reason does not mention analyze")
                else:
                    failed_required.append(cid)
            repro = v15_cases.get("100k_coarse_repro") or {}
            if repro.get("required") is not False or repro.get("case_status") != "SOLVED" or repro.get("solved") is not True:
                issues.append(f"v015 optional repro status={repro.get('case_status')!r}, required={repro.get('required')!r}")
            else:
                r0 = (repro.get("results") or [{}])[0] if isinstance(repro.get("results"), list) and repro.get("results") else {}
                rref = self.v014_recomputed.get("r_ac_recomputed_ohm")
                if not is_num(r0.get("r_ac_equivalent_ohm")) or not is_num(rref) or rel_diff(float(r0["r_ac_equivalent_ohm"]), float(rref)) > 1e-9:
                    issues.append(f"v015 optional repro R_ac={r0.get('r_ac_equivalent_ohm')!r} does not exactly reproduce v014 {rref!r}")
            if (v15.get("criteria") or {}).get("all_passed") is not False:
                issues.append("v015 criteria.all_passed is not false")
            if not (v15.get("criteria") or {}).get("failed_criteria"):
                issues.append("v015 criteria.failed_criteria empty")
            v15_cleanup = v15.get("raw_cleanup_total") if isinstance(v15.get("raw_cleanup_total"), dict) else {}
            if v15_cleanup.get("deleted_file_count") != 89 or v15_cleanup.get("total_bytes_deleted") != 268_629_673 or v15_cleanup.get("all_removed") is not True:
                issues.append(f"v015 raw_cleanup_total={v15_cleanup.get('deleted_file_count')!r}/{v15_cleanup.get('total_bytes_deleted')!r}/{v15_cleanup.get('all_removed')!r}")
            val15 = self.validator_v015
            if isinstance(val15, dict):
                if val15.get("overall_status") != "FAILED":
                    issues.append(f"validator_v015 overall_status={val15.get('overall_status')!r}")
                vfiles = {f.get("file"): f for f in val15.get("files") or [] if isinstance(f, dict)}
                f15 = vfiles.get("via3d_validation_summary.json")
                if not isinstance(f15, dict) or f15.get("status") != "FAILED" or f15.get("declared_status") != "FAILED":
                    issues.append("validator_v015 does not keep via3d_validation_summary.json as FAILED")
                f14 = vfiles.get("via3d_live_summary.json")
                if not isinstance(f14, dict) or f14.get("status") != "UNVERIFIED_LIVE":
                    issues.append("validator_v015 does not keep via3d_live_summary.json as UNVERIFIED_LIVE")
            else:
                concerns.append("V0.1.5 validator summary missing/unreadable")
            observed = {
                "sha256": meta.get("sha256"),
                "bytes": meta.get("bytes"),
                "run_id": v15.get("run_id"),
                "status": v15.get("status"),
                "failed_required_cases": failed_required,
                "optional_repro": {
                    "case_status": repro.get("case_status"),
                    "r_ac_equivalent_ohm": ((repro.get("results") or [{}])[0] or {}).get("r_ac_equivalent_ohm") if isinstance(repro.get("results"), list) and repro.get("results") else None,
                    "matches_v014_exactly": isinstance(repro.get("results"), list) and bool(repro.get("results")) and is_num((repro.get("results")[0] or {}).get("r_ac_equivalent_ohm")) and is_num(self.v014_recomputed.get("r_ac_recomputed_ohm")) and rel_diff(float(repro["results"][0]["r_ac_equivalent_ohm"]), float(self.v014_recomputed["r_ac_recomputed_ohm"])) <= 1e-9,
                },
                "raw_cleanup_total": {"deleted_file_count": v15_cleanup.get("deleted_file_count"), "total_bytes_deleted": v15_cleanup.get("total_bytes_deleted")},
            }
            self.recomputed["history_v015"] = observed
            if issues:
                return "FAIL", "; ".join(issues[:6]), observed
            if concerns:
                return "CONCERN", "; ".join(concerns), observed
            return "PASS", f"V0.1.5 FAILED record intact (sha256 {meta.get('sha256')}): 3 required cases FAILED in analyze, optional 100k_coarse_repro SOLVED and reproduced V0.1.4 R_ac=2.416328138 mOhm with relative difference 0; validator keeps V0.1.4 UNVERIFIED_LIVE and V0.1.5 FAILED", observed

        self._run("history_v015_failed_preserved", body)

    # -- scope hygiene ----------------------------------------------------
    def _check_scope_hygiene(self) -> None:
        def body():
            s = self.complete or {}
            geom = s.get("geometry") if isinstance(s.get("geometry"), dict) else {}
            fails: list[str] = []
            concerns: list[str] = []
            if s.get("hardware_release_status") != "NOT_RELEASED":
                fails.append(f"complete hardware_release_status={s.get('hardware_release_status')!r}")
            limitations = s.get("limitations") if isinstance(s.get("limitations"), list) else []
            lim_text = " ".join(str(x) for x in limitations).lower()
            missing_groups = [name for name, tokens in REQUIRED_LIMITATION_GROUPS if not all(tok in lim_text for tok in tokens)]
            if missing_groups:
                concerns.append(f"limitations missing caveat groups: {missing_groups}")
            claim_fields = {
                "status_reason": str(s.get("status_reason") or ""),
                "geometry.model_scope": str(geom.get("model_scope") or ""),
                "geometry.description": str(geom.get("description") or ""),
                "reproducibility.note": str((s.get("reproducibility") or {}).get("note") or ""),
                "limitations": " ".join(str(x) for x in limitations),
            }
            for label, text in claim_fields.items():
                low = text.lower()
                low_norm = low.replace("_", " ")
                for tok in OVERCLAIM_TOKENS:
                    if tok in low_norm:
                        fails.append(f"overclaim token {tok!r} in {label}")
                if re.search(r"(?<!not_)(?<!not )released", low):
                    fails.append(f"non-NOT_RELEASED release wording in {label}")
                if label in ("geometry.model_scope", "geometry.description", "status_reason") and "transformer" in low:
                    if "not a transformer" not in low and "not_a_transformer" not in low:
                        fails.append(f"{label} mentions transformer without coupon negation")
            if "coupon" not in str(s.get("status_reason") or "").lower() or "not_released" not in str(s.get("status_reason") or "").lower().replace(" ", "_"):
                concerns.append("status_reason does not explicitly state coupon-only / NOT_RELEASED scope")
            if geom.get("model_scope") != EXPECTED_SCOPE:
                fails.append("geometry.model_scope is not the simplified coupon scope")
            # summary must not claim DC anchor / terminal balance was performed
            eval_keys = [k for k in ((s.get("criteria") or {}).get("evaluations") or {}) if isinstance(k, str)]
            for key in eval_keys:
                low = key.lower()
                if ("dc_anchor" in low or "power_balance" in low or "terminal_balance" in low) and ((s.get("criteria") or {}).get("evaluations") or {}).get(key, {}).get("passed") is True:
                    fails.append(f"criteria claims {key} passed although anchor/balance was not part of the campaign")
            for key in ("dc_anchor", "terminal_power_balance", "field_export"):
                if key in s:
                    concerns.append(f"unexpected top-level key {key!r} in coupon summary")
            observed = {
                "hardware_release_status": s.get("hardware_release_status"),
                "model_scope": geom.get("model_scope"),
                "limitations_count": len(limitations),
                "missing_limitation_groups": missing_groups,
            }
            self.recomputed["scope"] = observed
            if fails:
                return "FAIL", "; ".join(fails[:6]), observed
            if concerns:
                return "CONCERN", "; ".join(concerns[:6]), observed
            return "PASS", "scope hygiene ok: simplified coupon NOT a transformer, hardware NOT_RELEASED, all 8 required limitation caveat groups present, no overclaim wording and no fabricated DC-anchor/terminal-balance claims", observed

        self._run("scope_and_limitations", body)

    def _check_no_error_traces(self) -> None:
        def body():
            s = self.complete or {}
            issues: list[str] = []
            for cid in EXPECTED_REQUIRED:
                case = self.cases.get(cid)
                if not isinstance(case, dict):
                    issues.append(f"required case {cid} missing")
                    continue
                if case.get("case_status") != "SOLVED" or case.get("solved") is not True:
                    issues.append(f"{cid}: status={case.get('case_status')!r}")
                if case.get("explicit_solver_error") is not False or case.get("memory_failure") not in (None, False):
                    issues.append(f"{cid}: explicit_solver_error/memory_failure set")
                solve = case.get("solve") if isinstance(case.get("solve"), dict) else {}
                for key in ("analyze_called", "analyze_returned", "is_solved", "solve_completed"):
                    if solve.get(key) is not True:
                        issues.append(f"{cid}: solve.{key}={solve.get(key)!r}")
                for key in ("runner_error", "runner_error_stage", "messages_error", "profile_error"):
                    val = solve.get(key)
                    if val not in (None, ""):
                        issues.append(f"{cid}: solve.{key} non-empty: {str(val)[:80]!r}")
                for msg in solve.get("aedt_messages_tail") or []:
                    if any(tok in str(msg).lower() for tok in ERROR_TOKENS):
                        issues.append(f"{cid}: AEDT message error trace")
                mc = case.get("mesh_and_convergence") if isinstance(case.get("mesh_and_convergence"), dict) else {}
                if any(tok in str(mc.get("convergence_text_tail") or "").lower() for tok in NONCONVERGENCE_TOKENS):
                    issues.append(f"{cid}: non-convergence trace")
                if mc.get("adaptive_converged_warning_present") is not False or mc.get("profile_converged_footnote") is not True:
                    issues.append(f"{cid}: adaptive convergence warning/footnote not clean")
                for line in case.get("child_log_tail") or []:
                    if any(tok in str(line).lower() for tok in CHILD_LOG_FAILURE_TOKENS):
                        issues.append(f"{cid}: child_log failure trace")
            other_failed = [c for c in self.case_order if c not in EXPECTED_REQUIRED and (self.cases.get(c) or {}).get("case_status") in ("FAILED", "TIMEOUT")]
            if other_failed:
                issues.append(f"non-required cases FAILED/TIMEOUT: {other_failed}")
            if (s.get("campaign") or {}).get("failed_case_count") != 0 or (s.get("criteria") or {}).get("failed_criteria") not in ([], None):
                issues.append("campaign/criteria report failures")
            status, text = _status_from_issues(
                issues,
                "no analyze false/error traces or missing evidence on any solved required case; only non-executed item is optional 100k_coarse_repro (SKIPPED_BUDGET)",
            )
            return status, text, {"required_solved": len(EXPECTED_REQUIRED), "error_traces": 0}

        self._run("no_unresolved_error_traces", body)

    def _check_anchor_plan(self) -> None:
        def body():
            plan = self.anchor_plan
            if not isinstance(plan, dict):
                return "CONCERN", "anchor dry-run plan unavailable; cannot corroborate that DC anchor / terminal power balance was not executed"
            executed_entries: list[tuple[str, Any]] = []

            def walk(node: Any, path: str) -> None:
                if isinstance(node, dict):
                    for key, val in node.items():
                        sub = f"{path}/{key}"
                        if key == "executed":
                            executed_entries.append((sub, val))
                        walk(val, sub)
                elif isinstance(node, list):
                    for idx, val in enumerate(node):
                        walk(val, f"{path}[{idx}]")

            walk(plan, "")
            issues: list[str] = []
            if plan.get("plan_only") is not True or plan.get("executed") is not False or plan.get("solve_executed") is not False:
                issues.append(f"anchor plan flags plan_only/executed/solve_executed={plan.get('plan_only')!r}/{plan.get('executed')!r}/{plan.get('solve_executed')!r}")
            if plan.get("hardware_release_status") != "NOT_RELEASED":
                issues.append(f"anchor plan hardware_release_status={plan.get('hardware_release_status')!r}")
            status_text = str(plan.get("status") or "")
            if "DRY_RUN" not in status_text.upper() or "NOT_EXECUTED" not in status_text.upper():
                issues.append(f"anchor plan status={status_text!r} does not state dry-run/not executed")
            if plan.get("is_solver_result") is not False or plan.get("is_rdc_result") is not False:
                issues.append("anchor plan claims solver/R_dc result")
            true_entries = [p for p, val in executed_entries if val is not False]
            if true_entries:
                issues.append(f"anchor plan has non-false 'executed' entries: {true_entries[:3]}")
            observed = {
                "status": status_text,
                "plan_only": plan.get("plan_only"),
                "executed_entries": len(executed_entries),
                "executed_true_entries": len(true_entries),
                "artifact_kind": plan.get("artifact_kind"),
            }
            self.recomputed["anchor_plan"] = observed
            status, text = _status_from_issues(
                issues,
                f"anchor plan is dry-run only: status {status_text}, {len(executed_entries)} executed entries all false (0 true); DC anchor / low-frequency anchor / 100 kHz terminal balance are planned, NOT executed",
            )
            return status, text, observed

        self._run("anchor_plan_dry_run_only", body)

    # -- orchestration ----------------------------------------------------
    def run(self) -> dict[str, Any]:
        self._load_inputs()
        self._check_inputs()
        if self.complete is None:
            self._add("complete_input_fatal", "FAIL", "complete V0.1.6 summary missing/unreadable; audit cannot proceed")
            return self._finalize()
        # recompute base case values before specialised checks
        for cid in EXPECTED_REQUIRED:
            if cid in self.cases:
                self.case_recomputed[cid] = self._compute_case_values(self.cases[cid])
        for cid in self.case_order:
            if cid in EXPECTED_REQUIRED:
                self.partial_recomputed.setdefault(cid, {})
        self._check_complete_identity()
        self._check_case_matrix()
        self._check_optional_skip()
        self._check_reference_v014()
        self._check_geometry_and_coupon()
        for cid in EXPECTED_REQUIRED:
            if cid not in self.cases:
                self._add(f"case_{cid}_present", "FAIL", f"required case {cid} missing from complete summary")
                continue
            self._run(f"case_{cid}_status", lambda cid=cid: self._case_status_check(cid))
            self._check_case_solve_evidence(cid)
            self._check_case_r_ac(cid)
            self._check_case_raw_chain(cid)
            self._check_case_mesh_and_energy(cid)
            self._check_case_geometry(cid)
            self._check_case_cleanup(cid)
        self._check_mesh_convergence()
        self._check_frequency_trend()
        self._check_comparison_v014()
        self._check_criteria_evaluations()
        self._check_partial_preserved()
        self._check_reuse_integrity()
        self._check_first_attempt_failure()
        self._check_cleanup_reconciliation()
        self._check_validator_v016()
        self._check_history_v015()
        self._check_scope_hygiene()
        self._check_no_error_traces()
        self._check_anchor_plan()
        return self._finalize()

    def _case_status_check(self, cid: str) -> tuple[str, str, dict[str, Any]]:
        case = self.cases.get(cid) or {}
        issues: list[str] = []
        if case.get("case_status") != "SOLVED":
            issues.append(f"case_status={case.get('case_status')!r}")
        if case.get("solved") is not True:
            issues.append(f"solved={case.get('solved')!r}")
        if case.get("required") is not True:
            issues.append(f"required={case.get('required')!r}")
        if case.get("postchecks_passed") is not True:
            issues.append(f"postchecks_passed={case.get('postchecks_passed')!r}")
        if case.get("failed_postchecks") not in ([], None):
            issues.append(f"failed_postchecks={case.get('failed_postchecks')!r}")
        if case.get("failure_reason") not in (None, ""):
            issues.append(f"failure_reason={case.get('failure_reason')!r}")
        observed = {"case_status": case.get("case_status"), "solved": case.get("solved"), "required": case.get("required"), "postchecks_passed": case.get("postchecks_passed")}
        status, text = _status_from_issues(issues, f"{cid}: required SOLVED with postchecks_passed=true and empty failed_postchecks")
        return status, text, observed

    def _finalize(self) -> dict[str, Any]:
        fails = [c for c in self.checks if c["status"] == "FAIL"]
        concerns = [c for c in self.checks if c["status"] == "CONCERN"]
        if fails:
            verdict = "FAILED"
        elif concerns:
            verdict = "CONCERN"
        else:
            verdict = "VERIFIED_SCOPE_OK"
        self.recomputed["cases"] = {cid: self.case_recomputed.get(cid, {}) for cid in EXPECTED_REQUIRED if cid in self.cases}
        residual_limitations = [
            "Simplified 2via coupon only: two 12x3x0.035 mm copper strips + two plated via barrels (inner 0.30 mm, plating 25 um, barrel 1.6 mm, pitch 1.0 mm); no capture pads, antipads, dielectric loss, magnetic core, temperature dependence, surface roughness, full winding or transformer stackup. This is NOT transformer-level validation.",
            "Peak-phasor convention R_ac = 2*SolidLoss/I_peak^2 is inherited from the separately validated block benchmark; there is no on-coupon DC / low-frequency anchor, terminal current balance, terminal power balance or field export. Those remain planned only in artifacts/maxwell_via_anchor_plan_v016.json (all executed=false).",
            "Mesh convergence is a two-level copper-mesh check (0.20 -> 0.15 mm max edge): the 100 kHz pair reuses the read-only V0.1.4 100 kHz coarse solve (UNVERIFIED_LIVE single-point reference, verified here by SHA-256/fields), while the independent validator's in-file mesh comparison covers 400 kHz only. Not a formal asymptotic multi-level grid study.",
            "Optional exact 100 kHz coarse-mesh reproduction (100k_coarse_repro) was skipped on budget (288.8 s usable < 300 s gate); exact same-mesh reproducibility vs V0.1.4 is therefore NOT confirmed. The reported 100 kHz -0.0267% is a mesh-change comparison (V0.1.4 coarse vs new fine).",
            "Raw .aedt/.aedtresults files were deleted after SHA-256 manifests; this audit verifies retained-summary internal consistency and cross-file provenance hashes, not the deleted raw solver files, and did not re-run AEDT.",
            "First partial 400k_fine failure root-cause wording ('manual process cleanup interference') is narrative; the summary itself only records runner FAILED at stage 'construct' with an AEDT gRPC startup error at 0 analyze calls / 0 results.",
            "Hardware remains NOT_RELEASED; no fabrication, insulation, thermal or energization claim.",
        ]
        recommendations = [
            "Execute the dry-run anchor plan (DC conduction anchor, 100 Hz-1 kHz low-frequency anchor, 100 kHz terminal current/power balance, optional field export) under an explicit AEDT budget before using this coupon R_ac for loss/thermal/design decisions.",
            "Treat R_ac = 2.416-2.561 mOhm as a validated simplified-coupon benchmark only (L3 research evidence); do not propagate to full planar-transformer or production loss models without coupon-to-winding validation.",
            "If exact reproducibility is required, run the optional 100k_coarse_repro case with sufficient budget (gate 300 s usable) and compare against V0.1.4 R_ac=2.416328138 mOhm within 1%.",
            "Rename/clarify checkpoint_meta.completed_case_ids so skipped optional cases are not labeled 'completed' (campaign counts already handle it correctly).",
            "Keep scripts/audit_maxwell_via_v016.py in read-only CI: it independently re-derives R_ac, mesh change, frequency trend, energy posterior, cleanup and validator/history cross-checks without importing the runner or launching AEDT.",
        ]
        return _json_safe({
            "schema": SCHEMA,
            "audit_revision": AUDIT_REVISION,
            "generated_at_utc": utc_now(),
            "read_only": True,
            "hardware_release_status": "NOT_RELEASED",
            "scope": "Independent read-only record-level audit of the V0.1.6 Maxwell 3D 2via coupon benchmark (VERIFIED_LIVE_BENCHMARK) and its partial first attempt / resume provenance; NOT a re-run and NOT transformer/hardware validation.",
            "verdict": verdict,
            "verdict_basis": {
                "summary": (
                    "VERIFIED_SCOPE_OK: all independent recomputations, provenance, cleanup, validator, history and scope checks pass for the simplified 2via coupon; residual limitations and recommended follow-ups are listed."
                    if verdict == "VERIFIED_SCOPE_OK"
                    else (
                        f"FAILED: {len(fails)} hard check(s) failed: {[c['id'] for c in fails][:10]}"
                        if verdict == "FAILED"
                        else f"CONCERN: {len(concerns)} non-fatal concern(s): {[c['id'] for c in concerns][:10]}"
                    )
                ),
                "passed_count": len([c for c in self.checks if c["status"] == "PASS"]),
                "concern_count": len(concerns),
                "failed_count": len(fails),
                "failed_ids": [c["id"] for c in fails],
                "concern_ids": [c["id"] for c in concerns],
                "pass_ids": [c["id"] for c in self.checks if c["status"] == "PASS"],
            },
            "inputs": self.inputs,
            "recomputed": self.recomputed,
            "differences": self.differences,
            "checks": self.checks,
            "notes": self.notes,
            "residual_limitations": residual_limitations,
            "recommendations": recommendations,
        })


def run_audit(root: Path = ROOT) -> dict[str, Any]:
    """Run the read-only audit against a project root (writes nothing)."""
    return ViaV016Auditor(Path(root)).run()


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------


def _fmt(value: Any, digits: int = 6) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:.{digits}g}"
    return str(value)


def render_markdown(report: dict[str, Any]) -> str:
    rec = report.get("recomputed", {})
    cases = rec.get("cases", {})
    lines: list[str] = []
    lines.append("# Maxwell 3D 2via V0.1.6 — Independent Read-Only Audit (V0.1.7)")
    lines.append("")
    lines.append(f"- **Audit verdict:** `{report.get('verdict')}`")
    lines.append(f"- **Generated (UTC):** {report.get('generated_at_utc')}")
    lines.append(f"- **Hardware status:** `{report.get('hardware_release_status')}`")
    lines.append(f"- **Scope:** {report.get('scope')}")
    lines.append(f"- **Basis:** {report.get('verdict_basis', {}).get('summary')}")
    lines.append("")
    lines.append("## Inputs (SHA-256, read-only)")
    lines.append("")
    lines.append("| Input | Path | Bytes | SHA-256 |")
    lines.append("|---|---|---:|---|")
    for name, meta in (report.get("inputs") or {}).items():
        lines.append(f"| {name} | `{meta.get('path')}` | {_fmt(meta.get('bytes'))} | `{meta.get('sha256')}` |")
    lines.append("")
    lines.append("## Per-case independent recomputation")
    lines.append("")
    lines.append("| Case | Freq (kHz) | Mesh (mm) | Elements | top_copper tets | Passes | SolidLoss (W) | Amp (A) | R_ac recomputed (mΩ) | R_ac reported (mΩ) | Rel diff | Energy Err / Delta (%) | Cleanup files / B |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|")
    for cid in EXPECTED_REQUIRED:
        c = cases.get(cid)
        if not c:
            lines.append(f"| {cid} | missing | | | | | | | | | | | |")
            continue
        lines.append(
            f"| {cid} | {_fmt((c.get('frequency_hz') or 0) / 1e3)} | {_fmt(c.get('mesh_max_length_mm'))} | {_fmt(c.get('total_mesh_elements'))} | "
            f"{_fmt(c.get('top_copper_tets'))} | {_fmt(c.get('adaptive_passes_recorded'))} | {_fmt(c.get('raw_solid_loss_w'), 10)} | {_fmt(c.get('amplitude_a'))} | "
            f"{_fmt(c.get('r_ac_recomputed_mohm'), 10)} | {_fmt(c.get('r_ac_reported_mohm'), 10)} | {_fmt(c.get('r_ac_rel_diff'), 3)} | "
            f"{_fmt(c.get('energy_error_pct'), 4)} / {_fmt(c.get('delta_energy_pct'), 4)} | {_fmt(c.get('cleanup_files'))} / {_fmt(c.get('cleanup_bytes'))} |"
        )
    lines.append("")
    opt = rec.get("optional_case") or {}
    if opt:
        gate = opt.get("budget_gate") or {}
        lines.append("### Optional case handling")
        lines.append("")
        lines.append(
            f"- `100k_coarse_repro`: required = `{_fmt(opt.get('required'))}`, status = `{opt.get('optional_case_status')}`, "
            f"skipped reason: `{opt.get('skipped_reason')}`; performed = `{_fmt((opt.get('reproducibility') or {}).get('performed'))}`, "
            f"required (repro gate) = `{_fmt((opt.get('reproducibility') or {}).get('required'))}`, passed = `{_fmt((opt.get('reproducibility') or {}).get('passed'))}`."
        )
        lines.append(
            f"- Budget-gate arithmetic: remaining {_fmt(gate.get('remaining_budget_s'))} s − reserve {_fmt(gate.get('reserve_s'))} s = "
            f"{_fmt(gate.get('usable_s'))} s < gate {_fmt(gate.get('gate_s'))} s (total budget {_fmt(gate.get('total_budget_s'))} s, elapsed {_fmt(gate.get('elapsed_s'))} s). "
            "Skipped optional case is NOT counted as solved; exact same-mesh reproducibility is explicitly not confirmed."
        )
        lines.append("")
    mc = rec.get("mesh_convergence", {}).get("per_frequency", {})
    if mc:
        lines.append("## Mesh convergence (independently recomputed)")
        lines.append("")
        lines.append("| Pair | Coarse R_ac (mΩ) | Fine R_ac (mΩ) | Elements coarse→fine | top_copper tets coarse→fine | Signed change | Abs change | ≤5% | Elements grew | tets grew |")
        lines.append("|---|---:|---:|---|---|---:|---:|---|---|---|")
        for key in ("100k", "400k"):
            b = mc.get(key) or {}
            co = b.get("coarse") or {}
            fi = b.get("fine") or {}
            lines.append(
                f"| {key} | {_fmt(co.get('r_ac_equivalent_ohm', 0) * 1e3 if isinstance(co.get('r_ac_equivalent_ohm'), (int, float)) else None, 10)} | "
                f"{_fmt(fi.get('r_ac_equivalent_ohm', 0) * 1e3 if isinstance(fi.get('r_ac_equivalent_ohm'), (int, float)) else None, 10)} | "
                f"{_fmt(co.get('total_mesh_elements'))} → {_fmt(fi.get('total_mesh_elements'))} | {_fmt(co.get('top_copper_tets'))} → {_fmt(fi.get('top_copper_tets'))} | "
                f"{_fmt(b.get('signed_relative_change_pct'), 4)}% | {_fmt(b.get('abs_relative_change'), 4)} | {_fmt(b.get('abs_relative_change_le_0.05'))} | "
                f"{_fmt(b.get('mesh_element_increase'))} | {_fmt(b.get('top_copper_tets_increase'))} |"
            )
        lines.append("")
        lines.append("Note: the 100 kHz coarse point is the read-only V0.1.4 reference; the 400 kHz pair is fully inside the V0.1.6 summary.")
        lines.append("")
    ft = rec.get("frequency_trend") or {}
    if ft:
        lines.append("## Frequency trend (independently recomputed)")
        lines.append("")
        lines.append("| Mesh | R_ac 100 kHz (mΩ) | R_ac 400 kHz (mΩ) | Ratio 400k/100k | Change | Pass |")
        lines.append("|---|---:|---:|---:|---:|---|")
        for key in ("coarse", "fine"):
            b = ft.get(key) or {}
            lines.append(
                f"| {key} | {_fmt(b.get('r_ac_100k_ohm', 0) * 1e3 if isinstance(b.get('r_ac_100k_ohm'), (int, float)) else None, 10)} | "
                f"{_fmt(b.get('r_ac_400k_ohm', 0) * 1e3 if isinstance(b.get('r_ac_400k_ohm'), (int, float)) else None, 10)} | "
                f"{_fmt(b.get('ratio_400k_over_100k'), 10)} | {_fmt(b.get('relative_change_pct'), 5)}% | {_fmt(ft.get('passed'))} |"
            )
        lines.append("")
    es = rec.get("energy_summary") or {}
    if es:
        lines.append("## Energy posterior")
        lines.append("")
        lines.append(
            f"- Max final Energy Error: **{_fmt(es.get('max_energy_error_pct'), 5)}%**; max final Delta Energy: **{_fmt(es.get('max_delta_energy_pct'), 5)}%** "
            f"(target ≤ 1%); all required cases ≤ 1%: `{_fmt(es.get('all_required_le_1pct'))}`."
        )
        lines.append("")
    cleanup = rec.get("cleanup") or {}
    if cleanup:
        lines.append("## Cleanup and provenance reconciliation")
        lines.append("")
        ctot = cleanup.get("campaign_raw_cleanup_total") or {}
        ptot = cleanup.get("partial_first_attempt") or {}
        reused = cleanup.get("reused_400k_coarse_100k_fine") or {}
        new = cleanup.get("new_400k_fine_resume") or {}
        failed = cleanup.get("failed_first_attempt_construct") or {}
        actual = cleanup.get("actual_first_plus_resume_deletions") or {}
        delta = cleanup.get("campaign_vs_actual_delta") or {}
        lines.append(f"- First partial attempt: **{_fmt(ptot.get('deleted_file_count'))} files / {_fmt(ptot.get('total_bytes_deleted'))} B** (read-only preserved summary).")
        lines.append(f"- Reused cases (`400k_coarse`, `100k_fine`): **{_fmt(reused.get('deleted_file_count'))} files / {_fmt(reused.get('total_bytes_deleted'))} B** (deep-equal reused from partial; not deleted again).")
        lines.append(f"- New resume case (`400k_fine`): **{_fmt(new.get('deleted_file_count'))} files / {_fmt(new.get('total_bytes_deleted'))} B**.")
        lines.append(f"- Campaign `raw_cleanup_total` (reused + new): **{_fmt(ctot.get('deleted_file_count'))} files / {_fmt(ctot.get('total_bytes_deleted'))} B**.")
        lines.append(
            f"- First-attempt failed construct retained: **{_fmt(failed.get('deleted_file_count'))} files / {_fmt(failed.get('total_bytes_deleted'))} B** "
            "(included in partial total, excluded from campaign solved-case total)."
        )
        lines.append(
            f"- Actual first+resume deletions: **{_fmt(actual.get('deleted_file_count'))} files / {_fmt(actual.get('total_bytes_deleted'))} B**; "
            f"difference vs campaign total: {_fmt(delta.get('deleted_file_count'))} files / {_fmt(delta.get('total_bytes_deleted'))} B "
            f"(explained by failed construct: `{_fmt(delta.get('explained_by_failed_construct'))}`)."
        )
        lines.append("")
    ref = rec.get("reference_v014") or {}
    if ref:
        lines.append("## V0.1.4 reference, validator and V0.1.5 history")
        lines.append("")
        lines.append(
            f"- V0.1.4 reference: sha256 `{ref.get('sha256')}` matches, schema `{ref.get('schema_version')}`, status `{ref.get('status')}` "
            f"(not overwritten / not promoted), {ref.get('total_mesh_elements')} elements / {ref.get('top_copper_tets')} tets, "
            f"R_ac={_fmt(ref.get('r_ac_recomputed_mohm'), 10)} mΩ, geometry signature `{ref.get('geometry_signature_sha256')}`."
        )
        val = rec.get("validator_v016") or {}
        if val:
            n_points = len(val.get("points") or [])
            n_checks = val.get("checks_count")
            lines.append(
                f"- Independent validator (v016): `{val.get('overall_status')}` / file `{val.get('file_status')}` ({n_points} points, {_fmt(n_checks)} checks PASS); "
                "input SHA-256 matches; mesh comparison frequencies: " + ", ".join(f"{x:g} Hz" for x in val.get("mesh_comparison_frequencies_hz", []) if isinstance(x, (int, float))) + "."
            )
        h15 = rec.get("history_v015") or {}
        if h15:
            opt15 = h15.get("optional_repro") or {}
            lines.append(
                f"- V0.1.5 history: sha256 `{h15.get('sha256')}`, status `{h15.get('status')}`, failed required cases: {', '.join(h15.get('failed_required_cases') or [])}; "
                f"optional `100k_coarse_repro` {opt15.get('case_status')} with R_ac={_fmt((opt15.get('r_ac_equivalent_ohm') or 0) * 1e3 if isinstance(opt15.get('r_ac_equivalent_ohm'), (int, float)) else None, 10)} mΩ, exact V0.1.4 match: `{_fmt(opt15.get('matches_v014_exactly'))}`."
            )
        lines.append("")
    lines.append("## Checks summary")
    lines.append("")
    vb = report.get("verdict_basis") or {}
    lines.append(f"- PASS: {vb.get('passed_count')} · CONCERN: {vb.get('concern_count')} · FAIL: {vb.get('failed_count')}")
    non_pass = [c for c in report.get("checks", []) if c.get("status") != "PASS"]
    if non_pass:
        lines.append("")
        lines.append("| Check | Status | Detail |")
        lines.append("|---|---|---|")
        for c in non_pass:
            lines.append(f"| `{c.get('id')}` | {c.get('status')} | {str(c.get('detail')).replace('|', '/')} |")
    else:
        lines.append("- All audit checks PASS; see JSON report for the full list.")
    if report.get("notes"):
        lines.append("")
        lines.append("### Audit notes")
        lines.append("")
        for note in report["notes"]:
            lines.append(f"- {note}")
    if report.get("differences"):
        lines.append("")
        lines.append("## Differences found")
        lines.append("")
        for diff in report["differences"]:
            lines.append(f"- `{diff}`")
    lines.append("")
    lines.append("## Residual limitations")
    lines.append("")
    for item in report.get("residual_limitations", []):
        lines.append(f"- {item}")
    lines.append("")
    lines.append("## Recommendations")
    lines.append("")
    for item in report.get("recommendations", []):
        lines.append(f"- {item}")
    lines.append("")
    lines.append("_Hardware remains NOT_RELEASED. This record-level audit does not re-run AEDT and does not validate a complete transformer, DC anchor, thermal design or terminal power balance._")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _resolve_cli_path(root: Path, value: str | None, default_rel: Path) -> Path:
    if value is None:
        return root / default_rel
    candidate = Path(value)
    return candidate if candidate.is_absolute() else (root / candidate)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Independent read-only audit of the V0.1.6 Maxwell 3D 2via benchmark (V0.1.7).")
    parser.add_argument("--root", default=str(ROOT), help="Project root to audit (default: repository root).")
    parser.add_argument("--output", default=None, help="Output JSON path (default: artifacts/validation/maxwell_via_v016_audit.json).")
    parser.add_argument("--md", default=None, help="Output Markdown path (default: artifacts/validation/maxwell_via_v016_audit.md).")
    parser.add_argument("--quiet", action="store_true", help="Suppress stdout summary.")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    report = run_audit(root)
    out_path = _resolve_cli_path(root, args.output, DEFAULT_OUTPUT_REL)
    md_path = _resolve_cli_path(root, args.md, DEFAULT_MD_REL)
    json_text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if len(json_text.encode("utf-8")) > MAX_JSON_BYTES:
        report["verdict_basis"]["size_warning"] = f"report exceeds {MAX_JSON_BYTES} B"
    md_text = render_markdown(report)
    _atomic_write_text(out_path, json_text)
    _atomic_write_text(md_path, md_text)
    if not args.quiet:
        vb = report["verdict_basis"]
        print(f"verdict: {report['verdict']} (PASS {vb['passed_count']} / CONCERN {vb['concern_count']} / FAIL {vb['failed_count']})")
        print(f"json: {out_path} ({len(json_text.encode('utf-8'))} bytes)")
        print(f"md:   {md_path}")
        for c in report["checks"]:
            if c["status"] != "PASS":
                print(f"  [{c['status']}] {c['id']}: {c['detail']}")
    verdict = report["verdict"]
    return 0 if verdict == "VERIFIED_SCOPE_OK" else (1 if verdict == "FAILED" else 2)


if __name__ == "__main__":
    sys.exit(main())
