"""Studio V1 benchmark pack, five-source comparison matrix and 6 kW sensitivity.

This module is an **offline, read-only** application layer on top of the
repository's audited research artifacts.  It never calls a solver, a network
service, EDA tools, PLECS or Zotero; it only reads JSON/CSV/JSONL/Markdown
files that already exist in the repository (and gracefully falls back to an
embedded, explicitly flagged snapshot when a file is absent).  It writes
nothing unless the caller explicitly invokes :func:`write_benchmark_csv` with
a path under ``<root>/artifacts/v1_studio/``.

Five benchmark objects
----------------------
1. ``shindo2025_via_placement`` — Shindo et al., INTELEC 2025, 4 via placements
   x 2 PCB spacings (source: T18 extraction/digitization).
2. ``prakash2026_6kw_llc`` — Prakash & Li, APEC 2026, 6 kW 800 V/50 V LLC
   (source: T19 audit + archived 6 kW Maxwell matrix, read-only).
3. ``ranjram2019_planar_magnetic_terminations`` — Ranjram, Acosta & Perreault,
   COMPEL 2019, planar magnetic terminations (curated v014 rows, 2-D Maxwell
   simulation facts).
4. ``prakash2023_tpel_termination_optimization`` — Prakash, Nabih & Li, TPEL
   2023 (catalog record only; full text unavailable locally, no fabricated
   numeric facts).
5. ``innoscience_db055_12kw`` — Innoscience DB055-INNDDD12KA1 12 kW HVDC demo
   manual (converter-level facts from curated v018 N6 note only; no planar
   transformer numeric table).

Reproduction status vocabulary (used only for ``reproduction_status``)
-----------------------------------------------------------------------
``VERIFIED``          complete inputs reproduced/recomputed with recorded checks
``SOLVED_UNVERIFIED`` a local solver/model result exists but is not a verified
                      reproduction of the paper target (scope/input mismatch)
``UNVERIFIED``        paper facts audited but reproduction not achieved
                      (conflicting/missing inputs)
``NOT_ATTEMPTED``     no reproduction attempted (missing capability/inputs)
``UNAVAILABLE``       required source document/data is not available locally

No benchmark reaches ``VERIFIED`` reproduction in this round and **no new
solver run was performed**.  Hardware is always ``NOT_RELEASED``.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from planarmag.analytical.eddy import slab_ac_resistance_factor

__all__ = [
    "HARDWARE_STATUS",
    "REPRODUCTION_STATUSES",
    "SOURCE_TYPES",
    "SOURCE_TIER",
    "BENCHMARK_IDS",
    "get_benchmark_pack",
    "build_comparison_matrix",
    "sensitivity_6kw",
    "reproduction_status_summary",
    "write_benchmark_csv",
]

SCHEMA_VERSION = "1.0"
HARDWARE_STATUS = "NOT_RELEASED"

PROJECT_ROOT = Path(__file__).resolve().parents[3]

REPRODUCTION_STATUSES = (
    "VERIFIED",
    "SOLVED_UNVERIFIED",
    "UNVERIFIED",
    "NOT_ATTEMPTED",
    "UNAVAILABLE",
)

SOURCE_TYPES = ("theory", "femm", "maxwell", "paper_simulation", "paper_experiment")
SOURCE_TIER = {
    "theory": "L0_L1_ANALYTICAL",
    "femm": "L2_FEMM_2D_AC",
    "maxwell": "L3_MAXWELL_3D",
    "paper_simulation": "PAPER_SIMULATION_AUTHOR",
    "paper_experiment": "PAPER_EXPERIMENT_AUTHOR",
}

BENCHMARK_IDS = (
    "shindo2025_via_placement",
    "prakash2026_6kw_llc",
    "ranjram2019_planar_magnetic_terminations",
    "prakash2023_tpel_termination_optimization",
    "innoscience_db055_12kw",
)

# Repository-relative input paths (read-only).
T18_DIR = Path("artifacts/runs/PM020-OC20-20261229/tasks/T18")
T18_RESULT = T18_DIR / "result.json"
T18_CSV = T18_DIR / "shindo2025_via_resistance_4x2.csv"
T18_FIG17 = T18_DIR / "shindo2025_fig17_layer_loss.csv"
T18_FIG21 = T18_DIR / "shindo2025_fig21_secondary_currents.csv"
T18_REPORT = T18_DIR / "report.md"

T19_DIR = Path("artifacts/runs/PM020-OC20-20261229/tasks/T19")
T19_RESULT = T19_DIR / "result.json"
T19_FACTS = T19_DIR / "paper_facts.csv"
T19_REPORT = T19_DIR / "report.md"

MATRIX6K_DIR = Path("artifacts/experiments/PM020-20261229-01a2c024/matrix6k")
MATRIX6K_RECALC = MATRIX6K_DIR / "recalculation.json"
MATRIX6K_DIFFERENCE = MATRIX6K_DIR / "difference.csv"
MATRIX6K_SR = MATRIX6K_DIR / "SR_615k.json"
MATRIX6K_SR_CSV = MATRIX6K_DIR / "SR_615k_last_cycle.csv"
MATRIX6K_CUTS = MATRIX6K_DIR / "candidate" / "cuts.csv"
MATRIX6K_PCB = MATRIX6K_DIR / "candidate" / "pcb.json"
MATRIX6K_CONV = MATRIX6K_DIR / "candidate" / "pcb.conv"
MATRIX6K_Z = MATRIX6K_DIR / "candidate" / "pcb_z.txt"
MATRIX6K_INTERFACE = MATRIX6K_DIR / "group16k5_interface.json"

PM020_SUMMARY = Path("artifacts/experiments/PM020-20261229-01a2c024/report/summary.json")
PM020_WINDING = Path("artifacts/experiments/PM020-20261229-01a2c024/report/winding.json")
PM020_RESEARCH_BRIEF = Path("artifacts/experiments/PM020-20261229-01a2c024/report/研究简报.md")
FEMM_MULTILAYER = Path("artifacts/validation/dowell_vs_femm_multilayer_v016.json")
AC_COMPARISON = Path("artifacts/validation/ac_model_comparison_v015.json")
MAXWELL_VIA_VALIDATION = Path("artifacts/validation/maxwell_via_validation_v016_summary.json")
MAXWELL_VIA_COMPLETE = Path(
    "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json"
)
MAXWELL_DC_V018 = Path("artifacts/maxwell_via3d_dc_v018/via3d_dc_summary.json")
MAXWELL_LOWFREQ_V017 = Path("artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json")

CATALOG = Path("databases/literature/catalog.jsonl")
CURATED_DIR = Path("datasets/literature")
CURATED_GLOB = "curated_benchmark_points_v01*.jsonl"
CURATED_V018_MD = Path("docs/research/curated_benchmarks_v018.md")
BENCH_REPRO_V15_MD = Path("docs/research/benchmark_reproducibility_v015.md")
ZOTERO_NUMERIC_MANIFEST = Path("datasets/literature/zotero_numeric_manifest_v013.json")

ARTIFACTS_EXPORT_ROOT = Path("artifacts") / "v1_studio"

DIFF_CONVENTION = (
    "difference_pct = (source_value - reference_value) / reference_value * 100. "
    "When an entry lists several items, difference_pct is the signed mean relative "
    "difference across the listed items and difference_detail holds every item."
)


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------
def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return path.as_posix()


def _root_dir(root: Path | str | None) -> Path:
    return Path(root).resolve() if root is not None else PROJECT_ROOT


def _meta_missing(rel_path: str | Path) -> dict:
    return {
        "path": Path(rel_path).as_posix(),
        "exists": False,
        "bytes": None,
        "sha256": None,
        "error": None,
    }


def _load_json_rel(rel_path: str | Path, root: Path) -> tuple[Any, dict]:
    path = root / rel_path
    rel = Path(rel_path).as_posix()
    if not path.is_file():
        return None, _meta_missing(rel)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        meta = _meta_missing(rel)
        meta["error"] = f"{type(exc).__name__}: {exc}"
        return None, meta
    meta = {"path": rel, "exists": True, "bytes": len(raw), "sha256": _sha256_bytes(raw), "error": None}
    try:
        return json.loads(raw.decode("utf-8-sig")), meta
    except (UnicodeDecodeError, ValueError) as exc:
        meta["error"] = f"{type(exc).__name__}: {exc}"
        return None, meta


def _load_text_rel(rel_path: str | Path, root: Path) -> tuple[str | None, dict]:
    path = root / rel_path
    rel = Path(rel_path).as_posix()
    if not path.is_file():
        return None, _meta_missing(rel)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        meta = _meta_missing(rel)
        meta["error"] = f"{type(exc).__name__}: {exc}"
        return None, meta
    meta = {"path": rel, "exists": True, "bytes": len(raw), "sha256": _sha256_bytes(raw), "error": None}
    try:
        return raw.decode("utf-8-sig"), meta
    except UnicodeDecodeError as exc:
        meta["error"] = f"{type(exc).__name__}: {exc}"
        return None, meta


def _load_csv_rel(rel_path: str | Path, root: Path) -> tuple[list[dict] | None, dict]:
    text, meta = _load_text_rel(rel_path, root)
    if text is None:
        return None, meta
    try:
        reader = csv.DictReader(io.StringIO(text))
        rows = [dict(r) for r in reader]
    except (csv.Error, UnicodeError) as exc:
        meta["error"] = f"{type(exc).__name__}: {exc}"
        return None, meta
    return rows, meta


def _load_jsonl_rel(rel_path: str | Path, root: Path) -> tuple[list[dict] | None, dict]:
    text, meta = _load_text_rel(rel_path, root)
    if text is None:
        return None, meta
    rows: list[dict] = []
    try:
        for lineno, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            rows.append(json.loads(line))
    except ValueError as exc:
        meta["error"] = f"line {lineno}: {type(exc).__name__}: {exc}"
        return None, meta
    return rows, meta


def _num(value: Any) -> float | None:
    """Parse a finite float or return None (blank / non-numeric / non-finite)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
    else:
        s = str(value).strip()
        if not s:
            return None
        try:
            f = float(s)
        except ValueError:
            return None
    return f if math.isfinite(f) else None


def _finite_num(value: Any) -> float | None:
    return _num(value)


def _pct(value: float, reference: float) -> float | None:
    if reference == 0 or not (math.isfinite(value) and math.isfinite(reference)):
        return None
    return (value - reference) / reference * 100.0


def _mean(values: list[float]) -> float | None:
    vals = [v for v in values if v is not None and math.isfinite(v)]
    if not vals:
        return None
    return sum(vals) / len(vals)


