#!/usr/bin/env python
"""Cross-model AC foil-loss comparison for PlanarMag Design OS (v015).

Reads the existing, already-solved AC loss artifacts (no FEMM or AEDT call is made):

* FEMM 2-D planar AC single-foil probe (10 x 0.5 mm baseline) and foil scan
  (5/10/20 mm x 0.1/0.35/0.5 mm x 100/400 kHz, 18 cases);
* FEMM 2-D AC cross-check cases that use the 20 mm depth / 58 MS/m geometry;
* Maxwell 3-D single copper block (20 x 5 x 0.5 mm, 1/10/100/400 kHz);
* Maxwell 3-D two coupled foils (20 x 5 x 0.5 mm each, 0.2 mm gap, 100/400 kHz);
* optional v015 studies (registered and summarised when present, otherwise
  reported as ``NOT_AVAILABLE`` without raising).

The report separates:

1. geometry-matched FEMM-vs-Maxwell comparison points (same frequency, foil count,
   field-boundary topology, width, thickness, current-direction length, gap,
   conductivity and peak-current convention) with FEMM-vs-Maxwell relative
   differences and independently recomputed 1-D references;
2. non-comparable pairs, explicitly marked ``comparable=False`` with reasons and
   excluded from matched statistics;
3. the 1-D applicability range of the 18-case foil scan (relative deviation vs
   the two-sided symmetric slab and vs one-sided Dowell m=1, grouped by width,
   thickness and frequency, plus how many 2-D points fall outside the 1-D
   bracket).

All 1-D numbers are recomputed from the saved geometry/frequency/resistivity using
``planarmag.analytical.eddy`` and ``planarmag.solvers.dowell.engine`` functions;
values stored in the source JSONs are only used for consistency cross-checks.

Outputs (default): ``artifacts/validation/ac_model_comparison_v015.json`` (<300 KB)
and ``.md``.  Hardware remains NOT_RELEASED; this script does not re-grade any
solver record.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import skin_depth  # noqa: E402
from planarmag.analytical.eddy import slab_ac_resistance_factor  # noqa: E402
from planarmag.core.io import sha256_file, write_json, write_text  # noqa: E402
from planarmag.solvers.dowell.engine import dowell_foil_factor, foil_layer_loss  # noqa: E402

SCHEMA = "ac_model_comparison_v015"
SCHEMA_VERSION = "1.0"
RECORD_TYPE = "auxiliary_cross_model_comparison"
KIND = "femm2d_vs_maxwell3d_vs_1d_ac_foil_loss_comparison"
HARDWARE_RELEASE_STATUS = "NOT_RELEASED"

DEFAULT_JSON = ROOT / "artifacts" / "validation" / "ac_model_comparison_v015.json"
DEFAULT_MD = ROOT / "artifacts" / "validation" / "ac_model_comparison_v015.md"
MAX_JSON_BYTES = 300 * 1024

# Required saved inputs.  The cross-check lives under artifacts/maxwell_v012 in
# this repository; the second candidate path is accepted for forward compatibility.
REQUIRED_INPUTS: dict[str, tuple[str, ...]] = {
    "femm_ac_probe": ("artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json",),
    "foil_scan_v014": ("artifacts/data_factory/femm_ac_probe/foil_scan_v014.json",),
    "maxwell_block_3d": ("artifacts/maxwell_v012/maxwell_3d_block_eddy.json",),
    "maxwell_two_foils_3d": ("artifacts/maxwell_v012/maxwell_3d_two_foils.json",),
    "ac_crosscheck_femm2d": (
        "artifacts/maxwell_v012/ac_crosscheck_femm2d.json",
        "artifacts/data_factory/femm_ac_probe/ac_crosscheck_femm2d.json",
    ),
}

OPTIONAL_FILES: dict[str, str] = {
    "two_foil_proximity_v015": "artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json",
    "mesh_convergence_v015": "artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json",
    "multilayer_scan_v015": "artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json",
    "airbox_sensitivity_v015": "artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json",
}
OPTIONAL_DIRS: dict[str, str] = {
    "maxwell_via3d_validation": "artifacts/maxwell_via3d_validation",
}

FIELD_ISOLATED = "isolated_single_foil_two_sided_field"
FIELD_COUPLED_PAIR = "coupled_foil_pair_single_sided_field"
TIER_FEMM = "L2_FEMM_2D_AC"
TIER_MAXWELL = "L3_MAXWELL_3D_LIVE"

# Geometry-matched tolerances: dimensions must agree to 1e-9 relative.
# Conductivity uses 1e-3 relative: the v015 two-foil FEMM run uses 58.00464 MS/m
# (rho 1.724e-8) vs Maxwell 58 MS/m, a 0.008% difference treated as the same
# copper (its R_dc/R_ac effect is still reported as a diff); the foil-scan
# 58.00464 MS/m vs 58 MS/m is already excluded by its 1000 mm vs 20 mm length.
DIM_REL_TOL = 1e-9
DIM_ABS_TOL_MM = 1e-9
SIGMA_REL_TOL = 1e-3
CURRENT_REL_TOL = 1e-9
FREQ_ABS_TOL_HZ = 1e-3


# ---------------------------------------------------------------------------
# Small numeric / serialization helpers
# ---------------------------------------------------------------------------


def rel_diff(a: float | None, b: float | None) -> float:
    """Signed relative difference ``(a - b) / b``; NaN when undefined."""
    if a is None or b is None:
        return float("nan")
    try:
        fa, fb = float(a), float(b)
    except (TypeError, ValueError):
        return float("nan")
    if not (math.isfinite(fa) and math.isfinite(fb)) or fb == 0.0:
        return float("nan")
    return (fa - fb) / fb


def _finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))


def _num(x: Any) -> float | None:
    return float(x) if _finite(x) else None


def _isclose(a: float | None, b: float | None, *, rel: float = DIM_REL_TOL, abs_tol: float = 0.0) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return math.isclose(float(a), float(b), rel_tol=rel, abs_tol=abs_tol)


def _fmt_geom(x: float | None, unit: str = "mm") -> str:
    if x is None:
        return "n/a"
    return f"{float(x):g} {unit}"


def _freq_label(freq_hz: float) -> str:
    return f"{float(freq_hz) / 1e3:g} kHz"


def _key_num(x: float) -> str:
    return f"{float(x):g}"


# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------


def _resolve_required_path(root: Path, candidates: Sequence[str]) -> tuple[str, Path, bool]:
    for rel in candidates:
        p = root / rel
        if p.exists():
            return rel, p, True
    first = candidates[0]
    return first, root / first, False


def _doc_status(doc: Any) -> Any:
    if not isinstance(doc, Mapping):
        return None
    for key in ("status", "status_label"):
        if isinstance(doc.get(key), str):
            return doc[key]
    return None


def load_required_documents(
    root: str | Path,
) -> tuple[dict[str, Any | None], dict[str, Any]]:
    """Load the required JSON documents (read-only).  Missing files are tolerated."""
    root = Path(root)
    docs: dict[str, Any | None] = {}
    entries: dict[str, Any] = {}
    for key, candidates in REQUIRED_INPUTS.items():
        rel, path, exists = _resolve_required_path(root, candidates)
        entry: dict[str, Any] = {
            "path": rel,
            "required": True,
            "exists": exists,
        }
        doc: Any | None = None
        if not exists:
            entry["status"] = "NOT_AVAILABLE"
            entry["error"] = None
        else:
            entry["bytes"] = int(path.stat().st_size)
            entry["sha256_before"] = sha256_file(path)
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
                entry["status"] = "AVAILABLE"
            except Exception as exc:  # corrupted input is recorded, not hidden
                entry["status"] = "PARSE_ERROR"
                entry["error"] = f"{type(exc).__name__}: {exc}"
            entry["document_status"] = _doc_status(doc)
        docs[key] = doc if isinstance(doc, Mapping) else None
        entries[key] = entry
    return docs, entries


_SKIP_SUMMARY_KEY_PARTS = (
    "raw_cleanup",
    "artifacts_written",
    "timings",
    "temp_root",
    "run_dir",
    "path",
    "workdir",
)


def _flatten_summary_scalars(
    obj: Any, prefix: str = "", *, depth: int = 0, out: dict[str, Any] | None = None, max_items: int = 32
) -> dict[str, Any]:
    """Flatten numeric/boolean/string summary fields to a compact JSON-safe digest."""
    if out is None:
        out = {}
    if len(out) >= max_items or depth > 2:
        return out
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if len(out) >= max_items:
                break
            key_l = str(k).lower()
            if any(part in key_l for part in _SKIP_SUMMARY_KEY_PARTS):
                continue
            key = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, (bool, str)) or v is None:
                out[key] = (v[:180] + "…") if isinstance(v, str) and len(v) > 180 else v
            elif _finite(v):
                out[key] = float(v)
            elif isinstance(v, Mapping):
                _flatten_summary_scalars(v, key, depth=depth + 1, out=out, max_items=max_items)
            elif isinstance(v, list) and 0 < len(v) <= 8 and all(isinstance(x, (int, float, bool)) for x in v):
                out[key] = list(v)
    return out


def _summarize_optional_doc(doc: Any) -> dict[str, Any]:
    """Schema-tolerant compact digest of an optional v015 artifact."""
    if not isinstance(doc, Mapping):
        return {"document_type": type(doc).__name__}
    digest: dict[str, Any] = {"top_level_keys": sorted(str(k) for k in doc.keys())[:40]}
    for key in (
        "status",
        "schema",
        "schema_version",
        "kind",
        "scan_id",
        "study_id",
        "benchmark_id",
        "record_id",
        "run_id",
        "record_type",
        "verified_live",
        "verified_live_benchmark",
        "campaign_complete",
        "is_solver_result",
        "has_live_loss_result",
        "hardware_release_status",
        "source_tier",
    ):
        if key in doc and isinstance(doc[key], (str, int, float, bool)):
            digest[key] = doc[key]
    counts: dict[str, int] = {}
    for key in ("cases", "results", "points", "rows", "samples", "files", "steps", "records"):
        val = doc.get(key)
        if isinstance(val, list):
            counts[key] = len(val)
            if val and isinstance(val[0], Mapping):
                digest.setdefault("record_keys", sorted(str(k) for k in val[0].keys())[:24])
                flags = {}
                flags["solved_true"] = sum(1 for r in val if isinstance(r, Mapping) and r.get("solved") is True)
                flags["passed_true"] = sum(1 for r in val if isinstance(r, Mapping) and r.get("passed") is True)
                if any(flags.values()):
                    digest["record_flag_counts"] = flags
    if counts:
        digest["record_counts"] = counts
    if isinstance(doc.get("summary"), Mapping):
        digest["summary_scalars"] = _flatten_summary_scalars(doc["summary"])
    return digest


def _inspect_optional_file(path: Path, rel: str) -> dict[str, Any]:
    entry: dict[str, Any] = {"path": rel, "optional": True, "kind": "file"}
    if not path.exists():
        entry["status"] = "NOT_AVAILABLE"
        return entry
    entry["exists"] = True
    entry["bytes"] = int(path.stat().st_size)
    entry["sha256"] = sha256_file(path)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        entry["status"] = "PARSE_ERROR"
        entry["error"] = f"{type(exc).__name__}: {exc}"
        return entry
    entry["status"] = "AVAILABLE"
    entry["digest"] = _summarize_optional_doc(doc)
    return entry


def _inspect_optional_dir(path: Path, rel: str) -> dict[str, Any]:
    entry: dict[str, Any] = {"path": rel, "optional": True, "kind": "directory"}
    if not path.exists() or not path.is_dir():
        entry["status"] = "NOT_AVAILABLE"
        return entry
    entry["exists"] = True
    files = sorted(p for p in path.rglob("*") if p.is_file())
    entry["file_count"] = len(files)
    if not files:
        entry["status"] = "AVAILABLE_EMPTY"
        entry["files"] = []
        return entry
    entry["status"] = "AVAILABLE"
    digests = []
    for p in files[:24]:
        rel_file = p.relative_to(path).as_posix()
        item: dict[str, Any] = {
            "relative_path": rel_file,
            "bytes": int(p.stat().st_size),
            "sha256": sha256_file(p),
        }
        if p.suffix.lower() == ".json":
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
                item["digest"] = _summarize_optional_doc(doc)
            except Exception as exc:
                item["parse_error"] = f"{type(exc).__name__}: {exc}"
        digests.append(item)
    entry["files"] = digests
    if len(files) > 24:
        entry["files_truncated"] = True
    return entry


def inspect_optional_inputs(root: str | Path) -> dict[str, Any]:
    """Inspect optional v015 studies; absent paths become ``NOT_AVAILABLE``."""
    root = Path(root)
    entries: dict[str, Any] = {}
    for key, rel in OPTIONAL_FILES.items():
        entries[key] = _inspect_optional_file(root / rel, rel)
    for key, rel in OPTIONAL_DIRS.items():
        entries[key] = _inspect_optional_dir(root / rel, rel)
    missing = [key for key, e in entries.items() if e.get("status") == "NOT_AVAILABLE"]
    return {
        "entries": entries,
        "available": [k for k, e in entries.items() if e.get("status") != "NOT_AVAILABLE"],
        "missing": missing,
        "all_available": len(missing) == 0,
    }


def load_optional_documents(root: str | Path) -> dict[str, Any | None]:
    """Load optional v015 JSON documents (read-only); absent/invalid -> None."""
    root = Path(root)
    out: dict[str, Any | None] = {}
    for key, rel in OPTIONAL_FILES.items():
        path = root / rel
        if not path.exists():
            out[key] = None
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            doc = None
        out[key] = doc if isinstance(doc, Mapping) else None
    return out


# ---------------------------------------------------------------------------
# 1-D reference recomputation (L0 analytical.eddy / L1 Dowell; never hard-copied)
# ---------------------------------------------------------------------------


def one_d_reference(
    thickness_m: float,
    frequency_hz: float,
    rho_ohm_m: float,
    mu_r: float = 1.0,
    *,
    width_m: float | None = None,
    current_peak_a: float = 1.0,
) -> dict[str, Any]:
    """Recompute 1-D slab factors from geometry / frequency / resistivity.

    * Two-sided symmetric slab (isolated foil with H = -/+ K/2 on its faces):
      ``F_R = Re[(z/2) coth(z/2)]`` with ``z = (1+j) t/delta``.  This identity
      equals the one-sided Dowell m=1 factor evaluated at ``t/2``, so it is
      obtained from ``analytical.eddy.slab_ac_resistance_factor(t/2, f, rho)``
      and cross-checked against ``dowell_foil_factor(t/2, f, 1, rho)``.
    * One-sided Dowell m=1:
      ``F_R = Re[z coth(z)] = dowell_foil_factor(t, f, 1, rho)``, cross-checked
      against ``slab_ac_resistance_factor(t, f, rho)``.
    * Optional layer-resolved 1-D cross-check: ``dowell.engine.foil_layer_loss``
      with boundary H = -/+ I/(2 w) (peak amplitudes).
    """
    t = float(thickness_m)
    f = float(frequency_hz)
    rho = float(rho_ohm_m)
    mu = float(mu_r)
    delta_m = skin_depth(f, rho, mu)
    delta = t / delta_m
    fr_sym = float(slab_ac_resistance_factor(t / 2.0, f, rho, mu))
    fr_sym_dowell_half = float(dowell_foil_factor(t / 2.0, f, 1, rho, mu))
    fr_dowell = float(dowell_foil_factor(t, f, 1, rho, mu))
    fr_eddy_one_sided = float(slab_ac_resistance_factor(t, f, rho, mu))
    out: dict[str, Any] = {
        "formula_two_sided_symmetric": "Re[(z/2)*coth(z/2)] = slab_ac_resistance_factor(t/2, f, rho, mu_r)",
        "formula_one_sided_dowell_m1": "Re[z*coth(z)] = dowell_foil_factor(t, f, m_layers=1, rho, mu_r)",
        "skin_depth_m": float(delta_m),
        "penetration_ratio_delta": float(delta),
        "two_sided_symmetric_f_r": fr_sym,
        "two_sided_symmetric_dowell_half_thickness_f_r": fr_sym_dowell_half,
        "one_sided_dowell_m1_f_r": fr_dowell,
        "one_sided_eddy_slab_f_r": fr_eddy_one_sided,
        "two_sided_eddy_vs_dowell_half_rel_diff": _num(rel_diff(fr_sym, fr_sym_dowell_half)),
        "one_sided_eddy_vs_dowell_rel_diff": _num(rel_diff(fr_eddy_one_sided, fr_dowell)),
        "two_sided_layer_solver_f_r": None,
        "two_sided_layer_vs_closed_form_rel_diff": None,
    }
    if width_m is not None and float(width_m) > 0.0 and float(current_peak_a) > 0.0:
        h_peak = 0.5 * float(current_peak_a) / float(width_m)
        p_layer_per_m = foil_layer_loss(t, float(width_m), f, -h_peak, +h_peak, rho_ohm_m=rho, mu_r=mu)
        # p_layer uses peak boundary H, so it equals 2 * time-average loss; R_ac = p_layer / I_peak^2.
        # R_dc per unit length = rho / (w * t); cancelling depth gives F_R = p_layer * w * t / (I^2 * rho).
        fr_layer = p_layer_per_m * float(width_m) * t / (float(current_peak_a) ** 2 * rho)
        out["two_sided_layer_solver_f_r"] = float(fr_layer)
        out["two_sided_layer_vs_closed_form_rel_diff"] = _num(rel_diff(fr_layer, fr_sym))
    return out


# ---------------------------------------------------------------------------
# Model loaders (pure functions of already-loaded JSON documents)
# ---------------------------------------------------------------------------


def _femm_point(
    *,
    source: str,
    case_id: str,
    width_mm: float,
    thickness_mm: float,
    depth_mm: float,
    rho_ohm_m: float,
    frequency_hz: float,
    r_ac_ohm: float,
    r_dc_ohm: float,
    current_peak_a: float = 1.0,
    mu_r: float = 1.0,
    mesh_copper_mm: float | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    sigma = 1.0 / rho_ohm_m
    r_ac_over_r_dc = r_ac_ohm / r_dc_ohm
    point: dict[str, Any] = {
        "source": source,
        "case_id": case_id,
        "source_tier": TIER_FEMM,
        "foil_count": 1,
        "field_boundary": FIELD_ISOLATED,
        "topology": "single_isolated_foil_2d_extrusion",
        "width_mm": float(width_mm),
        "thickness_mm": float(thickness_mm),
        "length_mm": float(depth_mm),
        "depth_mm": float(depth_mm),
        "gap_mm": None,
        "rho_ohm_m": float(rho_ohm_m),
        "sigma_s_per_m": float(sigma),
        "mu_r": float(mu_r),
        "current_peak_a": float(current_peak_a),
        "frequency_hz": float(frequency_hz),
        "r_dc_ohm": float(r_dc_ohm),
        "r_ac_ohm": float(r_ac_ohm),
        "r_ac_over_r_dc": float(r_ac_over_r_dc),
        "mesh_copper_mm": None if mesh_copper_mm is None else float(mesh_copper_mm),
    }
    if extra:
        point.update(dict(extra))
    return point


def load_femm_probe(doc: Mapping[str, Any] | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Load the V0.1.3 single-foil probe (10 x 0.5 mm, depth 1 m, fine 100/400 kHz)."""
    meta: dict[str, Any] = {"available": False, "excluded_case_ids": []}
    if not doc:
        return [], meta
    spec = doc["model"]["spec"]
    rho = float(spec["rho_ohm_m"])
    mu_r = float(spec.get("mu_r", 1.0))
    width_m = float(spec["width_m"])
    thickness_m = float(spec["thickness_m"])
    depth_m = float(spec["depth_m"])
    current_peak = float(spec.get("current_peak_a", 1.0))
    r_dc_calc = rho * depth_m / (width_m * thickness_m)
    fine_mesh_mm = float(spec["mesh_copper_m"]) * 1e3 if "mesh_copper_m" in spec else None
    points: list[dict[str, Any]] = []
    for case in doc.get("cases", []):
        f = float(case["frequency_hz"])
        cid = str(case["case_id"])
        if f <= 0.0:
            meta["excluded_case_ids"].append(cid)
            continue
        mesh_mm = float(case.get("mesh_copper_mm", fine_mesh_mm if fine_mesh_mm is not None else 0.0))
        if fine_mesh_mm is not None and abs(mesh_mm - fine_mesh_mm) > 1e-9:
            meta["excluded_case_ids"].append(cid)
            continue
        r_ac = float(case["impedance"]["re_ohm"])
        cur = case.get("circuit", {}).get("current")
        volt = case.get("circuit", {}).get("voltage")
        r_ac_circuit = None
        if isinstance(cur, Mapping) and isinstance(volt, Mapping):
            cur_c = complex(float(cur["re"]), float(cur["im"]))
            volt_c = complex(float(volt["re"]), float(volt["im"]))
            if abs(cur_c) > 0.0:
                r_ac_circuit = (volt_c / cur_c).real
        reported_ratio = case.get("r_ac_over_r_dc")
        r_dc_reported = (doc.get("model", {}).get("derived", {}) or {}).get("r_dc_analytic_ohm")
        points.append(
            _femm_point(
                source="femm_ac_probe",
                case_id=cid,
                width_mm=width_m * 1e3,
                thickness_mm=thickness_m * 1e3,
                depth_mm=depth_m * 1e3,
                rho_ohm_m=rho,
                frequency_hz=f,
                r_ac_ohm=r_ac,
                r_dc_ohm=r_dc_calc,
                current_peak_a=current_peak,
                mu_r=mu_r,
                mesh_copper_mm=mesh_mm,
                extra={
                    "r_dc_reported_ohm": _num(r_dc_reported),
                    "r_ac_over_r_dc_reported": _num(reported_ratio),
                    "r_ac_from_circuit_v_over_i_ohm": _num(r_ac_circuit),
                    "r_dc_formula": "rho*depth/(width*thickness)",
                },
            )
        )
    meta.update(
        {
            "available": True,
            "tier": doc.get("solver", {}).get("tier_tag"),
            "record_status": _doc_status(doc),
            "n_fine_ac_points": len(points),
            "excluded_case_ids": sorted(meta["excluded_case_ids"]),
        }
    )
    points.sort(key=lambda p: (p["frequency_hz"], p["case_id"]))
    return points, meta