def _integer(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    try:
        f = float(str(value).strip())
    except ValueError:
        return None
    if math.isfinite(f) and f.is_integer():
        return int(f)
    return None


def _is_close(a: float | None, b: float | None, rel_tol: float = 1e-7, abs_tol: float = 1e-9) -> bool:
    if a is None or b is None:
        return False
    return math.isclose(a, b, rel_tol=rel_tol, abs_tol=abs_tol)


# ---------------------------------------------------------------------------
# Embedded fallback snapshots (used only when the audited file is absent)
# ---------------------------------------------------------------------------
_SHINDO_FALLBACK_ROWS: list[dict[str, str]] = [
    {"placement": "Placement1", "spacing_mm": "0.125", "prototype": "Prototype1", "total_resistance_mohm": "642.0", "total_uncertainty_mohm": "0.5", "total_value_origin": "printed_in_text_exact", "additional_resistance_reported_mohm": "140.0", "additional_uncertainty_mohm": "0.5", "additional_status": "reported_fig15_additional_increase", "additional_source": "Fig. 15 printed bar label (pixel check agrees <=0.3 mOhm)", "ideal_reference_mohm": "502.0", "total_minus_ideal_mohm": "140.0", "derived_uncertainty_mohm": "1.5", "note": "Subtracting R_ideal=502 mOhm from total equals Fig. 15 value (self-consistent)."},
    {"placement": "Placement1", "spacing_mm": "1.0", "prototype": "Prototype5", "total_resistance_mohm": "602.0", "total_uncertainty_mohm": "0.5", "total_value_origin": "printed_in_text_exact", "additional_resistance_reported_mohm": "", "additional_uncertainty_mohm": "", "additional_status": "not_reported_for_d1.0_derived_only", "additional_source": "No equivalent of Fig. 15 is given for d=1.0 mm in the paper", "ideal_reference_mohm": "502.0", "total_minus_ideal_mohm": "100.0", "derived_uncertainty_mohm": "1.5", "note": "Derived as total(Fig.20) - 502 mOhm; assumes the same ideal-transformer reference R_ideal=502 mOhm also applies at d=1.0 mm (not stated by authors)."},
    {"placement": "Placement2", "spacing_mm": "0.125", "prototype": "Prototype2", "total_resistance_mohm": "626.0", "total_uncertainty_mohm": "2.0", "total_value_origin": "digitized_from_fig20_bar", "additional_resistance_reported_mohm": "124.0", "additional_uncertainty_mohm": "0.5", "additional_status": "reported_fig15_additional_increase", "additional_source": "Fig. 15 printed bar label (pixel check agrees <=0.3 mOhm)", "ideal_reference_mohm": "502.0", "total_minus_ideal_mohm": "124.0", "derived_uncertainty_mohm": "3.0", "note": "Subtracting R_ideal=502 mOhm from total equals Fig. 15 value (self-consistent)."},
    {"placement": "Placement2", "spacing_mm": "1.0", "prototype": "Prototype6", "total_resistance_mohm": "594.0", "total_uncertainty_mohm": "3.0", "total_value_origin": "digitized_from_fig20_bar", "additional_resistance_reported_mohm": "", "additional_uncertainty_mohm": "", "additional_status": "not_reported_for_d1.0_derived_only", "additional_source": "No equivalent of Fig. 15 is given for d=1.0 mm in the paper", "ideal_reference_mohm": "502.0", "total_minus_ideal_mohm": "92.0", "derived_uncertainty_mohm": "4.0", "note": "Derived as total(Fig.20) - 502 mOhm; assumes the same ideal-transformer reference R_ideal=502 mOhm also applies at d=1.0 mm (not stated by authors)."},
    {"placement": "Placement3", "spacing_mm": "0.125", "prototype": "Prototype3", "total_resistance_mohm": "615.0", "total_uncertainty_mohm": "2.0", "total_value_origin": "digitized_from_fig20_bar", "additional_resistance_reported_mohm": "113.0", "additional_uncertainty_mohm": "0.5", "additional_status": "reported_fig15_additional_increase", "additional_source": "Fig. 15 printed bar label (pixel check agrees <=0.3 mOhm)", "ideal_reference_mohm": "502.0", "total_minus_ideal_mohm": "113.0", "derived_uncertainty_mohm": "3.0", "note": "Subtracting R_ideal=502 mOhm from total equals Fig. 15 value (self-consistent)."},
    {"placement": "Placement3", "spacing_mm": "1.0", "prototype": "Prototype7", "total_resistance_mohm": "592.0", "total_uncertainty_mohm": "3.0", "total_value_origin": "digitized_from_fig20_bar", "additional_resistance_reported_mohm": "", "additional_uncertainty_mohm": "", "additional_status": "not_reported_for_d1.0_derived_only", "additional_source": "No equivalent of Fig. 15 is given for d=1.0 mm in the paper", "ideal_reference_mohm": "502.0", "total_minus_ideal_mohm": "90.0", "derived_uncertainty_mohm": "4.0", "note": "Derived as total(Fig.20) - 502 mOhm; assumes the same ideal-transformer reference R_ideal=502 mOhm also applies at d=1.0 mm (not stated by authors)."},
    {"placement": "Placement4", "spacing_mm": "0.125", "prototype": "Prototype4", "total_resistance_mohm": "602.0", "total_uncertainty_mohm": "0.5", "total_value_origin": "printed_in_text_exact", "additional_resistance_reported_mohm": "100.0", "additional_uncertainty_mohm": "0.5", "additional_status": "reported_fig15_additional_increase", "additional_source": "Fig. 15 printed bar label (pixel check agrees <=0.3 mOhm)", "ideal_reference_mohm": "502.0", "total_minus_ideal_mohm": "100.0", "derived_uncertainty_mohm": "1.5", "note": "Subtracting R_ideal=502 mOhm from total equals Fig. 15 value (self-consistent)."},
    {"placement": "Placement4", "spacing_mm": "1.0", "prototype": "Prototype8", "total_resistance_mohm": "589.0", "total_uncertainty_mohm": "0.5", "total_value_origin": "printed_in_text_exact", "additional_resistance_reported_mohm": "", "additional_uncertainty_mohm": "", "additional_status": "not_reported_for_d1.0_derived_only", "additional_source": "No equivalent of Fig. 15 is given for d=1.0 mm in the paper", "ideal_reference_mohm": "502.0", "total_minus_ideal_mohm": "87.0", "derived_uncertainty_mohm": "1.5", "note": "Derived as total(Fig.20) - 502 mOhm; assumes the same ideal-transformer reference R_ideal=502 mOhm also applies at d=1.0 mm (not stated by authors)."},
]

_SHINDO_FALLBACK_FIG17_SUMMARY = {
    "Prototype1": {"layers_1_8_sum_w": 0.6019, "connection_pin_w": 0.0066, "total_copper_loss_w": 0.6084, "connection_pin_share_pct": 1.08},
    "Prototype2": {"layers_1_8_sum_w": 0.5985, "connection_pin_w": 0.0064, "total_copper_loss_w": 0.6049, "connection_pin_share_pct": 1.06},
    "Prototype3": {"layers_1_8_sum_w": 0.5842, "connection_pin_w": 0.0062, "total_copper_loss_w": 0.5904, "connection_pin_share_pct": 1.05},
    "Prototype4": {"layers_1_8_sum_w": 0.5876, "connection_pin_w": 0.0065, "total_copper_loss_w": 0.5941, "connection_pin_share_pct": 1.10},
}

_SHINDO_FALLBACK_FIG21 = [
    {"prototype": "Prototype1", "placement": "Placement1", "spacing_mm": 0.125, "A1_a": 4.58, "A2_a": 7.26, "sum_a": 11.84, "A2_share_pct": 61.32},
    {"prototype": "Prototype2", "placement": "Placement2", "spacing_mm": 0.125, "A1_a": 4.35, "A2_a": 7.45, "sum_a": 11.80, "A2_share_pct": 63.14},
    {"prototype": "Prototype3", "placement": "Placement3", "spacing_mm": 0.125, "A1_a": 4.20, "A2_a": 7.60, "sum_a": 11.80, "A2_share_pct": 64.41},
    {"prototype": "Prototype4", "placement": "Placement4", "spacing_mm": 0.125, "A1_a": 4.22, "A2_a": 7.67, "sum_a": 11.89, "A2_share_pct": 64.51},
    {"prototype": "Prototype5", "placement": "Placement1", "spacing_mm": 1.0, "A1_a": 5.37, "A2_a": 6.32, "sum_a": 11.69, "A2_share_pct": 54.06},
    {"prototype": "Prototype6", "placement": "Placement2", "spacing_mm": 1.0, "A1_a": 5.20, "A2_a": 6.61, "sum_a": 11.81, "A2_share_pct": 55.97},
    {"prototype": "Prototype7", "placement": "Placement3", "spacing_mm": 1.0, "A1_a": 5.12, "A2_a": 6.67, "sum_a": 11.79, "A2_share_pct": 56.57},
    {"prototype": "Prototype8", "placement": "Placement4", "spacing_mm": 1.0, "A1_a": 5.11, "A2_a": 6.72, "sum_a": 11.83, "A2_share_pct": 56.80},
]

_SIXKW_FALLBACK: dict[str, Any] = {
    "paper": {
        "zotero_key": "YY66EZPY",
        "attachment_key": "XLDNN8C7",
        "doi": "10.1109/APEC51134.2026.11517167",
        "title": "High-Density, High-Efficiency GaN-Based 800 V/50 V LLC Converter for Future Datacenters",
        "authors": ["Pranav Raj Prakash", "Qiang Li"],
        "venue": "2026 IEEE Applied Power Electronics Conference and Exposition (APEC)",
        "year": 2026,
        "pdf_pages": 8,
        "proceedings_pages": "2790-2797",
        "pdf_path_template": "<ZOTERO_DATA>/storage/XLDNN8C7/Prakash和Li - 2026 - 面向未来数据中心的高密度高效 GaN 基 800 V50 V LLC 变换器.pdf",
        "pdf_size_bytes": 3942153,
        "pdf_sha256": "3179766b8f61a9c7e91623fa3408af83ef4a482098b91eec7f8b96c6c4ae33cf",
    },
    "lm_4M_uH": [13.061084386771718, 13.06168894585477],
    "Lsc_nH": [77.70418423271317, 77.79680005733371],
    "Pcu_W": 46.75099504443411,
    "volume_w": [7.189982405397346, 16.1911468555499, 7.197922295955326, 16.17194346049933],
    "assumptions": {
        "gap_mm": 0.32,
        "mu_r": 1300.0,
        "sigma_s_m": 44127000.0,
        "t_mm": 0.07,
        "pitch_mm": 0.35,
        "not_published": ["via and SR landing geometry", "terminal return straps", "complex material curves"],
    },
    "sequence": "SPPSSPPS",
    "frequency_hz": 615000.0,
    "excitation": {
        "ports": ["I_T1_P", "I_T1_S", "I_T2_P", "I_T2_S"],
        "actual_Isource_rms_a": [17.118980021325797, 66.64324407237564, 17.119180449261535, 66.64324407237564],
        "phase_deg": [-12.090123488499998, 180.0, -12.0891966527, 180.0],
        "waveform": "sinusoidal fundamental only",
    },
    "mesh": {"tetrahedra": 223854, "adaptive_passes_completed": 8, "adaptive_passes_max": 9, "energy_error_pct": 0.73804, "delta_energy_pct": 0.21739},
    "secondary_layer_peaks_A": {
        "T1": {"S1": 25.85636702536963, "S2": 22.323836474173902, "S3": 22.27525745625163, "S4": 24.08408205177043, "outer_fraction_pct": 52.82493175701467},
        "T2": {"S1": 25.83642041723358, "S2": 22.451800808525054, "S3": 22.07231727843261, "S4": 24.113929720986118, "outer_fraction_pct": 52.871798144620804},
    },
    "SR_replay": {
        "samples": 3519,
        "frequency_hz": 615000.0,
        "output_w": 5936.727428230971,
        "output_v": 49.73565331241456,
        "Pcu_fundamental_matrix_W": 46.93694911261079,
        "delta_vs_rated_pct": 0.39775424672765514,
    },
    "paper_secondary_loss_w": 12.2,
    "paper_sr_termination_loss_w": 18.0,
    "paper_efficiency_peak_pct": 98.75,
    "paper_efficiency_full_load_pct": 97.8,
    "paper_fig12_A": {"S1": 25.0, "S2": 27.0, "S3": 27.0, "S4": 25.0},
}

_RANJRAM_FALLBACK_META = {
    "title": "Design Considerations for Planar Magnetic Terminations",
    "authors": ["Mike K. Ranjram", "Pedro Acosta", "David J. Perreault"],
    "venue": "2019 20th Workshop on Control and Modeling for Power Electronics (COMPEL)",
    "year": 2019,
    "doi": "10.1109/COMPEL.2019.8769642",
    "zotero_key": "BQ8SJ58K",
    "attachment_key": "VD3G3ZSS",
    "fulltext_available": True,
    "attachments": [
        {"attachment_key": "VD3G3ZSS", "content_type": "application/pdf", "exists": True, "path": "<ZOTERO_DATA>/storage/VD3G3ZSS/BQ8SJ58K.pdf", "size_bytes": 6230290},
    ],
}

_RANJRAM_FALLBACK_POINTS = {
    "ranjram2019_via_array_1x5_isolation_fr_1p38": {
        "case_id": "ranjram2019_via_array_1x5_isolation_fr_1p38",
        "value": 1.38,
        "unit": "1",
        "quantity": "via_array_AC_resistance_factor_FR_Rac_over_Rdc",
        "source_kind": "PAPER_SIMULATION",
        "status": "CURATED_NOT_REPRODUCED",
        "page": 2,
        "frequency_hz": 1000000.0,
        "solver": "2D ANSYS Maxwell",
        "array": "1x5 vias in isolation (single row)",
        "via_radius_mil": 10.0,
        "via_edge_to_edge_spacing_mil": 10.0,
        "n_vias": 5,
        "current_a_peak_total": 1.0,
        "effective_vias_Ne": 3.6,
        "plating_assumption": "thin relative to skin depth (typical 1 mil / 25.4 um; single skin depth at 3.5 MHz in Cu at 25 C)",
    },
    "ranjram2019_via_termination_pair_edge_fr_2p1": {
        "case_id": "ranjram2019_via_termination_pair_edge_fr_2p1",
        "value": 2.1,
        "unit": "1",
        "quantity": "via_array_termination_AC_resistance_factor_FR_edge_configuration",
        "source_kind": "PAPER_SIMULATION",
        "status": "CURATED_NOT_REPRODUCED",
        "page": 5,
        "frequency_hz": 1000000.0,
        "solver": "2D ANSYS Maxwell",
        "array": "pair of 1x5 via arrays (Termination 1 and Termination 2)",
        "configuration": "edge (broad sides along the winding breadth; terminations face along short edges)",
        "via_radius_mil": 10.0,
        "via_edge_to_edge_spacing_mil": 10.0,
        "termination_spacing_dt_mm": 0.8,
        "current_a_peak_each_termination": 1.0,
        "excitation": "net sinusoidal 1 A at 1 MHz in each 1x5 array, opposite directions",
        "broadside_configuration_FR": 1.61,
    },
}

_PRAKASH2023_FALLBACK_META = {
    "title": "Termination Design Optimization of High-Current PCB-Winding Matrix Transformers",
    "authors": ["Pranav Raj Prakash", "Ahmed Nabih", "Qiang Li"],
    "venue": "IEEE Transactions on Power Electronics",
    "year": 2023,
    "doi": "10.1109/tpel.2022.3230639",
    "zotero_key": "EI6XA3R4",
    "fulltext_available": False,
    "attachments": [],
}

_DB055_FALLBACK_META = {
    "title": "DB055-INNDDD12KA1 12 kW 高压直流演示样机手册（Rev 0.5）",
    "authors": ["Eric Meng"],
    "venue": None,
    "year": 2026,
    "date": "2026-07-10",
    "doi": None,
    "zotero_key": "T33P6IHK",
    "attachment_key": "LVJ55U7Q",
    "fulltext_available": True,
    "attachments": [
        {
            "attachment_key": "LVJ55U7Q",
            "content_type": "application/pdf",
            "exists": True,
            "path": "<ZOTERO_DATA>/storage/LVJ55U7Q/Innoscience_2026_DB055_INNDDD12KA1_12kW-HVDC-Demo-Manual.pdf",
            "size_bytes": 3394377,
        }
    ],
    "url": "https://www.innoscience.com/cn/app/intro/13042",
}

_DB055_FALLBACK_FACTS = {
    "input_voltage_v": 800,
    "outputs": ["50 V / 120 A", "50 V / 120 A"],
    "rated_power_kw": 12.0,
    "peak_efficiency_pct_at_50pct_load": 98.63,
    "full_load_efficiency_pct": 98.18,
    "bom_transformers": "T_6KW transformer x2",
    "manual_pages_cited": [2, 10, 20],
    "transformer_level_numeric_table": "NOT_PRESENT_IN_CURATED_SUMMARY",
}

_FOIL_FALLBACK = [
    {"hz": 1000, "dowell_symmetric": 1.0000182045347585, "one_sided_reference": 1.00029123847309, "femm": 1.0010609563231136, "maxwell": 1.000982833325, "femm_minus_mw_pct": 0.007804629161745069, "sym_minus_mw_pct": -0.09636816517992752, "femm_source": "new L2", "maxwell_source": "stored L3"},
    {"hz": 10000, "dowell_symmetric": 1.0018190485383687, "one_sided_reference": 1.0287686877623587, "femm": 1.0791714254613396, "maxwell": 1.073183533315, "femm_minus_mw_pct": 0.5579560215430712, "sym_minus_mw_pct": -6.649793121237202, "femm_source": "new L2", "maxwell_source": "stored L3"},
    {"hz": 100000, "dowell_symmetric": 1.1689411211833662, "one_sided_reference": 2.3552294326741863, "femm": 1.7628303297251258, "maxwell": 1.69331608855, "femm_minus_mw_pct": 4.105213530136087, "sym_minus_mw_pct": -30.967341001033077, "femm_source": "stored L2", "maxwell_source": "stored L3"},
    {"hz": 400000, "dowell_symmetric": 2.3552294326741863, "one_sided_reference": 4.784373929382388, "femm": 3.3494057384879534, "maxwell": 3.33716358415, "femm_minus_mw_pct": 0.36684309981380725, "sym_minus_mw_pct": -29.424213908468598, "femm_source": "stored L2", "maxwell_source": "stored L3"},
]

_FEMM_MULTILAYER_FALLBACK = {
    "block_100k": {"femm": 4.978352440603435, "dowell": 7.100829831783679},
    "interleaved_100k": {"femm": 1.881176406325006, "dowell": 2.3553389420275654},
    "block_400k": {"femm": 11.187665268255067, "dowell": 14.501471181930093},
    "interleaved_400k": {"femm": 4.016251529764788, "dowell": 4.784565390008089},
}

_PM020_2VIA_FALLBACK = {
    "R_dc_0Hz_fine_mohm": {"bare.axial": 2.494658, "bare.transverse": 2.533145, "landed.axial": 2.446524, "landed.transverse": 2.488639},
    "R_ac_100kHz_fine_mohm": {"bare.axial": 2.525678, "bare.transverse": 2.562048, "landed.axial": 2.483856, "landed.transverse": 2.522843},
    "R_ac_400kHz_fine_mohm": {"bare.axial": 2.646842, "bare.transverse": 2.673082, "landed.axial": 2.61125, "landed.transverse": 2.637734},
    "analytic_reference_mohm": {"single_barrel_mohm": 1.033452, "two_barrels_parallel_mohm": 0.516726, "straight_foil_6mm_mohm": 1.970443, "straight_path_reference_H_NOM_mohm": 2.487169},
    "v016_2via_coupon_R_ac_mohm": {"100kHz_fine": 2.415684, "400kHz_coarse": 2.561313, "400kHz_fine": 2.561307},
}

_SPPS_FALLBACK = {
    "coarse": {"lsc_nH": 19.783315255114164, "two_M_uH": 0.9576843527317623, "matrix_power_mW": 18.461702599625042, "open_voltage_ratio": 2.0186245029157295},
    "fine": {"lsc_nH": 19.657690979545364, "two_M_uH": 0.9560578646528061, "matrix_power_mW": 18.43024584637498, "open_voltage_ratio": 2.0185817172871268},
}


# ---------------------------------------------------------------------------
# Catalog / curated loaders
# ---------------------------------------------------------------------------
def _load_catalog(root: Path) -> tuple[dict[str, dict], dict]:
    rows, meta = _load_jsonl_rel(CATALOG, root)
    by_key: dict[str, dict] = {}
    if rows:
        for lineno, row in enumerate(rows, start=1):
            key = row.get("zotero_key")
            if key:
                rec = dict(row)
                rec["_catalog_line"] = lineno
                by_key[str(key)] = rec
    return by_key, meta


def _sanitize_catalog_record(rec: dict) -> dict:
    """Remove absolute host paths from catalog metadata (placeholders only)."""
    out = {}
    for k, v in rec.items():
        if k.startswith("_"):
            continue
        if k == "attachments":
            atts = []
            for att in v or []:
                a = dict(att)
                p = str(a.get("path") or "")
                if "ZoteroData" in p:
                    tail = p.replace("\\", "/").split("ZoteroData/", 1)[-1]
                    a["path"] = f"<ZOTERO_DATA>/{tail}"
                elif p:
                    a["path"] = Path(p).name
                atts.append(a)
            out["attachments"] = atts
        else:
            out[k] = v
    return out


def _load_curated_for(root: Path, zotero_key: str, doi: str | None = None) -> tuple[list[dict], list[dict]]:
    """Scan all curated_benchmark_points_v01*.jsonl files for matching rows."""
    matches: list[dict] = []
    metas: list[dict] = []
    curated_dir = root / CURATED_DIR
    if curated_dir.is_dir():
        for path in sorted(curated_dir.glob(CURATED_GLOB)):
            rows, meta = _load_jsonl_rel(_rel(path, root), root)
            metas.append(meta)
            if not rows:
                continue
            for row in rows:
                key_match = str(row.get("zotero_key") or "") == zotero_key
                doi_match = bool(doi) and str(row.get("doi") or "").lower() == str(doi).lower()
                if key_match or doi_match:
                    rec = copy.deepcopy(row)
                    rec["_source_file"] = meta["path"]
                    matches.append(rec)
    return matches, metas


# ---------------------------------------------------------------------------
# Benchmark 1: Shindo INTELEC 2025
# ---------------------------------------------------------------------------
def _normalize_shindo_row(raw: Mapping[str, Any]) -> dict | None:
    placement = str(raw.get("placement") or "").strip()
    prototype = str(raw.get("prototype") or "").strip()
    spacing = _num(raw.get("spacing_mm"))
    total = _num(raw.get("total_resistance_mohm"))
    if not placement or not prototype or spacing is None or total is None:
        return None
    status = str(raw.get("additional_status") or "").strip()
    is_derived = status.lower().startswith("not_reported_for_d1.0_derived_only")
    reported = _num(raw.get("additional_resistance_reported_mohm"))
    total_minus_ideal = _num(raw.get("total_minus_ideal_mohm"))
    ideal = _num(raw.get("ideal_reference_mohm"))
    derived = total_minus_ideal if is_derived else None
    if reported is not None and not is_derived:
        effective = reported
        estimate_flag = "REPORTED_FIG15"
    elif is_derived:
        effective = None
        estimate_flag = "DERIVED_ESTIMATE_ASSUMES_RI_502_NOT_REPORTED"
    else:
        effective = None
        estimate_flag = "NOT_AVAILABLE"
    return {
        "placement": placement,
        "spacing_mm": spacing,
        "prototype": prototype,
        "total_resistance_mohm": total,
        "total_uncertainty_mohm": _num(raw.get("total_uncertainty_mohm")),
        "total_value_origin": str(raw.get("total_value_origin") or "").strip(),
        "additional_resistance_reported_mohm": reported if not is_derived else None,
        "additional_uncertainty_mohm": _num(raw.get("additional_uncertainty_mohm")),
        "additional_status": status,
        "additional_source": str(raw.get("additional_source") or "").strip(),
        "additional_is_derived_estimate": is_derived,
        "additional_estimate_flag": estimate_flag,
        "additional_reported_available": reported is not None and not is_derived,
        "additional_effective_mohm": effective,
        "derived_additional_estimate_mohm": derived,
        "derived_additional_is_estimate": derived is not None,
        "derived_uncertainty_mohm": _num(raw.get("derived_uncertainty_mohm")) if is_derived else None,
        "ideal_reference_mohm": ideal,
        "total_minus_ideal_mohm": total_minus_ideal,
        "note": str(raw.get("note") or "").strip(),
    }


def _summarize_fig17(rows: list[dict]) -> tuple[dict, list[dict]]:
    accum: dict[str, dict[str, float]] = {}
    clean_rows: list[dict] = []
    for raw in rows:
        proto = str(raw.get("prototype") or "").strip()
        group = str(raw.get("loss_group") or "").strip()
        loss = _num(raw.get("copper_loss_w"))
        if not proto or not group or loss is None:
            continue
        bucket = accum.setdefault(proto, {"layers": 0.0, "pin": 0.0})
        if group.lower() == "connection pin":
            bucket["pin"] += loss
        else:
            bucket["layers"] += loss
        clean_rows.append(
            {
                "prototype": proto,
                "placement": str(raw.get("placement") or "").strip(),
                "spacing_mm": _num(raw.get("spacing_mm")),
                "loss_group": group,
                "copper_loss_w": loss,
                "reading_uncertainty_w": _num(raw.get("reading_uncertainty_w")),
            }
        )
    summary: dict[str, dict] = {}
    for proto in sorted(accum):
        layers = accum[proto]["layers"]
        pin = accum[proto]["pin"]
        total = layers + pin
        summary[proto] = {
            "layers_1_8_sum_w": round(layers, 6),
            "connection_pin_w": round(pin, 6),
            "total_copper_loss_w": round(total, 6),
            "connection_pin_share_pct": round(pin / total * 100.0, 4) if total > 0 else None,
        }
    return summary, clean_rows


def _normalize_fig21(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for raw in rows:
        proto = str(raw.get("prototype") or "").strip()
        a1 = _num(raw.get("winding_A1_current_a"))
        a2 = _num(raw.get("winding_A2_current_a"))
        if not proto or a1 is None or a2 is None:
            continue
        s = _num(raw.get("sum_A1_A2_a"))
        if s is None:
            s = a1 + a2
        share = _num(raw.get("A2_share_pct"))
        if share is None and s > 0:
            share = a2 / s * 100.0
        out.append(
            {
                "prototype": proto,
                "placement": str(raw.get("placement") or "").strip(),
                "spacing_mm": _num(raw.get("spacing_mm")),
                "A1_a": a1,
                "A2_a": a2,
                "sum_a": round(s, 6),
                "A2_share_pct": round(share, 4) if share is not None else None,
            }
        )
    return out


def _build_shindo(root: Path) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    t18_result, meta_result = _load_json_rel(T18_RESULT, root)
    csv_rows, meta_csv = _load_csv_rel(T18_CSV, root)
    fig17_rows, meta_fig17 = _load_csv_rel(T18_FIG17, root)
    fig21_rows, meta_fig21 = _load_csv_rel(T18_FIG21, root)
    report_meta = _meta_missing(T18_REPORT.as_posix())
    if (root / T18_REPORT).is_file():
        _, report_meta = _load_text_rel(T18_REPORT, root)

    rows_source = "file"
    norm_rows: list[dict] = []
    if csv_rows:
        for raw in csv_rows:
            n = _normalize_shindo_row(raw)
            if n is not None:
                norm_rows.append(n)
    if len(norm_rows) != 8:
        if csv_rows is not None:
            warnings.append(f"shindo CSV did not yield 8 valid rows ({len(norm_rows)}); using embedded snapshot fallback")
        else:
            warnings.append("shindo2025_via_resistance_4x2.csv missing; using embedded snapshot fallback")
        rows_source = "embedded_snapshot_fallback"
        norm_rows = [n for n in (_normalize_shindo_row(r) for r in _SHINDO_FALLBACK_ROWS) if n is not None]

    if fig17_rows:
        fig17_summary, fig17_clean = _summarize_fig17(fig17_rows)
        fig17_source = "file"
        fig17_count: int | None = len(fig17_clean)
    else:
        warnings.append("shindo2025_fig17_layer_loss.csv missing; using embedded summary snapshot")
        fig17_summary = copy.deepcopy(_SHINDO_FALLBACK_FIG17_SUMMARY)
        fig17_clean = []
        fig17_source = "embedded_snapshot_fallback"
        fig17_count = None

    if fig21_rows:
        fig21 = _normalize_fig21(fig21_rows)
        fig21_source = "file"
    else:
        warnings.append("shindo2025_fig21_secondary_currents.csv missing; using embedded snapshot fallback")
        fig21 = copy.deepcopy(_SHINDO_FALLBACK_FIG21)
        fig21_source = "embedded_snapshot_fallback"

    availability: dict[str, Any] = {
        "status": "ORIGINAL_AVAILABLE_LOCAL_ZOTERO_ATTACHMENT",
        "t18_files_loaded": bool(t18_result),
        "t18_record_status": (t18_result or {}).get("status"),
        "t18_status_scope": (t18_result or {}).get("status_scope"),
        "catalog_record_note": "catalog.jsonl record zot-ZEWY43E9 is stale (fulltext_available=false, attachments=[]) relative to Zotero storage; catalog was not modified.",
        "zotero_key": "ZEWY43E9",
        "attachment_key": "N8SJGXY8",
        "catalog_attachment_key": "N8SJGXY8",
        "original_pdf_placeholder": "<ZOTERO_DATA>/storage/N8SJGXY8/INTELEC2025_Shindo_Vias-Placement-Strategy.pdf",
        "original_pdf_bytes": 1256856,
        "original_pdf_sha256": "39f7e150227c4bea618fb21fa18d1c6468004db4d296b356b8f25c02c5e84037",
        "pdf_pages": 7,
        "pdf_copied_into_repo": False,
        "verified_in_t18": bool(t18_result),
        "re_read_this_round": False,
    }
    if t18_result:
        av = t18_result.get("availability") or {}
        orig = av.get("original_pdf") or {}
        zp = av.get("zotero_readonly_check") or {}
        fields = zp.get("fields_subset") or {}
        availability.update(
            {
                "t18_availability_conclusion": av.get("conclusion"),
                "original_pdf_bytes": orig.get("bytes", availability["original_pdf_bytes"]),
                "original_pdf_sha256": orig.get("sha256", availability["original_pdf_sha256"]),
                "pdf_pages": orig.get("page_count", availability["pdf_pages"]),
                "zotero_fields_subset": {
                    "title": fields.get("title"),
                    "date": fields.get("date"),
                    "DOI": fields.get("DOI"),
                    "pages": fields.get("pages"),
                    "proceedingsTitle": fields.get("proceedingsTitle"),
                },
            }
        )

    meta = (t18_result or {}).get("paper_metadata") or {}
    source = {
        "title": meta.get("title", "Vias Placement Strategy for High Power Transformers with Vertically Stacked PCBs"),
        "authors": meta.get(
            "authors",
            ["Haruki Shindo", "Tomohide Shirakawa", "Masataka Ishihara", "Kazuhiro Umetani", "Eiji Hiraki"],
        ),
        "venue": meta.get("venue", "2025 IEEE International Communications Energy Conference (INTELEC)"),
        "year": meta.get("year", 2025),
        "doi": meta.get("doi", "10.1109/intelec63987.2025.11214764"),
        "zotero_key": "ZEWY43E9",
        "attachment_key": "N8SJGXY8",
        "venue_pages": meta.get("zotero_pages_field", "61-67"),
        "citation_pages_note": meta.get("pages_note", "PDF has 7 pages; citations use PDF 1-based page indices."),
    }

    conditions = {
        "experiment": {
            "measurement": "AC resistance at 1 MHz, LCR meter nf ZM2376, primary with secondary shorted (center-tap path); averaged 6 (P1-P4) / 5 (P5-P8) measurements; SD/error bars not reported",
            "prototypes_1_4": "Placements 1-4, d = 0.125 mm spacers",
            "prototypes_5_8": "Placements 1-4, d = 1.0 mm",
            "single_pcb_transformer_R_s_mohm": 251.0,
            "ideal_reference_mohm": 502.0,
            "ideal_relation": "r = R_i/(4 R_s) = 0.5 -> R_i = 502 mOhm (4 R_s = 1004 mOhm)",
            "stack": "2 vertically stacked 4-layer PCBs; 70 um copper/layer; primary 12 turns series; secondary A1/A2 and B1/B2 parallel center-tap; winding width 1.7 mm primary / 5.6 mm secondary",
        },
        "simulation": {
            "solver": "JMAG 3-D electromagnetic field analysis",
            "excitation": "1 Arms sinusoidal current on primary",
            "frequency": "NOT STATED in Sec. IV-B / V-B (experiment states 1 MHz) -> UNVERIFIED",
        },
        "not_stated_in_paper": [
            "copper electrical conductivity (S/m)",
            "test temperature (degC)",
            "measurement standard deviation / error bars",
            "JMAG simulation frequency",
            "exact via barrel copper thickness / drill diameter",
        ],
    }

    key_values = {
        "ideal_reference_mohm": 502.0,
        "single_pcb_R_s_mohm": 251.0,
        "ideal_relation": "r = R_i/(4 R_s) = 0.5 -> 4*251 = 1004 mOhm, R_i = 0.5*1004 = 502 mOhm",
        "resistance_table_4x2": norm_rows,
        "resistance_table_4x2_count": len(norm_rows),
        "resistance_table_source": f"{T18_CSV.as_posix()} ({rows_source})",
        "d_1_0_additional_is_derived_estimate": True,
        "d_1_0_additional_caveat": (
            "Paper Fig. 15 reports additional resistance only for d=0.125 mm (P1-P4). "
            "For d=1.0 mm (P5-P8) no plot/table is given; values 100/92/90/87 mOhm are derived as "
            "total(Fig. 20) - assumed R_i=502 mOhm and are marked derived estimates, not author-reported values."
        ),
        "fig17_layer_loss": {
            "source": f"{T18_FIG17.as_posix()} ({fig17_source})",
            "rows_count": fig17_count,
            "summary_by_prototype": fig17_summary,
            "frequency_note": "JMAG frequency not stated; 1 Arms sinusoidal primary; copper loss [W] numerically equals ohm at 1 Arms but is NOT the LCR total AC resistance",
            "prose_vs_digitized_discrepancy": (
                "Paper prose says connection pins are about 2% of total loss; Fig. 17 digitization gives "
                "1.05-1.10% (P1-P4). Unresolved; recorded, not altered."
            ),
        },
        "fig21_secondary_currents": {
            "source": f"{T18_FIG21.as_posix()} ({fig21_source})",
            "rows": fig21,
            "note": "JMAG 3-D secondary winding A1/A2 currents at 1 Arms sinusoidal primary; printed bar labels; frequency not stated; not a resistance.",
        },
    }

    scope_conflicts = [
        {
            "id": "SHINDO-C1",
            "type": "axis_label_vs_definition",
            "issue": "Fig. 15 y-axis reads 'AC Resistance [mOhm]' but caption/body define it as the ADDITIONAL resistance increase relative to ideal transformer R_i=502 mOhm.",
            "status": "RESOLVED_BY_TEXT_AND_SELF_CONSISTENCY (502+140=642, 502+100=602)",
        },
        {
            "id": "SHINDO-C2",
            "type": "derived_value_not_reported",
            "issue": "No Fig. 15 equivalent for d=1.0 mm (P5-P8); additional values 100/92/90/87 mOhm are derived under assumed R_i=502 mOhm.",
            "status": "DERIVED_ESTIMATE_FLAGGED",
        },
        {
            "id": "SHINDO-C3",
            "type": "digitized_vs_prose",
            "issue": "Connection-pin share from Fig. 17 digitization is 1.05-1.10% vs 'about 2%' in Sec. IV-B prose.",
            "status": "UNRESOLVED",
        },
        {
            "id": "SHINDO-C4",
            "type": "caption_typo",
            "issue": "Fig. 18 caption says 'prototype 1 and 4' while panels/text identify (a) prototype 1 and (b) prototype 3.",
            "status": "RECORDED_TYPO_NO_NUMERIC_USE",
        },
        {
            "id": "SHINDO-C5",
            "type": "missing_conditions",
            "issue": "Paper does not report copper conductivity, temperature, measurement SD/error bars, JMAG frequency, or via barrel dimensions.",
            "status": "OPEN_MISSING_INPUTS",
        },
    ]

    missing_materials = [
        "Original PDF is only in local Zotero storage (placeholder <ZOTERO_DATA>/storage/N8SJGXY8/...pdf); not copied into the repo.",
        "Paper does not state copper conductivity or test temperature -> cannot align material conditions with PM-DOS (58 MS/m, 20 C).",
        "Paper does not state JMAG simulation frequency (1 MHz is stated for experiment only).",
        "Paper does not report measurement standard deviation / error bars.",
        "Paper does not report exact via barrel plating thickness / drill diameter / pad geometry.",
        "No Fig. 15-type reported additional resistance for d=1.0 mm; only derived estimates under assumed R_i=502 mOhm.",
        "No same-condition PM-DOS 1 MHz 4-layer stacked-PCB via-placement model exists; local 2-via Maxwell coupon is a different object.",
    ]

    local_evidence = {
        "t18_files": {
            "result_json": meta_result,
            "resistance_csv": meta_csv,
            "fig17_csv": meta_fig17,
            "fig21_csv": meta_fig21,
            "report_md": report_meta,
        },
        "t18_task_status": (t18_result or {}).get("status"),
        "t18_status_scope": (t18_result or {}).get("status_scope"),
        "local_related_pm020": {
            "object": "PM020 Maxwell 3-D two-via coupon (two 12x3x0.035 mm foils + two parallel vias; 1.6 mm barrel; 0.3 mm drill / 25 um plating; sigma 58 MS/m; 20 C; no core; 0 / 0.1 / 100 / 400 kHz)",
            "status": "SOLVED_VERIFIED_COUPON_DIFFERENT_OBJECT",
            "comparability": "NON_COMPARABLE: 2-via coupon vs paper 4-layer stacked 12:1 transformer at 1 MHz; ~200-260x resistance scale difference",
            "report": "artifacts/runs/PM020-OC20-20261229/tasks/T18/report.md section 5",
        },
    }

    benchmark = {
        "benchmark_id": "shindo2025_via_placement",
        "order": 1,
        "name": "Shindo et al. INTELEC 2025 — via placement 4 layouts x 2 PCB spacings",
        "short_name": "Shindo INTELEC 2025 via placement",
        "category": "via_placement_stacked_pcb",
        "source": source,
        "local_availability": availability,
        "reproduction_status": "UNVERIFIED",
        "reproduction_status_reason": (
            "Paper facts, availability, digitization and self-consistency were verified in T18 (extraction scope only); "
            "the 4x2 resistance benchmark itself has NOT been reproduced by a same-condition PM-DOS model. "
            "Local Maxwell 2-via coupons are a different geometry/frequency and are non-comparable."
        ),
        "paper_fact_status": "VERIFIED_IN_T18_EXTRACTION_AND_DIGITIZATION_SCOPE",
        "hardware": HARDWARE_STATUS,
        "conditions": conditions,
        "key_values": key_values,
        "paper_facts": [
            {"id": "S01", "fact": "Ideal transformer reference R_i=502 mOhm (single PCB R_s=251 mOhm, r=0.5, 4*R_s=1004 mOhm)", "source": "T18 result.json definitions / PDF p.5", "evidence_type": "paper_text"},
            {"id": "S02", "fact": "Total AC resistance at 1 MHz (LCR, primary with secondary shorted): P1 642, P2 626, P3 615, P4 602 mOhm (d=0.125 mm); P5 602, P6 594, P7 592, P8 589 mOhm (d=1.0 mm)", "source": "PDF Fig. 20 p.6 + p.6 text anchors (P1/P5/P4/P8 exact; P2/P3/P6/P7 digitized)", "evidence_type": "paper_experiment"},
            {"id": "S03", "fact": "Additional resistance due to PCB lamination at d=0.125 mm: 140 / 124 / 113 / 100 mOhm (Fig. 15); d=1.0 mm not reported; derived only: 100 / 92 / 90 / 87 mOhm", "source": "PDF Fig. 15 p.5 + derived", "evidence_type": "paper_figure_read + derived_estimate"},
            {"id": "S04", "fact": "JMAG copper loss (1 Arms) Fig. 17 totals: P1 0.6084 W, P2 0.6049 W, P3 0.5904 W, P4 0.5941 W; connection pin 0.0062-0.0066 W (1.05-1.10% digitized)", "source": "T18 Fig.17 digitization", "evidence_type": "paper_simulation_digitized"},
            {"id": "S05", "fact": "Fig. 21 secondary A1/A2 currents: P1 4.58/7.26 A, P2 4.35/7.45 A, P3 4.20/7.60 A, P4 4.22/7.67 A; P5 5.37/6.32 A, P6 5.20/6.61 A, P7 5.12/6.67 A, P8 5.11/6.72 A", "source": "PDF Fig. 21 p.6 printed labels", "evidence_type": "paper_simulation"},
        ],
        "scope_conflicts": scope_conflicts,
        "missing_materials": missing_materials,
        "local_evidence": local_evidence,
        "evidence_paths": [
            T18_RESULT.as_posix(),
            T18_CSV.as_posix(),
            T18_FIG17.as_posix(),
            T18_FIG21.as_posix(),
            T18_REPORT.as_posix(),
            "artifacts/experiments/PM020-20261229-01a2c024/report/summary.json",
        ],
        "data_sources": {
            "T18": {
                "result_json": {"path": meta_result["path"], "loaded": bool(t18_result), "sha256": meta_result["sha256"]},
                "resistance_csv": {"path": meta_csv["path"], "loaded": bool(csv_rows), "sha256": meta_csv["sha256"], "used_snapshot": rows_source != "file"},
                "fig17_csv": {"path": meta_fig17["path"], "loaded": bool(fig17_rows), "sha256": meta_fig17["sha256"], "used_snapshot": fig17_source != "file"},
                "fig21_csv": {"path": meta_fig21["path"], "loaded": bool(fig21_rows), "sha256": meta_fig21["sha256"], "used_snapshot": fig21_source != "file"},
            }
        },
        "warnings": warnings,
    }
    return benchmark, warnings


# ---------------------------------------------------------------------------
# Benchmark 2: Prakash & Li APEC 2026 6 kW LLC
# ---------------------------------------------------------------------------
def _parse_pcb_conv(text: str | None) -> dict | None:
    if not text:
        return None
    out: dict[str, Any] = {}
    m = re.search(r"Completed\s*:\s*(\d+)", text)
    if m:
        out["adaptive_passes_completed"] = int(m.group(1))
    m = re.search(r"Maximum\s*:\s*(\d+)", text)
    if m:
        out["adaptive_passes_max"] = int(m.group(1))
    m = re.search(r"Current\s*:\s*\(([-0-9.eE+]+),\s*([-0-9.eE+]+)\)", text)
    if m:
        out["energy_error_pct"] = float(m.group(1))
        out["delta_energy_pct"] = float(m.group(2))
    rows = re.findall(r"^\s*(\d+)\|\s*(\d+)\|", text, flags=re.MULTILINE)
    if rows:
        out["tetrahedra"] = int(rows[-1][1])
    return out or None


def _compute_layer_peaks_from_cuts(rows: list[dict]) -> dict | None:
    peaks: dict[str, dict[str, float]] = {"T1": {}, "T2": {}}
    for raw in rows:
        leg = str(raw.get("leg") or "").strip()
        layer = str(raw.get("layer") or "").strip()
        ipk = _num(raw.get("Ipk_A"))
        if leg in peaks and layer.startswith("S") and ipk is not None:
            peaks[leg][layer] = ipk
    out: dict[str, dict[str, Any]] = {}
    for leg in ("T1", "T2"):
        d = peaks[leg]
        if not all(k in d for k in ("S1", "S2", "S3", "S4")):
            return None
        total = sum(d[k] for k in ("S1", "S2", "S3", "S4"))
        outer = (d["S1"] + d["S4"]) / total * 100.0
        item: dict[str, Any] = {k: d[k] for k in ("S1", "S2", "S3", "S4")}
        item["outer_fraction_pct"] = outer
        out[leg] = item
    return out


def _build_sixkw(root: Path) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    t19, meta_t19 = _load_json_rel(T19_RESULT, root)
    facts_csv, meta_facts = _load_csv_rel(T19_FACTS, root)
    report_meta = _meta_missing(T19_REPORT.as_posix())
    if (root / T19_REPORT).is_file():
        _, report_meta = _load_text_rel(T19_REPORT, root)
    recalc, meta_recalc = _load_json_rel(MATRIX6K_RECALC, root)
    diff_rows, meta_diff = _load_csv_rel(MATRIX6K_DIFFERENCE, root)
    sr, meta_sr = _load_json_rel(MATRIX6K_SR, root)
    cuts_rows, meta_cuts = _load_csv_rel(MATRIX6K_CUTS, root)
    pcb, meta_pcb = _load_json_rel(MATRIX6K_PCB, root)
    conv_text, meta_conv = _load_text_rel(MATRIX6K_CONV, root)

    if recalc is None:
        warnings.append("matrix6k/recalculation.json missing; using embedded 6 kW matrix snapshot fallback")
        lm_list = list(_SIXKW_FALLBACK["lm_4M_uH"])
        lsc_list = list(_SIXKW_FALLBACK["Lsc_nH"])
        pcu = float(_SIXKW_FALLBACK["Pcu_W"])
        volume_w = list(_SIXKW_FALLBACK["volume_w"])
        assumptions = copy.deepcopy(_SIXKW_FALLBACK["assumptions"])
        sequence = _SIXKW_FALLBACK["sequence"]
        frequency_hz = float(_SIXKW_FALLBACK["frequency_hz"])
        excitation = copy.deepcopy(_SIXKW_FALLBACK["excitation"])
        mesh = copy.deepcopy(_SIXKW_FALLBACK["mesh"])
        baseline_source = "embedded_snapshot_fallback"
    else:
        lm_list = [float(v) for v in (recalc.get("lm_4M_uH") or _SIXKW_FALLBACK["lm_4M_uH"])]
        lsc_list = [float(v) for v in (recalc.get("Lsc_nH") or _SIXKW_FALLBACK["Lsc_nH"])]
        pcu = float(recalc.get("Pcu_W", _SIXKW_FALLBACK["Pcu_W"]))
        volume_w = [float(v) for v in (recalc.get("volume_w") or _SIXKW_FALLBACK["volume_w"])]
        assumptions = dict(recalc.get("assumptions") or {})
        graph = ((recalc.get("graph_per_cell") or {}).get("sequence")) or _SIXKW_FALLBACK["sequence"]
        sequence = graph
        frequency_hz = float(recalc.get("frequency_hz", 615000.0))
        excitation = {
            "ports": ["I_T1_P", "I_T1_S", "I_T2_P", "I_T2_S"],
            "actual_Isource_rms_a": [float(v) for v in (recalc.get("current_rms_magnitude_a") or _SIXKW_FALLBACK["excitation"]["actual_Isource_rms_a"])],
            "phase_deg": [float(v) for v in (recalc.get("current_phase_deg") or _SIXKW_FALLBACK["excitation"]["phase_deg"])],
            "waveform": "sinusoidal fundamental only",
        }
        baseline_source = "file"
        parsed_conv = _parse_pcb_conv(conv_text)
        mesh = parsed_conv if parsed_conv and "tetrahedra" in parsed_conv else copy.deepcopy(_SIXKW_FALLBACK["mesh"])
        if parsed_conv is None:
            warnings.append("matrix6k/candidate/pcb.conv missing or unparsed; using embedded stored-mesh snapshot")

    if t19 is None:
        warnings.append("T19 result.json missing; using embedded 6 kW paper-fact snapshot fallback")
    if sr is None:
        warnings.append("matrix6k/SR_615k.json missing; using embedded replay snapshot fallback")
        sr_vals = dict(_SIXKW_FALLBACK["SR_replay"])
    else:
        sr_vals = {
            "samples": sr.get("samples"),
            "frequency_hz": sr.get("frequency_hz", 615000.0),
            "output_w": sr.get("output_w"),
            "output_v": sr.get("output_v"),
            "Pcu_fundamental_matrix_W": sr.get("Pcu_fundamental_matrix_W"),
            "delta_vs_rated_pct": ((sr.get("Pcu_fundamental_matrix_W", 0.0) - pcu) / pcu * 100.0) if pcu else None,
        }

    layer_peaks = _compute_layer_peaks_from_cuts(cuts_rows) if cuts_rows else None
    peaks_source = "file:candidate/cuts.csv"
    if layer_peaks is None:
        peaks_source = "embedded_snapshot_fallback"
        layer_peaks = {
            "T1": {k: v for k, v in _SIXKW_FALLBACK["secondary_layer_peaks_A"]["T1"].items()},
            "T2": {k: v for k, v in _SIXKW_FALLBACK["secondary_layer_peaks_A"]["T2"].items()},
        }
    recalc_offline = (t19 or {}).get("recalculated_offline") or {}
    paper_outer_share = recalc_offline.get("paper_layer_outer_fraction_pct")
    if paper_outer_share is None:
        pg = _SIXKW_FALLBACK["paper_fig12_A"]
        paper_outer_share = (pg["S1"] + pg["S4"]) / sum(pg.values()) * 100.0
    paper_outer_share = float(paper_outer_share)

    # Core comparisons (independent of T19 presence).
    lm_mean = _mean(lm_list)
    lsc_mean = _mean(lsc_list)
    lm_vs_13 = [_pct(v, 13.0) for v in lm_list]
    lm_vs_25 = [_pct(v, 25.0) for v in lm_list]
    lsc_vs_70 = [_pct(v, 70.0) for v in lsc_list]
    lsc_vs_85 = [_pct(v, 85.0) for v in lsc_list]
    local_ln_proxy = [lm_list[i] * 1000.0 / lsc_list[i] for i in range(min(len(lm_list), len(lsc_list)))]
    t1_out = float(layer_peaks["T1"]["outer_fraction_pct"])
    t2_out = float(layer_peaks["T2"]["outer_fraction_pct"])
    outer_diff_pp = [t1_out - paper_outer_share, t2_out - paper_outer_share]
    outer_diff_pct = [_pct(t1_out, paper_outer_share), _pct(t2_out, paper_outer_share)]
    paper_outer_inner = (25.0 + 25.0) / (27.0 + 27.0)
    local_outer_inner = [
        (layer_peaks["T1"]["S1"] + layer_peaks["T1"]["S4"]) / (layer_peaks["T1"]["S2"] + layer_peaks["T1"]["S3"]),
        (layer_peaks["T2"]["S1"] + layer_peaks["T2"]["S4"]) / (layer_peaks["T2"]["S2"] + layer_peaks["T2"]["S3"]),
    ]

    primary_total = volume_w[0] + volume_w[2]
    secondary_total = volume_w[1] + volume_w[3]
    secondary_t1 = volume_w[1]
    secondary_t2 = volume_w[3]

    paper_meta_fallback = copy.deepcopy(_SIXKW_FALLBACK["paper"])
    paper_block = dict((t19 or {}).get("paper") or {})
    paper_meta = {**paper_meta_fallback, **{k: v for k, v in paper_block.items() if v is not None}}
    pdf_sha = paper_meta.get("pdf_sha256")
    if not pdf_sha:
        pdf_sha = ((t19 or {}).get("inputs_sha256") or {}).get("paper_pdf")
    if not pdf_sha:
        pdf_sha = paper_meta_fallback["pdf_sha256"]

    paper_facts_out: list[dict] = []
    facts_source = "file"
    if t19 and isinstance(t19.get("paper_facts"), list):
        for f in t19["paper_facts"]:
            paper_facts_out.append(
                {
                    "fact_id": f.get("fact_id"),
                    "pdf_page": f.get("pdf_page"),
                    "figure_table": f.get("figure_table"),
                    "section": f.get("section"),
                    "topic": f.get("topic"),
                    "quantity": f.get("quantity"),
                    "value": f.get("value"),
                    "unit": f.get("unit"),
                    "evidence_type": f.get("evidence_type"),
                    "notes": f.get("notes"),
                }
            )
    elif facts_csv:
        facts_source = "file_csv"
        for f in facts_csv:
            paper_facts_out.append(
                {
                    "fact_id": f.get("fact_id"),
                    "pdf_page": f.get("pdf_page"),
                    "figure_table": f.get("figure_table"),
                    "section": f.get("section"),
                    "topic": f.get("topic"),
                    "quantity": f.get("quantity"),
                    "value": f.get("value"),
                    "unit": f.get("unit"),
                    "evidence_type": f.get("evidence_type"),
                    "notes": f.get("notes"),
                }
            )
    else:
        facts_source = "embedded_snapshot_fallback"
        paper_facts_out = [
            {"fact_id": "F03-F06", "fact": "800 V input, 50 V output, 6 kW (two transformers 3 kW each), 615 kHz", "source": "Table II", "evidence_type": "paper_text"},
            {"fact_id": "F12", "fact": "Design-stage choice Lm = 25 uH (not a measurement target)", "source": "p.5 Sec. IV", "evidence_type": "paper_design"},
            {"fact_id": "F13-F16", "fact": "Measured per transformer Lm = 13 uH; Lr = 85 nH in body text vs 70 nH in Table II; stated Ln ~ 186 matches 70 nH", "source": "p.7 Sec. VI / Table II", "evidence_type": "paper_measurement_conflict"},
            {"fact_id": "F17-F20", "fact": "8-layer order S1,P1,P2,S2,S3,P3,P4,S4; 4 primary layers series, 4 secondary layers parallel; gap at mid-plane", "source": "Fig. 11 / p.6 Sec. V", "evidence_type": "paper_figure_read"},
            {"fact_id": "F21-F24", "fact": "Fig. 12(b) secondary layer labels iS1=25, iS2=27, iS3=27, iS4=25 A; amplitude/integration definition not stated; outer share 48.077%", "source": "Fig. 12(b) p.6", "evidence_type": "paper_figure_read"},
            {"fact_id": "F26-F27", "fact": "Total secondary winding loss 12.2 W at 100 C (whole converter, both transformers); total simulated SR termination loss ~18 W at 100 C", "source": "p.6 Sec. V", "evidence_type": "paper_simulation"},
            {"fact_id": "F32-F33", "fact": "Measured peak efficiency 98.75% (~3 kW) and full-load efficiency 97.8% (6 kW, implies 132 W total loss)", "source": "Fig. 16 / p.8", "evidence_type": "paper_measurement"},
        ]

    conflicts_raw = (t19 or {}).get("source_conflicts_and_quirks")
    scope_conflicts: list[dict] = []
    if conflicts_raw:
        for c in conflicts_raw:
            scope_conflicts.append({k: c.get(k) for k in ("id", "type", "pages", "issue", "arithmetic", "status") if c.get(k) is not None})
    else:
        scope_conflicts = [
            {"id": "C1", "type": "internal_source_conflict", "pages": "p.7 Sec. VI vs Table II", "issue": "Lr = 85 nH in body text vs 70 nH in Table II, both per transformer with Lm = 13 uH.", "arithmetic": "13 uH / 85 nH = 152.94; 13 uH / 70 nH = 185.71; body states Ln ~= 186 supporting 70 nH.", "status": "UNRESOLVED in paper; retain both values."},
            {"id": "C2", "type": "stage_scope_difference", "pages": "p.5 Sec. IV vs p.7 Sec. VI", "issue": "Lm = 25 uH is a design-stage choice; Lm = 13 uH is reported measured per transformer; no reconciliation given.", "status": "Do not mix, average, or fit; design value is not an error target."},
            {"id": "C3", "type": "caption_error", "pages": "p.8 Fig. 17", "issue": "Fig.17 caption repeats efficiency caption while chart/body is full-load loss breakdown.", "status": "Treated as loss breakdown per body text."},
            {"id": "C4", "type": "existing_local_table_scope_flag", "pages": "difference.csv row 7 vs paper p.6", "issue": "difference.csv lists local per-transformer secondary losses [16.1911, 16.1719] W beside paper whole-converter total 12.2 W without a per-transformer-vs-total qualifier.", "status": "Report-only flag; difference.csv not modified."},
        ]
    # Always surface the conflict + scope items central to the benchmark.
    existing_ids = {c.get("id") for c in scope_conflicts}
    extra_conflicts = [
        {
            "id": "C5",
            "type": "pattern_mismatch_layer_current",
            "pages": "Fig. 12(b) vs local cuts.csv",
            "issue": "Paper inner layers higher (outer share 48.077%, outer/inner 0.926) vs local outer layers higher (T1 52.825%, T2 52.872%; outer/inner 1.120/1.122). Uniform amplitude scaling cannot reconcile; paper RMS/peak/avg and integration plane/time undefined.",
            "status": "UNRESOLVED_PATTERN_MISMATCH",
        },
        {
            "id": "C6",
            "type": "local_assumption_vs_missing_material_data",
            "pages": "local pcb.json / recalculation.json vs paper p.7 Table II",
            "issue": "Local linear mu_r=1300, gap=0.32 mm, linear lossless core (DMR59_linear_mu1300), Cu_100C sigma=44.127 MS/m, 70 um Cu, pitch 0.35 mm are local assumptions; paper gives only DMR59 material name and core r=5 mm / a=13 mm / c=6.9 mm, no gap length or material curves.",
            "status": "LOCAL_ASSUMPTIONS_NOT_CONFIRMED_BY_PAPER",
        },
    ]
    for c in extra_conflicts:
        if c["id"] not in existing_ids:
            scope_conflicts.append(c)

    missing_materials: list[str] = []
    missing_full = (t19 or {}).get("missing_information_for_reproduction")
    if isinstance(missing_full, dict):
        for category, items in missing_full.items():
            if isinstance(items, list):
                for item in items:
                    missing_materials.append(f"{category}: {item}")
    if not missing_materials:
        missing_materials = [
            "winding_geometry: per-layer copper thickness/width/turn length/routing coordinates/dielectric thickness",
            "via_sr_pad_return_copper: via count/diameter/pitch/plating, SR pad/footprint, top/bottom return copper shapes and thickness",
            "core_and_gap: complete EI/four-leg core drawing, air-gap length/shape/distribution",
            "materials: DMR59 complex permeability and loss curves, Bsat, Steinmetz/iGSE coefficients, 100 C copper properties",
            "excitation_and_simulation: loss-simulation current waveform/harmonics/DC bias/per-layer amplitude; Fig.12 RMS/peak/avg definition; solver/mesh/boundary conditions",
            "measurement: efficiency instrument/uncertainty/load points, thermal conditions, measured loss separation",
        ]

    key_values = {
        "specification": {
            "input_voltage_v": 800.0,
            "output_voltage_v": 50.0,
            "rated_power_kw": 6.0,
            "transformers": 2,
            "power_per_transformer_kw": 3.0,
            "operating_frequency_khz": 615.0,
            "core_material": "DMEGC DMR59 Mn-Zn ferrite",
            "power_density_w_per_in3": 2070.0,
            "prototype_dimensions_mm": [72.0, 60.0, 11.0],
            "core_geometry_given_mm": {"r": 5.0, "a": 13.0, "c_winding_width": 6.9},
            "layer_order_top_down": ["S1", "P1", "P2", "S2", "S3", "P3", "P4", "S4"],
            "primary_layers_series": 4,
            "secondary_layers_parallel": 4,
            "air_gap_location": "mid-plane of 8-layer stack",
        },
        "Lm_uH": {
            "design_choice_p5_uH": 25.0,
            "design_choice_is_reproduction_target": False,
            "measured_per_transformer_p7_uH": 13.0,
            "local_4M_open_uH": lm_list,
            "local_4M_open_mean_uH": lm_mean,
            "local_vs_13uH_measured_pct": lm_vs_13,
            "local_vs_25uH_design_choice_pct": lm_vs_25,
            "note": "25 uH is a design-stage loss trade-off choice; 13 uH is the reported measurement per transformer. Do not average or treat 25 uH as an error target.",
        },
        "Lr_nH": {
            "body_text_p7_measured_nH": 85.0,
            "table_II_p7_table_nH": 70.0,
            "conflict_open": True,
            "stated_Ln_approx": 186,
            "ratio_13uH_over_85nH": 13.0e3 / 85.0,
            "ratio_13uH_over_70nH": 13.0e3 / 70.0,
            "local_Lsc_shorted_secondaries_proxy_nH": lsc_list,
            "local_Lsc_mean_nH": lsc_mean,
            "local_vs_70nH_table_II_pct": lsc_vs_70,
            "local_vs_85nH_body_pct": lsc_vs_85,
            "local_Ln_proxy_4M_over_Lsc": local_ln_proxy,
            "note": "Lsc is a shorted-secondary proxy, not proven identical to the paper's undefined Lr extraction; both paper values retained.",
        },
        "losses_W": {
            "paper_secondary_winding_simulation_total_100C_W": 12.2,
            "paper_secondary_scope": "whole converter (both transformers), secondary PCB winding only, 100 C winding temperature; excludes SR termination (~18 W) and core loss",
            "paper_sr_termination_simulation_total_100C_W_approx": 18.0,
            "paper_sr_termination_scope": "whole converter SR termination network simulation; separate from SR device conduction (~42 W bar read-off)",
            "paper_full_load_total_loss_derived_from_97p8pct_W": 132.0,
            "local_T1_primary_W": volume_w[0],
            "local_T1_secondary_W": secondary_t1,
            "local_T2_primary_W": volume_w[2],
            "local_T2_secondary_W": secondary_t2,
            "local_primary_total_W": primary_total,
            "local_secondary_total_W": secondary_total,
            "local_total_copper_W": pcu,
            "local_includes_link_objects": True,
            "local_scope": "copper-only Maxwell AC Magnetic 615 kHz stored 4-port Z matrix replay; includes local link objects; excludes full SR termination network, core loss, device loss, thermal coupling",
            "local_vs_paper_12p2W_comparability": "NOT_DIRECTLY_COMPARABLE: per-transformer with links vs whole-converter winding-only; geometry/excitation/termination missing; do not report error %",
            "informational_ratio_secondary_total_over_paper_12p2": secondary_total / 12.2 if 12.2 else None,
            "informational_ratio_each_secondary_over_paper_12p2": [secondary_t1 / 12.2, secondary_t2 / 12.2],
            "difference_csv_row7_scope_flag": "Existing difference.csv row 7 lists [16.1911, 16.1719] W (two per-transformer secondary losses) beside paper 12.2 W 'total' without per-transformer-vs-total qualifier; read-only flag, file not modified.",
            "sr_last_cycle_replay": {
                "samples": sr_vals.get("samples"),
                "frequency_hz": sr_vals.get("frequency_hz"),
                "output_w": sr_vals.get("output_w"),
                "output_v": sr_vals.get("output_v"),
                "Pcu_fundamental_matrix_W": sr_vals.get("Pcu_fundamental_matrix_W"),
                "delta_vs_rated_sinusoid_pct": sr_vals.get("delta_vs_rated_pct"),
                "note": "Archived PLECS waveform applied to linear Maxwell Z matrix, fundamental only; not a Maxwell/PLECS rerun.",
            },
        },
        "layer_currents": {
            "paper_fig12b_A": {"S1": 25.0, "S2": 27.0, "S3": 27.0, "S4": 25.0},
            "paper_amplitude_definition": "NOT_DEFINED (RMS vs peak vs average, integration plane/time, T1/T2 assignment, per-layer or combined not stated)",
            "paper_outer_share_pct": paper_outer_share,
            "paper_outer_inner_ratio": paper_outer_inner,
            "local_T1_peaks_A": {k: layer_peaks["T1"][k] for k in ("S1", "S2", "S3", "S4")},
            "local_T2_peaks_A": {k: layer_peaks["T2"][k] for k in ("S1", "S2", "S3", "S4")},
            "local_T1_outer_share_pct": t1_out,
            "local_T2_outer_share_pct": t2_out,
            "outer_share_diff_pp": outer_diff_pp,
            "outer_share_diff_pct": outer_diff_pct,
            "local_outer_inner_ratio": local_outer_inner,
            "pattern": "paper INNER layers higher (outer share 48.077% < 50%); local OUTER layers higher (52.825% / 52.872% > 50%); uniform amplitude scaling cancels in the share",
            "local_peak_unit": "sinusoidal peak current (A) from candidate/cuts.csv Ipk_A",
            "peaks_source": peaks_source,
        },
        "efficiency_pct": {
            "paper_measured_peak_pct": 98.75,
            "paper_peak_load_approx_kw": 3.0,
            "paper_measured_full_load_pct": 97.8,
            "paper_full_load_power_kw": 6.0,
            "paper_measured_peak_note": "Fig. 16 measured solid red curve; peak load ~3 kW is chart read-off",
            "local": "UNAVAILABLE: copper-only offline model (46.75 W copper loss) cannot yield converter efficiency; needs devices, core loss, termination, thermal and measurement models",
        },
        "local_model_assumptions": {
            "source": "matrix6k/recalculation.json + candidate/pcb.json + candidate/pcb.conv",
            "sequence_per_cell": sequence,
            "primary_connection": "4 layers in series",
            "secondary_connection": "4 layers in parallel",
            "gap_mm": assumptions.get("gap_mm"),
            "core_mu_r": assumptions.get("mu_r"),
            "core_model": "linear, conductivity=0, magnetic_loss_tangent=0 (DMR59_linear_mu1300); no core loss",
            "copper_sigma_S_per_m": assumptions.get("sigma_s_m"),
            "copper_t_mm": assumptions.get("t_mm"),
            "pitch_mm": assumptions.get("pitch_mm"),
            "frequency_hz": frequency_hz,
            "excitation": excitation,
            "stored_mesh_record": mesh,
            "not_published_or_not_modeled": assumptions.get("not_published", _SIXKW_FALLBACK["assumptions"]["not_published"]),
        },
        "group16k5_interface": {
            "status": "BLOCKED",
            "candidate": "16 layers SPPS x 4, 400 kHz, group requirement resonance >400 kHz",
            "confirmed_netlist": None,
            "via_roles": None,
            "excitation": None,
            "note": "Not used for 6 kW quantitative conclusions.",
        },
    }

    source = {
        "title": paper_meta.get("title"),
        "authors": paper_meta.get("authors"),
        "venue": paper_meta.get("venue"),
        "year": paper_meta.get("year"),
        "doi": paper_meta.get("doi"),
        "zotero_key": paper_meta.get("zotero_key", "YY66EZPY"),
        "attachment_key": paper_meta.get("attachment_key", "XLDNN8C7"),
        "pdf_pages": paper_meta.get("pdf_pages", 8),
        "proceedings_pages": paper_meta.get("proceedings_pages", "2790-2797"),
        "pdf_placeholder": paper_meta.get("pdf_path_template", "PDF in local Zotero storage; not copied into repo"),
        "pdf_sha256": pdf_sha,
        "pdf_size_bytes": paper_meta.get("pdf_size_bytes", 3942153),
    }
    local_availability = {
        "status": "PAPER_METADATA_AND_PDF_TEMPLATE_IN_T19" if t19 else "T19_RESULT_MISSING_USING_SNAPSHOT",
        "t19_loaded": bool(t19),
        "zotero_key": source["zotero_key"],
        "attachment_key": source["attachment_key"],
        "pdf_sha256": pdf_sha,
        "pdf_copied_into_repo": False,
        "re_read_this_round": False,
        "catalog_note": "databases/literature/catalog.jsonl lists YY66EZPY with attachment XLDNN8C7.",
        "local_6kw_matrix_dir": MATRIX6K_DIR.as_posix(),
    }
    local_evidence = {
        "t19": {
            "result_json": meta_t19,
            "paper_facts_csv": meta_facts,
            "report_md": report_meta,
        },
        "matrix6k": {
            "recalculation_json": meta_recalc,
            "difference_csv": meta_diff,
            "SR_615k_json": meta_sr,
            "candidate_cuts_csv": meta_cuts,
            "candidate_pcb_json": meta_pcb,
            "candidate_pcb_conv": meta_conv,
        },
        "t19_reported_benchmark_reproduction_status": (t19 or {}).get("benchmark_reproduction_status", "UNVERIFIED"),
        "verified_scope": (t19 or {}).get("status_scope", "Paper facts/conflicts/offline recalculation verified; paper loss/efficiency reproduction UNVERIFIED."),
        "input_sha256_t19": (t19 or {}).get("inputs_sha256"),
    }

    benchmark = {
        "benchmark_id": "prakash2026_6kw_llc",
        "order": 2,
        "name": "Prakash & Li APEC 2026 — 6 kW 800 V/50 V GaN LLC",
        "short_name": "Prakash & Li APEC 2026 6 kW LLC",
        "category": "llc_planar_matrix_transformer",
        "source": source,
        "local_availability": local_availability,
        "reproduction_status": "UNVERIFIED",
        "reproduction_status_reason": (
            "T19 verified paper facts, source conflicts and offline recalculation of local stored 615 kHz Z-matrix data; "
            "independent reproduction of the paper's 12.2 W secondary winding loss, ~18 W SR termination loss, "
            "Fig.12 layer-current distribution or 98.75%/97.8% efficiency remains UNVERIFIED due to missing "
            "geometry/material/excitation/solver details. No new solver run this round."
        ),
        "paper_fact_status": "VERIFIED_IN_T19_AUDIT_SCOPE",
        "hardware": HARDWARE_STATUS,
        "paper_facts": paper_facts_out,
        "key_values": key_values,
        "scope_conflicts": scope_conflicts,
        "missing_materials": missing_materials,
        "missing_information_full": missing_full if isinstance(missing_full, dict) else None,
        "local_evidence": local_evidence,
        "evidence_paths": [
            T19_RESULT.as_posix(),
            T19_FACTS.as_posix(),
            T19_REPORT.as_posix(),
            MATRIX6K_RECALC.as_posix(),
            MATRIX6K_DIFFERENCE.as_posix(),
            MATRIX6K_SR.as_posix(),
            MATRIX6K_CUTS.as_posix(),
            MATRIX6K_PCB.as_posix(),
            MATRIX6K_CONV.as_posix(),
        ],
        "data_sources": {
            "T19": {
                "result_json": {"path": meta_t19["path"], "loaded": bool(t19), "sha256": meta_t19["sha256"], "used_snapshot": not bool(t19)},
                "paper_facts_csv": {"path": meta_facts["path"], "loaded": bool(facts_csv), "sha256": meta_facts["sha256"]},
            },
            "matrix6k": {
                "recalculation_json": {"path": meta_recalc["path"], "loaded": bool(recalc), "sha256": meta_recalc["sha256"], "used_snapshot": baseline_source != "file"},
                "difference_csv": {"path": meta_diff["path"], "loaded": bool(diff_rows), "sha256": meta_diff["sha256"]},
                "SR_615k_json": {"path": meta_sr["path"], "loaded": bool(sr), "sha256": meta_sr["sha256"]},
                "candidate_cuts_csv": {"path": meta_cuts["path"], "loaded": bool(cuts_rows), "sha256": meta_cuts["sha256"], "used_snapshot": peaks_source != "file:candidate/cuts.csv"},
                "candidate_pcb_json": {"path": meta_pcb["path"], "loaded": bool(pcb), "sha256": meta_pcb["sha256"]},
                "candidate_pcb_conv": {"path": meta_conv["path"], "loaded": bool(conv_text), "sha256": meta_conv["sha256"]},
            },
            "paper_facts_source": facts_source,
        },
        "warnings": warnings,
    }
    return benchmark, warnings


# ---------------------------------------------------------------------------
# Benchmark 3: Ranjram COMPEL 2019 planar magnetic terminations
# ---------------------------------------------------------------------------
def _build_ranjram(root: Path, catalog: dict[str, dict], catalog_meta: dict) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    rec = catalog.get("BQ8SJ58K")
    curated_rows, curated_metas = _load_curated_for(root, "BQ8SJ58K", "10.1109/COMPEL.2019.8769642")
    if curated_rows:
        points_source = "file"
        points = {}
        for row in curated_rows:
            cid = row.get("case_id")
            cond = row.get("conditions") or {}
            points[cid] = {
                "case_id": cid,
                "value": row.get("value"),
                "unit": row.get("unit"),
                "quantity": row.get("quantity"),
                "source_kind": row.get("source_kind"),
                "status": row.get("status"),
                "verification_status": row.get("verification_status"),
                "page": row.get("page"),
                "doi": row.get("doi"),
                "zotero_key": row.get("zotero_key"),
                "conditions": cond,
                "scope_limits": row.get("scope_limits"),
                "source_file": row.get("_source_file"),
            }
    else:
        warnings.append("curated BQ8SJ58K rows missing; using embedded snapshot fallback")
        points_source = "embedded_snapshot_fallback"
        points = {}
        for cid, p in _RANJRAM_FALLBACK_POINTS.items():
            cond = {k: v for k, v in p.items() if k not in ("case_id", "value", "unit", "quantity", "source_kind", "status", "page")}
            points[cid] = {
                "case_id": cid,
                "value": p["value"],
                "unit": p["unit"],
                "quantity": p["quantity"],
                "source_kind": p["source_kind"],
                "status": p["status"],
                "verification_status": "CURATED_FROM_SOURCE_PAGE_AND_SNIPPET",
                "page": p["page"],
                "doi": "10.1109/COMPEL.2019.8769642",
                "zotero_key": "BQ8SJ58K",
                "conditions": cond,
                "scope_limits": "Embedded snapshot of curated v014 record; curated file absent in this root.",
                "source_file": "embedded_snapshot_fallback",
            }
    if rec is not None:
        clean = _sanitize_catalog_record(rec)
        meta = {
            "title": clean.get("title"),
            "authors": clean.get("authors"),
            "venue": clean.get("venue"),
            "year": clean.get("year"),
            "doi": clean.get("doi"),
            "zotero_key": "BQ8SJ58K",
            "attachment_key": "VD3G3ZSS",
            "fulltext_available": clean.get("fulltext_available"),
            "attachments": clean.get("attachments", []),
            "catalog_line": rec.get("_catalog_line"),
            "url": clean.get("url"),
        }
        availability_status = "CATALOG_PDF_LISTED_AVAILABLE_NOT_RE_READ_THIS_ROUND" if clean.get("fulltext_available") else "CATALOG_NO_FULLTEXT"
    else:
        warnings.append("catalog.jsonl missing or lacks BQ8SJ58K; using embedded bibliographic snapshot")
        meta = copy.deepcopy(_RANJRAM_FALLBACK_META)
        meta["catalog_line"] = None
        availability_status = "CATALOG_MISSING_USING_EMBEDDED_METADATA_SNAPSHOT"

    isolated = points.get("ranjram2019_via_array_1x5_isolation_fr_1p38") or {}
    pair = points.get("ranjram2019_via_termination_pair_edge_fr_2p1") or {}
    iso_cond = isolated.get("conditions") or {}
    pair_cond = pair.get("conditions") or {}
    key_values = {
        "via_array_isolated_1x5": {
            "FR_Rac_over_Rdc": isolated.get("value"),
            "frequency_hz": iso_cond.get("frequency_hz", 1000000.0),
            "array": iso_cond.get("array", "1x5 vias in isolation (single row)"),
            "n_vias": iso_cond.get("n_vias", 5),
            "via_radius_mil": iso_cond.get("via_radius_mil", 10.0),
            "edge_to_edge_spacing_mil": iso_cond.get("via_edge_to_edge_spacing_mil", 10.0),
            "total_current_a_peak": iso_cond.get("current_a_peak_total", 1.0),
            "solver": iso_cond.get("solver", "2D ANSYS Maxwell"),
            "effective_vias_Ne": iso_cond.get("effective_vias_Ne", 3.6),
            "plating_assumption": iso_cond.get("plating_assumption"),
            "source_kind": isolated.get("source_kind", "PAPER_SIMULATION"),
            "curated_status": isolated.get("status", "CURATED_NOT_REPRODUCED"),
            "page": isolated.get("page", 2),
        },
        "via_pair_termination": {
            "edge_FR": pair.get("value"),
            "broadside_FR": pair_cond.get("broadside_configuration_FR", 1.61),
            "edge_over_broadside_pct": _pct(pair.get("value", 2.1), pair_cond.get("broadside_configuration_FR", 1.61)),
            "frequency_hz": pair_cond.get("frequency_hz", 1000000.0),
            "via_radius_mil": pair_cond.get("via_radius_mil", 10.0),
            "edge_to_edge_spacing_mil": pair_cond.get("via_edge_to_edge_spacing_mil", 10.0),
            "termination_spacing_dt_mm": pair_cond.get("termination_spacing_dt_mm", 0.8),
            "current_a_peak_each": pair_cond.get("current_a_peak_each_termination", 1.0),
            "solver": pair_cond.get("solver", "2D ANSYS Maxwell"),
            "configuration": pair_cond.get("configuration"),
            "source_kind": pair.get("source_kind", "PAPER_SIMULATION"),
            "curated_status": pair.get("status", "CURATED_NOT_REPRODUCED"),
            "page": pair.get("page", 5),
        },
        "curated_points_status": "CURATED_NOT_REPRODUCED",
        "curated_points_source": points_source,
    }
    scope_conflicts = [
        {
            "id": "RANJRAM-C1",
            "type": "missing_geometry_material_conditions",
            "issue": "Plating thickness and via height/board thickness are not individually specified beyond a thin-plating assumption (typical 1 mil / 25.4 um); temperature and conductivity are not specified; edge/broadside geometry definition and whether pads/terminal copper are included are unclear.",
            "status": "OPEN_MISSING_INPUTS",
        },
        {
            "id": "RANJRAM-C2",
            "type": "simulation_only",
            "issue": "Curated facts are 2-D ANSYS Maxwell simulation (PAPER_SIMULATION); no measured FR values are captured in the curated rows.",
            "status": "NO_EXPERIMENTAL_COUNTERPART_IN_CURATED_RECORD",
        },
    ]
    missing_materials = [
        "Plating thickness and via barrel height / board thickness for the 1x5 arrays are not individually specified (only 'thin plating ~1 mil' assumption).",
        "Temperature and copper conductivity not stated in curated record.",
        "Exact edge vs broadside geometry definition and dt=0.8 mm measurement basis (center-to-center vs edge-to-edge) not provided.",
        "Whether pads/terminal copper/antipads are included in FR is not stated.",
        "No measured data captured; PDF local at <ZOTERO_DATA>/storage/VD3G3ZSS/BQ8SJ58K.pdf was not re-read or copied this round.",
        "PM-DOS has no 2-D via-array AC model (FEMM AC probe is isolated single foil; FEMM coupled barrel is 0 Hz DC only and excluded from AC).",
    ]
    local_evidence = {
        "curated_points": [
            {
                "case_id": cid,
                "value": p.get("value"),
                "unit": p.get("unit"),
                "status": p.get("status"),
                "source_kind": p.get("source_kind"),
                "page": p.get("page"),
                "source_file": p.get("source_file"),
            }
            for cid, p in points.items()
        ],
        "reproducibility_assessment": "docs/research/benchmark_reproducibility_v015.md assesses item #6/#7 as C (not directly reproducible) with current PM-DOS capabilities; docs file not modified.",
        "local_related_pm020": {
            "object": "PM020 Maxwell 3-D two-via coupon",
            "status": "SOLVED_VERIFIED_COUPON_DIFFERENT_OBJECT",
            "comparability": "NON_COMPARABLE: 3-D 2-via coupon at 100/400 kHz vs 2-D 1x5 via arrays at 1 MHz",
        },
    }
    benchmark = {
        "benchmark_id": "ranjram2019_planar_magnetic_terminations",
        "order": 3,
        "name": "Ranjram, Acosta & Perreault COMPEL 2019 — Design Considerations for Planar Magnetic Terminations",
        "short_name": "Ranjram COMPEL 2019 terminations",
        "category": "via_array_termination_ac_loss",
        "source": {
            "title": meta.get("title"),
            "authors": meta.get("authors"),
            "venue": meta.get("venue"),
            "year": meta.get("year"),
            "doi": meta.get("doi"),
            "zotero_key": "BQ8SJ58K",
            "attachment_key": "VD3G3ZSS",
            "url": meta.get("url"),
        },
        "local_availability": {
            "status": availability_status,
            "zotero_key": "BQ8SJ58K",
            "attachment_key": "VD3G3ZSS",
            "catalog_fulltext_available": meta.get("fulltext_available"),
            "attachments": meta.get("attachments", []),
            "catalog_line": meta.get("catalog_line"),
            "verified_fulltext_read_in_this_round": False,
            "note": "Catalog lists PDF attachment VD3G3ZSS as existing; not opened/copied this round. Numeric facts come from curated v014 rows.",
        },
        "reproduction_status": "NOT_ATTEMPTED",
        "reproduction_status_reason": (
            "Curated 2-D simulation facts (FR=1.38 isolated 1x5 array; FR=2.1 edge / 1.61 broadside paired arrays at 1 MHz) "
            "are available, but reproduction was not attempted: missing plating thickness/barrel height/temperature/pad boundary "
            "and PM-DOS has no 2-D via-array AC model (FEMM coupled barrel is 0 Hz DC and cannot be used for AC FR)."
        ),
        "paper_fact_status": "CURATED_FROM_SOURCE_PAGE_AND_SNIPPET",
        "hardware": HARDWARE_STATUS,
        "key_values": key_values,
        "paper_facts": [
            {"id": "R01", "fact": "Isolated 1x5 via array at 1 MHz: FR = Rac/Rdc = 1.38 (effective Ne = 3.6), 2-D ANSYS Maxwell; a=s=10 mil, 1 A peak total sinusoidal.", "source": "curated v014 row / paper p.2 Fig. 1", "evidence_type": "paper_simulation"},
            {"id": "R02", "fact": "Pair of 1x5 via arrays at 1 MHz, dt=0.8 mm, opposite 1 A peak each: edge configuration FR = 2.1; broadside configuration FR = 1.61.", "source": "curated v014 row / paper p.5 Fig. 6", "evidence_type": "paper_simulation"},
        ],
        "scope_conflicts": scope_conflicts,
        "missing_materials": missing_materials,
        "local_evidence": local_evidence,
        "evidence_paths": [
            CATALOG.as_posix(),
            (CURATED_DIR / "curated_benchmark_points_v014.jsonl").as_posix(),
            BENCH_REPRO_V15_MD.as_posix(),
            "docs/research/curated_benchmarks_v014.md",
        ],
        "data_sources": {
            "catalog": {"path": catalog_meta.get("path"), "loaded": catalog_meta.get("exists"), "sha256": catalog_meta.get("sha256")},
            "curated": {
                "files": [
                    {"path": m.get("path"), "loaded": m.get("exists"), "sha256": m.get("sha256"), "rows_matched": sum(1 for r in curated_rows if r.get("_source_file") == m.get("path"))}
                    for m in curated_metas
                ],
                "points_source": points_source,
                "points_count": len(points),
            },
        },
        "warnings": warnings,
    }
    return benchmark, warnings


# ---------------------------------------------------------------------------
# Benchmark 4: Prakash 2023 TPEL termination optimization
# ---------------------------------------------------------------------------
def _build_prakash2023(root: Path, catalog: dict[str, dict], catalog_meta: dict) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    rec = catalog.get("EI6XA3R4")
    curated_rows, _ = _load_curated_for(root, "EI6XA3R4", "10.1109/tpel.2022.3230639")
    if rec is not None:
        clean = _sanitize_catalog_record(rec)
        meta = {
            "title": clean.get("title"),
            "authors": clean.get("authors"),
            "venue": clean.get("venue"),
            "year": clean.get("year"),
            "doi": clean.get("doi"),
            "zotero_key": "EI6XA3R4",
            "fulltext_available": clean.get("fulltext_available"),
            "attachments": clean.get("attachments", []),
            "catalog_line": rec.get("_catalog_line"),
            "url": clean.get("url"),
        }
        catalog_loaded = True
    else:
        warnings.append("catalog.jsonl missing or lacks EI6XA3R4; using embedded bibliographic snapshot")
        meta = copy.deepcopy(_PRAKASH2023_FALLBACK_META)
        meta["catalog_line"] = None
        catalog_loaded = False
    if curated_rows:
        warnings.append("unexpected curated rows matched EI6XA3R4; no numeric facts extracted from them by this module")
    missing_materials = [
        "Full text / PDF is NOT available locally: catalog fulltext_available=false and attachments=[] (record zot-EI6XA3R4, Zotero key EI6XA3R4).",
        "No verified numeric facts (loss, FR, geometry, efficiency, frequency) could be extracted; none are fabricated or inferred from other papers.",
        "Related but distinct source: Prakash 2021 VT master's thesis (Zotero AB67DL37, curated v017, 3 points: 642 mOhm measured 1 MHz, 53 C core temp, 1.37 mOhm 3-D FEA secondary) is NOT a substitute for this TPEL 2023 paper.",
    ]
    scope_conflicts = [
        {
            "id": "PRAKASH2023-C1",
            "type": "source_unavailable",
            "issue": "Catalog record exists but no local PDF/attachment; document availability status is UNAVAILABLE in this workspace.",
            "status": "UNAVAILABLE_LOCAL_FULLTEXT",
        }
    ]
    benchmark = {
        "benchmark_id": "prakash2023_tpel_termination_optimization",
        "order": 4,
        "name": "Prakash, Nabih & Li TPEL 2023 — Termination Design Optimization of High-Current PCB-Winding Matrix Transformers",
        "short_name": "Prakash 2023 TPEL termination optimization",
        "category": "termination_design_optimization",
        "source": {
            "title": meta.get("title"),
            "authors": meta.get("authors"),
            "venue": meta.get("venue"),
            "year": meta.get("year"),
            "doi": meta.get("doi"),
            "zotero_key": "EI6XA3R4",
            "fulltext_available": meta.get("fulltext_available"),
        },
        "local_availability": {
            "status": "UNAVAILABLE_NO_LOCAL_FULLTEXT",
            "catalog_loaded": catalog_loaded,
            "catalog_fulltext_available": meta.get("fulltext_available", False),
            "catalog_attachments": meta.get("attachments", []),
            "catalog_line": meta.get("catalog_line"),
            "note": "bibliographic metadata only; no PDF/attachment listed in catalog; no PDF copied or fetched.",
        },
        "reproduction_status": "UNAVAILABLE",
        "reproduction_status_reason": (
            "The catalog lists the paper (Prakash, Nabih & Li, IEEE TPEL 2023, DOI 10.1109/tpel.2022.3230639) "
            "but fulltext_available=false and attachments=[]; no verified numeric facts are available locally, "
            "so reproduction cannot be attempted and no values are invented."
        ),
        "paper_fact_status": "BIBLIOGRAPHIC_ONLY_UNAVAILABLE",
        "hardware": HARDWARE_STATUS,
        "key_values": {
            "status": "UNAVAILABLE",
            "verified_numeric_values": [],
            "note": "No verified numeric facts available locally; see missing_materials. Nothing fabricated.",
        },
        "paper_facts": [],
        "scope_conflicts": scope_conflicts,
        "missing_materials": missing_materials,
        "local_evidence": {
            "catalog_record": {"zotero_key": "EI6XA3R4", "fulltext_available": meta.get("fulltext_available"), "attachments": meta.get("attachments", []), "catalog_line": meta.get("catalog_line")},
            "curated_rows_matched": len(curated_rows),
        },
        "evidence_paths": [CATALOG.as_posix()],
        "data_sources": {
            "catalog": {"path": catalog_meta.get("path"), "loaded": catalog_meta.get("exists"), "sha256": catalog_meta.get("sha256")},
            "curated": {"points_source": "none_available", "points_count": len(curated_rows)},
        },
        "warnings": warnings,
    }
    return benchmark, warnings


# ---------------------------------------------------------------------------
# Benchmark 5: Innoscience DB055 12 kW
# ---------------------------------------------------------------------------
def _build_innoscience(root: Path, catalog: dict[str, dict], catalog_meta: dict) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    rec = catalog.get("T33P6IHK")
    rec_related = catalog.get("VPUAVJNL")
    doc_line: int | None = None
    doc_found = False
    doc_consistent = False
    doc_meta = _meta_missing(CURATED_V018_MD.as_posix())
    doc_text, doc_meta = _load_text_rel(CURATED_V018_MD, root)
    if doc_text:
        for lineno, line in enumerate(doc_text.splitlines(), start=1):
            if "T33P6IHK" in line and "DB055" in line and "12 kW" in line:
                doc_line = lineno
                doc_found = True
                doc_consistent = all(tok in line for tok in ("98.63", "98.18", "800 V", "50 V/120 A", "T_6KW"))
                break
    if not doc_found:
        warnings.append("curated_benchmarks_v018.md N6 row for T33P6IHK not found; using embedded snapshot facts")

    manifest_entry = None
    man_data, man_meta = _load_json_rel(ZOTERO_NUMERIC_MANIFEST, root)
    if isinstance(man_data, dict):
        for item in man_data.get("items") or man_data.get("documents") or []:
            if isinstance(item, dict) and item.get("zotero_key") == "T33P6IHK":
                manifest_entry = {k: item.get(k) for k in ("zotero_key", "attachment_key", "title", "year", "pdf_pages", "pages", "status", "text_chars", "snippets")}
                break
        if manifest_entry is None:
            # fallback scan of by_keyword nested lists
            for value in man_data.values():
                if isinstance(value, list):
                    for item in value:
                        if isinstance(item, dict) and item.get("zotero_key") == "T33P6IHK":
                            manifest_entry = {k: item.get(k) for k in ("zotero_key", "attachment_key", "title", "year", "pages", "status", "text_chars", "snippets")}
                            break
                    if manifest_entry:
                        break

    if rec is not None:
        clean = _sanitize_catalog_record(rec)
        meta = {
            "title": clean.get("title"),
            "authors": clean.get("authors"),
            "venue": clean.get("venue"),
            "year": clean.get("year"),
            "date": clean.get("date"),
            "doi": clean.get("doi"),
            "zotero_key": "T33P6IHK",
            "attachment_key": "LVJ55U7Q",
            "fulltext_available": clean.get("fulltext_available"),
            "attachments": clean.get("attachments", []),
            "catalog_line": rec.get("_catalog_line"),
            "url": clean.get("url"),
            "item_type": clean.get("item_type"),
        }
        availability_status = "CATALOG_MANUAL_PDF_LISTED_AVAILABLE_CONVERTER_LEVEL_FACTS_ONLY"
    else:
        warnings.append("catalog.jsonl missing or lacks T33P6IHK; using embedded bibliographic snapshot")
        meta = copy.deepcopy(_DB055_FALLBACK_META)
        meta["catalog_line"] = None
        availability_status = "CATALOG_MISSING_USING_EMBEDDED_METADATA_SNAPSHOT"

    related = None
    if rec_related is not None:
        rc = _sanitize_catalog_record(rec_related)
        related = {"zotero_key": "VPUAVJNL", "title": rc.get("title"), "url": rc.get("url"), "attachments": rc.get("attachments", []), "used": False}

    facts = copy.deepcopy(_DB055_FALLBACK_FACTS)
    key_values = {
        "converter_level": {
            "input_voltage_v": facts["input_voltage_v"],
            "outputs": facts["outputs"],
            "rated_power_kw": facts["rated_power_kw"],
            "peak_efficiency_pct_at_50pct_load": facts["peak_efficiency_pct_at_50pct_load"],
            "full_load_efficiency_pct": facts["full_load_efficiency_pct"],
            "bom_transformers": facts["bom_transformers"],
            "manual_pages_cited": facts["manual_pages_cited"],
            "evidence_note": "documented in docs/research/curated_benchmarks_v018.md row N6 (cites manual p.2, p.10, p.20); not a curated JSONL point",
        },
        "transformer_level": None,
        "transformer_level_note": "No planar transformer loss / temperature / parasitic numeric table is present in the curated summary; nothing fabricated.",
    }
    missing_materials = [
        "No planar transformer quantitative table (loss, AC/DC resistance, leakage, temperature, parasitics) in the curated summary.",
        "Winding layer stack-up, copper thickness/width, via array/pad/return copper geometry, core/gap drawing not extracted.",
        "Efficiency measurement conditions/instrument/uncertainty on manual p.10 not independently verified; manual PDF not re-read or copied this round (placeholder <ZOTERO_DATA>/storage/LVJ55U7Q/...pdf).",
        "No DOI; industry demo manual (not peer-reviewed); manufacturer claim category, not a verified design rule.",
        "Current PM-DOS model is copper-only and cannot reproduce converter-level efficiency (98.63% / 98.18%).",
    ]
    scope_conflicts = [
        {
            "id": "DB055-C1",
            "type": "converter_vs_transformer_scope",
            "issue": "Available facts are converter-level efficiency/BOM only (800 V input, two 50 V/120 A outputs, 12 kW, 98.63% peak at 50% load, 98.18% full load, T_6KW x2); no planar transformer loss/temperature/parasitic numbers.",
            "status": "TRANSFORMER_LEVEL_REPRODUCTION_UNAVAILABLE",
        },
        {
            "id": "DB055-C2",
            "type": "source_category",
            "issue": "Manufacturer demo manual (industry presentation), not a peer-reviewed paper; no DOI; PDF hash not recorded in catalog (sha256=null).",
            "status": "INDUSTRY_MANUAL_NOT_PEER_REVIEWED",
        },
    ]
    benchmark = {
        "benchmark_id": "innoscience_db055_12kw",
        "order": 5,
        "name": "Innoscience DB055-INNDDD12KA1 12 kW HVDC demo manual (Rev 0.5)",
        "short_name": "Innoscience DB055 12 kW",
        "category": "industry_12kw_hvdc_demo",
        "source": {
            "title": meta.get("title"),
            "authors": meta.get("authors"),
            "venue": meta.get("venue"),
            "year": meta.get("year"),
            "date": meta.get("date"),
            "doi": meta.get("doi"),
            "zotero_key": "T33P6IHK",
            "attachment_key": "LVJ55U7Q",
            "item_type": meta.get("item_type"),
            "url": meta.get("url"),
            "peer_reviewed": False,
            "source_category": "INDUSTRY_PRESENTATION_MANUAL",
        },
        "local_availability": {
            "status": availability_status,
            "catalog_fulltext_available": meta.get("fulltext_available"),
            "attachments": meta.get("attachments", []),
            "catalog_line": meta.get("catalog_line"),
            "related_teardown_article": related,
            "curated_doc": {
                "path": doc_meta.get("path"),
                "exists": doc_meta.get("exists"),
                "sha256": doc_meta.get("sha256"),
                "line": doc_line,
                "facts_consistent_with_doc_line": doc_consistent,
            },
            "numeric_manifest_entry": manifest_entry,
            "verified_fulltext_read_in_this_round": False,
            "note": "Catalog lists manual PDF attachment LVJ55U7Q as existing; not opened/copied this round. Facts come from curated v018 N6 note.",
        },
        "reproduction_status": "NOT_ATTEMPTED",
        "reproduction_status_reason": (
            "Only converter-level efficiency/BOM facts are available from the curated summary; no planar-transformer quantitative "
            "table exists to reproduce, and converter efficiency needs devices/core/thermal/measurement models. No attempt made."
        ),
        "paper_fact_status": "CURATED_SUMMARY_NOTE_NOT_CURATED_POINT",
        "hardware": HARDWARE_STATUS,
        "key_values": key_values,
        "paper_facts": [
            {"id": "D01", "fact": "800 V input, two 50 V/120 A outputs, 12 kW; peak efficiency 98.63% at 50% load, full-load efficiency 98.18%", "source": "docs/research/curated_benchmarks_v018.md N6 citing manual p.2, p.10, p.20", "evidence_type": "industry_manual_summary"},
            {"id": "D02", "fact": "BOM lists T_6KW transformer x2; no planar transformer loss/temperature/parasitic numeric table", "source": "docs/research/curated_benchmarks_v018.md N6", "evidence_type": "industry_manual_summary"},
        ],
        "scope_conflicts": scope_conflicts,
        "missing_materials": missing_materials,
        "local_evidence": {
            "curated_doc": {"path": doc_meta.get("path"), "line": doc_line, "facts_consistent_with_doc_line": doc_consistent},
            "manifest_entry": manifest_entry,
            "catalog_related_teardown": related,
        },
        "evidence_paths": [
            CATALOG.as_posix(),
            CURATED_V018_MD.as_posix(),
            ZOTERO_NUMERIC_MANIFEST.as_posix(),
        ],
        "data_sources": {
            "catalog": {"path": catalog_meta.get("path"), "loaded": catalog_meta.get("exists"), "sha256": catalog_meta.get("sha256")},
            "curated_v018_md": {"path": doc_meta.get("path"), "loaded": bool(doc_text), "sha256": doc_meta.get("sha256"), "line": doc_line},
            "zotero_numeric_manifest_v013": {"path": man_meta.get("path"), "loaded": bool(man_data), "sha256": man_meta.get("sha256")},
            "facts_source": "embedded_snapshot_verified_against_doc_line" if doc_consistent else "embedded_snapshot_fallback",
        },
        "warnings": warnings,
    }
    return benchmark, warnings


# ---------------------------------------------------------------------------
# Public API 1: get_benchmark_pack
# ---------------------------------------------------------------------------
def get_benchmark_pack(root: Path | str | None = None) -> dict:
    """Return the five-benchmark pack (read-only; no solver/network/Zotero).

    The returned dict is JSON-serialisable.  ``benchmarks`` is an ordered list
    of 5 objects and ``benchmarks_by_id`` maps ``benchmark_id -> object``.
    Each object carries source/DOI, local availability, paper facts, key
    values, scope conflicts, reproduction status and missing materials.
    """
    base = _root_dir(root)
    catalog, catalog_meta = _load_catalog(base)
    builders = [
        lambda: _build_shindo(base),
        lambda: _build_sixkw(base),
        lambda: _build_ranjram(base, catalog, catalog_meta),
        lambda: _build_prakash2023(base, catalog, catalog_meta),
        lambda: _build_innoscience(base, catalog, catalog_meta),
    ]
    benchmarks: list[dict] = []
    all_warnings: list[str] = []
    missing_files: list[str] = []
    for fn in builders:
        b, warns = fn()
        b["hardware"] = HARDWARE_STATUS
        b["doi"] = (b.get("source") or {}).get("doi")
        benchmarks.append(b)
        all_warnings.extend(f"{b['benchmark_id']}: {w}" for w in warns)
        for name, info in (b.get("data_sources") or {}).items():
            if isinstance(info, dict):
                if "path" in info and info.get("loaded") is False:
                    missing_files.append(info["path"])
                for sub in info.values():
                    if isinstance(sub, dict) and "path" in sub and sub.get("loaded") is False:
                        missing_files.append(sub["path"])
    missing_files = sorted(set(missing_files))
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "studio_benchmark_pack",
        "generated_utc": _utcnow(),
        "hardware": HARDWARE_STATUS,
        "research_only": True,
        "new_solver_run": False,
        "network_used": False,
        "zotero_write": False,
        "count": len(benchmarks),
        "benchmark_ids": [b["benchmark_id"] for b in benchmarks],
        "status_legend": {
            "VERIFIED": "complete inputs reproduced/recomputed with recorded checks",
            "SOLVED_UNVERIFIED": "local solver/model result exists but is not a verified reproduction of the paper target",
            "UNVERIFIED": "paper facts audited but reproduction not achieved (conflicting/missing inputs)",
            "NOT_ATTEMPTED": "no reproduction attempted (missing capability/inputs)",
            "UNAVAILABLE": "required source document/data not available locally",
        },
        "reproduction_status_values": list(REPRODUCTION_STATUSES),
        "benchmarks": benchmarks,
        "benchmarks_by_id": {b["benchmark_id"]: b for b in benchmarks},
        "summary": {
            "by_reproduction_status": _count_statuses(benchmarks),
            "verified_reproduction_count": sum(1 for b in benchmarks if b["reproduction_status"] == "VERIFIED"),
            "note": "No benchmark reaches VERIFIED reproduction; VERIFIED mentions on Shindo/6 kW refer only to T18/T19 paper-fact audit/extraction scope.",
        },
        "missing_files": missing_files,
        "warnings": all_warnings,
        "catalog_meta": {"path": catalog_meta.get("path"), "exists": catalog_meta.get("exists"), "sha256": catalog_meta.get("sha256")},
    }


def _count_statuses(benchmarks: list[dict]) -> dict[str, int]:
    counts = {s: 0 for s in REPRODUCTION_STATUSES}
    for b in benchmarks:
        s = b.get("reproduction_status")
        if s in counts:
            counts[s] += 1
    return counts


# ---------------------------------------------------------------------------
# Public API 2: build_comparison_matrix
# ---------------------------------------------------------------------------
def _src(
    source_type: str,
    *,
    available: bool,
    status: str,
    value: float | None = None,
    values: Any = None,
    unit: str | None = None,
    comparability: str = "",
    reference: str | None = None,
    difference_pct: float | None = None,
    difference_detail: Any = None,
    difference_note: str | None = None,
    evidence: Any = None,
    notes: Any = None,
) -> dict:
    if source_type not in SOURCE_TYPES:
        raise ValueError(f"invalid source_type {source_type!r}")
    ev = evidence if isinstance(evidence, list) else ([evidence] if evidence else [])
    nt = notes if isinstance(notes, list) else ([notes] if notes else [])
    return {
        "source_type": source_type,
        "tier": SOURCE_TIER[source_type],
        "available": bool(available),
        "status": status,
        "value": value,
        "values": values,
        "unit": unit,
        "comparability": comparability,
        "reference": reference,
        "difference_pct": difference_pct,
        "difference_detail": difference_detail,
        "difference_note": difference_note,
        "evidence": ev,
        "notes": nt,
    }


def _group(
    group_id: str,
    benchmark_id: str,
    methodology: str,
    metric: str,
    unit: str | None,
    conditions: str,
    reference_source: str | None,
    sources: dict[str, dict],
    notes: Any = None,
) -> dict:
    missing = [s for s in SOURCE_TYPES if s not in sources]
    if missing:
        raise ValueError(f"group {group_id} missing source types {missing}")
    return {
        "group_id": group_id,
        "benchmark_id": benchmark_id,
        "methodology": methodology,
        "metric": metric,
        "unit": unit,
        "conditions": conditions,
        "reference_source": reference_source,
        "sources": {s: sources[s] for s in SOURCE_TYPES},
        "notes": notes if isinstance(notes, list) else ([notes] if notes else []),
    }


def _absent(source_type: str, status: str, comparability: str, note: str, unit: str | None = None) -> dict:
    return _src(
        source_type,
        available=False,
        status=status,
        value=None,
        values=None,
        unit=unit,
        comparability=comparability,
        reference=None,
        difference_pct=None,
        difference_note=note,
        notes=[note],
    )


def build_comparison_matrix(root: Path | str | None = None) -> dict:
    """Build the five-source comparison matrix (read-only, no solver/network).

    Every entry lives in a ``groups`` item keyed by benchmark + metric and has
    exactly the five source types ``theory / femm / maxwell / paper_simulation
    / paper_experiment``.  Only matched-condition values get a numeric
    ``difference_pct``; non-comparable or missing entries are marked explicitly
    with ``available=False`` or a ``NON_COMPARABLE_*`` comparability code.
    L2 DC (0 Hz) data are never mixed with AC or 3-D data.
    """
    base = _root_dir(root)
    pack = get_benchmark_pack(root=base)
    by_id = pack["benchmarks_by_id"]

    # ---- load local simulation artifacts (graceful fallback) --------------
    summary, meta_summary = _load_json_rel(PM020_SUMMARY, base)
    winding, meta_winding = _load_json_rel(PM020_WINDING, base)
    femm_ml, meta_femm_ml = _load_json_rel(FEMM_MULTILAYER, base)
    t18, meta_t18 = _load_json_rel(T18_RESULT, base)
    maxwell_v16_val, meta_mv16 = _load_json_rel(MAXWELL_VIA_VALIDATION, base)
    maxwell_v17, meta_mv17 = _load_json_rel(MAXWELL_LOWFREQ_V017, base)
    maxwell_dc18, meta_mdc18 = _load_json_rel(MAXWELL_DC_V018, base)

    t18_pm = ((t18 or {}).get("pm_dos_comparison") or {}).get("pm_dos_values_mohm") or {}
    two_via = copy.deepcopy(_PM020_2VIA_FALLBACK)
    two_via_source = "embedded_snapshot_fallback"
    if summary and isinstance(summary.get("groups"), list):
        by_layout_hz: dict[str, dict[int, float]] = {}
        for g in summary["groups"]:
            if not isinstance(g, dict):
                continue
            layout = f"{g.get('variant')}.{g.get('layout')}"
            hz = _integer(g.get("hz"))
            r = _num(g.get("R_ohm"))
            if hz is None or r is None:
                continue
            by_layout_hz.setdefault(layout, {})[hz] = r
        if by_layout_hz:
            two_via_source = "file:report/summary.json"
            for layout, hzmap in by_layout_hz.items():
                for hz_key, key in ((0, "R_dc_0Hz_fine_mohm"), (100000, "R_ac_100kHz_fine_mohm"), (400000, "R_ac_400kHz_fine_mohm")):
                    if hz_key in hzmap:
                        two_via.setdefault(key, {})[layout] = hzmap[hz_key] * 1000.0
    if t18_pm.get("analytic_reference_T03"):
        ref = t18_pm["analytic_reference_T03"]
        two_via["analytic_reference_mohm"] = {
            "single_barrel_mohm": float(ref["single_barrel_mohm"]),
            "two_barrels_parallel_mohm": float(ref["two_barrels_parallel_mohm"]),
            "straight_foil_6mm_mohm": float(ref["straight_foil_6mm_mohm"]),
            "straight_path_reference_H_NOM_mohm": float(ref["straight_path_reference_H_NOM_mohm"]),
        }
    if maxwell_v16_val and isinstance(maxwell_v16_val.get("files"), list) and maxwell_v16_val["files"]:
        checks = maxwell_v16_val["files"][0].get("checks") or []
        for c in checks:
            if c.get("id") == "r_ac_finite_positive":
                ras = (c.get("observed") or {}).get("r_ac_ohm") or []
                if len(ras) >= 3:
                    two_via["v016_2via_coupon_R_ac_mohm"] = {
                        "100kHz_fine": ras[1] * 1000.0,
                        "400kHz_coarse": ras[0] * 1000.0,
                        "400kHz_fine": ras[2] * 1000.0,
                    }
                break

    sps = copy.deepcopy(_SPPS_FALLBACK)
    sps_source = "embedded_snapshot_fallback"
    if winding and isinstance(winding.get("runs"), list):
        parsed_runs: dict[str, dict] = {}
        for run in winding["runs"]:
            mesh = ((run.get("case") or {}).get("mesh"))
            if mesh and run.get("lsc_h") is not None:
                parsed_runs[mesh] = {
                    "lsc_nH": float(run["lsc_h"]) * 1e9,
                    "two_M_uH": float(run["lm_2m_h"]) * 1e6,
                    "matrix_power_mW": float(run["matrix_power_w"]) * 1e3,
                    "open_voltage_ratio": float(run.get("open_voltage_ratio", 0.0)),
                }
        if "coarse" in parsed_runs and "fine" in parsed_runs:
            sps = parsed_runs
            sps_source = "file:report/winding.json"

    foil_rows = copy.deepcopy(_FOIL_FALLBACK)
    foil_source = "embedded_snapshot_fallback"
    if summary and isinstance(summary.get("foil"), list) and len(summary["foil"]) >= 4:
        parsed = []
        for row in summary["foil"]:
            if not isinstance(row, dict) or _num(row.get("hz")) is None:
                continue
            parsed.append({k: row.get(k) for k in ("hz", "dowell_symmetric", "one_sided_reference", "femm", "maxwell", "femm_minus_mw_pct", "sym_minus_mw_pct", "femm_source", "maxwell_source")})
        if len(parsed) >= 4:
            foil_rows = parsed
            foil_source = "file:report/summary.json"

    ml_cases: dict[str, dict] = copy.deepcopy(_FEMM_MULTILAYER_FALLBACK)
    ml_source = "embedded_snapshot_fallback"
    if femm_ml and isinstance(femm_ml.get("cases"), list):
        parsed_cases: dict[str, dict] = {}
        for c in femm_ml["cases"]:
            cid = str(c.get("case_id") or "")
            if c.get("mesh_tag") != "fine":
                continue
            topo = c.get("topology")
            fk = _integer(c.get("frequency_khz"))
            femm_fr = (((c.get("femm") or {}).get("f_r_total")))
            dowell_fr = (((c.get("dowell") or {}).get("f_r_total")))
            if topo and fk and femm_fr is not None and dowell_fr is not None:
                parsed_cases[f"{topo}_{fk}k"] = {"femm": float(femm_fr), "dowell": float(dowell_fr)}
        if len(parsed_cases) >= 4:
            ml_cases = parsed_cases
            ml_source = "file:artifacts/validation/dowell_vs_femm_multilayer_v016.json"

    # Shindo values from the pack (already loaded from T18 or fallback).
    sh = by_id["shindo2025_via_placement"]
    sh_rows = sh["key_values"]["resistance_table_4x2"]
    sh_cond = sh["conditions"]
    sh_ev = [T18_CSV.as_posix(), T18_RESULT.as_posix(), T18_FIG17.as_posix(), T18_FIG21.as_posix()]

    groups: list[dict] = []

    # ---- Group 1: Shindo total/additional AC resistance -------------------
    identity = {
        "single_pcb_R_s_mohm": 251.0,
        "four_times_R_s_mohm": 1004.0,
        "r": 0.5,
        "R_i_mohm": 502.0,
        "checks": {r["prototype"]: round(r["ideal_reference_mohm"] + (r["additional_resistance_reported_mohm"] if r["additional_reported_available"] else r["derived_additional_estimate_mohm"]), 6) for r in sh_rows},
        "all_rounded_totals_match": all(_is_close(r["ideal_reference_mohm"] + (r["additional_resistance_reported_mohm"] if r["additional_reported_available"] else r["derived_additional_estimate_mohm"]), r["total_resistance_mohm"], abs_tol=0.51) for r in sh_rows),
    }
    groups.append(
        _group(
            "shindo2025_via_resistance_4x2",
            "shindo2025_via_placement",
            "paper_benchmark",
            "total_and_additional_ac_resistance_mohm",
            "mOhm",
            "2x4-layer vertically stacked PCB transformer, 12:1, 70 um Cu/layer, 1 MHz LCR (ZM2376) primary with secondary shorted; placements 1-4 x d=0.125/1.0 mm; ideal reference R_i=502 mOhm",
            "paper_experiment",
            {
                "theory": _src(
                    "theory",
                    available=True,
                    status="ARITHMETIC_IDENTITY_ONLY",
                    value=None,
                    values=identity,
                    unit="mOhm",
                    comparability="ARITHMETIC_IDENTITY_NOT_PHYSICS_PREDICTION",
                    reference="paper_experiment:definitions",
                    difference_pct=0.0,
                    difference_note="Only the definition R_total = R_i + additional is checked (R_i=502 from r=0.5 and R_s=251); no physical L0/L1 prediction is computed because sigma, temperature and via/transformer geometry for simulation are not reported.",
                    evidence=[T18_RESULT.as_posix()],
                ),
                "femm": _absent(
                    "femm",
                    "NOT_AVAILABLE",
                    "MISSING_CAPABILITY_NO_1MHZ_VIA_TRANSFORMER_MODEL",
                    "No 1 MHz 2-D via/stacked-PCB transformer model exists; FEMM AC probe is isolated single foil only; FEMM coupled barrel is 0 Hz DC and is not mixed into AC comparison.",
                ),
                "maxwell": _src(
                    "maxwell",
                    available=True,
                    status="LOCAL_SOLVE_NON_COMPARABLE",
                    value=None,
                    values={
                        "R_dc_0Hz_fine_mohm": two_via["R_dc_0Hz_fine_mohm"],
                        "R_ac_100kHz_fine_mohm": two_via["R_ac_100kHz_fine_mohm"],
                        "R_ac_400kHz_fine_mohm": two_via["R_ac_400kHz_fine_mohm"],
                        "v016_2via_coupon_R_ac_mohm": two_via["v016_2via_coupon_R_ac_mohm"],
                    },
                    unit="mOhm",
                    comparability="NON_COMPARABLE_DIFFERENT_OBJECT_DIFFERENT_FREQUENCY",
                    reference=None,
                    difference_pct=None,
                    difference_note="Not compared numerically: local Maxwell 3-D 2-via coupon (two 12x3x0.035 mm foils + two vias, 1.6 mm barrel, 0.3 mm drill / 25 um plating, no core, sigma 58 MS/m, 20 C, 0-400 kHz) vs paper 4-layer stacked 12:1 transformer at 1 MHz. Resistance scale differs ~200-260x; no 1 MHz local solve exists.",
                    evidence=[PM020_SUMMARY.as_posix(), MAXWELL_VIA_VALIDATION.as_posix()],
                ),
                "paper_simulation": _src(
                    "paper_simulation",
                    available=True,
                    status="PAPER_SIMULATION_FACT",
                    value=None,
                    values={
                        "fig17_total_copper_loss_mW_at_1Arms": {p: d["total_copper_loss_w"] * 1000.0 for p, d in sh["key_values"]["fig17_layer_loss"]["summary_by_prototype"].items()},
                        "fig17_connection_pin_share_pct": {p: d["connection_pin_share_pct"] for p, d in sh["key_values"]["fig17_layer_loss"]["summary_by_prototype"].items()},
                        "fig21_secondary_currents_a": sh["key_values"]["fig21_secondary_currents"]["rows"],
                        "jmag_frequency": "NOT_STATED",
                    },
                    unit="mW (at 1 Arms) / A",
                    comparability="NON_COMPARABLE_SCOPE_AND_UNDEFINED_FREQUENCY",
                    reference="paper_experiment",
                    difference_pct=None,
                    difference_note="JMAG 3-D copper loss by layer + connection pin at 1 Arms (frequency not stated) is not the LCR total AC resistance; connection-pin share 1.05-1.10% by digitization vs 'about 2%' prose unresolved.",
                    evidence=[T18_FIG17.as_posix(), T18_FIG21.as_posix()],
                ),
                "paper_experiment": _src(
                    "paper_experiment",
                    available=True,
                    status="PAPER_EXPERIMENT_FACT_T18_EXTRACTED",
                    value=None,
                    values=sh_rows,
                    unit="mOhm",
                    comparability="REFERENCE",
                    reference="self",
                    difference_pct=0.0,
                    difference_note="Reference values. d=0.125 additional is reported (Fig. 15); d=1.0 additional is NOT reported and only provided as flagged derived estimate (total - assumed R_i=502 mOhm).",
                    evidence=sh_ev,
                    notes=sh_cond["experiment"]["measurement"],
                ),
            },
        )
    )

    # ---- 6 kW groups ------------------------------------------------------
    six = by_id["prakash2026_6kw_llc"]
    k6 = six["key_values"]
    six_ev = [T19_RESULT.as_posix(), MATRIX6K_RECALC.as_posix(), MATRIX6K_DIFFERENCE.as_posix(), MATRIX6K_SR.as_posix(), MATRIX6K_CUTS.as_posix()]
    six_cond = "Prakash & Li APEC 2026 6 kW 800 V/50 V LLC, 615 kHz, two transformers (3 kW each), 8-layer S1-P1-P2-S2-S3-P3-P4-S4, gap at mid-plane; local stored Maxwell AC Magnetic 615 kHz 4-port Z matrix (gap 0.32 mm, mu_r 1300 linear lossless, Cu_100C 44.127 MS/m, 70 um Cu, SPPSSPPS)"

    lm_vs_13 = k6["Lm_uH"]["local_vs_13uH_measured_pct"]
    lm_vs_25 = k6["Lm_uH"]["local_vs_25uH_design_choice_pct"]
    lsc_70 = k6["Lr_nH"]["local_vs_70nH_table_II_pct"]
    lsc_85 = k6["Lr_nH"]["local_vs_85nH_body_pct"]
    groups.append(
        _group(
            "prakash2026_6kw_Lm_per_transformer",
            "prakash2026_6kw_llc",
            "paper_benchmark",
            "Lm_per_transformer_uH",
            "uH",
            six_cond,
            "paper_experiment",
            {
                "theory": _absent(
                    "theory",
                    "MISSING_INPUTS",
                    "NOT_COMPUTABLE_MISSING_CORE_GEOMETRY_AND_GAP",
                    "Absolute Lm needs full core/window/gap geometry; paper gives only r=5 mm, a=13 mm, c=6.9 mm and mid-plane gap location. Scaled sensitivity proxies are provided separately by sensitivity_6kw() and are not reproduction.",
                    unit="uH",
                ),
                "femm": _absent(
                    "femm",
                    "NOT_AVAILABLE",
                    "MISSING_CAPABILITY_NO_MATCHED_2D_MODEL",
                    "FEMM 2-D AC probe covers isolated foils only; FEMM coupled barrel is 0 Hz DC and cannot model this 3-D matrix transformer.",
                    unit="uH",
                ),
                "maxwell": _src(
                    "maxwell",
                    available=True,
                    status="SOLVED_UNVERIFIED_PROXY",
                    value=k6["Lm_uH"]["local_4M_open_mean_uH"],
                    values={
                        "T1_uH": k6["Lm_uH"]["local_4M_open_uH"][0],
                        "T2_uH": k6["Lm_uH"]["local_4M_open_uH"][1],
                        "vs_13uH_pct": lm_vs_13,
                        "vs_25uH_design_choice_pct": lm_vs_25,
                    },
                    unit="uH",
                    comparability="SEMI_COMPARABLE_PROXY_4M_OPEN",
                    reference="paper_experiment:Lm_13uH_measured_per_transformer",
                    difference_pct=_mean(lm_vs_13),
                    difference_detail={"per_transformer_vs_13uH_pct": lm_vs_13, "per_transformer_vs_25uH_design_choice_pct": lm_vs_25},
                    difference_note="Mean signed difference vs measured 13 uH. 25 uH is a design-stage choice and NOT an error target (values shown for scope awareness only). 4M open with in-phase primaries approximates per-transformer Lm; paper measurement fixture undefined; local mu_r/gap are assumptions.",
                    evidence=six_ev,
                ),
                "paper_simulation": _absent(
                    "paper_simulation",
                    "NOT_REPORTED",
                    "NO_SIMULATED_LM_IN_PAPER",
                    "Paper reports no simulated Lm; 25 uH is a design-stage loss trade-off choice recorded under paper_experiment scope only.",
                    unit="uH",
                ),
                "paper_experiment": _src(
                    "paper_experiment",
                    available=True,
                    status="PAPER_MEASUREMENT_FACT",
                    value=13.0,
                    values={"measured_per_transformer_uH": 13.0, "design_choice_p5_uH": 25.0, "design_choice_is_reproduction_target": False},
                    unit="uH",
                    comparability="REFERENCE",
                    reference="self",
                    difference_pct=0.0,
                    difference_note="Lm=13 uH measured per transformer (p.7 Sec. VI / Table II). Lm=25 uH (p.5 Sec. IV) is a design choice, not a measurement target.",
                    evidence=six_ev,
                ),
            },
        )
    )
    groups.append(
        _group(
            "prakash2026_6kw_Lr_or_Lsc_per_transformer",
            "prakash2026_6kw_llc",
            "paper_benchmark",
            "Lr_or_Lsc_proxy_per_transformer_nH",
            "nH",
            six_cond + "; Lr paper conflict: body 85 nH vs Table II 70 nH; local Lsc = shorted-secondary proxy",
            "paper_experiment",
            {
                "theory": _absent(
                    "theory",
                    "MISSING_INPUTS",
                    "NOT_COMPUTABLE_MISSING_3D_WINDING_GEOMETRY",
                    "Absolute leakage inductance needs 3-D winding/terminal geometry and gap shape not published; no L0/L1 prediction computed.",
                    unit="nH",
                ),
                "femm": _absent(
                    "femm",
                    "NOT_AVAILABLE",
                    "MISSING_CAPABILITY_NO_MATCHED_MODEL",
                    "FEMM 2-D cannot represent this 3-D 8-layer matrix transformer with vias/terminals; no matched FEMM model exists.",
                    unit="nH",
                ),
                "maxwell": _src(
                    "maxwell",
                    available=True,
                    status="SOLVED_UNVERIFIED_PROXY",
                    value=k6["Lr_nH"]["local_Lsc_mean_nH"],
                    values={
                        "T1_Lsc_nH": k6["Lr_nH"]["local_Lsc_shorted_secondaries_proxy_nH"][0],
                        "T2_Lsc_nH": k6["Lr_nH"]["local_Lsc_shorted_secondaries_proxy_nH"][1],
                        "local_Ln_proxy_4M_over_Lsc": k6["Lr_nH"]["local_Ln_proxy_4M_over_Lsc"],
                    },
                    unit="nH",
                    comparability="PROXY_ONLY_SOURCE_CONFLICT_OPEN",
                    reference="paper_experiment:dual_70nH_tableII_and_85nH_body",
                    difference_pct=None,
                    difference_detail={"mean_Lsc_nH": k6["Lr_nH"]["local_Lsc_mean_nH"], "vs_70nH_tableII_pct": lsc_70, "vs_85nH_body_pct": lsc_85},
                    difference_note="Two paper references conflict (70 nH Table II vs 85 nH body text); both differences reported, no single difference_pct chosen. Lsc is a shorted-secondary proxy, not proven identical to the paper's undefined Lr.",
                    evidence=six_ev,
                ),
                "paper_simulation": _absent(
                    "paper_simulation",
                    "NOT_REPORTED",
                    "NO_SIMULATED_LR_IN_PAPER",
                    "Paper reports no simulated Lr; measured/table values conflict.",
                    unit="nH",
                ),
                "paper_experiment": _src(
                    "paper_experiment",
                    available=True,
                    status="PAPER_MEASUREMENT_FACT_CONFLICT_OPEN",
                    value=None,
                    values={
                        "body_text_p7_nH": 85.0,
                        "table_II_p7_nH": 70.0,
                        "stated_Ln_approx": 186,
                        "ratio_13uH_over_85nH": k6["Lr_nH"]["ratio_13uH_over_85nH"],
                        "ratio_13uH_over_70nH": k6["Lr_nH"]["ratio_13uH_over_70nH"],
                    },
                    unit="nH",
                    comparability="REFERENCE_SOURCE_CONFLICT_RETAIN_BOTH",
                    reference=None,
                    difference_pct=None,
                    difference_note="Both 85 nH (body) and 70 nH (Table II) retained; Ln~186 arithmetic matches 70 nH (185.71) not 85 nH (152.94). Conflict unresolved in paper.",
                    evidence=six_ev,
                ),
            },
        )
    )
    sec_total = k6["losses_W"]["local_secondary_total_W"]
    sec_t1 = k6["losses_W"]["local_T1_secondary_W"]
    sec_t2 = k6["losses_W"]["local_T2_secondary_W"]
    groups.append(
        _group(
            "prakash2026_6kw_secondary_winding_loss_100C",
            "prakash2026_6kw_llc",
            "paper_benchmark",
            "secondary_winding_loss_at_100C_W",
            "W",
            six_cond + "; paper 12.2 W = whole-converter total (both transformers) secondary PCB winding only at 100 C, excludes SR termination (~18 W) and core; local includes link objects, excludes full SR termination/core",
            "paper_simulation",
            {
                "theory": _absent(
                    "theory",
                    "MISSING_INPUTS",
                    "NOT_COMPUTABLE_MISSING_WINDING_GEOMETRY_AND_WAVEFORM",
                    "No absolute winding-loss calculation without per-layer copper thickness/width/turn length/waveform; analytical scaling sensitivity only in sensitivity_6kw().",
                    unit="W",
                ),
                "femm": _absent(
                    "femm",
                    "NOT_AVAILABLE",
                    "MISSING_CAPABILITY_NO_MATCHED_MODEL",
                    "FEMM 2-D AC multilayer coupon is a different object; FEMM coupled barrel is 0 Hz DC and not mixed into AC loss.",
                    unit="W",
                ),
                "maxwell": _src(
                    "maxwell",
                    available=True,
                    status="SOLVED_UNVERIFIED",
                    value=sec_total,
                    values={
                        "T1_secondary_with_links_W": sec_t1,
                        "T2_secondary_with_links_W": sec_t2,
                        "secondary_total_W": sec_total,
                        "primary_total_W": k6["losses_W"]["local_primary_total_W"],
                        "total_copper_W": k6["losses_W"]["local_total_copper_W"],
                        "SR_fundamental_replay_total_copper_W": k6["losses_W"]["sr_last_cycle_replay"]["Pcu_fundamental_matrix_W"],
                        "informational_ratio_secondary_total_over_paper_12p2": k6["losses_W"]["informational_ratio_secondary_total_over_paper_12p2"],
                        "informational_ratio_each_secondary_over_paper_12p2": k6["losses_W"]["informational_ratio_each_secondary_over_paper_12p2"],
                    },
                    unit="W",
                    comparability="NON_COMPARABLE_SCOPE_AND_MODEL",
                    reference="paper_simulation:12.2W_total_whole_converter",
                    difference_pct=None,
                    difference_detail={
                        "informational_ratio_secondary_total_over_12p2": k6["losses_W"]["informational_ratio_secondary_total_over_paper_12p2"],
                        "informational_ratio_each_secondary_over_12p2": k6["losses_W"]["informational_ratio_each_secondary_over_paper_12p2"],
                        "is_error_pct": False,
                    },
                    difference_note="NOT a directly comparable error: local T1/T2 values are per-transformer secondary copper loss including link objects; paper 12.2 W is whole-converter winding-only total. Existing difference.csv row 7 places per-transformer [16.19, 16.17] W beside 12.2 W without qualifier (read-only flag). Ratios shown informational only.",
                    evidence=six_ev,
                ),
                "paper_simulation": _src(
                    "paper_simulation",
                    available=True,
                    status="PAPER_SIMULATION_FACT",
                    value=12.2,
                    values={
                        "total_secondary_winding_loss_W": 12.2,
                        "temperature_C": 100.0,
                        "scope": "whole converter, both transformers, secondary PCB winding only; excludes SR termination (~18 W) and core loss",
                        "full_load_total_loss_derived_W": 132.0,
                    },
                    unit="W",
                    comparability="REFERENCE_SCOPE_WHOLE_CONVERTER",
                    reference="self",
                    difference_pct=0.0,
                    difference_note="Reference value: 12.2 W total secondary winding loss at 100 C (simulation, whole converter).",
                    evidence=six_ev,
                ),
                "paper_experiment": _absent(
                    "paper_experiment",
                    "NOT_SEPARATELY_MEASURED_IN_PAPER",
                    "NO_ISOLATED_MEASURED_SECONDARY_LOSS",
                    "Paper reports measured converter efficiency only (98.75% peak / 97.8% full load -> 132 W total loss); no isolated measured secondary-winding loss table.",
                    unit="W",
                ),
            },
        )
    )
    groups.append(
        _group(
            "prakash2026_6kw_sr_termination_loss_100C",
            "prakash2026_6kw_llc",
            "paper_benchmark",
            "sr_termination_loss_at_100C_W",
            "W",
            six_cond + "; paper ~18 W total simulated SR termination loss at 100 C (whole converter; separate from SR device conduction ~42 W bar read-off)",
            "paper_simulation",
            {
                "theory": _absent("theory", "MISSING_INPUTS", "NOT_COMPUTABLE_MISSING_TERMINATION_GEOMETRY", "No via/SR pad/return copper geometry or terminal impedance network published; no L0/L1 estimate computed.", unit="W"),
                "femm": _absent("femm", "NOT_AVAILABLE", "MISSING_CAPABILITY_NO_VIA_SR_TERMINATION_MODEL", "FEMM coupled barrel is 0 Hz DC only and cannot represent AC SR termination loss; not used.", unit="W"),
                "maxwell": _absent(
                    "maxwell",
                    "UNAVAILABLE_UNVERIFIED",
                    "MISSING_OBJECTS_NO_FULL_SR_TERMINATION_MODEL",
                    "Local 6 kW matrix includes link objects only; via and SR landing geometry, terminal return straps and full 16-SR return network are not modeled (recalculation.json not_published list).",
                    unit="W",
                ),
                "paper_simulation": _src(
                    "paper_simulation",
                    available=True,
                    status="PAPER_SIMULATION_FACT_APPROXIMATE",
                    value=18.0,
                    values={"approx_total_simulated_termination_loss_W": 18.0, "temperature_C": 100.0, "scope": "whole converter SR termination network; separate from SR device conduction (~42 W bar read-off)"},
                    unit="W",
                    comparability="REFERENCE",
                    reference="self",
                    difference_pct=0.0,
                    difference_note="Reference value: approximately 18 W total simulated termination loss at 100 C (p.6 Sec. V).",
                    evidence=six_ev,
                ),
                "paper_experiment": _absent("paper_experiment", "NOT_SEPARATELY_MEASURED_IN_PAPER", "NO_ISOLATED_MEASURED_TERMINATION_LOSS", "No isolated measured termination loss; efficiency is converter-level.", unit="W"),
            },
        )
    )
    t1_peaks = k6["layer_currents"]["local_T1_peaks_A"]
    t2_peaks = k6["layer_currents"]["local_T2_peaks_A"]
    paper_outer = k6["layer_currents"]["paper_outer_share_pct"]
    groups.append(
        _group(
            "prakash2026_6kw_secondary_layer_outer_share",
            "prakash2026_6kw_llc",
            "paper_benchmark",
            "secondary_layer_outer_share_pct",
            "%",
            six_cond + "; paper Fig.12(b) outer share = (iS1+iS4)/sum; local = (Ipk_S1+Ipk_S4)/sum from cuts.csv",
            "paper_simulation",
            {
                "theory": _absent("theory", "MISSING_INPUTS", "NOT_COMPUTABLE_MISSING_LAYOUT_AND_RETURN_COPPER", "Layer current sharing needs full 3-D layout/via/return geometry; uniform scaling is an invariance check only (sensitivity_6kw), not a prediction.", unit="%"),
                "femm": _absent("femm", "NOT_AVAILABLE", "MISSING_CAPABILITY_NO_MATCHED_3D_MODEL", "FEMM 2-D cannot model this 8-layer matrix winding/return copper; no matched model.", unit="%"),
                "maxwell": _src(
                    "maxwell",
                    available=True,
                    status="SOLVED_UNVERIFIED",
                    value=None,
                    values={
                        "T1_peaks_A": t1_peaks,
                        "T2_peaks_A": t2_peaks,
                        "T1_outer_share_pct": k6["layer_currents"]["local_T1_outer_share_pct"],
                        "T2_outer_share_pct": k6["layer_currents"]["local_T2_outer_share_pct"],
                        "outer_share_diff_pp": k6["layer_currents"]["outer_share_diff_pp"],
                        "outer_share_diff_pct": k6["layer_currents"]["outer_share_diff_pct"],
                        "local_outer_inner_ratio": k6["layer_currents"]["local_outer_inner_ratio"],
                    },
                    unit="% / A",
                    comparability="PATTERN_MISMATCH_NOT_FIXABLE_BY_COMMON_SCALE",
                    reference="paper_simulation:fig12b_outer_share_pct",
                    difference_pct=_mean(k6["layer_currents"]["outer_share_diff_pct"]),
                    difference_detail={
                        "T1_outer_share_pct": k6["layer_currents"]["local_T1_outer_share_pct"],
                        "T2_outer_share_pct": k6["layer_currents"]["local_T2_outer_share_pct"],
                        "paper_outer_share_pct": paper_outer,
                        "T1_minus_paper_pp": k6["layer_currents"]["outer_share_diff_pp"][0],
                        "T2_minus_paper_pp": k6["layer_currents"]["outer_share_diff_pp"][1],
                        "T1_minus_paper_pct_relative": k6["layer_currents"]["outer_share_diff_pct"][0],
                        "T2_minus_paper_pct_relative": k6["layer_currents"]["outer_share_diff_pct"][1],
                    },
                    difference_note="Paper inner layers higher (outer/inner 0.926); local outer layers higher (1.120/1.122). Uniform RMS/peak scaling cancels out of the share, so amplitude convention cannot reconcile the order; integration plane/time, T1/T2 assignment and SR return copper are missing.",
                    evidence=six_ev,
                ),
                "paper_simulation": _src(
                    "paper_simulation",
                    available=True,
                    status="PAPER_SIMULATION_FACT",
                    value=paper_outer,
                    values={
                        "iS1_A": 25.0,
                        "iS2_A": 27.0,
                        "iS3_A": 27.0,
                        "iS4_A": 25.0,
                        "outer_share_pct": paper_outer,
                        "outer_inner_ratio": k6["layer_currents"]["paper_outer_inner_ratio"],
                        "amplitude_definition": k6["layer_currents"]["paper_amplitude_definition"],
                    },
                    unit="%",
                    comparability="REFERENCE",
                    reference="self",
                    difference_pct=0.0,
                    difference_note="Paper Fig.12(b) labels 25/27/27/25 A; outer share 48.077%. Amplitude and integration definitions not stated.",
                    evidence=six_ev,
                ),
                "paper_experiment": _absent("paper_experiment", "NOT_MEASURED", "NO_MEASURED_LAYER_CURRENT_SHARE", "Paper layer currents are simulated (Fig.12b); no measured layer-current table.", unit="%"),
            },
        )
    )
    groups.append(
        _group(
            "prakash2026_6kw_full_load_efficiency",
            "prakash2026_6kw_llc",
            "paper_benchmark",
            "converter_efficiency_pct",
            "%",
            "6 kW 800 V/50 V LLC prototype; measured peak 98.75% (~3 kW) and full-load 97.8% (6 kW, implies 132 W total loss); Fig.16 also has calculated dashed curve (not extracted numerically)",
            "paper_experiment",
            {
                "theory": _absent("theory", "MISSING_INPUTS", "NOT_COMPUTABLE_MISSING_DEVICE_CORE_THERMAL_MODELS", "Converter efficiency needs device/core/termination/thermal models; no L0/L1 calculation performed.", unit="%"),
                "femm": _absent("femm", "NOT_AVAILABLE", "NO_CONVERTER_LEVEL_MODEL", "FEMM 2-D AC foils cannot produce converter efficiency.", unit="%"),
                "maxwell": _absent("maxwell", "UNAVAILABLE_UNVERIFIED", "COPPER_ONLY_MODEL_CANNOT_YIELD_EFFICIENCY", "Local model is copper-only (46.75 W total copper loss, no core/device/termination/thermal model); cannot yield converter efficiency.", unit="%"),
                "paper_simulation": _absent("paper_simulation", "CALCULATED_CURVE_ONLY_NOT_EXTRACTED", "NO_NUMERIC_CALCULATED_EFFICIENCY_EXTRACTED", "Fig.16 includes a calculated dashed curve but no numeric values were extracted; Fig.17 loss breakdown (12.2 W winding, ~18 W termination) is recorded in the loss groups.", unit="%"),
                "paper_experiment": _src(
                    "paper_experiment",
                    available=True,
                    status="PAPER_MEASUREMENT_FACT",
                    value=97.8,
                    values={"peak_measured_pct": 98.75, "peak_load_approx_kW": 3.0, "full_load_measured_pct": 97.8, "full_load_power_kW": 6.0, "full_load_loss_derived_W": 132.0},
                    unit="%",
                    comparability="REFERENCE",
                    reference="self",
                    difference_pct=0.0,
                    difference_note="Reference measured prototype efficiency; peak load position ~3 kW is chart read-off.",
                    evidence=six_ev,
                ),
            },
        )
    )

    # ---- Ranjram COMPEL 2019 ---------------------------------------------
    ran = by_id["ranjram2019_planar_magnetic_terminations"]
    rk = ran["key_values"]
    groups.append(
        _group(
            "ranjram2019_via_array_and_pair_FR",
            "ranjram2019_planar_magnetic_terminations",
            "paper_benchmark",
            "via_array_FR_Rac_over_Rdc_at_1MHz",
            "1",
            "1 MHz, 2-D ANSYS Maxwell; 1x5 via arrays (a=s=10 mil, 1 A peak total); isolated array FR and paired arrays dt=0.8 mm edge/broadside (opposite 1 A peak each); thin-plating assumption (typical 1 mil)",
            "paper_simulation",
            {
                "theory": _absent("theory", "MISSING_INPUTS", "NOT_COMPUTABLE_MISSING_PLATING_THICKNESS_HEIGHT_TEMPERATURE", "Plating thickness, barrel height/board thickness, temperature/conductivity are not individually specified; no explicit closed-form FR in the curated record.", unit="1"),
                "femm": _absent("femm", "NOT_AVAILABLE", "MISSING_CAPABILITY_NO_2D_VIA_ARRAY_AC_MODEL", "FEMM AC probe is a single rectangular foil only; FEMM coupled barrel is 0 Hz DC and excluded from AC.", unit="1"),
                "maxwell": _src(
                    "maxwell",
                    available=True,
                    status="LOCAL_SOLVE_NON_COMPARABLE",
                    value=None,
                    values={
                        "R_dc_0Hz_fine_mohm": two_via["R_dc_0Hz_fine_mohm"],
                        "R_ac_400kHz_fine_mohm": two_via["R_ac_400kHz_fine_mohm"],
                        "FR_400kHz": {k: two_via["R_ac_400kHz_fine_mohm"][k] / two_via["R_dc_0Hz_fine_mohm"][k] for k in two_via["R_dc_0Hz_fine_mohm"]},
                    },
                    unit="1 / mOhm",
                    comparability="NON_COMPARABLE_DIFFERENT_OBJECT_FREQUENCY_AND_TOPOLOGY",
                    reference=None,
                    difference_pct=None,
                    difference_note="PM020 3-D two-via coupon (2 foils, 35 um Cu, 0.3 mm drill / 25 um plating, 1.6 mm barrel, sigma 58 MS/m, 20 C, 100/400 kHz) is not the 1 MHz 2-D 1x5 via array; no numeric FR comparison computed.",
                    evidence=[PM020_SUMMARY.as_posix()],
                ),
                "paper_simulation": _src(
                    "paper_simulation",
                    available=True,
                    status="CURATED_NOT_REPRODUCED",
                    value=1.38,
                    values={
                        "isolated_1x5_FR": rk["via_array_isolated_1x5"]["FR_Rac_over_Rdc"],
                        "isolated_effective_vias_Ne": rk["via_array_isolated_1x5"]["effective_vias_Ne"],
                        "paired_edge_FR": rk["via_pair_termination"]["edge_FR"],
                        "paired_broadside_FR": rk["via_pair_termination"]["broadside_FR"],
                        "paired_edge_over_broadside_pct": rk["via_pair_termination"]["edge_over_broadside_pct"],
                        "solver": "2D ANSYS Maxwell",
                    },
                    unit="1",
                    comparability="REFERENCE_PAPER_SIMULATION_2D",
                    reference="self",
                    difference_pct=0.0,
                    difference_note="Reference values (isolated 1x5 FR=1.38; paired edge FR=2.1 vs broadside FR=1.61); curated status CURATED_NOT_REPRODUCED.",
                    evidence=[(CURATED_DIR / "curated_benchmark_points_v014.jsonl").as_posix(), CATALOG.as_posix()],
                ),
                "paper_experiment": _absent("paper_experiment", "NOT_AVAILABLE", "NO_MEASUREMENT_IN_CURATED_SOURCE", "Curated points are 2-D simulation only; no measured FR captured.", unit="1"),
            },
        )
    )

    # ---- Prakash 2023 (unavailable source) --------------------------------
    groups.append(
        _group(
            "prakash2023_tpel_termination_optimization_unavailable",
            "prakash2023_tpel_termination_optimization",
            "paper_benchmark",
            "termination_design_optimization_metrics",
            None,
            "Prakash, Nabih & Li, IEEE TPEL 2023, DOI 10.1109/tpel.2022.3230639; catalog fulltext_available=false, attachments=[]",
            None,
            {
                "theory": _absent("theory", "UNAVAILABLE_SOURCE", "UNAVAILABLE_NO_LOCAL_FULLTEXT", "No local full text; no verified numerical facts extracted; nothing fabricated.", unit=None),
                "femm": _absent("femm", "NOT_ATTEMPTED", "UNAVAILABLE_NO_LOCAL_FULLTEXT", "No local full text or benchmark target available.", unit=None),
                "maxwell": _absent("maxwell", "NOT_ATTEMPTED", "UNAVAILABLE_NO_LOCAL_FULLTEXT", "No local full text or benchmark target available.", unit=None),
                "paper_simulation": _absent("paper_simulation", "UNAVAILABLE_SOURCE_NOT_LOCAL", "UNAVAILABLE_NO_LOCAL_FULLTEXT", "Catalog record zot-EI6XA3R4 lists fulltext_available=false and attachments=[]; no numeric facts extracted.", unit=None),
                "paper_experiment": _absent("paper_experiment", "UNAVAILABLE_SOURCE_NOT_LOCAL", "UNAVAILABLE_NO_LOCAL_FULLTEXT", "Catalog record zot-EI6XA3R4 lists fulltext_available=false and attachments=[]; no numeric facts extracted.", unit=None),
            },
            notes="Related Prakash 2021 VT thesis (AB67DL37) is a different source and is not substituted.",
        )
    )

    # ---- Innoscience DB055 (converter-level only) -------------------------
    inn = by_id["innoscience_db055_12kw"]
    ik = inn["key_values"]["converter_level"]
    groups.append(
        _group(
            "innoscience_db055_converter_efficiency",
            "innoscience_db055_12kw",
            "paper_benchmark",
            "converter_efficiency_pct_and_bom_scope",
            "%",
            "Innoscience DB055-INNDDD12KA1 12 kW HVDC demo manual Rev 0.5 (industry manual, no DOI); 800 V input, two 50 V/120 A outputs, 12 kW; T_6KW transformer x2; facts from curated v018 N6 note citing p.2/p.10/p.20",
            "paper_experiment",
            {
                "theory": _absent("theory", "MISSING_INPUTS", "NOT_COMPUTABLE_CONVERTER_LEVEL", "No transformer-level parameters or converter loss model available; no calculation possible.", unit="%"),
                "femm": _absent("femm", "NOT_AVAILABLE", "NO_CONVERTER_LEVEL_MODEL", "No FEMM model applicable to converter efficiency.", unit="%"),
                "maxwell": _absent("maxwell", "UNAVAILABLE_UNVERIFIED", "COPPER_ONLY_MODEL_CANNOT_YIELD_EFFICIENCY", "Current PM-DOS model is copper-only; cannot reproduce converter efficiency.", unit="%"),
                "paper_simulation": _absent("paper_simulation", "NOT_REPORTED", "NO_TRANSFORMER_SIMULATION_TABLE_IN_CURATED_SUMMARY", "Curated N6 note exposes only converter-level efficiency/BOM; no transformer simulation table.", unit="%"),
                "paper_experiment": _src(
                    "paper_experiment",
                    available=True,
                    status="INDUSTRY_MANUAL_DOCUMENTED_SUMMARY_NOT_CURATED_POINT",
                    value=ik["peak_efficiency_pct_at_50pct_load"],
                    values={
                        "peak_efficiency_pct_at_50pct_load": ik["peak_efficiency_pct_at_50pct_load"],
                        "full_load_efficiency_pct": ik["full_load_efficiency_pct"],
                        "input_voltage_V": ik["input_voltage_v"],
                        "outputs": ik["outputs"],
                        "rated_power_kW": ik["rated_power_kw"],
                        "bom_transformers": ik["bom_transformers"],
                        "manual_pages_cited": ik["manual_pages_cited"],
                    },
                    unit="%",
                    comparability="REFERENCE_CONVERTER_LEVEL_ONLY",
                    reference="self",
                    difference_pct=0.0,
                    difference_note="Manufacturer demo manual summary (not peer-reviewed, not a curated JSONL point); transformer-level reproduction is unavailable because no transformer loss/temperature/parasitic table exists.",
                    evidence=[CURATED_V018_MD.as_posix(), CATALOG.as_posix()],
                ),
            },
            notes="No planar transformer quantitative table in the curated summary; converter-level numbers are not a transformer benchmark.",
        )
    )

    # ---- Local PM020 Maxwell 2-via coupon --------------------------------
    ref2 = two_via["analytic_reference_mohm"]
    dc2 = two_via["R_dc_0Hz_fine_mohm"]
    # difference = source (theory straight-path reference) - reference (Maxwell DC fine) relative to Maxwell
    theory_diff_vs_dc = {k: _pct(ref2["straight_path_reference_H_NOM_mohm"], dc2[k]) for k in dc2}
    groups.append(
        _group(
            "pm020_maxwell_2via_coupon_R",
            "pm020_maxwell_2via_coupon",
            "local_benchmark",
            "R_dc_and_R_ac_by_layout_mohm",
            "mOhm",
            "Two 12x3x0.035 mm Cu foils + two parallel vias (barrel 1.6 mm, drill 0.3 mm, plating 25 um, finished 0.35 mm, sigma 58 MS/m, 20 C, mu_r=1, no core); layouts bare/landed x axial/transverse; 0 / 100 Hz / 100 kHz / 400 kHz; Maxwell 3-D L3 (PM020) + L0 straight-path reference (T03)",
            "maxwell",
            {
                "theory": _src(
                    "theory",
                    available=True,
                    status="L0_ANALYTICAL_REFERENCE_T03",
                    value=ref2["straight_path_reference_H_NOM_mohm"],
                    values=ref2,
                    unit="mOhm",
                    comparability="MATCHED_CONDITION_DC_STRAIGHT_PATH_REFERENCE",
                    reference="maxwell:DC_0Hz_fine_mean",
                    difference_pct=_mean(list(theory_diff_vs_dc.values())),
                    difference_detail={
                        "per_layout_diff_vs_H_NOM_straight_reference_pct": theory_diff_vs_dc,
                        "note": "Difference sign: (theory reference - Maxwell layout value)/Maxwell layout value * 100; analytic reference is a single straight-path value shared by all layouts.",
                    },
                    difference_note="L0 straight-path reference H_NOM=2.487169 mOhm (T03) vs fine DC Maxwell values; layout-dependent difference within about +/-1.9%.",
                    evidence=[T18_RESULT.as_posix(), T18_REPORT.as_posix()],
                ),
                "femm": _absent("femm", "NOT_AVAILABLE", "MISSING_CAPABILITY_2VIA_IS_3D_NOT_2D", "2-D FEMM AC foil coupons are not the 3-D two-via coupon; FEMM coupled barrel is 0 Hz DC and must not be mixed into AC/3D comparison.", unit="mOhm"),
                "maxwell": _src(
                    "maxwell",
                    available=True,
                    status="SOLVED_VERIFIED_LOCAL_COUPON",
                    value=None,
                    values={
                        "R_dc_0Hz_fine_mohm": two_via["R_dc_0Hz_fine_mohm"],
                        "R_ac_100kHz_fine_mohm": two_via["R_ac_100kHz_fine_mohm"],
                        "R_ac_400kHz_fine_mohm": two_via["R_ac_400kHz_fine_mohm"],
                        "FR_400kHz": {k: two_via["R_ac_400kHz_fine_mohm"][k] / two_via["R_dc_0Hz_fine_mohm"][k] for k in two_via["R_dc_0Hz_fine_mohm"]},
                        "v016_2via_coupon_R_ac_mohm": two_via["v016_2via_coupon_R_ac_mohm"],
                    },
                    unit="mOhm",
                    comparability="REFERENCE_LOCAL_SIMULATION_L3",
                    reference="self",
                    difference_pct=0.0,
                    difference_note="Local reference column (PM020 Maxwell 3-D). v016 2via simplified coupon (R_ac 2.415684 mOhm @100 kHz, 2.561307 mOhm @400 kHz fine; VERIFIED_LIVE_BENCHMARK) is a different simplified coupon, listed for context only.",
                    evidence=[PM020_SUMMARY.as_posix(), T18_RESULT.as_posix(), MAXWELL_VIA_VALIDATION.as_posix()],
                ),
                "paper_simulation": _absent("paper_simulation", "NOT_AVAILABLE", "NOT_A_LITERATURE_BENCHMARK", "Local simulation coupon; no paper simulation counterpart.", unit="mOhm"),
                "paper_experiment": _absent("paper_experiment", "NOT_AVAILABLE", "NO_L4_EXPERIMENT_LOCAL", "No experiment (L4=0); coupon is simulation only.", unit="mOhm"),
            },
        )
    )

    # ---- Local PM020 SPPS 4-layer Maxwell ---------------------------------
    sps_c = sps["coarse"]
    sps_f = sps["fine"]
    sps_diff = {
        "lsc_pct": _pct(sps_c["lsc_nH"], sps_f["lsc_nH"]),
        "two_M_pct": _pct(sps_c["two_M_uH"], sps_f["two_M_uH"]),
        "matrix_power_pct": _pct(sps_c["matrix_power_mW"], sps_f["matrix_power_mW"]),
        "open_voltage_ratio_pct": _pct(sps_c["open_voltage_ratio"], sps_f["open_voltage_ratio"]),
    }
    groups.append(
        _group(
            "pm020_spps_4layer_winding",
            "pm020_spps_4layer",
            "local_benchmark",
            "Lsc_2M_and_copper_loss_100kHz",
            "nH / uH / mW",
            "4-layer SPPS (S-P-P-S) 16x14 mm outer, 8x6 mm bore, 70 um foil, 180 um dielectric er=4.2, linear lossless core mu_r=1300, gap 0.2 mm, 100 kHz, 2-port Maxwell 3-D; coarse vs fine mesh",
            "maxwell",
            {
                "theory": _absent("theory", "NOT_AVAILABLE", "NO_INDEPENDENT_L0_MODEL_FOR_3D_SPPS", "No independent closed-form L0 prediction for this 3-D banked 4-layer winding; model-internal lsc_ideal_h is mesh-dependent (not an independent analytical prediction) and is excluded.", unit="nH"),
                "femm": _absent("femm", "NOT_AVAILABLE", "NO_MATCHED_2D_MODEL", "No matched FEMM 2-D model; FEMM multilayer foil coupon is a different object and is not mixed with this 3-D SPPS winding.", unit="nH"),
                "maxwell": _src(
                    "maxwell",
                    available=True,
                    status="SOLVED_VERIFIED_LOCAL_COUPON",
                    value=sps_f["lsc_nH"],
                    values={
                        "coarse": sps_c,
                        "fine": sps_f,
                        "coarse_minus_fine_pct": sps_diff,
                    },
                    unit="nH / uH / mW",
                    comparability="REFERENCE_LOCAL_SIMULATION_L3",
                    reference="self",
                    difference_pct=0.0,
                    difference_note="Local reference column: fine mesh Lsc=19.6577 nH, 2M=0.95606 uH, copper loss 18.4302 mW; coarse-fine mesh changes <=0.64%.",
                    evidence=[PM020_WINDING.as_posix()],
                ),
                "paper_simulation": _absent("paper_simulation", "NOT_AVAILABLE", "NOT_A_LITERATURE_BENCHMARK", "Local simulation coupon; no paper simulation counterpart.", unit="nH"),
                "paper_experiment": _absent("paper_experiment", "NOT_AVAILABLE", "NO_L4_EXPERIMENT_LOCAL", "No experiment (L4=0); coupon is simulation only.", unit="nH"),
            },
        )
    )

    # ---- Local FEMM 2-D AC multilayer vs L1 Dowell ------------------------
    ml_order = ("block_100k", "interleaved_100k", "block_400k", "interleaved_400k")
    dowell_vals = {k: ml_cases[k]["dowell"] for k in ml_order}
    femm_vals = {k: ml_cases[k]["femm"] for k in ml_order}
    dowell_vs_femm = {k: _pct(ml_cases[k]["dowell"], ml_cases[k]["femm"]) for k in ml_order}
    groups.append(
        _group(
            "pm020_femm_multilayer_4layer_foil",
            "pm020_femm_multilayer_4layer_foil",
            "local_benchmark",
            "F_R_total_AC_resistance_factor",
            "1",
            "4-layer 10x0.5 mm foil stack, 0.2 mm layer gap, 1 m depth, 20 C Cu; block vs interleaved; 100 kHz and 400 kHz; 2-D FEMM AC (L2) vs layer-resolved 1-D Dowell L1",
            "femm",
            {
                "theory": _src(
                    "theory",
                    available=True,
                    status="L1_DOWELL_LAYER_RESOLVED",
                    value=None,
                    values=dowell_vals,
                    unit="1",
                    comparability="MATCHED_CONDITION_1D_DOWELL",
                    reference="femm",
                    difference_pct=_mean(list(dowell_vs_femm.values())),
                    difference_detail={"dowell_vs_femm_pct": dowell_vs_femm, "note": "Sign: (Dowell - FEMM)/FEMM * 100; positive means Dowell over-predicts F_R vs FEMM 2-D AC."},
                    difference_note="L1 Dowell layer-resolved model over-predicts F_R by +19% to +43% vs FEMM 2-D AC (FEMM lower by 16-30%); all 6 stored FEMM cases negative vs Dowell.",
                    evidence=[FEMM_MULTILAYER.as_posix()],
                ),
                "femm": _src(
                    "femm",
                    available=True,
                    status="VERIFIED_LIVE_AC_2D_MULTILAYER_FOIL",
                    value=None,
                    values=femm_vals,
                    unit="1",
                    comparability="REFERENCE_LOCAL_SIMULATION_L2_AC",
                    reference="self",
                    difference_pct=0.0,
                    difference_note="Local reference column: 2-D planar AC FEMM multilayer foil stack (isolated coupon, no vias/core/3-D ends; terminal vs block loss closure checked in source).",
                    evidence=[FEMM_MULTILAYER.as_posix()],
                ),
                "maxwell": _absent("maxwell", "NOT_AVAILABLE", "NO_MATCHED_MAXWELL_4LAYER_MODEL", "Existing Maxwell 3-D coupons are single block / two foils / 2-via coupons; no matched 4-layer stack model exists, so they are not mixed into this group.", unit="1"),
                "paper_simulation": _absent("paper_simulation", "NOT_AVAILABLE", "NOT_A_LITERATURE_BENCHMARK", "Local simulation benchmark; no paper simulation counterpart.", unit="1"),
                "paper_experiment": _absent("paper_experiment", "NOT_AVAILABLE", "NOT_A_LITERATURE_BENCHMARK", "Local simulation benchmark; no paper experiment counterpart.", unit="1"),
            },
        )
    )

    # ---- Local FEMM 2-D AC vs Maxwell 3-D single block vs 1-D slab --------
    for row in foil_rows:
        hz = _integer(row.get("hz"))
        if hz is None:
            continue
        maxwell_val = _num(row.get("maxwell"))
        femm_val = _num(row.get("femm"))
        sym_val = _num(row.get("dowell_symmetric"))
        one_sided = _num(row.get("one_sided_reference"))
        femm_diff = _num(row.get("femm_minus_mw_pct"))
        sym_diff = _num(row.get("sym_minus_mw_pct"))
        if femm_diff is None and maxwell_val and femm_val is not None:
            femm_diff = _pct(femm_val, maxwell_val)
        if sym_diff is None and maxwell_val and sym_val is not None:
            sym_diff = _pct(sym_val, maxwell_val)
        label_hz = f"{hz} Hz" if hz < 1000 else f"{hz / 1000:g} kHz"
        groups.append(
            _group(
                f"foil_5x0.5mm_ac_{hz}hz",
                "pm020_foil_5x0.5mm_crosscheck",
                "local_benchmark",
                f"R_ac_over_R_dc_at_{hz}hz",
                "1",
                f"5x0.5 mm copper foil section, 20 C (sigma ~58 MS/m), 1 A peak, {label_hz}; 1-D symmetric slab reference vs FEMM 2-D AC single foil vs stored Maxwell 3-D single block",
                "maxwell",
                {
                    "theory": _src(
                        "theory",
                        available=sym_val is not None,
                        status="L1_SYMMETRIC_SLAB_1D",
                        value=sym_val,
                        values={"dowell_symmetric_Rac_over_Rdc": sym_val, "one_sided_reference": one_sided},
                        unit="1",
                        comparability="MATCHED_SECTION_1D_REFERENCE_LIMITED",
                        reference="maxwell",
                        difference_pct=sym_diff,
                        difference_note="1-D slab does not include finite-width edge crowding or 3-D end effects; large negative difference at 100/400 kHz is expected and is NOT a solver error (FEMM vs Maxwell agree within ~4.1%).",
                        evidence=[PM020_SUMMARY.as_posix()],
                    ),
                    "femm": _src(
                        "femm",
                        available=femm_val is not None,
                        status="VERIFIED_LIVE_AC_2D_PM020",
                        value=femm_val,
                        values={"femm_source": row.get("femm_source")},
                        unit="1",
                        comparability="MATCHED_SECTION_AC_2D",
                        reference="maxwell",
                        difference_pct=femm_diff,
                        difference_note=f"FEMM source tag: {row.get('femm_source')}; 2-D AC planar foil coupon.",
                        evidence=[PM020_SUMMARY.as_posix(), AC_COMPARISON.as_posix()],
                    ),
                    "maxwell": _src(
                        "maxwell",
                        available=maxwell_val is not None,
                        status="UNVERIFIED_LIVE_STORED_L3_SINGLE_BLOCK",
                        value=maxwell_val,
                        values={"maxwell_source": row.get("maxwell_source")},
                        unit="1",
                        comparability="REFERENCE_LOCAL_SIMULATION_L3",
                        reference="self",
                        difference_pct=0.0,
                        difference_note="Reference column is the stored Maxwell 3-D single block (UNVERIFIED_LIVE against 1-D slab because finite-width 3-D edge effect >20% postcheck); agreement with FEMM 2-D AC is a cross-model observation, not full validation.",
                        evidence=[PM020_SUMMARY.as_posix(), AC_COMPARISON.as_posix()],
                    ),
                    "paper_simulation": _absent("paper_simulation", "NOT_AVAILABLE", "NOT_A_LITERATURE_BENCHMARK", "Local cross-model coupon; no paper simulation counterpart.", unit="1"),
                    "paper_experiment": _absent("paper_experiment", "NOT_AVAILABLE", "NO_L4_EXPERIMENT_LOCAL", "No experiment (L4=0).", unit="1"),
                },
            )
        )

    # ---- flatten rows -----------------------------------------------------
    rows: list[dict] = []
    for g in groups:
        for st in SOURCE_TYPES:
            e = g["sources"][st]
            rows.append(
                {
                    "row_id": f"{g['group_id']}::{st}",
                    "group_id": g["group_id"],
                    "benchmark_id": g["benchmark_id"],
                    "methodology": g["methodology"],
                    "metric": g["metric"],
                    "source_type": st,
                    "tier": e["tier"],
                    "available": e["available"],
                    "status": e["status"],
                    "value": e["value"],
                    "values": e["values"],
                    "unit": e["unit"],
                    "comparability": e["comparability"],
                    "reference": e["reference"],
                    "difference_pct": e["difference_pct"],
                    "difference_detail": e["difference_detail"],
                    "difference_note": e["difference_note"],
                    "conditions": g["conditions"],
                    "evidence": e["evidence"],
                    "notes": e["notes"],
                }
            )

    local_sources = {
        "pm020_maxwell_2via_coupon": {"source": two_via_source},
        "pm020_spps_4layer": {"source": sps_source},
        "pm020_femm_multilayer": {"source": ml_source, "validation_file": FEMM_MULTILAYER.as_posix()},
        "pm020_foil_crosscheck": {"source": foil_source, "validation_file": AC_COMPARISON.as_posix()},
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "studio_comparison_matrix",
        "generated_utc": _utcnow(),
        "hardware": HARDWARE_STATUS,
        "research_only": True,
        "new_solver_run": False,
        "source_types": list(SOURCE_TYPES),
        "source_tier": dict(SOURCE_TIER),
        "difference_convention": DIFF_CONVENTION,
        "comparability_legend": {
            "REFERENCE": "reference entry of the group",
            "MATCHED_CONDITION_1D_DOWELL": "matched geometry/frequency 1-D analytical comparison",
            "MATCHED_SECTION_AC_2D": "matched cross-section 2-D AC comparison",
            "SEMI_COMPARABLE_PROXY_4M_OPEN": "4M open-circuit proxy with undefined paper fixture",
            "PROXY_ONLY_SOURCE_CONFLICT_OPEN": "Lsc proxy vs two conflicting paper Lr values",
            "NON_COMPARABLE_*": "explicitly non-comparable object/scope/frequency; difference_pct must be null",
            "MISSING_* / NOT_AVAILABLE / UNAVAILABLE_*": "missing data or capability; no fabricated values",
        },
        "l2_dc_not_mixed": "FEMM coupled barrel (0 Hz DC) and other DC datasets are excluded from every AC/3-D group; L2 AC entries come only from FEMM 2-D AC foil probes.",
        "local_sources": local_sources,
        "group_count": len(groups),
        "row_count": len(rows),
        "groups": groups,
        "rows": rows,
        "inputs": {
            "pm020_summary": meta_summary,
            "pm020_winding": meta_winding,
            "femm_multilayer": meta_femm_ml,
            "t18_result": meta_t18,
            "maxwell_via_validation_v016": meta_mv16,
            "maxwell_lowfreq_v017": meta_mv17,
            "maxwell_dc_v018": meta_mdc18,
        },
        "warnings": pack.get("warnings", []),
    }


# ---------------------------------------------------------------------------
# Public API 3: sensitivity_6kw
# ---------------------------------------------------------------------------
SENSITIVITY_STATUS = "UNVERIFIED_ANALYTICAL_SENSITIVITY_ONLY"

SENS_PARAM_ORDER = (
    "gap_mm",
    "mu_r",
    "copper_sigma_ms_m",
    "copper_thickness_um",
    "frequency_khz",
    "amplitude_factor",
    "sr_termination_loss_w",
)

SENS_UNITS = {
    "gap_mm": "mm",
    "mu_r": "1",
    "copper_sigma_ms_m": "MS/m",
    "copper_thickness_um": "um",
    "frequency_khz": "kHz",
    "amplitude_factor": "1",
    "sr_termination_loss_w": "W",
}

# (base, min, max, steps)
SENS_DEFAULTS: dict[str, dict[str, Any]] = {
    "gap_mm": {
        "base": 0.32,
        "min": 0.28,
        "max": 0.36,
        "steps": 5,
        "formula": "Lm(g) = Lm_base * (gap_base / g); Ln_proxy = Lm_4M / Lsc_base with Lsc held constant (proxy only)",
        "assumptions": [
            "gap reluctance dominates / core reluctance treated as constant scaling: Lm proportional to 1/gap (elasticity -1)",
            "2-D fringing, gap shape and saturation ignored",
            "anchored to the stored local 615 kHz 4M open-circuit Lm (T1/T2 mean), which itself assumes gap=0.32 mm and mu_r=1300",
        ],
    },
    "mu_r": {
        "base": 1300.0,
        "min": 1100.0,
        "max": 1500.0,
        "steps": 5,
        "formula": "Lm(mu_r) = Lm_base * (mu_r / base_mu_r); Ln_proxy = Lm_4M / Lsc_base",
        "assumptions": [
            "linear Lm proportional to mu_r (elasticity +1); upper-bound proxy because a gap-dominated core has weaker dependence on mu_r",
            "DMR59 complex permeability, saturation and core loss not modeled; mu_r=1300 is a local assumption, not paper data",
        ],
    },
    "copper_sigma_ms_m": {
        "base": 44.127,
        "min": 41.64,
        "max": 46.93,
        "steps": 5,
        "formula": "P_cu(sigma) = P_cu_base * (sigma_base / sigma)",
        "assumptions": [
            "fixed geometry/current, copper loss scales as 1/sigma (elasticity -1) for both ohmic and eddy loss in the thin-conductor approximation",
            "range 41.64-46.93 MS/m is an explicit assumption envelope derived from 58 MS/m at 20 C with linear TCR alpha=0.00393/K (120 C -> 41.64, 80 C -> 46.93); base 44.127 MS/m is the stored local Cu_100C value",
            "paper 100 C winding temperature statement is used as context only; conductivity is not reported in the paper",
        ],
    },
    "copper_thickness_um": {
        "base": 70.0,
        "min": 35.0,
        "max": 140.0,
        "steps": 5,
        "formula": "P_cu(t) = P_cu_base * [ (F_R(t, f0)/t) / (F_R(t0, f0)/t0) ], F_R = Re[z coth z] (one-sided 1-D slab, f0=615 kHz, rho=1/sigma_base)",
        "assumptions": [
            "1-D one-sided-field slab factor (planarmag.analytical.eddy.slab_ac_resistance_factor) applied to total local copper loss at 615 kHz",
            "uniform thickness scaling of an equivalent foil; ignores multilayer proximity/field distribution, vias/termination copper and harmonics; treat as monotone scaling estimate only",
            "base 70 um matches stored local model; range 35-140 um is an explicit assumption envelope (not paper data)",
        ],
    },
    "frequency_khz": {
        "base": 615.0,
        "min": 500.0,
        "max": 700.0,
        "steps": 5,
        "formula": "P_cu(f) = P_cu_base * sqrt(f / f0)  (high-frequency skin-effect asymptotic proxy; elasticity +0.5)",
        "assumptions": [
            "asymptotic sqrt(f) AC resistance proxy applied to total copper loss; ignores proximity-effect scaling, harmonics, core loss and SR timing",
            "local Z matrix exists only at 615 kHz; no re-solve at other frequencies is performed",
            "range 500-700 kHz brackets nominal 615 kHz as an explicit assumption envelope",
        ],
    },
    "amplitude_factor": {
        "base": 1.0,
        "min": 0.5,
        "max": 2.0,
        "steps": 5,
        "formula": "outer_share = (I_S1 + I_S4) / (I_S1 + I_S2 + I_S3 + I_S4); all layer currents multiplied by k -> share unchanged (elasticity 0); currents scale linearly",
        "assumptions": [
            "uniform amplitude convention factor k applied to all four secondary layers (e.g. RMS vs peak conversion) cancels in ratios",
            "proves that paper outer share 48.077% vs local 52.825%/52.872% cannot be reconciled by RMS/peak convention; does not resolve the missing integration-plane/time definition",
        ],
    },
    "sr_termination_loss_w": {
        "base": 0.0,
        "min": 0.0,
        "max": 18.0,
        "steps": 4,
        "formula": "P_secondary_side(w) = P_local_secondary_total + w; base w=0 because local model has no full SR termination network",
        "assumptions": [
            "purely additive scope scenario: paper ~18 W total simulated SR termination loss at 100 C used as upper reference only",
            "not a model prediction; local model cannot reproduce the ~18 W because via/SR pad/return copper geometry is missing",
            "paper 12.2 W winding + ~18 W termination = 30.2 W whole-converter secondary side for scope awareness only; still not directly comparable to local 32.36 W with links",
        ],
    },
}


def _check_number(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    f = float(value)
    if not math.isfinite(f):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return f


def _normalize_param_ranges(params: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    if params is None:
        params = {}
    if not isinstance(params, Mapping):
        raise ValueError("params must be a dict/mapping or None")
    unknown = [k for k in params if k not in SENS_DEFAULTS]
    if unknown:
        raise ValueError(f"unknown sensitivity parameter(s): {unknown}; allowed: {list(SENS_PARAM_ORDER)}")
    out: dict[str, dict[str, Any]] = {}
    for name in SENS_PARAM_ORDER:
        d = SENS_DEFAULTS[name]
        base = float(d["base"])
        lo = float(d["min"])
        hi = float(d["max"])
        steps = int(d["steps"])
        raw = params.get(name) if name in params else None
        if raw is not None:
            if isinstance(raw, Mapping):
                allowed = {"min", "max", "steps", "base"}
                extra = set(raw) - allowed
                if extra:
                    raise ValueError(f"{name}: unknown range key(s) {sorted(extra)}; allowed: {sorted(allowed)}")
                if "min" in raw:
                    lo = _check_number(f"{name}.min", raw["min"])
                if "max" in raw:
                    hi = _check_number(f"{name}.max", raw["max"])
                if "steps" in raw:
                    if isinstance(raw["steps"], bool) or not isinstance(raw["steps"], int):
                        if isinstance(raw["steps"], float) and raw["steps"].is_integer():
                            steps = int(raw["steps"])
                        else:
                            raise ValueError(f"{name}.steps must be an integer, got {raw['steps']!r}")
                    else:
                        steps = int(raw["steps"])
                if "base" in raw:
                    b_in = _check_number(f"{name}.base", raw["base"])
                    if not math.isclose(b_in, base, rel_tol=1e-9, abs_tol=1e-12):
                        raise ValueError(
                            f"{name}.base is fixed at {base} by the stored PM020 baseline; only min/max/steps may be overridden"
                        )
            elif isinstance(raw, (list, tuple)):
                if len(raw) != 2:
                    raise ValueError(f"{name}: range list must be [min, max], got length {len(raw)}")
                lo = _check_number(f"{name}[0]", raw[0])
                hi = _check_number(f"{name}[1]", raw[1])
            else:
                raise ValueError(
                    f"{name}: expected [min, max] or {{'min':..., 'max':..., 'steps':...}}, got {type(raw).__name__}"
                )
        if not (math.isfinite(base) and math.isfinite(lo) and math.isfinite(hi)):
            raise ValueError(f"{name}: range values must be finite")
        if lo >= hi:
            raise ValueError(f"{name}: min ({lo}) must be strictly less than max ({hi})")
        if not isinstance(steps, int) or isinstance(steps, bool) or steps < 2 or steps > 51:
            raise ValueError(f"{name}: steps must be an integer in [2, 51], got {steps!r}")
        if name == "mu_r":
            if lo <= 1.0:
                raise ValueError(f"{name}: relative permeability must be > 1.0, got min {lo}")
        elif name == "sr_termination_loss_w":
            if lo < 0.0:
                raise ValueError(f"{name}: must be >= 0, got min {lo}")
        else:
            if lo <= 0.0:
                raise ValueError(f"{name}: must be > 0, got min {lo}")
        if base < lo - 1e-12 * max(1.0, abs(base)) or base > hi + 1e-12 * max(1.0, abs(base)):
            raise ValueError(f"{name}: range [{lo}, {hi}] must include the stored baseline {base}")
        out[name] = {"base": base, "min": lo, "max": hi, "steps": steps}
    return out


def _linspace(lo: float, hi: float, steps: int) -> list[float]:
    if steps == 1:
        return [lo]
    return [lo + (hi - lo) * i / (steps - 1) for i in range(steps)]


def _load_6kw_baseline_for_sensitivity(root: Path) -> dict[str, Any]:
    """Read the stored 6 kW matrix values (read-only) with embedded fallback."""
    recalc, meta = _load_json_rel(MATRIX6K_RECALC, root)
    t19, meta_t19 = _load_json_rel(T19_RESULT, root)
    sr, meta_sr = _load_json_rel(MATRIX6K_SR, root)
    cuts_rows, meta_cuts = _load_csv_rel(MATRIX6K_CUTS, root)

    if recalc is not None:
        lm = [float(v) for v in recalc.get("lm_4M_uH", _SIXKW_FALLBACK["lm_4M_uH"])]
        lsc = [float(v) for v in recalc.get("Lsc_nH", _SIXKW_FALLBACK["Lsc_nH"])]
        pcu = float(recalc.get("Pcu_W", _SIXKW_FALLBACK["Pcu_W"]))
        vol = [float(v) for v in recalc.get("volume_w", _SIXKW_FALLBACK["volume_w"])]
        source = "file:matrix6k/recalculation.json"
    else:
        lm = list(_SIXKW_FALLBACK["lm_4M_uH"])
        lsc = list(_SIXKW_FALLBACK["Lsc_nH"])
        pcu = float(_SIXKW_FALLBACK["Pcu_W"])
        vol = list(_SIXKW_FALLBACK["volume_w"])
        source = "embedded_snapshot_fallback"
    peaks = _compute_layer_peaks_from_cuts(cuts_rows) if cuts_rows else None
    peaks_source = "file:matrix6k/candidate/cuts.csv"
    if peaks is None:
        peaks = {
            "T1": dict(_SIXKW_FALLBACK["secondary_layer_peaks_A"]["T1"]),
            "T2": dict(_SIXKW_FALLBACK["secondary_layer_peaks_A"]["T2"]),
        }
        peaks_source = "embedded_snapshot_fallback"
    paper_outer = ((t19 or {}).get("recalculated_offline") or {}).get("paper_layer_outer_fraction_pct")
    if paper_outer is None:
        paper_outer = (25.0 + 25.0) / 104.0 * 100.0
    return {
        "lm_4M_open_uH": lm,
        "Lsc_nH": lsc,
        "total_copper_loss_W": pcu,
        "volume_w": vol,
        "secondary_total_W": vol[1] + vol[3],
        "layer_peaks_A": peaks,
        "paper_outer_share_pct": float(paper_outer),
        "paper_secondary_loss_W": 12.2,
        "paper_sr_termination_loss_W": 18.0,
        "source": source,
        "peaks_source": peaks_source,
        "inputs_meta": {
            "recalculation_json": meta,
            "t19_result_json": meta_t19,
            "SR_615k_json": meta_sr,
            "candidate_cuts_csv": meta_cuts,
        },
    }


def _thickness_proxy_ratio(t_um: float, t0_um: float, f_hz: float, sigma_s_per_m: float) -> tuple[float, float, float]:
    """Return (F_R(t), F_R(t0), ratio P_cu(t)/P_cu(t0)) for the 1-D slab proxy."""
    rho = 1.0 / sigma_s_per_m
    fr_t = slab_ac_resistance_factor(t_um * 1e-6, f_hz, rho)
    fr_0 = slab_ac_resistance_factor(t0_um * 1e-6, f_hz, rho)
    ratio = (fr_t / t_um) / (fr_0 / t0_um)
    return fr_t, fr_0, ratio


def _elasticity(fn, x0: float, h_rel: float = 1e-4) -> float:
    h = x0 * h_rel
    f_plus = fn(x0 + h)
    f_minus = fn(x0 - h)
    return (math.log(f_plus) - math.log(f_minus)) / (math.log(x0 + h) - math.log(x0 - h))


def sensitivity_6kw(params: dict | None = None, root: Path | str | None = None) -> dict:
    """Explicit-assumption sensitivity analysis for the 6 kW benchmark.

    Parameters
    ----------
    params : dict | None
        Optional per-parameter range overrides.  Keys are a subset of
        ``gap_mm, mu_r, copper_sigma_ms_m, copper_thickness_um, frequency_khz,
        amplitude_factor, sr_termination_loss_w``.  Each value is either
        ``[min, max]`` or ``{"min": ..., "max": ..., "steps": ...}`` (``base``
        may be given only if equal to the fixed stored baseline).  Invalid
        ranges (min >= max, non-positive physical values, mu_r <= 1, negative
        loss, base outside range, unknown keys, NaN/inf, non-integer steps)
        raise ``ValueError``.
    root : Path | str | None
        Optional project root override for read-only loading/testing.

    Returns
    -------
    dict
        JSON-serialisable result with ``status =
        "UNVERIFIED_ANALYTICAL_SENSITIVITY_ONLY"``, explicit formulas and
        assumptions, parameter ranges, per-sample result rows, sensitivity
        ranking, invariants and limitations.  No solver is called and no new
        3-D prediction is claimed; the local stored matrix is used only as a
        baseline anchor and scaled analytically.
    """
    base_root = _root_dir(root)
    ranges = _normalize_param_ranges(params)
    base = _load_6kw_baseline_for_sensitivity(base_root)

    lm = base["lm_4M_open_uH"]
    lsc = base["Lsc_nH"]
    lm_mean_base = _mean(lm)
    lsc_mean_base = _mean(lsc)
    ln_t1_base = lm[0] * 1000.0 / lsc[0]
    ln_t2_base = lm[1] * 1000.0 / lsc[1]
    ln_mean_base = _mean([ln_t1_base, ln_t2_base])
    pcu_base = base["total_copper_loss_W"]
    sigma_base = ranges["copper_sigma_ms_m"]["base"]
    thickness_base = ranges["copper_thickness_um"]["base"]
    freq_base = ranges["frequency_khz"]["base"]
    f0_hz = freq_base * 1000.0
    peaks = base["layer_peaks_A"]
    paper_outer = base["paper_outer_share_pct"]
    t1_base_share = peaks["T1"]["outer_fraction_pct"]
    t2_base_share = peaks["T2"]["outer_fraction_pct"]
    sec_base = base["secondary_total_W"]

    results: list[dict] = []
    parameter_ranges_out: dict[str, dict] = {}

    def add_row(
        name: str,
        value: float,
        metric: str,
        baseline_value: float,
        result_value: float,
        formula: str,
        extra_metrics: dict | None = None,
    ) -> dict:
        row = {
            "parameter": name,
            "value": value,
            "unit": SENS_UNITS[name],
            "is_baseline": math.isclose(value, ranges[name]["base"], rel_tol=1e-12, abs_tol=1e-12),
            "metric": metric,
            "baseline_value": baseline_value,
            "result_value": result_value,
            "change_pct_vs_baseline": _pct(result_value, baseline_value) if baseline_value not in (0, None) else None,
            "extra_metrics": extra_metrics or {},
            "formula": formula,
            "status": SENSITIVITY_STATUS,
        }
        results.append(row)
        return row

    # 1) gap
    spec = ranges["gap_mm"]
    for g in _linspace(spec["min"], spec["max"], spec["steps"]):
        factor = spec["base"] / g
        lm1 = lm[0] * factor
        lm2 = lm[1] * factor
        lmean = lm_mean_base * factor
        ln_mean = ln_mean_base * factor
        add_row(
            "gap_mm",
            g,
            "Lm_4M_open_mean_uH",
            lm_mean_base,
            lmean,
            SENS_DEFAULTS["gap_mm"]["formula"],
            {
                "Lm_4M_open_T1_uH": lm1,
                "Lm_4M_open_T2_uH": lm2,
                "Ln_proxy_mean": ln_mean,
                "Ln_proxy_T1": ln_t1_base * factor,
                "Ln_proxy_T2": ln_t2_base * factor,
                "scale_factor": factor,
            },
        )

    # 2) mu_r
    spec = ranges["mu_r"]
    for mu in _linspace(spec["min"], spec["max"], spec["steps"]):
        factor = mu / spec["base"]
        lm1 = lm[0] * factor
        lm2 = lm[1] * factor
        add_row(
            "mu_r",
            mu,
            "Lm_4M_open_mean_uH",
            lm_mean_base,
            lm_mean_base * factor,
            SENS_DEFAULTS["mu_r"]["formula"],
            {
                "Lm_4M_open_T1_uH": lm1,
                "Lm_4M_open_T2_uH": lm2,
                "Ln_proxy_mean": ln_mean_base * factor,
                "Ln_proxy_T1": ln_t1_base * factor,
                "Ln_proxy_T2": ln_t2_base * factor,
                "scale_factor": factor,
            },
        )

    # 3) copper sigma
    spec = ranges["copper_sigma_ms_m"]
    for sigma in _linspace(spec["min"], spec["max"], spec["steps"]):
        factor = spec["base"] / sigma
        add_row(
            "copper_sigma_ms_m",
            sigma,
            "total_copper_loss_W",
            pcu_base,
            pcu_base * factor,
            SENS_DEFAULTS["copper_sigma_ms_m"]["formula"],
            {"loss_scale_factor": factor, "delta_vs_baseline_W": pcu_base * factor - pcu_base},
        )

    # 4) copper thickness (1-D slab proxy; uses base sigma for rho)
    spec = ranges["copper_thickness_um"]
    for t_um in _linspace(spec["min"], spec["max"], spec["steps"]):
        fr_t, fr_0, ratio = _thickness_proxy_ratio(t_um, thickness_base, f0_hz, sigma_base * 1e6)
        add_row(
            "copper_thickness_um",
            t_um,
            "total_copper_loss_W",
            pcu_base,
            pcu_base * ratio,
            SENS_DEFAULTS["copper_thickness_um"]["formula"],
            {
                "slab_F_R_at_base_frequency": fr_t,
                "slab_F_R_at_base_thickness": fr_0,
                "loss_scale_factor_F_R_over_t": ratio,
                "delta_vs_baseline_W": pcu_base * ratio - pcu_base,
            },
        )

    # 5) frequency (sqrt proxy)
    spec = ranges["frequency_khz"]
    for f_khz in _linspace(spec["min"], spec["max"], spec["steps"]):
        factor = math.sqrt(f_khz / spec["base"])
        add_row(
            "frequency_khz",
            f_khz,
            "total_copper_loss_W",
            pcu_base,
            pcu_base * factor,
            SENS_DEFAULTS["frequency_khz"]["formula"],
            {"sqrt_frequency_scale_factor": factor, "delta_vs_baseline_W": pcu_base * factor - pcu_base},
        )

    # 6) amplitude factor (outer share invariant)
    spec = ranges["amplitude_factor"]
    for k in _linspace(spec["min"], spec["max"], spec["steps"]):
        scaled_t1 = {layer: peaks["T1"][layer] * k for layer in ("S1", "S2", "S3", "S4")}
        scaled_t2 = {layer: peaks["T2"][layer] * k for layer in ("S1", "S2", "S3", "S4")}
        # recompute shares from scaled currents to demonstrate exact invariance
        share_t1 = (scaled_t1["S1"] + scaled_t1["S4"]) / sum(scaled_t1.values()) * 100.0
        share_t2 = (scaled_t2["S1"] + scaled_t2["S4"]) / sum(scaled_t2.values()) * 100.0
        add_row(
            "amplitude_factor",
            k,
            "secondary_outer_share_T1_pct",
            t1_base_share,
            share_t1,
            SENS_DEFAULTS["amplitude_factor"]["formula"],
            {
                "secondary_outer_share_T2_pct": share_t2,
                "paper_outer_share_pct": paper_outer,
                "T1_peaks_scaled_A": scaled_t1,
                "T2_peaks_scaled_A": scaled_t2,
                "invariant": math.isclose(share_t1, t1_base_share, rel_tol=1e-12, abs_tol=1e-12)
                and math.isclose(share_t2, t2_base_share, rel_tol=1e-12, abs_tol=1e-12),
            },
        )

    # 7) SR termination loss additive scope scenario
    spec = ranges["sr_termination_loss_w"]
    for w in _linspace(spec["min"], spec["max"], spec["steps"]):
        add_row(
            "sr_termination_loss_w",
            w,
            "secondary_copper_plus_termination_W",
            sec_base,
            sec_base + w,
            SENS_DEFAULTS["sr_termination_loss_w"]["formula"],
            {
                "secondary_copper_W": sec_base,
                "sr_termination_loss_W": w,
                "paper_secondary_plus_termination_W": base["paper_secondary_loss_W"] + base["paper_sr_termination_loss_W"],
                "delta_vs_baseline_W": w,
            },
        )

    # ---- parameter_ranges metadata + ranking ------------------------------
    for name in SENS_PARAM_ORDER:
        spec = ranges[name]
        rows = [r for r in results if r["parameter"] == name]
        vals = [r["result_value"] for r in rows]
        vmin, vmax = min(vals), max(vals)
        swing_pct = (vmax - vmin) / vmin * 100.0 if vmin > 0 else None
        # elasticity at base (numeric log-log where applicable)
        elast: float | None = None
        if name == "gap_mm":
            elast = _elasticity(lambda x: lm_mean_base * (spec["base"] / x), spec["base"])
        elif name == "mu_r":
            elast = _elasticity(lambda x: lm_mean_base * (x / spec["base"]), spec["base"])
        elif name == "copper_sigma_ms_m":
            elast = _elasticity(lambda x: pcu_base * (spec["base"] / x), spec["base"])
        elif name == "copper_thickness_um":
            elast = _elasticity(
                lambda x: pcu_base * _thickness_proxy_ratio(x, thickness_base, f0_hz, sigma_base * 1e6)[2],
                thickness_base,
            )
        elif name == "frequency_khz":
            elast = _elasticity(lambda x: pcu_base * math.sqrt(x / spec["base"]), spec["base"])
        elif name == "amplitude_factor":
            elast = 0.0
        else:
            elast = None
        is_default_range = (
            math.isclose(spec["min"], SENS_DEFAULTS[name]["min"], rel_tol=1e-12)
            and math.isclose(spec["max"], SENS_DEFAULTS[name]["max"], rel_tol=1e-12)
            and spec["steps"] == SENS_DEFAULTS[name]["steps"]
        )
        parameter_ranges_out[name] = {
            "base": spec["base"],
            "min": spec["min"],
            "max": spec["max"],
            "steps": spec["steps"],
            "unit": SENS_UNITS[name],
            "primary_metric": rows[0]["metric"],
            "formula": SENS_DEFAULTS[name]["formula"],
            "assumptions": list(SENS_DEFAULTS[name]["assumptions"]),
            "elasticity_at_base": elast,
            "result_min": vmin,
            "result_max": vmax,
            "range_swing_pct": swing_pct,
            "range_is_default_assumption": is_default_range,
        }

    ranking = []
    for name in SENS_PARAM_ORDER:
        info = parameter_ranges_out[name]
        ranking.append(
            {
                "parameter": name,
                "primary_metric": info["primary_metric"],
                "range": [info["min"], info["max"]],
                "unit": info["unit"],
                "result_min": info["result_min"],
                "result_max": info["result_max"],
                "range_swing_pct": info["range_swing_pct"],
                "elasticity_at_base": info["elasticity_at_base"],
                "range_is_default_assumption": (
                    math.isclose(info["min"], SENS_DEFAULTS[name]["min"], rel_tol=1e-12)
                    and math.isclose(info["max"], SENS_DEFAULTS[name]["max"], rel_tol=1e-12)
                    and info["steps"] == SENS_DEFAULTS[name]["steps"]
                ),
            }
        )
    ranking.sort(key=lambda r: (-(r["range_swing_pct"] if r["range_swing_pct"] is not None else -1.0), SENS_PARAM_ORDER.index(r["parameter"])))
    for i, r in enumerate(ranking, start=1):
        r["rank"] = i
    ranking = [{k: r[k] for k in ("rank", "parameter", "primary_metric", "range", "unit", "result_min", "result_max", "range_swing_pct", "elasticity_at_base", "range_is_default_assumption")} for r in ranking]

    # invariant summary
    inv_rows = [r for r in results if r["parameter"] == "amplitude_factor"]
    invariant = {
        "uniform_amplitude_outer_share_invariant": all(r["extra_metrics"].get("invariant") for r in inv_rows),
        "T1_outer_share_pct": t1_base_share,
        "T2_outer_share_pct": t2_base_share,
        "paper_outer_share_pct": paper_outer,
        "local_minus_paper_pp": [t1_base_share - paper_outer, t2_base_share - paper_outer],
        "statement": "Multiplying all four secondary-layer currents by any common factor leaves the outer-layer share unchanged; RMS/peak convention cannot turn 52.8% into the paper's 48.1% (the paper has inner layers higher, local has outer layers higher).",
    }

    assumptions = {
        "scope": "UNVERIFIED_ANALYTICAL_SENSITIVITY_ONLY: analytical scaling around the stored local 6 kW Maxwell matrix baseline; no solver was re-run and no 3-D prediction is claimed.",
        "baseline_anchor": "Stored 615 kHz 4-port Z-matrix result for the PM020 6 kW matrix (S1-P1-P2-S2-S3-P3-P4-S4; gap 0.32 mm; mu_r 1300; Cu_100C sigma 44.127 MS/m; 70 um Cu) — itself an unverified local model with assumptions not confirmed by the paper.",
        "gap_and_mu_r": "Lm scaled as Lm_base * (mu_r/1300) * (0.32/gap); ignores core-reluctance floor, fringing and saturation; Lsc held constant as a proxy (not a 3-D prediction).",
        "copper_sigma": "Total copper loss scaled as 1/sigma; envelope 41.64-46.93 MS/m derived from 58 MS/m at 20 C with linear TCR alpha=0.00393/K (120 C / 80 C); base 44.127 MS/m stored local assumption.",
        "copper_thickness": "1-D one-sided-field slab factor F_R=Re[z coth z] applied to total copper loss at 615 kHz; ignores multilayer proximity and via/SR copper; monotone proxy only.",
        "frequency": "sqrt(f) high-frequency skin-effect proxy on total copper loss; no re-solve at any frequency; harmonics/core/SR ignored.",
        "amplitude": "Uniform amplitude factor cancels in layer-current shares; demonstrates invariance only.",
        "sr_termination": "Paper ~18 W total simulated SR termination loss at 100 C used only as an additive scope scenario; local model has no full SR termination network and cannot predict it.",
        "paper_references_used_for_context_only": {"secondary_winding_loss_W": 12.2, "sr_termination_loss_W_approx": 18.0, "outer_share_pct": paper_outer},
    }

    limitations = [
        "All results are analytical scaling proxies around one stored 615 kHz Maxwell matrix; none is a new FEMM/Maxwell solve or a verified reproduction of the paper.",
        "Gap and mu_r sensitivities assume exact inverse-gap / linear-mu_r scaling; actual sensitivity depends on core reluctance, fringing and nonlinear DMR59 permeability (unknown).",
        "Copper-loss scalings assume uniform material/field behavior; real 8-layer proximity effects, link/via/SR termination copper and harmonics are not modeled.",
        "Thickness proxy uses a single isolated 1-D slab; absolute loss change is indicative, not a design prediction.",
        "SR termination scenario is additive arithmetic with the paper's ~18 W estimate; it does not validate or reproduce that ~18 W.",
        "Paper 12.2 W/~18 W are whole-converter simulation values with unpublished geometry/excitation; direct error percentages are not claimed.",
    ]

    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "studio_sensitivity_6kw",
        "generated_utc": _utcnow(),
        "status": SENSITIVITY_STATUS,
        "hardware": HARDWARE_STATUS,
        "research_only": True,
        "new_solver_run": False,
        "network_used": False,
        "scope": assumptions["scope"],
        "baseline": {
            "source": base["source"],
            "peaks_source": base["peaks_source"],
            "lm_4M_open_uH": lm,
            "lm_4M_open_mean_uH": lm_mean_base,
            "Lsc_shorted_secondaries_nH": lsc,
            "Lsc_mean_nH": lsc_mean_base,
            "Ln_proxy_4M_over_Lsc": [ln_t1_base, ln_t2_base],
            "Ln_proxy_mean": ln_mean_base,
            "total_copper_loss_W": pcu_base,
            "secondary_total_copper_W": sec_base,
            "secondary_layer_peaks_A": peaks,
            "T1_outer_share_pct": t1_base_share,
            "T2_outer_share_pct": t2_base_share,
            "paper_outer_share_pct": paper_outer,
            "paper_secondary_loss_W": base["paper_secondary_loss_W"],
            "paper_sr_termination_loss_W": base["paper_sr_termination_loss_W"],
            "inputs_meta": base["inputs_meta"],
        },
        "assumptions": assumptions,
        "parameter_ranges": parameter_ranges_out,
        "params_requested": copy.deepcopy(dict(params)) if isinstance(params, Mapping) else None,
        "results": results,
        "result_count": len(results),
        "sensitivity_ranking": ranking,
        "invariants": invariant,
        "limitations": limitations,
        "unverified_flags": [
            "UNVERIFIED_ANALYTICAL_SENSITIVITY_ONLY",
            "NO_NEW_SOLVER_RUN",
            "NO_3D_PREDICTION",
            "BASELINE_IS_LOCAL_ASSUMPTION_MODEL",
        ],
    }


# ---------------------------------------------------------------------------
# Public API 4: reproduction_status_summary
# ---------------------------------------------------------------------------
def reproduction_status_summary(root: Path | str | None = None) -> dict:
    """Summarise reproduction status, evidence paths and missing inputs per benchmark.

    Explicitly states that no new solver run was performed this round and that
    no benchmark has a VERIFIED reproduction.
    """
    base = _root_dir(root)
    pack = get_benchmark_pack(root=base)
    items: list[dict] = []
    for b in pack["benchmarks"]:
        extras: dict[str, Any] = {}
        if b["benchmark_id"] == "shindo2025_via_placement":
            extras["paper_fact_status"] = b.get("paper_fact_status")
            extras["local_related_solver_status"] = "SOLVED_VERIFIED_COUPON_DIFFERENT_OBJECT (non-comparable)"
            extras["key_gaps"] = [
                "d=1.0 additional resistance only derived (100/92/90/87 mOhm) under assumed R_i=502 mOhm",
                "copper conductivity/temperature/JMAG frequency/via barrel dimensions not reported",
                "connection-pin share 1.05-1.10% digitized vs ~2% prose unresolved",
            ]
        elif b["benchmark_id"] == "prakash2026_6kw_llc":
            extras["paper_fact_status"] = b.get("paper_fact_status")
            extras["local_solver_status"] = "SOLVED_UNVERIFIED (stored 615 kHz Maxwell matrix; offline recalculation verified in T19; paper loss/efficiency not reproduced)"
            extras["key_conflicts"] = ["25 uH design choice vs 13 uH measured", "85 nH body vs 70 nH Table II", "12.2 W / ~18 W whole-converter simulation scope vs local per-transformer/link-inclusive copper", "Fig.12 outer share 48.077% (inner higher) vs local 52.825%/52.872% (outer higher)"]
            extras["key_gaps"] = [
                "8-layer PCB geometry, via/SR pad/return copper, core/gap drawing, DMR59 complex curves, excitation waveform/harmonics, solver/mesh settings missing",
                "local model: gap 0.32 mm, mu_r 1300 linear lossless, includes links, excludes full SR termination and core loss",
            ]
        elif b["benchmark_id"] == "ranjram2019_planar_magnetic_terminations":
            extras["paper_fact_status"] = b.get("paper_fact_status")
            extras["local_related_solver_status"] = "PM020 2-via Maxwell coupon exists but is non-comparable (different object/frequency)"
            extras["key_gaps"] = ["plating thickness/barrel height/temperature/pad boundary unspecified", "no 2-D via-array AC model in PM-DOS (FEMM coupled is 0 Hz DC only)"]
        elif b["benchmark_id"] == "prakash2023_tpel_termination_optimization":
            extras["paper_fact_status"] = b.get("paper_fact_status")
            extras["key_gaps"] = ["catalog fulltext_available=false, attachments=[]; no local PDF/full text", "no verified numeric facts; none fabricated"]
        elif b["benchmark_id"] == "innoscience_db055_12kw":
            extras["paper_fact_status"] = b.get("paper_fact_status")
            extras["key_gaps"] = ["converter-level efficiency/BOM only (98.63% peak, 98.18% full load, 12 kW, T_6KW x2); no transformer-level numeric table", "industry manual, not peer-reviewed; PDF not re-read this round"]
        items.append(
            {
                "benchmark_id": b["benchmark_id"],
                "name": b["name"],
                "reproduction_status": b["reproduction_status"],
                "status_reason": b["reproduction_status_reason"],
                "evidence_paths": list(b.get("evidence_paths") or []),
                "missing_inputs": list(b.get("missing_materials") or []),
                "scope_conflict_ids": [c.get("id") for c in (b.get("scope_conflicts") or [])],
                "new_solver_run_this_round": False,
                **extras,
            }
        )
    counts = _count_statuses(items)
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "studio_reproduction_status_summary",
        "generated_utc": _utcnow(),
        "hardware": HARDWARE_STATUS,
        "research_only": True,
        "new_solver_run": False,
        "network_used": False,
        "zotero_write": False,
        "status_vocabulary": list(REPRODUCTION_STATUSES),
        "item_count": len(items),
        "items": items,
        "items_by_id": {it["benchmark_id"]: it for it in items},
        "counts": counts,
        "verified_reproduction_count": counts.get("VERIFIED", 0),
        "summary_statement": (
            "No benchmark has a VERIFIED reproduction this round and no new solver was run. "
            "T18/T19 VERIFIED statuses apply only to paper-fact extraction/audit and offline recalculation; "
            "the five benchmark reproduction statuses are UNVERIFIED x2, NOT_ATTEMPTED x2, UNAVAILABLE x1. "
            "Hardware NOT_RELEASED."
        ),
        "warnings": pack.get("warnings", []),
    }


# ---------------------------------------------------------------------------
# Optional CSV export
# ---------------------------------------------------------------------------
CSV_COLUMNS = [
    "row_id",
    "group_id",
    "benchmark_id",
    "methodology",
    "metric",
    "unit",
    "source_type",
    "tier",
    "available",
    "status",
    "value",
    "values_json",
    "comparability",
    "reference",
    "difference_pct",
    "difference_detail_json",
    "difference_note",
    "conditions",
    "evidence",
    "notes",
]


def write_benchmark_csv(out_path: str | os.PathLike[str], root: Path | str | None = None) -> dict:
    """Write the flattened five-source comparison matrix to a CSV file.

    The destination must resolve to a ``*.csv`` file strictly inside
    ``<root>/artifacts/v1_studio/``; any other path raises ``ValueError``
    before creating directories or files.  Atomic write via a temporary
    sibling file is used.  Read APIs in this module never write anything.
    """
    base = _root_dir(root)
    allowed_root = (base / ARTIFACTS_EXPORT_ROOT).resolve()
    target = Path(out_path)
    if not target.is_absolute():
        target = base / target
    target = target.resolve()
    try:
        rel_to_allowed = target.relative_to(allowed_root)
    except ValueError as exc:
        raise ValueError(
            f"refusing to write outside {ARTIFACTS_EXPORT_ROOT.as_posix()}/ (allowed under {base}): {target}"
        ) from exc
    if str(rel_to_allowed) in ("", ".") or target == allowed_root:
        raise ValueError("out_path must name a CSV file under artifacts/v1_studio/, not the directory itself")
    if target.suffix.lower() != ".csv":
        raise ValueError(f"out_path must have a .csv suffix, got {target.name!r}")
    if target.exists() and target.is_dir():
        raise ValueError(f"out_path is a directory: {target}")

    matrix = build_comparison_matrix(root=base)
    rows = matrix["rows"]
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh, lineterminator="\n")
            writer.writerow(CSV_COLUMNS)
            for r in rows:
                writer.writerow(
                    [
                        r.get("row_id", ""),
                        r.get("group_id", ""),
                        r.get("benchmark_id", ""),
                        r.get("methodology", ""),
                        r.get("metric", ""),
                        r.get("unit", ""),
                        r.get("source_type", ""),
                        r.get("tier", ""),
                        "true" if r.get("available") else "false",
                        r.get("status", ""),
                        "" if r.get("value") is None else r.get("value"),
                        json.dumps(r.get("values"), ensure_ascii=False, sort_keys=True, allow_nan=False) if r.get("values") is not None else "",
                        r.get("comparability", ""),
                        "" if r.get("reference") is None else r.get("reference"),
                        "" if r.get("difference_pct") is None else r.get("difference_pct"),
                        json.dumps(r.get("difference_detail"), ensure_ascii=False, sort_keys=True, allow_nan=False) if r.get("difference_detail") is not None else "",
                        r.get("difference_note") or "",
                        r.get("conditions", ""),
                        " | ".join(r.get("evidence") or []),
                        " | ".join(r.get("notes") or []),
                    ]
                )
        os.replace(tmp, target)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise
    raw = target.read_bytes()
    try:
        rel = target.relative_to(base.resolve()).as_posix()
    except ValueError:
        rel = target.as_posix()
    return {
        "ok": True,
        "path": rel,
        "rows": len(rows),
        "bytes": len(raw),
        "sha256": _sha256_bytes(raw),
        "hardware": HARDWARE_STATUS,
    }