def load_foil_scan(doc: Mapping[str, Any] | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Load the 18-case single-foil FEMM scan (5/10/20 mm x 0.1/0.35/0.5 mm x 100/400 kHz)."""
    meta: dict[str, Any] = {"available": False}
    if not doc:
        return [], meta
    model = doc["metadata"]["model"]
    material = model.get("material", {})
    rho = float(material["rho_ohm_m"])
    mu_r = float(material.get("mu_r", 1.0))
    depth_m = float(model.get("geometry", {}).get("depth_m", model.get("settings", {}).get("depth_m", 1.0)))
    current_peak = float(model.get("excitation", {}).get("current_peak_a", 1.0))
    points: list[dict[str, Any]] = []
    for case in doc.get("cases", []):
        if case.get("solved") is False:
            continue
        w_m = float(case.get("width_m", float(case["width_mm"]) * 1e-3))
        t_m = float(case.get("thickness_m", float(case["thickness_mm"]) * 1e-3))
        f = float(case["frequency_hz"])
        r_dc_calc = rho * depth_m / (w_m * t_m)
        r_ac = float(case["r_ac_ohm"])
        one_d = case.get("one_d", {}) if isinstance(case.get("one_d"), Mapping) else {}
        points.append(
            _femm_point(
                source="foil_scan_v014",
                case_id=str(case["case_id"]),
                width_mm=w_m * 1e3,
                thickness_mm=t_m * 1e3,
                depth_mm=depth_m * 1e3,
                rho_ohm_m=rho,
                frequency_hz=f,
                r_ac_ohm=r_ac,
                r_dc_ohm=r_dc_calc,
                current_peak_a=current_peak,
                mu_r=mu_r,
                mesh_copper_mm=_num(case.get("mesh_copper_mm")),
                extra={
                    "r_dc_reported_ohm": _num(case.get("r_dc_ohm")),
                    "r_ac_over_r_dc_reported": _num(case.get("r_ac_over_r_dc")),
                    "reported_one_d": {
                        "f_r_symmetric_slab": _num(one_d.get("f_r_symmetric_slab")),
                        "f_r_dowell_m1": _num(one_d.get("f_r_dowell_m1")),
                        "rel_diff_vs_symmetric_slab": _num(one_d.get("rel_diff_vs_symmetric_slab")),
                        "rel_diff_vs_dowell_m1": _num(one_d.get("rel_diff_vs_dowell_m1")),
                        "between_1d_brackets": one_d.get("between_1d_brackets"),
                    },
                },
            )
        )
    meta.update(
        {
            "available": True,
            "tier": doc.get("metadata", {}).get("solver", {}).get("tier_tag"),
            "record_status": _doc_status(doc),
            "n_points": len(points),
            "widths_mm": sorted({p["width_mm"] for p in points}),
            "thicknesses_mm": sorted({p["thickness_mm"] for p in points}),
            "frequencies_khz": sorted({p["frequency_hz"] / 1e3 for p in points}),
        }
    )
    points.sort(key=lambda p: (p["width_mm"], p["thickness_mm"], p["frequency_hz"]))
    return points, meta


def load_ac_crosscheck(doc: Mapping[str, Any] | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Load fine-mesh AC cases of the FEMM 2-D cross-check (coarse/DC excluded)."""
    meta: dict[str, Any] = {"available": False, "excluded_case_ids": []}
    if not doc:
        return [], meta
    specs = doc.get("specs", {})
    points: list[dict[str, Any]] = []
    for case in doc.get("femm_cases", []):
        cid = str(case["case_id"])
        f = float(case["frequency_hz"])
        if f <= 0.0:
            meta["excluded_case_ids"].append(cid)
            continue
        spec = specs.get(case.get("spec_key"), {})
        mesh_spec = spec.get("mesh_copper_mm")
        mesh_case = float(case.get("mesh_copper_mm", mesh_spec if mesh_spec is not None else 0.0))
        if mesh_spec is not None and abs(mesh_case - float(mesh_spec)) > 1e-9:
            meta["excluded_case_ids"].append(cid)
            continue
        geom = case.get("geometry_mm", {})
        width_mm = float(geom.get("width_mm", spec.get("width_mm")))
        thickness_mm = float(geom.get("thickness_mm", spec.get("thickness_mm")))
        if "depth_mm" in geom:
            depth_mm = float(geom["depth_mm"])
        else:
            depth_mm = float(spec["depth_m"]) * 1e3
        rho = float(case.get("rho_ohm_m", spec["rho_ohm_m"]))
        current_peak = float(spec.get("current_peak_a", 1.0))
        r_dc_calc = rho * (depth_mm * 1e-3) / ((width_mm * 1e-3) * (thickness_mm * 1e-3))
        r_ac = float(case["impedance"]["re_ohm"])
        r_ac_circuit = None
        cur = case.get("circuit", {}).get("current")
        volt = case.get("circuit", {}).get("voltage")
        if isinstance(cur, Mapping) and isinstance(volt, Mapping):
            cur_c = complex(float(cur["re"]), float(cur["im"]))
            volt_c = complex(float(volt["re"]), float(volt["im"]))
            if abs(cur_c) > 0.0:
                r_ac_circuit = (volt_c / cur_c).real
        points.append(
            _femm_point(
                source="ac_crosscheck_femm2d",
                case_id=cid,
                width_mm=width_mm,
                thickness_mm=thickness_mm,
                depth_mm=depth_mm,
                rho_ohm_m=rho,
                frequency_hz=f,
                r_ac_ohm=r_ac,
                r_dc_ohm=r_dc_calc,
                current_peak_a=current_peak,
                mu_r=1.0,
                mesh_copper_mm=mesh_case,
                extra={
                    "spec_key": case.get("spec_key"),
                    "r_dc_reported_ohm": _num(case.get("r_dc_analytic_ohm")),
                    "r_ac_over_r_dc_reported": _num(case.get("r_ac_over_r_dc")),
                    "r_ac_from_circuit_v_over_i_ohm": _num(r_ac_circuit),
                },
            )
        )
    meta.update(
        {
            "available": True,
            "tier": "L2_FEMM_2D_AC_CROSSCHECK",
            "record_status": _doc_status(doc),
            "record_type": doc.get("record_type"),
            "n_fine_ac_points": len(points),
            "excluded_case_ids": sorted(meta["excluded_case_ids"]),
        }
    )
    points.sort(key=lambda p: (p["frequency_hz"], p["case_id"]))
    return points, meta


def load_femm_two_foil_proximity(doc: Mapping[str, Any] | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Load the optional v015 FEMM 2-D two-foil proximity study (canonical fine AC cases).

    The saved study contains six cases: DC, 100 kHz fine, 400 kHz fine, 400 kHz
    coarse-mesh, 400 kHz depth-1m and 400 kHz wide-box variants.  Only the
    canonical fine AC cases at the baseline geometry (5 x 0.5 mm foils, 0.2 mm
    gap, 20 mm depth, 58.00464 MS/m) enter cross-model pairing; the other cases
    are recorded in ``excluded_case_details`` as study variants.
    """
    meta: dict[str, Any] = {"available": False}
    if not doc:
        return [], meta
    model = doc.get("model")
    spec = model.get("spec") if isinstance(model, Mapping) else None
    if not isinstance(spec, Mapping) or not isinstance(doc.get("cases"), list):
        meta.update(
            {
                "available": False,
                "status": "UNRECOGNIZED_SCHEMA",
                "record_status": _doc_status(doc),
                "note": "optional two-foil file present but missing model.spec/cases; no points extracted and no error raised",
            }
        )
        return [], meta
    width_mm = float(spec["width_m"]) * 1e3
    thickness_mm = float(spec["thickness_m"]) * 1e3
    gap_mm = float(spec["gap_m"]) * 1e3
    depth_mm_ref = float(spec["depth_m"]) * 1e3
    box_x_ref = float(spec["box_half_x_m"]) * 1e3
    box_y_ref = float(spec["box_half_y_m"]) * 1e3
    fine_mesh_mm = float(spec["mesh_copper_m"]) * 1e3
    current_peak = float(spec.get("current_peak_a", 1.0))
    points: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for case in doc.get("cases", []):
        cid = str(case["case_id"])
        f = float(case["frequency_hz"])
        geom = case.get("geometry_mm", {})
        c_width = float(geom.get("foil_width_x_mm", spec["width_m"] * 1e3))
        c_thickness = float(geom.get("foil_thickness_y_mm", spec["thickness_m"] * 1e3))
        c_gap = float(geom.get("gap_y_mm", spec["gap_m"] * 1e3))
        c_depth = float(geom.get("depth_mm", case.get("depth_mm", depth_mm_ref)))
        c_mesh = float(case.get("mesh_copper_mm", fine_mesh_mm))
        c_box_x = float(case.get("box_half_x_mm", box_x_ref))
        c_box_y = float(case.get("box_half_y_mm", box_y_ref))
        reason = None
        if f <= 0.0:
            reason = "dc_anchor_case"
        elif abs(c_mesh - fine_mesh_mm) > 1e-9:
            reason = "coarse_mesh_variant"
        elif abs(c_depth - depth_mm_ref) > 1e-9:
            reason = "depth_check_variant"
        elif abs(c_box_x - box_x_ref) > 1e-9 or abs(c_box_y - box_y_ref) > 1e-9:
            reason = "wide_box_variant"
        elif (
            abs(c_width - width_mm) > 1e-9
            or abs(c_thickness - thickness_mm) > 1e-9
            or abs(c_gap - gap_mm) > 1e-9
        ):
            reason = "nonbaseline_geometry_variant"
        if reason is not None:
            excluded.append(
                {
                    "case_id": cid,
                    "frequency_hz": f,
                    "reason": reason,
                    "mesh_copper_mm": c_mesh,
                    "depth_mm": c_depth,
                    "box_half_x_mm": c_box_x,
                    "box_half_y_mm": c_box_y,
                }
            )
            continue
        rho = float(case.get("rho_ohm_m", spec["rho_ohm_m"]))
        mu_r = float(spec.get("mu_r", 1.0))
        circuits = case.get("circuits", {})
        r_foils: list[float] = []
        for cname in ("foil_1", "foil_2"):
            circ = circuits.get(cname)
            if not isinstance(circ, Mapping):
                raise ValueError(f"{cid}: missing circuit {cname}")
            cur = circ["current"]
            volt = circ["voltage"]
            i_c = complex(float(cur["re"]), float(cur["im"]))
            v_c = complex(float(volt["re"]), float(volt["im"]))
            if abs(i_c) == 0.0:
                raise ValueError(f"{cid}: zero current in {cname}")
            r_foils.append((v_c / i_c).real)
        r_ac_mean = 0.5 * (r_foils[0] + r_foils[1])
        r_dc_foil = rho * (c_depth * 1e-3) / ((c_width * 1e-3) * (c_thickness * 1e-3))
        totals = case.get("totals", {}) if isinstance(case.get("totals"), Mapping) else {}
        point = _femm_point(
            source="two_foil_proximity_v015",
            case_id=cid,
            width_mm=c_width,
            thickness_mm=c_thickness,
            depth_mm=c_depth,
            rho_ohm_m=rho,
            frequency_hz=f,
            r_ac_ohm=r_ac_mean,
            r_dc_ohm=r_dc_foil,
            current_peak_a=current_peak,
            mu_r=mu_r,
            mesh_copper_mm=c_mesh,
            extra={
                "r_ac_foil_1_ohm": float(r_foils[0]),
                "r_ac_foil_2_ohm": float(r_foils[1]),
                "r_ac_total_ohm": float(2.0 * r_ac_mean),
                "r_dc_total_ohm": float(2.0 * r_dc_foil),
                "foil_resistance_asymmetry_rel": _num(abs(r_foils[0] - r_foils[1]) / r_ac_mean),
                "r_dc_reported_ohm": _num(totals.get("r_dc_analytic_per_foil_ohm")),
                "r_ac_mean_reported_ohm": _num(totals.get("r_ac_mean_per_foil_ohm")),
                "r_ac_over_r_dc_reported": _num(totals.get("r_ac_over_r_dc_mean_per_foil")),
                "box_half_x_mm": c_box_x,
                "box_half_y_mm": c_box_y,
            },
        )
        point.update(
            {
                "foil_count": 2,
                "field_boundary": FIELD_COUPLED_PAIR,
                "topology": "two_coupled_foils_2d_extrusion_opposite_currents",
                "gap_mm": float(c_gap),
                "per_foil": True,
                "opposite_currents": True,
                "per_foil_note": "per-foil R_ac = arithmetic mean of Re(V/I) of the two prescribed +1 A / -1 A peak series circuits; foils are mirror-symmetric (asymmetry recorded)",
            }
        )
        points.append(point)
    checks = doc.get("validation_checks") or []
    gating_checks = [c for c in checks if isinstance(c, Mapping) and c.get("gating", True)]
    meta.update(
        {
            "available": True,
            "tier": "L2_FEMM_2D_AC_TWO_FOIL_OPTIONAL",
            "record_status": _doc_status(doc),
            "record_id": doc.get("record_id"),
            "kind": doc.get("kind"),
            "n_canonical_ac_points": len(points),
            "canonical_case_ids": [p["case_id"] for p in points],
            "excluded_case_details": excluded,
            "geometry_mm": {
                "foil_count": 2,
                "width_mm": width_mm,
                "thickness_mm": thickness_mm,
                "gap_mm": gap_mm,
                "depth_mm": depth_mm_ref,
            },
            "sigma_s_per_m": float(1.0 / float(spec["rho_ohm_m"])),
            "validation_checks_total": len(checks),
            "validation_checks_gating": len(gating_checks),
            "validation_checks_all_passed": bool(gating_checks) and all(bool(c.get("passed")) for c in gating_checks),
        }
    )
    points.sort(key=lambda p: p["frequency_hz"])
    return points, meta


def _maxwell_point(
    *,
    source: str,
    case_id: str,
    foil_count: int,
    field_boundary: str,
    topology: str,
    width_mm: float,
    thickness_mm: float,
    length_mm: float,
    gap_mm: float | None,
    sigma_s_per_m: float,
    frequency_hz: float,
    r_ac_ohm: float,
    r_dc_ohm: float,
    current_peak_a: float,
    record_status: Any,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    point: dict[str, Any] = {
        "source": source,
        "case_id": case_id,
        "source_tier": TIER_MAXWELL,
        "foil_count": int(foil_count),
        "field_boundary": field_boundary,
        "topology": topology,
        "width_mm": float(width_mm),
        "thickness_mm": float(thickness_mm),
        "length_mm": float(length_mm),
        "gap_mm": None if gap_mm is None else float(gap_mm),
        "sigma_s_per_m": float(sigma_s_per_m),
        "rho_ohm_m": float(1.0 / sigma_s_per_m),
        "mu_r": 1.0,
        "current_peak_a": float(current_peak_a),
        "frequency_hz": float(frequency_hz),
        "r_dc_ohm": float(r_dc_ohm),
        "r_ac_ohm": float(r_ac_ohm),
        "r_ac_over_r_dc": float(r_ac_ohm / r_dc_ohm),
        "record_status": record_status,
    }
    if extra:
        point.update(dict(extra))
    return point


def load_maxwell_block(doc: Mapping[str, Any] | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Load the Maxwell 3-D single copper block (20 x 5 x 0.5 mm, sigma 58 MS/m)."""
    meta: dict[str, Any] = {"available": False}
    if not doc:
        return [], meta
    model = doc["model"]
    conductors = model["conductors"]
    if len(conductors) != 1:
        raise ValueError(f"single-block document must have 1 conductor, got {len(conductors)}")
    cond = conductors[0]
    sx, sy, sz = (float(v) for v in cond["size_mm"])
    direction = str(cond.get("current_direction", "+x")).lower()
    if not direction.endswith("x"):
        raise ValueError(f"single-block current direction must be +/-x, got {direction}")
    length_mm, width_mm, thickness_mm = sx, sy, sz
    sigma = model.get("sigma_s_per_m")
    if sigma is None:
        sigma = model["material"]["conductivity_s_per_m_readback"]
    sigma = float(sigma)
    rho = 1.0 / sigma
    current_a = float(doc.get("current_a", 1.0))
    r_dc_calc = rho * (length_mm * 1e-3) / ((width_mm * 1e-3) * (thickness_mm * 1e-3))
    r_dc_reported = _num(doc.get("r_dc_uniform_single_conductor_ohm"))
    conv = str(doc.get("excitation", {}).get("amplitude_convention", "peak"))
    points: list[dict[str, Any]] = []
    for row in doc.get("results", []):
        f = float(row["frequency_hz"])
        p_raw = float(row["raw_solid_loss_w"])
        if conv == "peak":
            r_ac_loss = 2.0 * p_raw / (current_a**2)
        elif conv == "rms":
            r_ac_loss = p_raw / (current_a**2)
        else:
            r_ac_loss = None
        r_ac_reported = _num(row.get("r_ac_total_ohm"))
        r_ac = r_ac_loss if r_ac_loss is not None else r_ac_reported
        if r_ac is None:
            raise ValueError(f"cannot determine R_ac for Maxwell block at {f} Hz")
        points.append(
            _maxwell_point(
                source="maxwell_block_3d",
                case_id=f"maxwell_block_f{_key_num(f / 1e3)}khz",
                foil_count=1,
                field_boundary=FIELD_ISOLATED,
                topology="single_isolated_conductor_3d_terminals",
                width_mm=width_mm,
                thickness_mm=thickness_mm,
                length_mm=length_mm,
                gap_mm=None,
                sigma_s_per_m=sigma,
                frequency_hz=f,
                r_ac_ohm=r_ac,
                r_dc_ohm=r_dc_calc,
                current_peak_a=current_a,
                record_status=_doc_status(doc),
                extra={
                    "amplitude_convention": conv,
                    "raw_solid_loss_w": p_raw,
                    "r_ac_reported_ohm": r_ac_reported,
                    "r_ac_from_raw_loss_ohm": _num(r_ac_loss),
                    "r_ac_over_r_dc_reported": _num(row.get("r_ac_over_r_dc_total")),
                    "r_dc_reported_ohm": r_dc_reported,
                },
            )
        )
    meta.update(
        {
            "available": True,
            "tier": doc.get("source_tier"),
            "record_status": _doc_status(doc),
            "benchmark_id": doc.get("benchmark_id"),
            "n_points": len(points),
            "geometry_mm": {"width_mm": width_mm, "thickness_mm": thickness_mm, "length_mm": length_mm},
            "sigma_s_per_m": sigma,
            "frequencies_hz": sorted(p["frequency_hz"] for p in points),
        }
    )
    points.sort(key=lambda p: p["frequency_hz"])
    return points, meta


def load_maxwell_two_foils(doc: Mapping[str, Any] | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Load the Maxwell 3-D two-foil pair (each 20 x 5 x 0.5 mm, 0.2 mm gap, per-foil values)."""
    meta: dict[str, Any] = {"available": False}
    if not doc:
        return [], meta
    model = doc["model"]
    conductors = model["conductors"]
    if len(conductors) != 2:
        raise ValueError(f"two-foil document must have 2 conductors, got {len(conductors)}")
    c1, c2 = conductors
    s1 = [float(v) for v in c1["size_mm"]]
    s2 = [float(v) for v in c2["size_mm"]]
    if any(abs(a - b) > 1e-9 for a, b in zip(s1, s2)):
        raise ValueError(f"two-foil conductors have different sizes: {s1} vs {s2}")
    length_mm, width_mm, thickness_mm = s1
    z0 = float(c1.get("origin_mm", [0.0, 0.0, 0.0])[2])
    z1 = float(c2.get("origin_mm", [0.0, 0.0, 0.0])[2])
    gap_mm = z1 - (z0 + thickness_mm)
    d1 = str(c1.get("current_direction", "")).lower()
    d2 = str(c2.get("current_direction", "")).lower()
    opposite = {d1, d2} == {"+x", "-x"}
    sigma = model.get("sigma_s_per_m")
    if sigma is None:
        sigma = model["material"]["conductivity_s_per_m_readback"]
    sigma = float(sigma)
    rho = 1.0 / sigma
    current_a = float(doc.get("current_a", 1.0))
    r_dc_per_foil = rho * (length_mm * 1e-3) / ((width_mm * 1e-3) * (thickness_mm * 1e-3))
    r_dc_reported = _num(doc.get("r_dc_uniform_single_conductor_ohm"))
    conv = str(doc.get("excitation", {}).get("amplitude_convention", "peak"))
    points: list[dict[str, Any]] = []
    for row in doc.get("results", []):
        f = float(row["frequency_hz"])
        p_total = float(row["raw_solid_loss_w"])
        # Only the summed SolidLoss is available; per-foil split assumes two
        # identical foils with equal |current| and therefore equal loss.
        p_per_foil = 0.5 * p_total
        if conv == "peak":
            r_ac_per_foil_loss = 2.0 * p_per_foil / (current_a**2)  # = p_total / I^2 for I=1 A
        elif conv == "rms":
            r_ac_per_foil_loss = p_per_foil / (current_a**2)
        else:
            r_ac_per_foil_loss = None
        r_ac_reported = _num(row.get("r_ac_per_foil_ohm"))
        r_ac = r_ac_per_foil_loss if r_ac_per_foil_loss is not None else r_ac_reported
        if r_ac is None:
            raise ValueError(f"cannot determine per-foil R_ac for Maxwell two-foil at {f} Hz")
        points.append(
            _maxwell_point(
                source="maxwell_two_foils_3d",
                case_id=f"maxwell_two_foils_f{_key_num(f / 1e3)}khz",
                foil_count=2,
                field_boundary=FIELD_COUPLED_PAIR,
                topology="two_coupled_foils_3d_terminals",
                width_mm=width_mm,
                thickness_mm=thickness_mm,
                length_mm=length_mm,
                gap_mm=gap_mm,
                sigma_s_per_m=sigma,
                frequency_hz=f,
                r_ac_ohm=r_ac,
                r_dc_ohm=r_dc_per_foil,
                current_peak_a=current_a,
                record_status=_doc_status(doc),
                extra={
                    "per_foil": True,
                    "opposite_currents": opposite,
                    "amplitude_convention": conv,
                    "raw_solid_loss_total_w": p_total,
                    "per_foil_loss_assumption": "equal loss split between two identical foils carrying equal |I| (only total SolidLoss is available)",
                    "r_ac_per_foil_reported_ohm": r_ac_reported,
                    "r_ac_per_foil_from_raw_loss_ohm": _num(r_ac_per_foil_loss),
                    "r_ac_total_ohm": _num(row.get("r_ac_total_ohm")),
                    "r_dc_total_ohm": _num(row.get("r_dc_uniform_total_ohm")),
                    "r_ac_over_r_dc_per_foil_reported": _num(row.get("r_ac_over_r_dc_per_foil")),
                    "r_dc_per_foil_reported_ohm": r_dc_reported,
                },
            )
        )
    meta.update(
        {
            "available": True,
            "tier": doc.get("source_tier"),
            "record_status": _doc_status(doc),
            "benchmark_id": doc.get("benchmark_id"),
            "n_points": len(points),
            "geometry_mm": {
                "width_mm": width_mm,
                "thickness_mm": thickness_mm,
                "length_mm": length_mm,
                "gap_mm": gap_mm,
                "foil_count": 2,
            },
            "sigma_s_per_m": sigma,
            "opposite_currents": opposite,
            "frequencies_hz": sorted(p["frequency_hz"] for p in points),
        }
    )
    points.sort(key=lambda p: p["frequency_hz"])
    return points, meta


# ---------------------------------------------------------------------------
# Comparability rule and matched-point metrics
# ---------------------------------------------------------------------------


def assess_comparability(femm: Mapping[str, Any], mw: Mapping[str, Any]) -> dict[str, Any]:
    """Decide whether a FEMM point and a Maxwell point are directly comparable.

    Returns ``{"comparable": bool, "reasons": [...], "reason_codes": [...], "relation": str}``.
    """
    reasons: list[str] = []
    codes: list[str] = []

    def add(code: str, message: str) -> None:
        if code not in codes:
            codes.append(code)
        reasons.append(f"{code}: {message}")

    if not _isclose(femm.get("frequency_hz"), mw.get("frequency_hz"), rel=0.0, abs_tol=FREQ_ABS_TOL_HZ):
        add("frequency_mismatch", f"{_freq_label(femm['frequency_hz'])} vs {_freq_label(mw['frequency_hz'])}")

    if int(femm["foil_count"]) != int(mw["foil_count"]):
        add(
            "foil_count_mismatch",
            f"FEMM has {femm['foil_count']} foil(s) ({femm['field_boundary']}); Maxwell has {mw['foil_count']} foil(s) "
            f"({mw['field_boundary']}, gap {_fmt_geom(mw.get('gap_mm'))})",
        )
    if femm["field_boundary"] != mw["field_boundary"]:
        add(
            "field_boundary_mismatch",
            f"FEMM field boundary '{femm['field_boundary']}' vs Maxwell '{mw['field_boundary']}'",
        )

    dim_fields = (
        ("width_mm", "width"),
        ("thickness_mm", "thickness"),
        ("length_mm", "current-direction length"),
        ("gap_mm", "gap"),
    )
    for field, label in dim_fields:
        a = femm.get(field)
        b = mw.get(field)
        if a is None and b is None:
            continue
        if (a is None) != (b is None) or not _isclose(a, b, rel=DIM_REL_TOL, abs_tol=DIM_ABS_TOL_MM):
            add(f"{field.replace('_mm', '')}_mismatch", f"{label} {_fmt_geom(a)} vs {_fmt_geom(b)}")

    if not _isclose(femm.get("sigma_s_per_m"), mw.get("sigma_s_per_m"), rel=SIGMA_REL_TOL, abs_tol=1e-3):
        add(
            "conductivity_mismatch",
            f"conductivity {float(femm['sigma_s_per_m']):.6g} S/m vs {float(mw['sigma_s_per_m']):.6g} S/m",
        )
    if not _isclose(femm.get("current_peak_a"), mw.get("current_peak_a"), rel=CURRENT_REL_TOL, abs_tol=1e-12):
        add(
            "current_mismatch",
            f"peak current {femm.get('current_peak_a')} A vs {mw.get('current_peak_a')} A",
        )

    comparable = len(reasons) == 0
    if comparable:
        relation = "geometry_matched"
    elif {"foil_count_mismatch", "field_boundary_mismatch"} & set(codes):
        relation = "different_topology_or_field_boundary"
    elif {"width_mismatch", "thickness_mismatch"} & set(codes):
        relation = "different_cross_section"
    elif "length_mismatch" in codes:
        relation = "same_cross_section_different_length"
    elif "conductivity_mismatch" in codes:
        relation = "same_geometry_different_conductivity"
    else:
        relation = "other_mismatch"
    return {"comparable": comparable, "reasons": reasons, "reason_codes": codes, "relation": relation}


def _femm_brief(point: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "source": point["source"],
        "case_id": point["case_id"],
        "source_tier": point["source_tier"],
        "width_mm": point["width_mm"],
        "thickness_mm": point["thickness_mm"],
        "length_mm": point["length_mm"],
        "gap_mm": point.get("gap_mm"),
        "rho_ohm_m": point["rho_ohm_m"],
        "sigma_s_per_m": point["sigma_s_per_m"],
        "current_peak_a": point["current_peak_a"],
        "mesh_copper_mm": point.get("mesh_copper_mm"),
        "r_dc_ohm": point["r_dc_ohm"],
        "r_ac_ohm": point["r_ac_ohm"],
        "r_ac_over_r_dc": point["r_ac_over_r_dc"],
        "foil_count": point["foil_count"],
        "field_boundary": point["field_boundary"],
    }
    if point.get("per_foil"):
        out["per_foil"] = True
        out["per_foil_note"] = point.get("per_foil_note")
        out["r_ac_foil_1_ohm"] = point.get("r_ac_foil_1_ohm")
        out["r_ac_foil_2_ohm"] = point.get("r_ac_foil_2_ohm")
        out["r_ac_total_ohm"] = point.get("r_ac_total_ohm")
        out["r_dc_total_ohm"] = point.get("r_dc_total_ohm")
        out["foil_resistance_asymmetry_rel"] = point.get("foil_resistance_asymmetry_rel")
    return out


def _maxwell_brief(point: Mapping[str, Any]) -> dict[str, Any]:
    out = {
        "source": point["source"],
        "case_id": point["case_id"],
        "source_tier": point["source_tier"],
        "record_status": point.get("record_status"),
        "width_mm": point["width_mm"],
        "thickness_mm": point["thickness_mm"],
        "length_mm": point["length_mm"],
        "gap_mm": point.get("gap_mm"),
        "sigma_s_per_m": point["sigma_s_per_m"],
        "current_peak_a": point["current_peak_a"],
        "r_dc_ohm": point["r_dc_ohm"],
        "r_ac_ohm": point["r_ac_ohm"],
        "r_ac_over_r_dc": point["r_ac_over_r_dc"],
        "foil_count": point["foil_count"],
        "field_boundary": point["field_boundary"],
    }
    if point.get("per_foil"):
        out["per_foil"] = True
        out["per_foil_note"] = point.get("per_foil_loss_assumption")
        out["r_ac_total_ohm"] = point.get("r_ac_total_ohm")
        out["r_dc_total_ohm"] = point.get("r_dc_total_ohm")
    return out


def build_matched_row(femm: Mapping[str, Any], mw: Mapping[str, Any]) -> dict[str, Any]:
    """Compute all matched metrics for one geometry-matched FEMM/Maxwell pair."""
    # Thermal/material consistency is guaranteed by assess_comparability; use the
    # FEMM point's rho (identical to Maxwell 1/sigma within SIGMA_REL_TOL).
    ref = one_d_reference(
        femm["thickness_mm"] * 1e-3,
        femm["frequency_hz"],
        femm["rho_ohm_m"],
        femm["mu_r"],
        width_m=femm["width_mm"] * 1e-3,
        current_peak_a=femm["current_peak_a"],
    )
    f_ratio = float(femm["r_ac_over_r_dc"])
    m_ratio = float(mw["r_ac_over_r_dc"])
    sym = float(ref["two_sided_symmetric_f_r"])
    dow = float(ref["one_sided_dowell_m1_f_r"])
    if int(femm["foil_count"]) == 1:
        pair_family = "single_foil_vs_maxwell_single_block"
        comparison_metric = "R_ac/R_dc ratio (primary); R_ac in ohm (secondary; matched 20 mm length and sigma)"
        caveats = [
            "FEMM is a 2-D planar extrusion (no end faces/terminals); Maxwell is 3-D with current terminals on both 20 mm end faces. Identical cross-section, 20 mm current-direction length and 58 MS/m conductivity make R_dc and R_ac directly comparable in ohm; the residual gap is consistent with 3-D end/terminal and discretisation differences (not separately quantified here).",
            "Maxwell single-block record remains UNVERIFIED_LIVE under its original 1-D postcheck; this comparison does not overwrite or re-grade it.",
        ]
    else:
        pair_family = "two_coupled_foils_vs_maxwell_two_foils"
        comparison_metric = (
            "per-foil R_ac/R_dc ratio (primary); per-foil R_ac in ohm (secondary; 20 mm length matched, "
            "conductivity differs by ~0.008% and R_dc rel diff is reported separately)"
        )
        caveats = [
            "FEMM is a 2-D planar extrusion of two 5 x 0.5 mm foils with 0.2 mm gap and separate +1 A / -1 A peak series circuits; Maxwell is 3-D with 1 A peak current terminals per foil in opposite directions (+x/-x). Both have 20 mm current-direction length and opposite-current single-sided pair fields; the residual gap is consistent with 3-D end/terminal and discretisation differences (not separately quantified here).",
            "FEMM uses rho = 1.724e-8 ohm*m (58.00464 MS/m) while Maxwell uses 58 MS/m (rho 1/58e6): conductivity differs by ~0.008% and R_dc by -0.008%, so per-foil R_ac in ohm is not scale-identical; R_ac/R_dc is the primary metric.",
            "Maxwell two-foil per-foil R_ac assumes two identical foils with equal |current| and equal loss (only the summed SolidLoss is reported); the FEMM two-foil model reports two mirror-symmetric circuits whose mean is used (asymmetry recorded).",
            "Maxwell two-foil record is VERIFIED_LIVE per its own 20% postcheck (fails the validator default 15% tolerance); this comparison does not overwrite or re-grade it.",
        ]
    row: dict[str, Any] = {
        "pair_id": f"{femm['source']}:{femm['case_id']}__vs__{mw['source']}:{mw['case_id']}",
        "pair_family": pair_family,
        "comparable": True,
        "relation": "geometry_matched",
        "frequency_hz": float(femm["frequency_hz"]),
        "frequency_label": _freq_label(femm["frequency_hz"]),
        "comparison_metric": comparison_metric,
        "geometry_mm": {
            "foil_count": int(femm["foil_count"]),
            "width_mm": float(femm["width_mm"]),
            "thickness_mm": float(femm["thickness_mm"]),
            "length_mm": float(femm["length_mm"]),
            "gap_mm": femm.get("gap_mm"),
        },
        "conductivity_s_per_m": {
            "femm": float(femm["sigma_s_per_m"]),
            "maxwell": float(mw["sigma_s_per_m"]),
            "rel_diff": _num(rel_diff(femm["sigma_s_per_m"], mw["sigma_s_per_m"])),
        },
        "femm": _femm_brief(femm),
        "maxwell": _maxwell_brief(mw),
        "femm_vs_maxwell": {
            "r_ac_over_r_dc_rel_diff": _num(rel_diff(f_ratio, m_ratio)),
            "r_ac_ohm_rel_diff": _num(rel_diff(femm["r_ac_ohm"], mw["r_ac_ohm"])),
            "r_dc_ohm_rel_diff": _num(rel_diff(femm["r_dc_ohm"], mw["r_dc_ohm"])),
            "r_ac_over_r_dc_abs_diff": _num(f_ratio - m_ratio),
            "r_ac_ohm_abs_diff": _num(femm["r_ac_ohm"] - mw["r_ac_ohm"]),
        },
        "one_d": {
            "rho_ohm_m_used": float(femm["rho_ohm_m"]),
            "rho_basis": "pair 1-D reference uses the FEMM rho (identical to Maxwell 1/sigma within 0.008% for the two-foil pair; cross-check rows show both conductivities)",
            "mu_r": float(femm["mu_r"]),
            "skin_depth_m": ref["skin_depth_m"],
            "penetration_ratio_delta": ref["penetration_ratio_delta"],
            "two_sided_symmetric_f_r": sym,
            "two_sided_symmetric_dowell_half_thickness_f_r": ref["two_sided_symmetric_dowell_half_thickness_f_r"],
            "two_sided_layer_solver_f_r": ref["two_sided_layer_solver_f_r"],
            "one_sided_dowell_m1_f_r": dow,
            "one_sided_eddy_slab_f_r": ref["one_sided_eddy_slab_f_r"],
            "one_sided_eddy_vs_dowell_rel_diff": ref["one_sided_eddy_vs_dowell_rel_diff"],
            "femm_vs_two_sided_symmetric_1d_rel_diff": _num(rel_diff(f_ratio, sym)),
            "femm_vs_one_sided_dowell_m1_rel_diff": _num(rel_diff(f_ratio, dow)),
            "maxwell_vs_two_sided_symmetric_1d_rel_diff": _num(rel_diff(m_ratio, sym)),
            "maxwell_vs_one_sided_dowell_m1_rel_diff": _num(rel_diff(m_ratio, dow)),
            "recompute": "planarmag.analytical.eddy.slab_ac_resistance_factor + planarmag.solvers.dowell.engine.dowell_foil_factor / foil_layer_loss",
        },
        "caveats": caveats,
    }
    return row


_MATCHED_METRICS: tuple[tuple[str, Callable[[Mapping[str, Any]], Any]], ...] = (
    ("femm_vs_maxwell_r_ac_over_r_dc", lambda r: r["femm_vs_maxwell"]["r_ac_over_r_dc_rel_diff"]),
    ("femm_vs_maxwell_r_ac_ohm", lambda r: r["femm_vs_maxwell"]["r_ac_ohm_rel_diff"]),
    ("femm_vs_maxwell_r_dc_ohm", lambda r: r["femm_vs_maxwell"]["r_dc_ohm_rel_diff"]),
    ("femm_vs_two_sided_symmetric_1d", lambda r: r["one_d"]["femm_vs_two_sided_symmetric_1d_rel_diff"]),
    ("femm_vs_one_sided_dowell_m1", lambda r: r["one_d"]["femm_vs_one_sided_dowell_m1_rel_diff"]),
    ("maxwell_vs_two_sided_symmetric_1d", lambda r: r["one_d"]["maxwell_vs_two_sided_symmetric_1d_rel_diff"]),
    ("maxwell_vs_one_sided_dowell_m1", lambda r: r["one_d"]["maxwell_vs_one_sided_dowell_m1_rel_diff"]),
)


def summarize_metric(
    rows: Sequence[Mapping[str, Any]],
    extractor: Callable[[Mapping[str, Any]], Any],
    label_fn: Callable[[Mapping[str, Any]], str],
) -> dict[str, Any]:
    entries: list[tuple[str, float]] = []
    for row in rows:
        val = extractor(row)
        if _finite(val):
            entries.append((label_fn(row), float(val)))
    if not entries:
        return {
            "count": 0,
            "max_abs_rel_diff": None,
            "mean_abs_rel_diff": None,
            "min_signed_rel_diff": None,
            "max_signed_rel_diff": None,
            "max_abs_case": None,
            "by_point": [],
        }
    abs_vals = [abs(v) for _, v in entries]
    i_max = max(range(len(entries)), key=lambda i: abs_vals[i])
    signed_vals = [v for _, v in entries]
    return {
        "count": len(entries),
        "max_abs_rel_diff": _num(max(abs_vals)),
        "mean_abs_rel_diff": _num(sum(abs_vals) / len(abs_vals)),
        "min_signed_rel_diff": _num(min(signed_vals)),
        "max_signed_rel_diff": _num(max(signed_vals)),
        "max_abs_case": entries[i_max][0],
        "by_point": [
            {"label": label, "rel_diff": _num(v), "abs_rel_diff": _num(abs(v))}
            for label, v in entries
        ],
    }


def _summarize_group(rows: Sequence[Mapping[str, Any]], label_fn: Callable[[Mapping[str, Any]], str]) -> dict[str, Any]:
    metrics = {name: summarize_metric(rows, fn, label_fn) for name, fn in _MATCHED_METRICS}
    primary = metrics["femm_vs_maxwell_r_ac_over_r_dc"]
    if primary["count"] > 0:
        max_abs_case = primary["max_abs_case"]
        signed_at_max = next(p["rel_diff"] for p in primary["by_point"] if p["label"] == max_abs_case)
        max_rel = {
            "metric": "femm_vs_maxwell_r_ac_over_r_dc",
            "abs_value": primary["max_abs_rel_diff"],
            "signed_value": signed_at_max,
            "case": max_abs_case,
        }
        mean_abs = {
            "metric": "femm_vs_maxwell_r_ac_over_r_dc",
            "value": primary["mean_abs_rel_diff"],
        }
    else:
        max_rel = None
        mean_abs = None
    return {
        "count": len(rows),
        "primary_metric": "femm_vs_maxwell_r_ac_over_r_dc",
        "max_relative_difference": max_rel,
        "mean_absolute_relative_difference": mean_abs,
        "metrics": metrics,
    }


def summarize_matched(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    label_fn = lambda r: f"{r['frequency_label']}: {r['femm']['case_id']} vs {r['maxwell']['case_id']}"  # noqa: E731
    overall = _summarize_group(rows, label_fn)
    families: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        families.setdefault(str(row.get("pair_family", "unspecified")), []).append(row)
    overall["by_pair_family"] = {
        family: _summarize_group(family_rows, label_fn) for family, family_rows in sorted(families.items())
    }
    return overall


# ---------------------------------------------------------------------------
# 1-D applicability over the 18-case foil scan
# ---------------------------------------------------------------------------


def _range_stats(rows: Sequence[Mapping[str, Any]], value_key: str) -> dict[str, Any]:
    vals = [(r["case_id"], float(r[value_key])) for r in rows if _finite(r.get(value_key))]
    if not vals:
        return {
            "n": 0,
            "min": None,
            "max": None,
            "min_case": None,
            "max_case": None,
            "mean_abs": None,
            "max_abs": None,
            "outside_1d_bracket_count": 0,
        }
    abs_vals = [abs(v) for _, v in vals]
    min_case, min_v = min(vals, key=lambda kv: kv[1])
    max_case, max_v = max(vals, key=lambda kv: kv[1])
    return {
        "n": len(vals),
        "min": _num(min_v),
        "max": _num(max_v),
        "min_case": min_case,
        "max_case": max_case,
        "mean_abs": _num(sum(abs_vals) / len(abs_vals)),
        "max_abs": _num(max(abs_vals)),
        "outside_1d_bracket_count": int(sum(1 for r in rows if r.get("between_1d_brackets") is False)),
    }


def _grouped_ranges(
    rows: Sequence[Mapping[str, Any]], group_key: str, value_key: str, *, key_formatter: Callable[[float], str]
) -> dict[str, Any]:
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        groups.setdefault(key_formatter(float(row[group_key])), []).append(row)
    return {key: _range_stats(groups[key], value_key) for key in sorted(groups, key=lambda s: float(s))}


def build_one_d_applicability(
    foil_points: Sequence[Mapping[str, Any]], foil_doc: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Recompute 1-D references for all foil-scan points and summarise deviations."""
    points: list[dict[str, Any]] = []
    recompute_diffs: dict[str, float] = {
        "r_ac_over_r_dc": 0.0,
        "two_sided_symmetric_f_r": 0.0,
        "one_sided_dowell_m1_f_r": 0.0,
        "rel_diff_vs_two_sided_symmetric": 0.0,
        "rel_diff_vs_one_sided_dowell_m1": 0.0,
        "layer_solver_two_sided_f_r": 0.0,
    }
    reported_available = {"two_sided": 0, "dowell": 0, "rel": 0, "between": 0}
    for pt in foil_points:
        ref = one_d_reference(
            pt["thickness_mm"] * 1e-3,
            pt["frequency_hz"],
            pt["rho_ohm_m"],
            pt["mu_r"],
            width_m=pt["width_mm"] * 1e-3,
            current_peak_a=pt["current_peak_a"],
        )
        ratio = float(pt["r_ac_over_r_dc"])
        sym = float(ref["two_sided_symmetric_f_r"])
        dow = float(ref["one_sided_dowell_m1_f_r"])
        d_sym = rel_diff(ratio, sym)
        d_dow = rel_diff(ratio, dow)
        lower, upper = (sym, dow) if sym <= dow else (dow, sym)
        tol = 1e-12 * max(1.0, abs(upper))
        between = (lower - tol) <= ratio <= (upper + tol)
        side = None
        if not between:
            side = "above_one_sided_dowell_m1" if ratio > upper else "below_two_sided_symmetric_slab"
        row: dict[str, Any] = {
            "case_id": pt["case_id"],
            "width_mm": float(pt["width_mm"]),
            "thickness_mm": float(pt["thickness_mm"]),
            "frequency_khz": float(pt["frequency_hz"] / 1e3),
            "frequency_hz": float(pt["frequency_hz"]),
            "femm_r_ac_ohm": pt["r_ac_ohm"],
            "femm_r_ac_over_r_dc": ratio,
            "skin_depth_m": ref["skin_depth_m"],
            "penetration_ratio_delta": ref["penetration_ratio_delta"],
            "two_sided_symmetric_f_r": sym,
            "two_sided_layer_solver_f_r": ref["two_sided_layer_solver_f_r"],
            "one_sided_dowell_m1_f_r": dow,
            "one_sided_eddy_slab_f_r": ref["one_sided_eddy_slab_f_r"],
            "one_sided_eddy_vs_dowell_rel_diff": ref["one_sided_eddy_vs_dowell_rel_diff"],
            "rel_diff_vs_two_sided_symmetric": _num(d_sym),
            "rel_diff_vs_one_sided_dowell_m1": _num(d_dow),
            "between_1d_brackets": bool(between),
            "outside_bracket_side": side,
        }
        reported = pt.get("reported_one_d") or {}
        recompute_diffs["r_ac_over_r_dc"] = max(
            recompute_diffs["r_ac_over_r_dc"], abs(ratio - float(pt["r_ac_over_r_dc_reported"]))
        ) if _finite(pt.get("r_ac_over_r_dc_reported")) else recompute_diffs["r_ac_over_r_dc"]
        if _finite(reported.get("f_r_symmetric_slab")):
            reported_available["two_sided"] += 1
            recompute_diffs["two_sided_symmetric_f_r"] = max(
                recompute_diffs["two_sided_symmetric_f_r"], abs(sym - float(reported["f_r_symmetric_slab"]))
            )
        if _finite(reported.get("f_r_dowell_m1")):
            reported_available["dowell"] += 1
            recompute_diffs["one_sided_dowell_m1_f_r"] = max(
                recompute_diffs["one_sided_dowell_m1_f_r"], abs(dow - float(reported["f_r_dowell_m1"]))
            )
        if _finite(reported.get("rel_diff_vs_symmetric_slab")):
            reported_available["rel"] += 1
            recompute_diffs["rel_diff_vs_two_sided_symmetric"] = max(
                recompute_diffs["rel_diff_vs_two_sided_symmetric"],
                abs(d_sym - float(reported["rel_diff_vs_symmetric_slab"])),
            )
        if _finite(reported.get("rel_diff_vs_dowell_m1")):
            recompute_diffs["rel_diff_vs_one_sided_dowell_m1"] = max(
                recompute_diffs["rel_diff_vs_one_sided_dowell_m1"],
                abs(d_dow - float(reported["rel_diff_vs_dowell_m1"])),
            )
        if ref.get("two_sided_layer_solver_f_r") is not None:
            recompute_diffs["layer_solver_two_sided_f_r"] = max(
                recompute_diffs["layer_solver_two_sided_f_r"],
                abs(float(ref["two_sided_layer_solver_f_r"]) - sym),
            )
        if reported.get("between_1d_brackets") is not None:
            reported_available["between"] += 1
        points.append(row)

    points.sort(key=lambda r: (r["width_mm"], r["thickness_mm"], r["frequency_khz"]))
    vs_sym = "rel_diff_vs_two_sided_symmetric"
    vs_dow = "rel_diff_vs_one_sided_dowell_m1"

    def _section(val_key: str) -> dict[str, Any]:
        return {
            "overall": _range_stats(points, val_key),
            "by_width_mm": _grouped_ranges(points, "width_mm", val_key, key_formatter=_key_num),
            "by_thickness_mm": _grouped_ranges(points, "thickness_mm", val_key, key_formatter=_key_num),
            "by_frequency_khz": _grouped_ranges(points, "frequency_khz", val_key, key_formatter=_key_num),
        }

    outside = [
        {
            "case_id": r["case_id"],
            "width_mm": r["width_mm"],
            "thickness_mm": r["thickness_mm"],
            "frequency_khz": r["frequency_khz"],
            "femm_r_ac_over_r_dc": r["femm_r_ac_over_r_dc"],
            "two_sided_symmetric_f_r": r["two_sided_symmetric_f_r"],
            "one_sided_dowell_m1_f_r": r["one_sided_dowell_m1_f_r"],
            "outside_bracket_side": r["outside_bracket_side"],
            "rel_diff_vs_two_sided_symmetric": r["rel_diff_vs_two_sided_symmetric"],
            "rel_diff_vs_one_sided_dowell_m1": r["rel_diff_vs_one_sided_dowell_m1"],
        }
        for r in points
        if not r["between_1d_brackets"]
    ]
    outside_rows = [r for r in points if not r["between_1d_brackets"]]
    applicability_failure = {
        "criterion": "FEMM R_ac/R_dc lies outside [min(two-sided symmetric, one-sided Dowell m=1), max(...)] for that geometry/frequency",
        "outside_count": len(outside_rows),
        "outside_fraction": _num(len(outside_rows) / len(points)) if points else None,
        "outside_cases": [r["case_id"] for r in outside_rows],
        "deviation_range_vs_two_sided_symmetric_on_outside_cases": _range_stats(outside_rows, vs_sym),
        "deviation_range_vs_one_sided_dowell_m1_on_outside_cases": _range_stats(outside_rows, vs_dow),
        "note": "For these foil-scan points neither 1-D slab bracket contains the 2-D FEMM result; the deviation ranges above are the observed 1-D applicability failure scope (informational, not a solver failure).",
    }

    # Cross-check recomputed overall ranges against the ranges saved in foil_scan_v014.json.
    saved_summary = ((foil_doc or {}).get("summary") or {}).get("one_d_deviation") or {}
    saved_checks: dict[str, Any] = {}
    for saved_key, field in (("vs_symmetric_slab", vs_sym), ("vs_dowell_m1", vs_dow)):
        saved = (saved_summary.get(saved_key) or {}).get("overall") if isinstance(saved_summary, Mapping) else None
        rec = _range_stats(points, field)
        if isinstance(saved, Mapping) and _finite(saved.get("min")) and _finite(saved.get("max")):
            saved_checks[saved_key] = {
                "saved_min": float(saved["min"]),
                "saved_max": float(saved["max"]),
                "recomputed_min": rec["min"],
                "recomputed_max": rec["max"],
                "max_abs_diff": max(abs(rec["min"] - float(saved["min"])), abs(rec["max"] - float(saved["max"]))),
                "saved_min_case": saved.get("min_case"),
                "saved_max_case": saved.get("max_case"),
                "cases_match": saved.get("min_case") == rec["min_case"] and saved.get("max_case") == rec["max_case"],
            }
    saved_between = saved_summary.get("between_1d_brackets") if isinstance(saved_summary, Mapping) else None
    if isinstance(saved_between, Mapping) and _finite(saved_between.get("count")):
        saved_checks["between_1d_brackets_count"] = {
            "saved_count": int(saved_between["count"]),
            "recomputed_count": int(sum(1 for r in points if r["between_1d_brackets"])),
            "cases_match": set(saved_between.get("cases_not_between", []))
            == {r["case_id"] for r in outside},
        }

    return {
        "n_points": len(points),
        "rho_ohm_m": float(foil_points[0]["rho_ohm_m"]) if foil_points else None,
        "mu_r": float(foil_points[0]["mu_r"]) if foil_points else None,
        "definition": (
            "signed relative difference (f_r_femm_2d - f_r_1d) / f_r_1d with f_r = R_ac/R_dc. "
            "f_r_femm_2d = r_ac_ohm / (rho*depth/(w*t)) recomputed from saved FEMM results; "
            "1-D values are recomputed via planarmag.analytical.eddy.slab_ac_resistance_factor(t/2, f, rho) "
            "(two-sided symmetric) and planarmag.solvers.dowell.engine.dowell_foil_factor(t, f, m_layers=1, rho) "
            "(one-sided, cross-checked with slab_ac_resistance_factor(t, f, rho))."
        ),
        "vs_two_sided_symmetric": _section(vs_sym),
        "vs_one_sided_dowell_m1": _section(vs_dow),
        "bracket": {
            "definition": "between brackets iff min(symmetric, dowell) <= FEMM R_ac/R_dc <= max(symmetric, dowell); informational only (finite-width 2-D edge crowding can leave the 1-D bracket).",
            "total": len(points),
            "between_count": int(sum(1 for r in points if r["between_1d_brackets"])),
            "outside_count": len(outside),
            "between_fraction": _num(sum(1 for r in points if r["between_1d_brackets"]) / len(points)) if points else None,
            "outside_cases": [r["case_id"] for r in outside],
            "outside_details": outside,
        },
        "applicability_failure": applicability_failure,
        "recompute_consistency": {
            "max_abs_diff_vs_reported_values": {k: _num(v) for k, v in recompute_diffs.items()},
            "reported_values_compared_counts": reported_available,
            "saved_summary_comparison": saved_checks,
        },
        "points": points,
    }


# ---------------------------------------------------------------------------
# Report assembly
# ---------------------------------------------------------------------------


def build_optional_studies(
    optional_docs: Mapping[str, Any | None] | None,
    optional_entries: Mapping[str, Any] | None,
    two_femm_pts: Sequence[Mapping[str, Any]],
    two_femm_meta: Mapping[str, Any],
) -> dict[str, Any]:
    """Compact, honest digest of optional v015 studies (available or NOT_AVAILABLE)."""
    opt_docs = optional_docs or {}
    entries = (optional_entries or {}).get("entries", {}) if isinstance(optional_entries, Mapping) else {}
    studies: dict[str, Any] = {}
    for key, rel in OPTIONAL_FILES.items():
        doc = opt_docs.get(key)
        entry_status = (entries.get(key) or {}).get("status") if isinstance(entries, Mapping) else None
        if not isinstance(doc, Mapping):
            studies[key] = {
                "path": rel,
                "status": entry_status or "NOT_AVAILABLE",
                "integration": "not integrated (file absent or unreadable); marked NOT_AVAILABLE without error",
            }
            continue
        rec: dict[str, Any] = {
            "path": rel,
            "status": _doc_status(doc) or entry_status or "AVAILABLE",
            "kind": doc.get("kind"),
            "record_id": doc.get("record_id") or doc.get("study_id") or doc.get("scan_id") or doc.get("benchmark_id"),
        }
        if isinstance(doc.get("summary"), Mapping):
            rec["summary_scalars"] = _flatten_summary_scalars(doc["summary"])
        if key == "two_foil_proximity_v015":
            rec["n_canonical_fine_cases_integrated"] = len(two_femm_pts)
            rec["canonical_fine_cases_integrated"] = [p["case_id"] for p in two_femm_pts]
            rec["excluded_variant_cases"] = list(two_femm_meta.get("excluded_case_details", []))
            rec["femm_validation_checks_all_passed"] = two_femm_meta.get("validation_checks_all_passed")
            rec["geometry_mm"] = two_femm_meta.get("geometry_mm")
            rec["sigma_s_per_m"] = two_femm_meta.get("sigma_s_per_m")
            cmp_summary = ((doc.get("maxwell_3d_comparison") or {}).get("summary") or {}) if isinstance(doc.get("maxwell_3d_comparison"), Mapping) else {}
            if isinstance(cmp_summary, Mapping):
                rec["maxwell_3d_comparison_summary"] = _flatten_summary_scalars(cmp_summary)
            rec["integration"] = (
                "canonical fine AC two-foil FEMM cases (5x0.5 mm foils, 0.2 mm gap, 20 mm depth) are paired against "
                "Maxwell 3-D two-foil rows in matched_comparisons; DC/coarse-mesh/depth-check/wide-box variants are "
                "excluded from pairing and kept for provenance"
            )
        elif key == "mesh_convergence_v015":
            rec["integration"] = (
                "supporting optional FEMM v015 multi-level mesh-convergence study included as an evidence digest; "
                "it contains no Maxwell 3-D rows, so it adds no geometry-matched FEMM-vs-Maxwell points"
            )
        elif key == "multilayer_scan_v015":
            rec["integration"] = (
                "supporting optional FEMM v015 multilayer proximity scan included as an evidence digest; "
                "it contains no Maxwell 3-D rows, so it adds no geometry-matched FEMM-vs-Maxwell points"
            )
        elif key == "airbox_sensitivity_v015":
            rec["integration"] = (
                "supporting optional FEMM v015 air-box sensitivity study included as an evidence digest; "
                "it contains no Maxwell 3-D rows, so it adds no geometry-matched FEMM-vs-Maxwell points"
            )
        studies[key] = rec
    for key, rel in OPTIONAL_DIRS.items():
        entry = entries.get(key, {}) if isinstance(entries, Mapping) else {}
        file_summaries = []
        for f in entry.get("files", []) if isinstance(entry, Mapping) else []:
            if not isinstance(f, Mapping):
                continue
            dg = f.get("digest") if isinstance(f.get("digest"), Mapping) else None
            if dg:
                file_summaries.append(
                    {
                        "relative_path": f.get("relative_path"),
                        "document_status": dg.get("status"),
                        "schema": dg.get("schema_version") or dg.get("schema"),
                        "kind": dg.get("kind"),
                        "verified_live": dg.get("verified_live"),
                        "campaign_complete": dg.get("campaign_complete"),
                        "is_solver_result": dg.get("is_solver_result"),
                        "record_counts": dg.get("record_counts"),
                    }
                )
        studies[key] = {
            "path": rel,
            "status": entry.get("status", "NOT_AVAILABLE"),
            "file_count": entry.get("file_count"),
            "json_summaries": file_summaries,
            "integration": "optional directory of Maxwell via-validation records; compact document summaries recorded when present; contains no FEMM 2-D rows, so it adds no geometry-matched FEMM-vs-Maxwell points",
        }
    return studies


def build_report(
    docs: Mapping[str, Any | None],
    *,
    required_inputs: Mapping[str, Any] | None = None,
    optional_inputs: Mapping[str, Any] | None = None,
    optional_docs: Mapping[str, Any | None] | None = None,
    hashes_unchanged: bool | None = None,
    generated_at_utc: str | None = None,
) -> dict[str, Any]:
    """Pure report builder from already-loaded documents."""
    probe_pts, probe_meta = load_femm_probe(docs.get("femm_ac_probe"))
    scan_pts, scan_meta = load_foil_scan(docs.get("foil_scan_v014"))
    cross_pts, cross_meta = load_ac_crosscheck(docs.get("ac_crosscheck_femm2d"))
    opt_docs = optional_docs or {}
    two_femm_pts, two_femm_meta = load_femm_two_foil_proximity(opt_docs.get("two_foil_proximity_v015"))
    block_pts, block_meta = load_maxwell_block(docs.get("maxwell_block_3d"))
    two_pts, two_meta = load_maxwell_two_foils(docs.get("maxwell_two_foils_3d"))

    femm_points = sorted(
        probe_pts + scan_pts + cross_pts + two_femm_pts,
        key=lambda p: (p["frequency_hz"], p["width_mm"], p["thickness_mm"], p["source"], p["case_id"]),
    )
    maxwell_points = block_pts + two_pts

    matched: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    for fp in femm_points:
        for mp in maxwell_points:
            if not _isclose(fp["frequency_hz"], mp["frequency_hz"], rel=0.0, abs_tol=FREQ_ABS_TOL_HZ):
                continue
            verdict = assess_comparability(fp, mp)
            if verdict["comparable"]:
                matched.append(build_matched_row(fp, mp))
            else:
                unmatched.append(
                    {
                        "pair_id": f"{fp['source']}:{fp['case_id']}__vs__{mp['source']}:{mp['case_id']}",
                        "comparable": False,
                        "relation": verdict["relation"],
                        "excluded_from_matched_statistics": True,
                        "frequency_hz": float(fp["frequency_hz"]),
                        "frequency_label": _freq_label(fp["frequency_hz"]),
                        "femm": {
                            k: fp.get(k)
                            for k in (
                                "source",
                                "case_id",
                                "source_tier",
                                "foil_count",
                                "field_boundary",
                                "width_mm",
                                "thickness_mm",
                                "length_mm",
                                "gap_mm",
                                "sigma_s_per_m",
                            )
                        },
                        "maxwell": {
                            k: mp.get(k)
                            for k in (
                                "source",
                                "case_id",
                                "source_tier",
                                "record_status",
                                "foil_count",
                                "field_boundary",
                                "width_mm",
                                "thickness_mm",
                                "length_mm",
                                "gap_mm",
                                "sigma_s_per_m",
                            )
                        },
                        "reason_codes": verdict["reason_codes"],
                        "reasons": verdict["reasons"],
                    }
                )
    matched.sort(key=lambda r: (r["pair_family"], r["frequency_hz"], r["pair_id"]))
    unmatched.sort(key=lambda r: (r["maxwell"]["source"], r["frequency_hz"], r["femm"]["source"], r["femm"]["case_id"]))

    # Pair points that have no counterpart at their frequency at all.
    femm_freqs = {round(p["frequency_hz"], 3) for p in femm_points}
    unpaired: dict[str, list[dict[str, Any]]] = {"maxwell_block_3d": [], "maxwell_two_foils_3d": []}
    for mp in maxwell_points:
        if round(mp["frequency_hz"], 3) not in femm_freqs:
            slot = unpaired.setdefault(mp["source"], [])
            slot.append(
                {
                    "case_id": mp["case_id"],
                    "frequency_hz": float(mp["frequency_hz"]),
                    "frequency_label": _freq_label(mp["frequency_hz"]),
                    "r_ac_ohm": mp["r_ac_ohm"],
                    "r_ac_over_r_dc": mp["r_ac_over_r_dc"],
                    "reason": "no_femm_case_at_this_frequency",
                }
            )
    unpaired = {k: v for k, v in unpaired.items() if v}

    by_model: dict[str, int] = {}
    by_code: dict[str, int] = {}
    by_relation: dict[str, int] = {}
    for row in unmatched:
        by_model[row["maxwell"]["source"]] = by_model.get(row["maxwell"]["source"], 0) + 1
        by_relation[row["relation"]] = by_relation.get(row["relation"], 0) + 1
        for code in row["reason_codes"]:
            by_code[code] = by_code.get(code, 0) + 1

    matched_summary = summarize_matched(matched)
    one_d_app = build_one_d_applicability(scan_pts, docs.get("foil_scan_v014"))

    optional = dict(optional_inputs) if optional_inputs is not None else {
        "entries": {},
        "available": [],
        "missing": sorted(OPTIONAL_FILES) + sorted(OPTIONAL_DIRS),
        "all_available": False,
    }
    optional_note = (
        "Optional v015 studies are registered and compactly summarised when the file/directory exists; "
        "absent paths are reported as NOT_AVAILABLE and never raise. The optional two-foil proximity FEMM study "
        "(two_foil_proximity_v015.json) contributes its canonical fine AC cases to matched_comparisons when present; "
        "the other optional FEMM studies contribute evidence digests only. No matched cross-model pairs are fabricated."
    )
    optional_studies = build_optional_studies(optional_docs, optional, two_femm_pts, two_femm_meta)

    # ---- consistency checks ------------------------------------------------
    checks: list[dict[str, Any]] = []

    def add_check(name: str, passed: bool, value: Any, limit: Any, note: str, *, gating: bool = True) -> None:
        checks.append(
            {
                "name": name,
                "gating": bool(gating),
                "passed": bool(passed),
                "value": _num(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else value,
                "limit": limit,
                "note": note,
            }
        )

    n_matched = len(matched)
    matched_finite = all(
        _finite(r["femm"]["r_ac_over_r_dc"])
        and _finite(r["maxwell"]["r_ac_over_r_dc"])
        and _finite(r["femm_vs_maxwell"]["r_ac_over_r_dc_rel_diff"])
        and _finite(r["one_d"]["two_sided_symmetric_f_r"])
        and _finite(r["one_d"]["one_sided_dowell_m1_f_r"])
        for r in matched
    )
    add_check(
        "matched_comparisons_available",
        n_matched > 0,
        n_matched,
        ">= 1",
        "at least one geometry-matched FEMM-vs-Maxwell comparison point exists",
    )
    add_check(
        "matched_values_finite",
        matched_finite if n_matched > 0 else True,
        matched_finite,
        True,
        "all matched FEMM/Maxwell values and 1-D references are finite",
    )

    # Independent derivation of FEMM R_ac from circuit V/I.
    circuit_diffs = []
    for pt in probe_pts + cross_pts:
        ref = pt.get("r_ac_from_circuit_v_over_i_ohm")
        if _finite(ref) and pt["r_ac_ohm"] != 0.0:
            circuit_diffs.append(abs(rel_diff(ref, pt["r_ac_ohm"])))
    max_circuit = max(circuit_diffs) if circuit_diffs else 0.0
    add_check(
        "femm_r_ac_recomputed_from_circuit_v_over_i",
        max_circuit < 1e-9,
        max_circuit,
        1e-9,
        f"max |Re(V/I) - impedance.re_ohm| / R_ac over {len(circuit_diffs)} probe/crosscheck cases",
    )
    # Independent derivation of Maxwell R_ac from raw SolidLoss (2*P/I_peak^2).
    loss_diffs = []
    for pt in block_pts:
        ref = pt.get("r_ac_per_foil_from_raw_loss_ohm") if pt.get("per_foil") else pt.get("r_ac_from_raw_loss_ohm")
        rep = pt.get("r_ac_per_foil_reported_ohm") if pt.get("per_foil") else pt.get("r_ac_reported_ohm")
        if _finite(ref) and _finite(rep) and rep != 0.0:
            loss_diffs.append(abs(rel_diff(ref, rep)))
    for pt in two_pts:
        ref = pt.get("r_ac_per_foil_from_raw_loss_ohm")
        rep = pt.get("r_ac_per_foil_reported_ohm")
        if _finite(ref) and _finite(rep) and rep != 0.0:
            loss_diffs.append(abs(rel_diff(ref, rep)))
    max_loss = max(loss_diffs) if loss_diffs else 0.0
    add_check(
        "maxwell_r_ac_recomputed_from_raw_solid_loss",
        max_loss < 1e-9,
        max_loss,
        1e-9,
        f"max |2*P_loss/I_peak^2 (per foil for two-foil model) - reported R_ac| / R_ac over {len(loss_diffs)} Maxwell points",
    )
    # FEMM R_dc from geometry/material vs saved values.
    rdc_diffs = []
    for pt in probe_pts + scan_pts + cross_pts + two_femm_pts:
        rep = pt.get("r_dc_reported_ohm")
        if _finite(rep) and rep != 0.0:
            rdc_diffs.append(abs(rel_diff(pt["r_dc_ohm"], rep)))
    max_rdc = max(rdc_diffs) if rdc_diffs else 0.0
    add_check(
        "femm_r_dc_recomputed_matches_reported",
        max_rdc < 1e-9,
        max_rdc,
        1e-9,
        f"max |rho*depth/(w*t) - reported R_dc| / R_dc over {len(rdc_diffs)} FEMM points",
    )
    if two_femm_pts:
        mean_diffs = []
        for pt in two_femm_pts:
            rep = pt.get("r_ac_mean_reported_ohm")
            if _finite(rep) and rep != 0.0:
                mean_diffs.append(abs(rel_diff(pt["r_ac_ohm"], rep)))
        max_mean = max(mean_diffs) if mean_diffs else 0.0
        add_check(
            "two_foil_femm_r_ac_from_circuits_matches_reported",
            max_mean < 1e-9,
            max_mean,
            1e-9,
            f"max |mean_foils Re(V/I) - totals.r_ac_mean_per_foil_ohm| / R_ac over {len(mean_diffs)} canonical two-foil FEMM cases",
        )
        max_asym = max((abs(float(pt.get("foil_resistance_asymmetry_rel") or 0.0)) for pt in two_femm_pts), default=0.0)
        add_check(
            "two_foil_femm_mirror_foil_asymmetry",
            max_asym < 1e-3,
            max_asym,
            1e-3,
            "max |R_foil1 - R_foil2| / R_ac_mean over canonical two-foil FEMM cases (mirror-symmetric foils)",
        )
        add_check(
            "two_foil_proximity_source_validation_checks_passed",
            bool(two_femm_meta.get("validation_checks_all_passed")),
            bool(two_femm_meta.get("validation_checks_all_passed")),
            True,
            f"source record {two_femm_meta.get('validation_checks_gating')} gating validation checks all passed (informational; source record not re-graded)",
            gating=False,
        )
    # 1-D recomputation vs saved foil-scan values.
    rc = one_d_app["recompute_consistency"]
    max_1d_saved = max(
        rc["max_abs_diff_vs_reported_values"]["two_sided_symmetric_f_r"],
        rc["max_abs_diff_vs_reported_values"]["one_sided_dowell_m1_f_r"],
        rc["max_abs_diff_vs_reported_values"]["rel_diff_vs_two_sided_symmetric"],
        rc["max_abs_diff_vs_reported_values"]["rel_diff_vs_one_sided_dowell_m1"],
    )
    if one_d_app["n_points"] > 0:
        add_check(
            "one_d_recompute_matches_foil_scan_reported",
            max_1d_saved < 1e-11 and one_d_app["n_points"] == 18,
            max_1d_saved,
            1e-11,
            f"max abs diff recomputed vs saved foil_scan one_d values over {one_d_app['n_points']} points",
        )
        saved_summary_diffs = [v["max_abs_diff"] for v in rc["saved_summary_comparison"].values() if isinstance(v, Mapping) and _finite(v.get("max_abs_diff"))]
        max_saved_range = max(saved_summary_diffs) if saved_summary_diffs else 0.0
        saved_cases_ok = all(
            bool(v.get("cases_match", True)) for v in rc["saved_summary_comparison"].values() if isinstance(v, Mapping)
        )
        add_check(
            "one_d_recompute_matches_foil_scan_saved_summary",
            max_saved_range < 1e-11 and saved_cases_ok,
            max_saved_range,
            1e-11,
            "recomputed overall ranges and bracket membership vs saved foil_scan summary.one_d_deviation",
        )
        layer_diff = rc["max_abs_diff_vs_reported_values"]["layer_solver_two_sided_f_r"]
        add_check(
            "one_d_symmetric_closed_form_vs_layer_solver",
            layer_diff is not None and layer_diff < 1e-9,
            layer_diff,
            1e-9,
            "max |slab_ac_resistance_factor(t/2) - dowell.engine.foil_layer_loss symmetric| over 18 foil scan points",
        )
    else:
        add_check(
            "one_d_recompute_matches_foil_scan_reported",
            True,
            None,
            1e-11,
            "foil_scan_v014 unavailable (0 points); 1-D recomputation check skipped",
            gating=False,
        )
        add_check(
            "one_d_symmetric_closed_form_vs_layer_solver",
            True,
            None,
            1e-9,
            "foil_scan_v014 unavailable (0 points); layer-solver cross-check skipped",
            gating=False,
        )
    eddy_dow = max(
        [abs(v) for v in (r["one_sided_eddy_vs_dowell_rel_diff"] for r in one_d_app["points"]) if _finite(v)]
        + [abs(r["one_d"]["one_sided_eddy_vs_dowell_rel_diff"]) for r in matched if _finite(r["one_d"]["one_sided_eddy_vs_dowell_rel_diff"])]
        + [0.0]
    )
    add_check(
        "one_d_dowell_vs_eddy_slab_consistent",
        eddy_dow < 1e-12,
        eddy_dow,
        1e-12,
        "max relative difference between analytical.eddy.slab_ac_resistance_factor(t) and dowell_foil_factor(t, m=1)",
    )
    if hashes_unchanged is not None:
        add_check(
            "required_inputs_unchanged",
            bool(hashes_unchanged),
            bool(hashes_unchanged),
            True,
            "SHA-256 of every required input JSON identical before/after this read-only comparison",
        )

    # Informational reproduction of the saved FEMM 2-D vs Maxwell 3-D cross-check.
    crosscheck_doc = docs.get("ac_crosscheck_femm2d")
    cross_rows_saved = (
        ((crosscheck_doc or {}).get("evaluation") or {}).get("comparison_5mm_vs_maxwell_block") or {}
    ).get("rows") if isinstance(crosscheck_doc, Mapping) else None
    if isinstance(cross_rows_saved, list) and matched:
        saved_by_f = {float(r["frequency_hz"]): r for r in cross_rows_saved if isinstance(r, Mapping) and _finite(r.get("frequency_hz"))}
        diffs_cross = []
        diffs_one_d_saved = []
        for r in matched:
            saved = saved_by_f.get(r["frequency_hz"])
            if not saved or r["femm"]["source"] != "ac_crosscheck_femm2d":
                continue
            if _finite(saved.get("ratio_rel_diff")):
                diffs_cross.append(abs(r["femm_vs_maxwell"]["r_ac_over_r_dc_rel_diff"] - float(saved["ratio_rel_diff"])))
            if _finite(saved.get("r_ac_rel_diff")):
                diffs_cross.append(abs(r["femm_vs_maxwell"]["r_ac_ohm_rel_diff"] - float(saved["r_ac_rel_diff"])))
            ref_saved = saved.get("one_d_references") or {}
            if _finite(ref_saved.get("two_sided_symmetric_slab_f_r")):
                diffs_one_d_saved.append(abs(r["one_d"]["two_sided_symmetric_f_r"] - float(ref_saved["two_sided_symmetric_slab_f_r"])))
            if _finite(ref_saved.get("one_sided_dowell_m1_f_r")):
                diffs_one_d_saved.append(abs(r["one_d"]["one_sided_dowell_m1_f_r"] - float(ref_saved["one_sided_dowell_m1_f_r"])))
        if diffs_cross:
            add_check(
                "matched_diffs_reproduce_saved_crosscheck",
                max(diffs_cross) < 1e-9,
                max(diffs_cross),
                1e-9,
                "recomputed FEMM-vs-Maxwell relative differences vs saved ac_crosscheck_femm2d.json (informational)",
                gating=False,
            )
        if diffs_one_d_saved:
            add_check(
                "matched_one_d_reproduces_saved_crosscheck",
                max(diffs_one_d_saved) < 1e-11,
                max(diffs_one_d_saved),
                1e-11,
                "recomputed 1-D factors vs saved ac_crosscheck_femm2d.json one_d_references (informational)",
                gating=False,
            )

    # Informational reproduction of the optional two-foil proximity study's saved Maxwell comparison.
    two_prox_doc = opt_docs.get("two_foil_proximity_v015")
    two_saved_rows = (
        (two_prox_doc.get("maxwell_3d_comparison") or {}).get("rows")
        if isinstance(two_prox_doc, Mapping) and isinstance(two_prox_doc.get("maxwell_3d_comparison"), Mapping)
        else None
    )
    if isinstance(two_saved_rows, list):
        saved_two = {
            float(r["frequency_hz"]): r
            for r in two_saved_rows
            if isinstance(r, Mapping) and _finite(r.get("frequency_hz"))
        }
        diffs_two_cmp = []
        diffs_two_1d = []
        for r in matched:
            if r.get("pair_family") != "two_coupled_foils_vs_maxwell_two_foils":
                continue
            saved = saved_two.get(r["frequency_hz"])
            if not saved:
                continue
            sv = saved.get("femm_vs_maxwell_3d") or {}
            so = saved.get("one_d_reference") or {}
            for key, our_val in (
                ("r_ac_over_r_dc_rel_diff", r["femm_vs_maxwell"]["r_ac_over_r_dc_rel_diff"]),
                ("r_ac_ohm_rel_diff", r["femm_vs_maxwell"]["r_ac_ohm_rel_diff"]),
                ("r_dc_ohm_rel_diff", r["femm_vs_maxwell"]["r_dc_ohm_rel_diff"]),
            ):
                if _finite(sv.get(key)) and _finite(our_val):
                    diffs_two_cmp.append(abs(float(our_val) - float(sv[key])))
            for key, our_val in (
                ("femm_vs_dowell_m1_rel_diff", r["one_d"]["femm_vs_one_sided_dowell_m1_rel_diff"]),
                ("femm_vs_symmetric_slab_rel_diff", r["one_d"]["femm_vs_two_sided_symmetric_1d_rel_diff"]),
                ("maxwell_vs_dowell_m1_rel_diff", r["one_d"]["maxwell_vs_one_sided_dowell_m1_rel_diff"]),
                ("maxwell_vs_symmetric_slab_rel_diff", r["one_d"]["maxwell_vs_two_sided_symmetric_1d_rel_diff"]),
                ("f_r_dowell_m1", r["one_d"]["one_sided_dowell_m1_f_r"]),
                ("f_r_symmetric_two_sided_slab", r["one_d"]["two_sided_symmetric_f_r"]),
            ):
                if _finite(so.get(key)) and _finite(our_val):
                    diffs_two_1d.append(abs(float(our_val) - float(so[key])))
        if diffs_two_cmp:
            add_check(
                "two_foil_matched_diffs_reproduce_saved_proximity_study",
                max(diffs_two_cmp) < 1e-9,
                max(diffs_two_cmp),
                1e-9,
                "recomputed two-foil FEMM-vs-Maxwell relative differences vs saved two_foil_proximity_v015.json maxwell_3d_comparison rows (informational)",
                gating=False,
            )
        if diffs_two_1d:
            add_check(
                "two_foil_one_d_reproduces_saved_proximity_study",
                max(diffs_two_1d) < 1e-11,
                max(diffs_two_1d),
                1e-11,
                "recomputed two-foil 1-D factors/deviations vs saved two_foil_proximity_v015.json one_d_reference (informational)",
                gating=False,
            )

    essentials = [c for c in checks if c["gating"]]
    if not essentials or not all(c["passed"] for c in essentials):
        if n_matched == 0:
            status = "UNVERIFIED"
            status_basis = "no geometry-matched FEMM-vs-Maxwell comparison points are available; no cross-model agreement is claimed"
        else:
            status = "FAILED"
            status_basis = "a gating recomputation/consistency check failed"
    else:
        status = "VERIFIED"
        status_basis = (
            f"{n_matched} geometry-matched FEMM-vs-Maxwell point(s) recomputed from saved inputs; "
            "all gating recomputation/consistency checks passed"
        )

    report: dict[str, Any] = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "record_type": RECORD_TYPE,
        "status": status,
        "status_basis": status_basis,
        "status_meaning": (
            "VERIFIED means this script recomputed at least one geometry-matched FEMM-vs-Maxwell pair from the saved inputs "
            "and all gating recomputation/consistency checks passed. UNVERIFIED means no matched pair was available. "
            "It does not re-grade solver records or hardware (NOT_RELEASED)."
        ),
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "generated_at_utc": generated_at_utc or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "scope": (
            "Cross-model comparison of existing AC foil-loss results: FEMM 2-D single-foil probe + 18-case foil scan + "
            "5x0.5 mm FEMM cross-check (+ optional two-foil proximity FEMM cases when present), Maxwell 3-D single block "
            "and two coupled foils, and recomputed 1-D slab references. Read-only analysis; no FEMM/AEDT solve is run."
        ),
        "definitions": {
            "relative_difference": "(a - b) / b (signed); absolute relative difference uses |(a - b) / b|",
            "primary_cross_model_metric": "R_ac/R_dc ratio (per-foil for the two-foil model); R_ac in ohm is secondary and only comparable when current-direction length and conductivity match",
            "two_sided_symmetric_1d": "isolated foil with H = -/+ K/2 on its faces: Re[(z/2)coth(z/2)] = planarmag.analytical.eddy.slab_ac_resistance_factor(t/2, f, rho, mu_r)",
            "one_sided_dowell_m1": "Dowell m=1 foil: Re[z*coth(z)] = planarmag.solvers.dowell.engine.dowell_foil_factor(t, f, 1, rho, mu_r), cross-checked with slab_ac_resistance_factor(t, f, rho, mu_r)",
            "comparable_rule": (
                "comparable iff same frequency, same foil count/topology and field boundary, width/thickness/current-direction length/gap "
                f"agree within rel {DIM_REL_TOL:g} (abs {DIM_ABS_TOL_MM:g} mm), conductivity within rel {SIGMA_REL_TOL:g} "
                "(58.000 vs 58.00464 MS/m = 0.008% treated as the same copper; its R_dc/R_ac effect is reported), "
                f"and peak current within rel {CURRENT_REL_TOL:g}; otherwise comparable=False with reasons and excluded from matched statistics"
            ),
        },
        "inputs": {
            "required": dict(required_inputs) if required_inputs is not None else {},
            "optional": optional,
            "optional_note": optional_note,
        },
        "optional_studies": optional_studies,
        "models": {
            "femm_ac_probe": probe_meta,
            "foil_scan_v014": scan_meta,
            "ac_crosscheck_femm2d": cross_meta,
            "two_foil_proximity_v015": two_femm_meta,
            "maxwell_block_3d": block_meta,
            "maxwell_two_foils_3d": two_meta,
            "femm_fine_ac_points_total": len(femm_points),
            "maxwell_points_total": len(maxwell_points),
        },
        "matched_comparisons": matched,
        "matched_summary": matched_summary,
        "unmatched_summary": {
            "count": len(unmatched),
            "comparable_false_count": sum(1 for r in unmatched if r["comparable"] is False),
            "excluded_from_matched_statistics": True,
            "by_maxwell_model": by_model,
            "by_reason_code": by_code,
            "by_relation": by_relation,
            "note": "Unmatched pairs are listed for transparency only; no cross-model differences are computed for them and they never enter matched_summary.",
        },
        "unmatched_comparisons": unmatched,
        "unpaired_model_points": unpaired,
        "one_d_applicability": {"foil_scan_18": one_d_app},
        "checks": checks,
        "limitations": _build_limitations(
            two_femm_pts=two_femm_pts,
            optional=optional,
            n_matched=n_matched,
        ),
    }
    return report


def _build_limitations(
    *,
    two_femm_pts: Sequence[Mapping[str, Any]],
    optional: Mapping[str, Any],
    n_matched: int,
) -> list[str]:
    missing_optional = optional.get("missing") or []
    lims = [
        "Simulation/analytical comparison only (L2/L3/L0-L1); no experimental (L4) validation is included. Hardware remains NOT_RELEASED.",
        (
            "Geometry-matched pairs use the strict rule in definitions.comparable_rule. Conductivity tolerance is 0.1% relative so the "
            "two-foil FEMM copper (58.00464 MS/m) is treated as the same copper as Maxwell 58 MS/m (0.008% difference; R_dc rel diff is reported)."
        ),
        "Foil-scan 5x0.5 mm points use a 1.0 m depth and 58.00464 MS/m conductivity vs the Maxwell block's 20 mm length and 58 MS/m, so they are excluded from matched statistics by the same-geometry rule even though the cross-section and dimensionless ratio are close.",
        "Even for matched points, FEMM is 2-D planar (no end faces/terminals) while Maxwell is 3-D with current terminals; residual differences are consistent with 3-D end/terminal and discretisation effects, not separately quantified here.",
        "1-D slabs assume infinite width, uniform material and tangential field; 2-D finite-width edge crowding explains why FEMM foil-scan values often lie outside the 1-D bracket. Bracket membership is informational, not a pass/fail gate.",
        "The foil scan uses one fixed copper mesh (0.02 mm) and one fixed air box (30 x 20 mm); its points are not individually mesh-converged or air-box-swept in this comparison (separate optional v015 mesh/air-box studies exist only at selected points).",
        "Maxwell single-block record is UNVERIFIED_LIVE under its original 1-D postcheck; the two-foil record is VERIFIED_LIVE per its own 20% postcheck, which fails the validator's default 15% tolerance. This script does not overwrite or re-grade those statuses.",
        "R_ac values in ohm assume the stated effective current-direction length; R_ac/R_dc is the primary dimensionless metric.",
        (
            "Optional v015 studies absent on disk are marked NOT_AVAILABLE and contribute no numbers to matched statistics"
            + (f" (absent here: {', '.join(missing_optional)})." if missing_optional else "; all registered optional paths were available in this run.")
        ),
    ]
    if two_femm_pts:
        lims.insert(
            1,
            (
                f"Matched comparison has {n_matched} points in two families: (a) single isolated 5x0.5x20 mm foil, FEMM cross-check vs Maxwell "
                "single block; (b) two coupled 5x0.5x20 mm foils with 0.2 mm gap and opposite currents, FEMM two-foil proximity study vs "
                "Maxwell two-foil model (per-foil values, equal-loss split assumption on the Maxwell side). Non-canonical FEMM two-foil variants "
                "(DC, coarse mesh, depth 1 m, wide box) are excluded from matched pairing."
            ),
        )
    else:
        lims.insert(
            1,
            "No FEMM two-foil simulation was available in the inputs, so Maxwell two-foil results cannot be matched to FEMM and are listed as comparable=False context.",
        )
    return lims


def _snapshot_required_hashes(root: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, candidates in REQUIRED_INPUTS.items():
        rel, path, exists = _resolve_required_path(root, candidates)
        out[key] = {
            "path": rel,
            "exists": exists,
            "sha256": sha256_file(path) if exists else None,
            "bytes": int(path.stat().st_size) if exists else None,
        }
    return out


def run_comparison(
    root: str | Path = ROOT,
    *,
    json_path: str | Path | None = DEFAULT_JSON,
    md_path: str | Path | None = DEFAULT_MD,
    write_outputs: bool = True,
) -> dict[str, Any]:
    """Load inputs from ``root``, build the comparison report, optionally write JSON/MD."""
    root = Path(root)
    before = _snapshot_required_hashes(root)
    docs, required_entries = load_required_documents(root)
    optional = inspect_optional_inputs(root)
    optional_docs = load_optional_documents(root)
    after = _snapshot_required_hashes(root)
    hashes_unchanged = all(
        before[k]["sha256"] == after[k]["sha256"] and before[k]["exists"] == after[k]["exists"] for k in REQUIRED_INPUTS
    )
    for key, entry in required_entries.items():
        entry["sha256_after"] = after[key]["sha256"]
        entry["unchanged"] = bool(
            entry.get("exists") and after[key]["exists"] and entry.get("sha256_before") == after[key]["sha256"]
        ) if entry.get("exists") else None
    report = build_report(
        docs,
        required_inputs=required_entries,
        optional_inputs=optional,
        optional_docs=optional_docs,
        hashes_unchanged=hashes_unchanged,
    )
    if write_outputs:
        out_json = Path(json_path) if json_path is not None else None
        out_md = Path(md_path) if md_path is not None else None
        if out_json is not None:
            write_json(out_json, report)
        if out_md is not None:
            write_text(out_md, render_markdown(report))
    return report


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------


def _pct(x: Any, digits: int = 2, signed: bool = True) -> str:
    if not _finite(x):
        return "—"
    return f"{float(x) * 100:+.{digits}f}%" if signed else f"{float(x) * 100:.{digits}f}%"


def _g(x: Any, digits: int = 6) -> str:
    if not _finite(x):
        return "—"
    return f"{float(x):.{digits}g}"


def render_markdown(report: Mapping[str, Any]) -> str:
    lines: list[str] = []
    a = lines.append
    a("# AC 损耗跨模型比较（v015）：FEMM 2-D / Maxwell 3-D / 1-D 参考")
    a("")
    a(f"- 状态：`{report.get('status')}` — {report.get('status_basis')}")
    a(f"- 硬件状态：`{report.get('hardware_release_status')}`；记录类型：`{report.get('record_type')}`")
    a(f"- 生成时间（UTC）：`{report.get('generated_at_utc')}`")
    ms = report.get("matched_summary", {})
    a(
        f"- 同几何匹配对照点：**{ms.get('count', 0)}**；"
        f"不可直接比较的配对数：**{report.get('unmatched_summary', {}).get('count', 0)}**（全部 `comparable=False`，不进入匹配统计）"
    )
    a("- 方法：只读取已有 JSON 结果（未运行 FEMM/AEDT）；所有 1-D 数值由 `planarmag.analytical.eddy` 与 `planarmag.solvers.dowell.engine` 函数按几何/频率/电阻率重算，源 JSON 中的 1-D 数值仅用于一致性复核。")
    a("")

    # ---- inputs -----------------------------------------------------------
    a("## 1. 输入文件与可选新数据")
    a("")
    a("| 输入 | 状态 | 路径 | 大小 (B) | SHA-256（前 16 位） | 源文档状态 |")
    a("|---|---|---|---:|---|---|")
    req = report.get("inputs", {}).get("required", {})
    for key, e in req.items():
        sha = (e.get("sha256_before") or "")[:16]
        a(
            f"| `{key}` | `{e.get('status')}` | `{e.get('path')}` | {e.get('bytes', '—')} | `{sha or '—'}` | "
            f"{e.get('document_status') if e.get('document_status') is not None else '—'} |"
        )
    optional = report.get("inputs", {}).get("optional", {})
    for key, e in (optional.get("entries") or {}).items():
        sha = (e.get("sha256") or "")[:16]
        digest = e.get("digest") or {}
        brief_parts = []
        if digest.get("kind"):
            brief_parts.append(str(digest["kind"]))
        if digest.get("record_counts"):
            brief_parts.append("records=" + ",".join(f"{k}:{v}" for k, v in digest["record_counts"].items()))
        if e.get("kind") == "directory":
            brief_parts.append(f"files={e.get('file_count', '—')}")
        brief = "；".join(brief_parts) if brief_parts else "—"
        a(
            f"| `{key}` (可选) | `{e.get('status')}` | `{e.get('path')}` | {e.get('bytes', '—')} | `{sha or '—'}` | {brief} |"
        )
    missing = optional.get("missing") or []
    a("")
    a(f"- 可选 v015 数据缺失项（`NOT_AVAILABLE`，不报错）：{', '.join(f'`{m}`' for m in missing) if missing else '无'}")
    a("- 可选文件存在时纳入登记与摘要；只有 `two_foil_proximity_v015.json` 含可配对的 FEMM 两箔-对-Maxwell 两箔数据，其余可选 FEMM 研究作为支撑证据摘要，不伪造跨模型对照点。")
    a("")
    studies = report.get("optional_studies") or {}
    if studies:
        a("### 可选 v015 研究摘要")
        a("")
        a("| 可选输入 | 状态 | 角色 / 纳入方式 |")
        a("|---|---|---|")
        for key, s in studies.items():
            a(f"| `{key}` | `{s.get('status')}` | {s.get('integration', '—')} |")
        a("")
        tfo = studies.get("two_foil_proximity_v015") or {}
        if tfo.get("status") not in (None, "NOT_AVAILABLE"):
            excluded_labels = ", ".join(
                f"{e.get('case_id')}({e.get('reason')})" for e in tfo.get("excluded_variant_cases", [])
            ) or "无"
            integrated = ", ".join(tfo.get("canonical_fine_cases_integrated", [])) or "—"
            a(
                f"- `two_foil_proximity_v015`：规范细网格 AC 算例纳入 {tfo.get('n_canonical_fine_cases_integrated', 0)} 个"
                f"（{integrated}）；排除变体 {excluded_labels}；"
                f"源记录校验全部通过：{tfo.get('femm_validation_checks_all_passed')}。"
            )
        for key in ("mesh_convergence_v015", "multilayer_scan_v015", "airbox_sensitivity_v015"):
            s = studies.get(key) or {}
            if s.get("status") == "NOT_AVAILABLE":
                continue
            sc = s.get("summary_scalars") or {}
            interesting = [
                f"{k}={v}"
                for k, v in sc.items()
                if any(tok in k.lower() for tok in ("converged", "max_finest", "all_cases", "cases_recorded", "cases_solved", "cases_passed", "solves_solved", "all_boxes", "robust", "max_abs_rel_diff_r_ac", "width_trend_robust"))
            ][:6]
            a(f"- `{key}`（`{s.get('status')}`）：{'; '.join(interesting) if interesting else '已登记摘要，详见 JSON `optional_studies`'}。")
        via = studies.get("maxwell_via3d_validation") or {}
        if via.get("status") not in (None, "NOT_AVAILABLE"):
            js = via.get("json_summaries") or []
            labels = [
                f"{j.get('relative_path')}（document_status={j.get('document_status')}, verified_live={j.get('verified_live')}, campaign_complete={j.get('campaign_complete')}, is_solver_result={j.get('is_solver_result')}）"
                for j in js
            ]
            a(f"- `maxwell_via3d_validation`（`{via.get('status')}`，文件数 {via.get('file_count')}）：{'；'.join(labels) if labels else '已登记目录摘要'}；不含 FEMM 2-D 行，不新增匹配对照点。")
        a("")

    # ---- matched ----------------------------------------------------------
    a("## 2. 同几何可比较：FEMM vs Maxwell（几何/拓扑/材料/激励匹配）")
    a("")
    rows = report.get("matched_comparisons", [])
    if rows:
        a("| 对照组 | f (kHz) | FEMM 来源 / case | Maxwell case | R_ac/R_dc FEMM | R_ac/R_dc Maxwell | FEMM vs Maxwell | R_ac FEMM (Ω) | R_ac Maxwell (Ω) | R_ac 相对差 | 双面 1-D | 单面 Dowell m=1 | FEMM vs 双面 1-D | Maxwell vs 双面 1-D | FEMM vs Dowell | Maxwell vs Dowell |")
        a("|---|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        family_short = {
            "single_foil_vs_maxwell_single_block": "A 单箔-单铜板",
            "two_coupled_foils_vs_maxwell_two_foils": "B 双箔-双箔",
        }
        for r in rows:
            f = r["femm"]
            m = r["maxwell"]
            d = r["femm_vs_maxwell"]
            o = r["one_d"]
            fam = family_short.get(r.get("pair_family"), r.get("pair_family") or "—")
            a(
                f"| {fam} | {r['frequency_hz'] / 1e3:g} | `{f['source']}` / `{f['case_id']}` | `{m['case_id']}` | "
                f"{f['r_ac_over_r_dc']:.4f} | {m['r_ac_over_r_dc']:.4f} | {_pct(d['r_ac_over_r_dc_rel_diff'])} | "
                f"{_g(f['r_ac_ohm'])} | {_g(m['r_ac_ohm'])} | {_pct(d['r_ac_ohm_rel_diff'])} | "
                f"{o['two_sided_symmetric_f_r']:.4f} | {o['one_sided_dowell_m1_f_r']:.4f} | "
                f"{_pct(o['femm_vs_two_sided_symmetric_1d_rel_diff'])} | {_pct(o['maxwell_vs_two_sided_symmetric_1d_rel_diff'])} | "
                f"{_pct(o['femm_vs_one_sided_dowell_m1_rel_diff'])} | {_pct(o['maxwell_vs_one_sided_dowell_m1_rel_diff'])} |"
            )
        a("")
        a("- A 单箔-单铜板：5 × 0.5 mm 截面、电流方向 20 mm、单箔孤立双面场、σ = 58 MS/m、峰值 1 A；FEMM 为 2-D 平面挤出，Maxwell 为 3-D 端面电流端子。")
        a("- B 双箔-双箔：两片 5 × 0.5 mm 箔、间隙 0.2 mm、电流方向 20 mm、反向峰值 1 A、单面耦合场；FEMM 用 58.00464 MS/m（ρ=1.724e-8 Ω·m），Maxwell 用 58 MS/m（差异 0.008%，R_dc 相对差 -0.008% 已计入）；Maxwell 每箔值按两片相同箔等损耗拆分（仅有总 SolidLoss），FEMM 每箔值取两镜像电路均值。")
        a("- 两组均为 2-D 挤出 vs 3-D 端面端子模型；R_ac/R_dc 为主指标，Ω 量纲 R_ac 仅在长度/电导率匹配下作次要对照（A 组两者均匹配；B 组电导率差 0.008%）。")
        a("")
    else:
        a("**无几何匹配对照点**：状态为 `UNVERIFIED`，未凑任何跨模型差值。")
    a("")
    a("### 匹配统计（仅统计 `comparable=True` 的点）")
    a("")
    a("| 指标 | n | 最大绝对相对差 | 平均绝对相对差 | 有符号范围 | 最大点 |")
    a("|---|---:|---:|---:|---|---|")
    metric_labels = {
        "femm_vs_maxwell_r_ac_over_r_dc": "FEMM vs Maxwell（R_ac/R_dc，主指标）",
        "femm_vs_maxwell_r_ac_ohm": "FEMM vs Maxwell（R_ac，Ω）",
        "femm_vs_maxwell_r_dc_ohm": "FEMM vs Maxwell（R_dc，Ω）",
        "femm_vs_two_sided_symmetric_1d": "FEMM vs 双面对称 1-D",
        "femm_vs_one_sided_dowell_m1": "FEMM vs 单面 Dowell m=1",
        "maxwell_vs_two_sided_symmetric_1d": "Maxwell vs 双面对称 1-D",
        "maxwell_vs_one_sided_dowell_m1": "Maxwell vs 单面 Dowell m=1",
    }
    for key, label in metric_labels.items():
        m = (ms.get("metrics") or {}).get(key, {})
        rng = "—"
        if _finite(m.get("min_signed_rel_diff")) and _finite(m.get("max_signed_rel_diff")):
            rng = f"{_pct(m['min_signed_rel_diff'])} … {_pct(m['max_signed_rel_diff'])}"
        a(
            f"| {label} | {m.get('count', 0)} | {_pct(m.get('max_abs_rel_diff'), signed=False)} | {_pct(m.get('mean_abs_rel_diff'), signed=False)} | "
            f"{rng} | {m.get('max_abs_case') or '—'} |"
        )
    a("")
    by_family = ms.get("by_pair_family") or {}
    if by_family:
        a("按对照组分项（R_ac/R_dc 主指标，其余指标同见上表与 JSON）：")
        a("")
        a("| 对照组 | n | FEMM vs Maxwell 最大绝对相对差 | FEMM vs Maxwell 平均绝对相对差 | FEMM vs 双面 1-D 最大 | Maxwell vs 双面 1-D 最大 | FEMM vs Dowell 最大 | Maxwell vs Dowell 最大 |")
        a("|---|---:|---:|---:|---:|---:|---:|---:|")
        for fam, fs in by_family.items():
            fm = fs.get("metrics", {})
            a(
                f"| `{fam}` | {fs.get('count', 0)} | {_pct((fm.get('femm_vs_maxwell_r_ac_over_r_dc') or {}).get('max_abs_rel_diff'), signed=False)} | "
                f"{_pct((fm.get('femm_vs_maxwell_r_ac_over_r_dc') or {}).get('mean_abs_rel_diff'), signed=False)} | "
                f"{_pct((fm.get('femm_vs_two_sided_symmetric_1d') or {}).get('max_abs_rel_diff'), signed=False)} | "
                f"{_pct((fm.get('maxwell_vs_two_sided_symmetric_1d') or {}).get('max_abs_rel_diff'), signed=False)} | "
                f"{_pct((fm.get('femm_vs_one_sided_dowell_m1') or {}).get('max_abs_rel_diff'), signed=False)} | "
                f"{_pct((fm.get('maxwell_vs_one_sided_dowell_m1') or {}).get('max_abs_rel_diff'), signed=False)} |"
            )
        a("")
    if rows:
        seen_families = set()
        for r in rows:
            fam = r.get("pair_family")
            if fam in seen_families:
                continue
            seen_families.add(fam)
            a(f"- `{fam}` 说明：{r['caveats'][0]}")
        a("- 其余注意事项（电导率/等损耗拆分/源记录状态）见 JSON `matched_comparisons[].caveats`；本比较不改写、不重评任何源求解器记录状态。")
        a("")

    # ---- unmatched --------------------------------------------------------
    a("## 3. 不可直接比较（`comparable=False`，不计入匹配统计）")
    a("")
    us = report.get("unmatched_summary", {})
    a(f"- 总数：{us.get('count', 0)}；全部 `comparable=False`：{us.get('comparable_false_count', 0)} == {us.get('count', 0)}；`excluded_from_matched_statistics=True`")
    a(f"- 按 Maxwell 模型：{json.dumps(us.get('by_maxwell_model', {}), ensure_ascii=False)}")
    a(f"- 按原因代码计数：{json.dumps(us.get('by_reason_code', {}), ensure_ascii=False)}")
    a("")
    unmatched = report.get("unmatched_comparisons", [])
    if unmatched:
        a("| f (kHz) | FEMM（来源/case，截面×长度 mm） | Maxwell 模型/case | 关系类别 | 原因代码 |")
        a("|---:|---|---|---|---|")
        for u in unmatched:
            gf = u["femm"]
            gm = u["maxwell"]
            a(
                f"| {u['frequency_hz'] / 1e3:g} | `{gf['source']}` / `{gf['case_id']}`，"
                f"{gf['width_mm']:g}×{gf['thickness_mm']:g}×{gf['length_mm']:g} | `{gm['source']}` / `{gm['case_id']}` | "
                f"`{u['relation']}` | {', '.join(u['reason_codes'])} |"
            )
        a("")
        # Show full reasons for representative mismatches.
        wanted = []
        for u in unmatched:
            gf, gm = u["femm"], u["maxwell"]
            if (
                gf["source"] == "femm_ac_probe"
                and gf["case_id"] == "ac_100khz_fine"
                and gm["source"] in ("maxwell_block_3d", "maxwell_two_foils_3d")
            ):
                wanted.append(u)
            if gf["source"] == "ac_crosscheck_femm2d" and gf["case_id"] == "w5_d1000_ac_400khz_fine" and gm["source"] == "maxwell_block_3d":
                wanted.append(u)
            if (
                gf["source"] == "foil_scan_v014"
                and gf["case_id"] == "w5mm_t0p5mm_f100khz"
                and gm["source"] == "maxwell_two_foils_3d"
            ):
                wanted.append(u)
        if wanted:
            a("代表性不匹配原因（完整列表见 JSON `unmatched_comparisons`）：")
            a("")
            for u in wanted[:6]:
                a(f"- `{u['pair_id']}`：")
                for reason in u["reasons"]:
                    a(f"  - {reason}")
            a("")
    else:
        a("无不可比配对。")
        a("")
    unpaired = report.get("unpaired_model_points") or {}
    if unpaired:
        a("未参与配对的模型点（无同频率 FEMM 对照）：")
        for src, items in unpaired.items():
            labels = ", ".join(f"{it['case_id']} ({it['frequency_label']})" for it in items)
            a(f"- `{src}`：{labels}")
        a("")

    # ---- 1-D applicability ------------------------------------------------
    app = report.get("one_d_applicability", {}).get("foil_scan_18", {})
    a("## 4. 1-D 适用范围与偏差范围（foil_scan 18 点）")
    a("")
    a("定义：相对差 = (FEMM R_ac/R_dc − 1-D F_R) / 1-D F_R。双面对称 1-D 为 `Re[(z/2)coth(z/2)]`（由 `slab_ac_resistance_factor(t/2)` 重算），单面为 Dowell m=1 `Re[z coth(z)]`（由 `dowell_foil_factor(t, m=1)` 重算）。")
    a("")
    if app.get("points"):
        br = app.get("bracket", {})
        vs_sym_o = app.get("vs_two_sided_symmetric", {}).get("overall", {})
        vs_dow_o = app.get("vs_one_sided_dowell_m1", {}).get("overall", {})
        a(
            f"- 相对双面对称 1-D 的偏差范围：**{_pct(vs_sym_o.get('min'))} … {_pct(vs_sym_o.get('max'))}**"
            f"（最小 `{vs_sym_o.get('min_case')}`，最大 `{vs_sym_o.get('max_case')}`；平均绝对 {_pct(vs_sym_o.get('mean_abs'), signed=False)}）"
        )
        a(
            f"- 相对单面 Dowell m=1 的偏差范围：**{_pct(vs_dow_o.get('min'))} … {_pct(vs_dow_o.get('max'))}**"
            f"（最小 `{vs_dow_o.get('min_case')}`，最大 `{vs_dow_o.get('max_case')}`；平均绝对 {_pct(vs_dow_o.get('mean_abs'), signed=False)}）"
        )
        a(
            f"- 落在 1-D 区间 [双面, 单面] 内的点数：**{br.get('between_count')}/{br.get('total')}**；"
            f"落在区间外（1-D 区间不适用）：**{br.get('outside_count')}/{br.get('total')}**"
        )
        if br.get("outside_cases"):
            a(f"- 区间外算例：{', '.join(f'`{c}`' for c in br['outside_cases'])}")
        af = app.get("applicability_failure") or {}
        af_sym = af.get("deviation_range_vs_two_sided_symmetric_on_outside_cases") or {}
        af_dow = af.get("deviation_range_vs_one_sided_dowell_m1_on_outside_cases") or {}
        if af:
            a(
                f"- 1-D applicability 失败范围（仅在区间外的 {af.get('outside_count')} 点上）：vs 双面 1-D "
                f"{_pct(af_sym.get('min'))} … {_pct(af_sym.get('max'))}；vs 单面 Dowell m=1 "
                f"{_pct(af_dow.get('min'))} … {_pct(af_dow.get('max'))}（说明：1-D 无限宽假设不适用，不是求解器失败）。"
            )
        a("")
        a("### 4.1 按宽度 / 厚度 / 频率分组的偏差范围")
        a("")
        a("| 分组维度 | 取值 | n | vs 双面对称 1-D（min … max） | vs 单面 Dowell m=1（min … max） | 平均绝对（双面 / 单面） | 1-D 区间外点数 |")
        a("|---|---|---:|---|---|---|---:|")
        for dim_key, dim_label in (
            ("by_width_mm", "宽度 (mm)"),
            ("by_thickness_mm", "厚度 (mm)"),
            ("by_frequency_khz", "频率 (kHz)"),
        ):
            sym_groups = app.get("vs_two_sided_symmetric", {}).get(dim_key, {})
            dow_groups = app.get("vs_one_sided_dowell_m1", {}).get(dim_key, {})
            for val in sorted(sym_groups, key=lambda s: float(s)):
                s = sym_groups[val]
                d = dow_groups.get(val, {})
                a(
                    f"| {dim_label} | {val} | {s.get('n', 0)} | {_pct(s.get('min'))} … {_pct(s.get('max'))} | "
                    f"{_pct(d.get('min'))} … {_pct(d.get('max'))} | "
                    f"{_pct(s.get('mean_abs'), signed=False)} / {_pct(d.get('mean_abs'), signed=False)} | {s.get('outside_1d_bracket_count', 0)} |"
                )
        a("")
        a("### 4.2 18 点明细")
        a("")
        a("| case | w (mm) | t (mm) | f (kHz) | FEMM R_ac/R_dc | 双面 1-D | 单面 Dowell | FEMM vs 双面 | FEMM vs Dowell | 在 1-D 区间内 | 区间外方向 |")
        a("|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|")
        for p in app["points"]:
            a(
                f"| `{p['case_id']}` | {p['width_mm']:g} | {p['thickness_mm']:g} | {p['frequency_khz']:g} | "
                f"{p['femm_r_ac_over_r_dc']:.4f} | {p['two_sided_symmetric_f_r']:.4f} | {p['one_sided_dowell_m1_f_r']:.4f} | "
                f"{_pct(p['rel_diff_vs_two_sided_symmetric'])} | {_pct(p['rel_diff_vs_one_sided_dowell_m1'])} | "
                f"{p['between_1d_brackets']} | {p['outside_bracket_side'] or '—'} |"
            )
        a("")
        rc = app.get("recompute_consistency", {}).get("max_abs_diff_vs_reported_values", {})
        a(
            "- 重算与源 JSON 一致性：R_ac/R_dc 最大差 "
            f"{_g(rc.get('r_ac_over_r_dc'), 3)}；双面 1-D 最大差 {_g(rc.get('two_sided_symmetric_f_r'), 3)}；"
            f"Dowell 最大差 {_g(rc.get('one_sided_dowell_m1_f_r'), 3)}；逐点相对差最大差 "
            f"{_g(max(rc.get('rel_diff_vs_two_sided_symmetric') or 0.0, rc.get('rel_diff_vs_one_sided_dowell_m1') or 0.0), 3)}。"
        )
    else:
        a("foil_scan 数据不可用：1-D 适用范围为 `UNVERIFIED`，未给出数值。")
    a("")

    # ---- checks & limitations --------------------------------------------
    a("## 5. 一致性与重算校验")
    a("")
    a("| 检查 | gating | 通过 | 数值 | 限值 | 说明 |")
    a("|---|---|---|---:|---:|---|")
    for c in report.get("checks", []):
        val = c.get("value")
        val_s = f"{val:.3e}" if isinstance(val, float) else str(val)
        lim = c.get("limit")
        lim_s = f"{lim:g}" if isinstance(lim, (int, float)) and not isinstance(lim, bool) else str(lim)
        a(f"| `{c['name']}` | {c['gating']} | {c['passed']} | {val_s} | {lim_s} | {c['note']} |")
    a("")
    a("## 6. 局限")
    a("")
    for lim in report.get("limitations", []):
        a(f"- {lim}")
    a("")
    a("---")
    a(f"数据文件：`artifacts/validation/ac_model_comparison_v015.json`（本 Markdown 由 `scripts/compare_ac_models.py` 同步生成）。")
    a("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=str(ROOT), help="project root to read inputs from")
    parser.add_argument("--json", dest="json_path", default=str(DEFAULT_JSON), help="output JSON path")
    parser.add_argument("--md", dest="md_path", default=str(DEFAULT_MD), help="output Markdown path")
    parser.add_argument("--no-write", action="store_true", help="compute only; do not write outputs")
    args = parser.parse_args(argv)
    report = run_comparison(
        args.root,
        json_path=args.json_path,
        md_path=args.md_path,
        write_outputs=not args.no_write,
    )
    ms = report["matched_summary"]
    usable = report["one_d_applicability"]["foil_scan_18"].get("n_points", 0)
    print(f"[compare_ac_models] status={report['status']} matched={ms['count']} unmatched={report['unmatched_summary']['count']} foil_scan_points={usable}")
    if ms["count"]:
        m = ms["metrics"]["femm_vs_maxwell_r_ac_over_r_dc"]
        print(
            f"[compare_ac_models] FEMM vs Maxwell R_ac/R_dc: max|rel|={m['max_abs_rel_diff']*100:.3f}% "
            f"mean|rel|={m['mean_abs_rel_diff']*100:.3f}%"
        )
    else:
        print("[compare_ac_models] UNVERIFIED: no geometry-matched FEMM-vs-Maxwell points available")
    missing = (report.get("inputs", {}).get("optional") or {}).get("missing", [])
    if missing:
        print("[compare_ac_models] optional NOT_AVAILABLE: " + ", ".join(missing))
    if not args.no_write:
        print(f"[compare_ac_models] wrote {args.json_path} and {args.md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
