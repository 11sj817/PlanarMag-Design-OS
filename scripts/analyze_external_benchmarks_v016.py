#!/usr/bin/env python
"""Usability / computability assessment of the V0.1.5 external planar3d references (V0.1.6).

What this script does
---------------------
Read-only assessment of ``datasets/external/planar3d_benchmarks_v015.json``
(manifest SHA-256 pinned below) plus the few local files it consumes:

* verifies the manifest SHA-256 and the SHA-256 / byte size of every auxiliary
  file it reads (two FBW-open ``.tab`` tables, FBW-open ``data_README.md`` and
  the wrapped kicad-pcb-magnetics JLCPCB FastHenry results object);
* classifies every dataset / case on input completeness (geometry, material,
  frequency, current, turns, length, temperature, reference result);
* independently recomputes, with the existing deterministic L0/L1 Python
  formulas only (``analytical.conductor``, ``analytical.eddy``,
  ``solvers.dowell.engine``):
    - the four P55 exact 1-D double-sided (m = 0.5) F_R values, via the
      symmetric slab identity ``eddy.slab_ac_resistance_factor(h/2, f, rho)``
      with ``h`` reconstructed from the published penetration ratio Delta, and
      the one-sided Dowell m=1 values via ``dowell_foil_factor`` (exact
      analytical identity check, not an experiment);
    - an *approximate* ideal uniform-pitch spiral trace R_dc for the 16
      JLCPCB 8-layer 2 oz PCB spirals (``foil_dc_resistance`` with
      ``copper_resistivity``; formula per shape documented in the artifact);
      labelled approximate, not validation;
    - an *approximate* ideal square-spiral R_dc for the P67 secondary row;
  and deliberately does NOT compute quantities whose geometry/inputs cannot be
  honestly approximated with the current L0 formulas or that are outside their
  scope (via barrels without diameter / barrel length, 3-D inductance, 3-D /
  ground-plane / coplanar AC resistance, Litz bundles, FBW loss, solver-input
  configs).  Those cases are marked ``NOT_COMPUTABLE_WITH_CURRENT_L0`` or
  ``INPUT_ONLY_NO_REFERENCE_RESULT`` with explicit reason codes;
* summarises what each dataset can and cannot be used for in PM-DOS validation
  (L0 R_dc, L0/L1 1-D factors, future FEMM 2-D / FastHenry 3-D PEEC cross
  checks, trend / secondary reference only), and gives dataset-specific
  conclusions for FBW-open, litzgen and PyETK.

What this script does NOT do
----------------------------
* No FEMM, Maxwell/AEDT, FastHenry, HFSS, LitzGen or any other solver is run;
  no network call is made; no input file is modified.
* No fitting, calibration or parameter selection against the external values.
* Every external record stays ``UNVERIFIED_EXTERNAL_REFERENCE``; hardware stays
  ``NOT_RELEASED``.  Recomputed values are L0 formulas with explicit
  approximations and are NOT validation of any external data or hardware.

Outputs (compact JSON < 200 KB)
-------------------------------
Default: ``artifacts/validation/external_benchmark_usability_v016.json`` and
``artifacts/validation/external_benchmark_usability_v016.md``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import (  # noqa: E402
    copper_resistivity,
    foil_dc_resistance,
    skin_depth,
)
from planarmag.analytical.eddy import slab_ac_resistance_factor  # noqa: E402
from planarmag.core.constants import COPPER_ALPHA_20_PER_K  # noqa: E402
from planarmag.core.io import to_jsonable, write_json, write_text  # noqa: E402
from planarmag.solvers.dowell.engine import dowell_foil_factor  # noqa: E402

SCHEMA_VERSION = "external-benchmark-usability-v016"
ASSESSMENT_ID = "external_benchmark_usability_v016"
SOURCE_SCHEMA_VERSION = "planar3d-benchmarks-v015"
SOURCE_REL_PATH = "datasets/external/planar3d_benchmarks_v015.json"
# SHA-256 of datasets/external/planar3d_benchmarks_v015.json as collected in V0.1.5.
PINNED_MANIFEST_SHA256 = "1f44ebd08c3238b07c2142ce13da2088bf6b3d466ea225aa6fe2384d548705a7"
VERIFICATION_STATUS = "UNVERIFIED_EXTERNAL_REFERENCE"
HARDWARE_STATUS = "NOT_RELEASED"
MAX_JSON_BYTES = 200 * 1024
JSON_INDENT = 1  # compact artifact (indent=2 would exceed the 200 KB cap)

DEFAULT_MANIFEST = ROOT / SOURCE_REL_PATH
DEFAULT_OUT_JSON = ROOT / "artifacts" / "validation" / "external_benchmark_usability_v016.json"
DEFAULT_OUT_MD = ROOT / "artifacts" / "validation" / "external_benchmark_usability_v016.md"

# Classification vocabulary (per case).
CLASS_EXACT = "L0_EXACT_RECOMPUTED"
CLASS_APPROX = "L0_APPROX_RECOMPUTED_RDC"
CLASS_NOT_COMPUTABLE = "NOT_COMPUTABLE_WITH_CURRENT_L0"
CLASS_INPUT_ONLY = "INPUT_ONLY_NO_REFERENCE_RESULT"

CLASSIFICATIONS = {
    CLASS_EXACT: "closed-form L0 identity reproduced independently (dimensionless factor only; not validation)",
    CLASS_APPROX: "approximate idealised L0 R_dc recomputed from stated geometry (not validation; partial quantity only)",
    CLASS_NOT_COMPUTABLE: "reference value exists but inputs are missing or the quantity/geometry is outside current L0 scope",
    CLASS_INPUT_ONLY: "solver input configuration only; no reference result to compare against",
}

INPUT_VOCAB = {
    "COMPLETE": "stated in the manifest/case (or directly derivable without further geometry assumptions)",
    "PARTIAL": "partly stated / derivable only with an explicit idealisation or some fields absent",
    "MISSING": "not stated in the pinned manifest/case",
    "NOT_REQUIRED": "not needed for the reference quantity or for the attempted L0 recomputation",
}
INPUT_FIELDS = ["geometry", "material", "frequency", "current", "turns", "length", "temperature", "reference_result"]

# Reason codes for non-computable / partial cases.
R_GEOM = "MISSING_GEOMETRY"
R_LEN = "MISSING_CONDUCTOR_LENGTH_OR_LAYOUT"
R_VIA = "MISSING_VIA_DIAMETER_AND_BARREL_LENGTH"
R_MAT = "MISSING_MATERIAL_TEMPERATURE"
R_CUR = "MISSING_CURRENT_EXCITATION"
R_SOLVER = "MISSING_SOLVER_DIMENSION_SETUP_MESH"
R_RESULT = "MISSING_REFERENCE_RESULT"
R_UNIT = "MISSING_UNIT_OR_DEFINITION"
R_AMBIG = "AMBIGUOUS_SPIRAL_SHAPE_OR_CONVENTION"
R_NOL0 = "NO_PM_DOS_L0_MODEL_FOR_QUANTITY"
R_3DAC = "BEYOND_L0_SCOPE_3D_OR_AC"
R_LITZ = "BEYOND_L0_SCOPE_MULTISTRAND_MICROVIAS"
R_SEC = "SECONDARY_TRANSCRIPTION_OR_VENDOR_ESTIMATE"
R_L1MISS = "MISSING_LAYER_SEQUENCE_INPUTS_FOR_L1"

# Usable-for vocabulary.
U_RDC_APPROX = "L0_RDC_APPROX_CHECK"
U_P55_SYM = "L0_SYMMETRIC_SLAB_FACTOR_EXACT_CHECK"
U_P55_DOW = "L1_DOWELL_M1_FACTOR_EXACT_CHECK"
U_FUTURE_PEEC = "FUTURE_3D_PEEC_CROSSCHECK_REFERENCE"
U_TREND = "EXTERNAL_TREND_REFERENCE_ONLY"
U_SECONDARY = "EXTERNAL_SECONDARY_REFERENCE_ONLY"
U_SYSTEM = "EXTERNAL_SYSTEM_LEVEL_REFERENCE_ONLY"
U_TEMPLATE = "FUTURE_MAXWELL3D_INPUT_TEMPLATE_REFERENCE"
U_GEOM_SANITY = "GEOMETRY_SANITY_REFERENCE_AFTER_UNIT_CONFIRMATION_ONLY"

GLOBAL_NOT_USABLE_FOR = [
    "TRAINING_DATA_OR_SURROGATE_TARGET",
    "L2_DC_SURROGATE_DATASET",
    "L3_MAXWELL_VALIDATION",
    "HARDWARE_FABRICATION_OR_RELEASE",
]

# kicad-pcb-magnetics copper convention (README + manifest context): 1.7241e-8 ohm*m at 20 C.
KICAD_RHO_20_OHM_M = 1.7241e-8
KICAD_ALPHA_20_PER_K = 0.00393
JLC_RESULTS_REL = "planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_results.json"
FBW_TAB_RELS = {
    "fbw_open_ansys_fr_vs_freq_fbw": "planar3d/sources/FBW-open/ansys_fr_vs_freq_fbw.tab",
    "fbw_open_ansys_fr_vs_freq_int": "planar3d/sources/FBW-open/ansys_fr_vs_freq_int.tab",
}
FBW_README_REL = "planar3d/sources/FBW-open/data_README.md"
FBW_TAB_HEADER = ["oz []", "Freq [kHz]", "SolidLoss [W]"]

KNOWN_DATASETS = (
    "kicad_pcb_magnetics_jlcpcb_8l_fasthenry",
    "kicad_pcb_magnetics_p66_p70_mhz_validation",
    "kicad_pcb_magnetics_published_benchmarks",
    "fbw_open_ansys_fr_vs_freq_fbw",
    "fbw_open_ansys_fr_vs_freq_int",
    "litzgen_paper_coil_validation",
    "ansys_pyetk_planar_configs",
)

# P67 geometry is stated in the manifest dataset caveat (kicad README transcription):
# "1-layer 17-turn square spiral 51 mm OD, 1 mm w, 0.25 mm s, 140 um Cu, 1.3 mm FR-4
#  over continuous bottom Cu plane"; row upstream_notes give "25 C IEC 60028 Cu, 4 oz = 140 um".
P67_GEOMETRY = {
    "layers": 1,
    "turns": 17,
    "outer_side_m": 51.0e-3,
    "track_width_m": 1.0e-3,
    "spacing_m": 0.25e-3,
    "copper_thickness_m": 140.0e-6,
    "temperature_c": 25.0,
    "rho_20_ohm_m": KICAD_RHO_20_OHM_M,
    "alpha_20_per_k": KICAD_ALPHA_20_PER_K,
}
P67_CAVEAT_TOKENS = ("17-turn square spiral 51 mm OD", "1 mm w, 0.25 mm s, 140 um Cu")

P55_MATCH_TOL = 1e-6  # relative tolerance for the exact 1-D identity check


class ExternalBenchmarkDataError(ValueError):
    """Raised when the external reference manifest or an auxiliary file is missing/corrupt/inconsistent."""


# ---------------------------------------------------------------------------
# Small validation / formatting helpers
# ---------------------------------------------------------------------------


def _rel_label(path: str | Path) -> str:
    p = Path(path).resolve()
    try:
        return p.relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return p.name


def _num(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ExternalBenchmarkDataError(f"{what}: expected a finite number, got {value!r}")
    out = float(value)
    if not math.isfinite(out):
        raise ExternalBenchmarkDataError(f"{what}: expected a finite number, got {value!r}")
    return out


def _pos(value: Any, what: str) -> float:
    out = _num(value, what)
    if out <= 0.0:
        raise ExternalBenchmarkDataError(f"{what}: expected > 0, got {value!r}")
    return out


def _nonneg(value: Any, what: str) -> float:
    out = _num(value, what)
    if out < 0.0:
        raise ExternalBenchmarkDataError(f"{what}: expected >= 0, got {value!r}")
    return out


def _int_ge(value: Any, what: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ExternalBenchmarkDataError(f"{what}: expected int >= {minimum}, got {value!r}")
    return value


def _sha256_hex(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _pretty(x: float | None, digits: int = 4) -> str:
    if x is None:
        return "—"
    return f"{x:+.{digits}f}"


def _pretty_abs(x: float | None, digits: int = 4) -> str:
    if x is None:
        return "—"
    return f"{x:.{digits}f}"


# ---------------------------------------------------------------------------
# Manifest loading and verified local-file access
# ---------------------------------------------------------------------------


def load_manifest(path: str | Path, expected_sha256: str | None = PINNED_MANIFEST_SHA256) -> tuple[dict[str, Any], str]:
    """Read the manifest read-only, verify its SHA-256 and basic structure."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"external benchmark manifest not found: {p}")
    raw = p.read_bytes()
    digest = _sha256_hex(raw)
    if expected_sha256 is not None and digest != expected_sha256.strip().lower():
        raise ExternalBenchmarkDataError(
            f"manifest SHA-256 mismatch for {p.name}: expected {expected_sha256.strip().lower()}, got {digest}"
        )
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExternalBenchmarkDataError(f"manifest is not valid UTF-8 JSON: {p.name}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ExternalBenchmarkDataError("manifest top level must be a JSON object")
    if manifest.get("schema_version") != SOURCE_SCHEMA_VERSION:
        raise ExternalBenchmarkDataError(
            f"unexpected manifest schema_version {manifest.get('schema_version')!r}; expected {SOURCE_SCHEMA_VERSION!r}"
        )
    if not isinstance(manifest.get("datasets"), list) or not isinstance(manifest.get("cases"), list):
        raise ExternalBenchmarkDataError("manifest must contain 'datasets' and 'cases' lists")
    return manifest, digest


def verify_local_file(manifest: Mapping[str, Any], base_dir: str | Path, rel_path: str) -> bytes:
    """Verify a local file against manifest.local_files (path, bytes, SHA-256) and return bytes."""
    entries = manifest.get("local_files")
    if not isinstance(entries, list):
        raise ExternalBenchmarkDataError("manifest.local_files must be a list")
    rel = Path(rel_path)
    if rel.is_absolute() or ".." in rel.parts:
        raise ExternalBenchmarkDataError(f"unsafe local file path: {rel_path!r}")
    entry = next((e for e in entries if isinstance(e, Mapping) and e.get("path") == rel_path), None)
    if entry is None:
        raise ExternalBenchmarkDataError(f"local file is not listed in manifest.local_files: {rel_path}")
    path = Path(base_dir) / rel_path
    if not path.is_file():
        raise FileNotFoundError(f"listed local benchmark file is missing: {rel_path}")
    raw = path.read_bytes()
    expected_bytes = entry.get("bytes")
    if expected_bytes is not None and len(raw) != expected_bytes:
        raise ExternalBenchmarkDataError(
            f"local file size mismatch for {rel_path}: manifest {expected_bytes}, disk {len(raw)}"
        )
    expected_sha = str(entry.get("sha256", "")).lower()
    actual_sha = _sha256_hex(raw)
    if actual_sha != expected_sha:
        raise ExternalBenchmarkDataError(
            f"local file SHA-256 mismatch for {rel_path}: manifest {expected_sha}, disk {actual_sha}"
        )
    return raw


class LocalFileStore:
    """Read-only cache of hash-verified local files under the manifest directory."""

    def __init__(self, manifest: Mapping[str, Any], base_dir: str | Path) -> None:
        self._manifest = manifest
        self._base_dir = Path(base_dir)
        self._cache: dict[str, bytes] = {}
        self._order: list[tuple[str, int, str]] = []

    def read_bytes(self, rel_path: str) -> bytes:
        if rel_path not in self._cache:
            raw = verify_local_file(self._manifest, self._base_dir, rel_path)
            self._cache[rel_path] = raw
            self._order.append((rel_path, len(raw), _sha256_hex(raw)))
        return self._cache[rel_path]

    def read_text(self, rel_path: str) -> str:
        raw = self.read_bytes(rel_path)
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ExternalBenchmarkDataError(f"local file is not valid UTF-8: {rel_path}") from exc

    def read_json(self, rel_path: str) -> Any:
        try:
            return json.loads(self.read_text(rel_path))
        except json.JSONDecodeError as exc:
            raise ExternalBenchmarkDataError(f"local file is not valid JSON: {rel_path}: {exc}") from exc

    def verified_entries(self) -> list[dict[str, Any]]:
        return [{"path": p, "bytes": b, "sha256": s} for p, b, s in self._order]


# ---------------------------------------------------------------------------
# FBW-open ASCII table parser
# ---------------------------------------------------------------------------


def parse_fbw_tab(raw_bytes: bytes, label: str) -> dict[str, Any]:
    """Parse a 3-column ANSYS SolidLoss-vs-frequency ``.tab`` file (read-only)."""
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ExternalBenchmarkDataError(f"{label}: not valid UTF-8 text") from exc
    lines = text.splitlines()
    if len(lines) < 3:
        raise ExternalBenchmarkDataError(f"{label}: expected a header and at least two data rows")
    header = [cell.strip().strip('"') for cell in lines[0].split("\t")]
    if header != FBW_TAB_HEADER:
        raise ExternalBenchmarkDataError(f"{label}: unexpected header {header!r}; expected {FBW_TAB_HEADER!r}")
    rows: list[dict[str, Any]] = []
    for lineno, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) != 3:
            raise ExternalBenchmarkDataError(f"{label}:{lineno}: expected 3 tab-separated fields, got {len(parts)}")
        try:
            oz_f, freq_f, loss_f = (float(x) for x in parts)
        except ValueError as exc:
            raise ExternalBenchmarkDataError(f"{label}:{lineno}: non-numeric field ({exc})") from exc
        if not all(math.isfinite(v) for v in (oz_f, freq_f, loss_f)):
            raise ExternalBenchmarkDataError(f"{label}:{lineno}: non-finite value")
        if oz_f != int(oz_f) or int(oz_f) < 1:
            raise ExternalBenchmarkDataError(f"{label}:{lineno}: copper weight must be a positive integer oz, got {oz_f!r}")
        if freq_f <= 0.0 or loss_f <= 0.0:
            raise ExternalBenchmarkDataError(f"{label}:{lineno}: frequency and SolidLoss must be > 0")
        rows.append({"line": lineno, "oz": int(oz_f), "freq_khz": freq_f, "solid_loss_w": loss_f})
    if not rows:
        raise ExternalBenchmarkDataError(f"{label}: no numeric rows")
    by_oz: dict[int, list[dict[str, Any]]] = {}
    for r in rows:
        by_oz.setdefault(r["oz"], []).append(r)
    ref_grid = [r["freq_khz"] for r in next(iter(by_oz.values()))]
    if len(ref_grid) < 2:
        raise ExternalBenchmarkDataError(f"{label}: each oz group needs at least two frequency points")
    for oz, grp in by_oz.items():
        grid = [r["freq_khz"] for r in grp]
        if len(grid) != len(ref_grid):
            raise ExternalBenchmarkDataError(f"{label}: oz={oz} has {len(grid)} points, expected {len(ref_grid)}")
        for i, (a, b) in enumerate(zip(ref_grid, grid)):
            if abs(a - b) > 1e-9 * max(1.0, abs(a)):
                raise ExternalBenchmarkDataError(f"{label}: oz={oz} frequency grid differs at index {i}")
        if any(b <= a for a, b in zip(grid, grid[1:])):
            raise ExternalBenchmarkDataError(f"{label}: oz={oz} frequency grid is not strictly increasing")
    return {
        "header": header,
        "rows": rows,
        "by_oz": {oz: sorted(grp, key=lambda r: r["freq_khz"]) for oz, grp in sorted(by_oz.items())},
        "oz_values": sorted(by_oz),
        "points_per_oz": len(ref_grid),
        "frequency_khz_grid": ref_grid,
    }


# ---------------------------------------------------------------------------
# Statistics helpers
# ---------------------------------------------------------------------------


def _error_stats(signed_pct: Sequence[float], case_ids: Sequence[str]) -> dict[str, Any]:
    if not signed_pct:
        return {"n": 0}
    if len(signed_pct) != len(case_ids):
        raise ValueError("signed_pct and case_ids length mismatch")
    abs_pct = [abs(v) for v in signed_pct]
    i_abs = max(range(len(abs_pct)), key=lambda i: abs_pct[i])
    return {
        "n": len(signed_pct),
        "mean_signed_pct": statistics.fmean(signed_pct),
        "mean_abs_pct": statistics.fmean(abs_pct),
        "median_abs_pct": statistics.median(abs_pct),
        "max_abs_pct": abs_pct[i_abs],
        "max_abs_case_id": case_ids[i_abs],
        "min_signed_pct": min(signed_pct),
        "max_signed_pct": max(signed_pct),
    }


def _inputs(
    geometry: str,
    material: str,
    frequency: str,
    current: str,
    turns: str,
    length: str,
    temperature: str,
    reference_result: str = "COMPLETE",
) -> dict[str, str]:
    return {
        "geometry": geometry,
        "material": material,
        "frequency": frequency,
        "current": current,
        "turns": turns,
        "length": length,
        "temperature": temperature,
        "reference_result": reference_result,
    }


def _case_entry(
    case: Mapping[str, Any],
    classification: str,
    inputs: Mapping[str, str],
    usable_for: Sequence[str],
    *,
    recompute: Mapping[str, Any] | None = None,
    reasons: Sequence[str] | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "case_id": case["case_id"],
        "dataset_id": case["dataset_id"],
        "evidence_type": case.get("evidence_type"),
        "classification": classification,
        "verification_status": VERIFICATION_STATUS,
        "inputs": dict(inputs),
        "usable_for": list(usable_for),
    }
    if recompute is not None:
        entry["recompute"] = dict(recompute)
    if reasons:
        entry["not_computable_reasons"] = list(reasons)
    if extra:
        entry.update(extra)
    return entry


def _check_case_status(case: Mapping[str, Any]) -> None:
    if case.get("verification_status") != VERIFICATION_STATUS:
        raise ExternalBenchmarkDataError(
            f"case {case.get('case_id')!r}: verification_status must remain {VERIFICATION_STATUS!r}, "
            f"got {case.get('verification_status')!r}"
        )


def _spiral_layer_length_m(shape: str, size_m: float, turns: int, width_m: float, spacing_m: float) -> float:
    """Ideal uniform-pitch planar spiral centreline length of one layer.

    Square/rectangular footprint of outer side ``size_m``:
        L_layer = 4 * N * [size - w - (w + s) * (N - 1)]
    Circular footprint of outer diameter ``size_m``:
        L_layer = pi * N * [size - w - (w + s) * (N - 1)]
    Ignores leads, layer transitions, corner etching and exact inner-window convention.
    """
    pitch = width_m + spacing_m
    if shape == "rect":
        per_turn_factor = 4.0
    elif shape == "circle":
        per_turn_factor = math.pi
    else:
        raise ExternalBenchmarkDataError(f"unsupported spiral shape {shape!r}")
    length = per_turn_factor * turns * (size_m - width_m - pitch * (turns - 1))
    if not (length > 0.0 and math.isfinite(length)):
        raise ExternalBenchmarkDataError(f"spiral geometry does not fit: shape={shape} size={size_m} N={turns} w={width_m} s={spacing_m}")
    return length


# ---------------------------------------------------------------------------
# Dataset analyzers
# ---------------------------------------------------------------------------


def _analyze_jlc(ds: Mapping[str, Any], cases: Sequence[Mapping[str, Any]], store: LocalFileStore) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    did = ds["dataset_id"]
    ctx = ds.get("context")
    if not isinstance(ctx, Mapping) or not isinstance(ctx.get("meta"), Mapping):
        raise ExternalBenchmarkDataError(f"{did}: missing context.meta")
    meta = ctx["meta"]
    stackup = meta.get("stackup_cu_um")
    if not isinstance(stackup, list) or not stackup:
        raise ExternalBenchmarkDataError(f"{did}: context.meta.stackup_cu_um missing")
    cu_um = [_pos(v, f"{did}: stackup_cu_um") for v in stackup]
    if max(cu_um) - min(cu_um) > 1e-9:
        raise ExternalBenchmarkDataError(f"{did}: unequal copper thicknesses in stackup are not supported by the trace approximation")
    n_layers = len(cu_um)
    t_cu_m = cu_um[0] * 1e-6
    rho20 = _pos(meta.get("copper_rho_20_ohm_m"), f"{did}: copper_rho_20_ohm_m")
    temp_c = _num(meta.get("T_cu_C"), f"{did}: T_cu_C")
    via_plating_um = _pos(meta.get("via_plating_um"), f"{did}: via_plating_um")
    rho = copper_resistivity(temp_c, rho20_ohm_m=rho20, alpha20_per_k=KICAD_ALPHA_20_PER_K)

    # Upstream wrapped results supply n_vias / via_barrels_in_series (not in the manifest cases).
    wrapper = store.read_json(JLC_RESULTS_REL)
    try:
        upstream = wrapper["records"][0]
        up_cases = upstream["cases"]
        up_rows = upstream["rows"]
        up_meta = upstream["meta"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ExternalBenchmarkDataError(f"{did}: wrapped JLCPCB results object is malformed ({exc})") from exc
    if not isinstance(up_cases, list) or not isinstance(up_rows, list):
        raise ExternalBenchmarkDataError(f"{did}: wrapped JLCPCB cases/rows must be lists")
    up_by_suffix = {str(u["case"]): u for u in up_cases if isinstance(u, Mapping) and "case" in u}
    up_rows_by_suffix = {str(r["case"]): r for r in up_rows if isinstance(r, Mapping) and "case" in r}
    if up_meta.get("stackup_dielectric_gaps_um") != meta.get("stackup_dielectric_gaps_um"):
        raise ExternalBenchmarkDataError(f"{did}: wrapped results meta dielectric gaps disagree with manifest meta")

    entries: list[dict[str, Any]] = []
    error_rows_vs_pred: list[tuple[str, float]] = []
    error_rows_vs_fh: list[tuple[str, float]] = []
    via_multipliers: list[float] = []
    via_series_vals: list[int] = []
    n_vias_vals: list[int] = []
    ac_available = 0
    ac_skipped_ids: list[str] = []
    per_case_details: list[dict[str, Any]] = []

    for case in cases:
        _check_case_status(case)
        cid = case["case_id"]
        suffix = cid.split("__", 1)[1] if "__" in cid else cid
        if suffix not in up_by_suffix or suffix not in up_rows_by_suffix:
            raise ExternalBenchmarkDataError(f"{did}: case {cid!r} not found in wrapped upstream results")
        u = up_by_suffix[suffix]
        ur = up_rows_by_suffix[suffix]
        shape = case.get("shape")
        size_mm = _pos(case.get("size_mm"), f"{cid}: size_mm")
        n_turns = _int_ge(case.get("turns_per_layer"), f"{cid}: turns_per_layer", 1)
        total_turns = _int_ge(case.get("total_turns"), f"{cid}: total_turns", 1)
        if total_turns != n_layers * n_turns:
            raise ExternalBenchmarkDataError(f"{cid}: total_turns {total_turns} != {n_layers} layers * {n_turns} turns")
        w_mm = _pos(case.get("w_mm"), f"{cid}: w_mm")
        s_mm = _nonneg(case.get("s_mm"), f"{cid}: s_mm")
        r_dc_pred = _pos(case.get("R_dc_pred_mohm"), f"{cid}: R_dc_pred_mohm")
        r_dc_fh = _pos(case.get("R_dc_fh_mohm"), f"{cid}: R_dc_fh_mohm")
        via_r_ref = _pos(case.get("via_barrel_R_mohm"), f"{cid}: via_barrel_R_mohm")
        r_dc_pred_vias = _pos(case.get("R_dc_pred_plus_vias_mohm"), f"{cid}: R_dc_pred_plus_vias_mohm")

        l_layer = _spiral_layer_length_m(shape, size_mm * 1e-3, n_turns, w_mm * 1e-3, s_mm * 1e-3)
        l_total = l_layer * n_layers
        r_trace_ohm = foil_dc_resistance(l_total, w_mm * 1e-3, t_cu_m, rho_ohm_m=rho)
        r_trace_mohm = r_trace_ohm * 1e3
        err_pred = (r_trace_mohm - r_dc_pred) / r_dc_pred * 100.0
        err_fh = (r_trace_mohm - r_dc_fh) / r_dc_fh * 100.0
        error_rows_vs_pred.append((cid, err_pred))
        error_rows_vs_fh.append((cid, err_fh))

        via_mult = (r_dc_pred_vias - r_dc_pred) / via_r_ref
        if abs(via_mult - 1.0) > 1e-6:
            raise ExternalBenchmarkDataError(
                f"{cid}: stored R_dc_pred_plus_vias - R_dc_pred is {via_mult:.6f} x via_barrel_R, expected 1.0 x"
            )
        via_multipliers.append(via_mult)
        n_vias_vals.append(int(u.get("n_vias", 0)))
        via_series_vals.append(int(u.get("via_barrels_in_series", 0)))

        ac_status = {k: case.get(f"ac_{k}_status") for k in ("100k", "1M", "5M")}
        ac_ok = all(v == "ok" for v in ac_status.values())
        if ac_ok:
            ac_available += 1
        else:
            ac_skipped_ids.append(cid)

        via_share_pct = via_r_ref / r_dc_fh * 100.0
        recompute = {
            "kind": "approximate_L0_trace_dc_resistance",
            "approximate": True,
            "validation": False,
            "model_ref": "dataset.l0_approx_trace_rdc (formula + assumptions)",
            "turns_per_layer": n_turns,
            "layers": n_layers,
            "length_per_layer_m": l_layer,
            "total_trace_length_m": l_total,
            "rho_ohm_m": rho,
            "copper_thickness_m": t_cu_m,
            "r_dc_trace_l0_mohm": r_trace_mohm,
            "r_dc_jlc_analytic_pred_mohm": r_dc_pred,
            "rel_err_vs_jlc_analytic_pred_pct": err_pred,
            "r_dc_fasthenry_mohm": r_dc_fh,
            "rel_err_vs_fasthenry_rdc_pct": err_fh,
            "via_barrel_share_of_fasthenry_rdc_pct": via_share_pct,
            "via_barrel": {
                "status": CLASS_NOT_COMPUTABLE,
                "reference_value_mohm": via_r_ref,
                "missing_inputs": ["via_finished_diameter_m", "via_effective_barrel_length_m", "via_count_on_dc_path"],
                "reason": (
                    "manifest/README give only 25 um via plating, not the via finished diameter or effective barrel length; "
                    f"upstream layout metadata lists n_vias={int(u.get('n_vias', 0))}, "
                    f"via_barrels_in_series={int(u.get('via_barrels_in_series', 0))}, while the stored total adds exactly "
                    f"{via_mult:.6g} x via_barrel_R_mohm"
                ),
            },
        }
        inputs = _inputs(
            geometry="PARTIAL",
            material="COMPLETE",
            frequency="COMPLETE",
            current="NOT_REQUIRED",
            turns="COMPLETE",
            length="PARTIAL",
            temperature="COMPLETE",
            reference_result="COMPLETE" if ac_ok else "PARTIAL",
        )
        usable = [U_RDC_APPROX, U_FUTURE_PEEC]
        if ac_ok:
            usable.append(U_TREND)
        extra = {
            "shape": shape,
            "size_mm": size_mm,
            "recomputed_quantity": "trace_dc_resistance_mohm_approximate_only",
            "not_computed_quantities": ["L", "R_ac", "via_barrel_R"],
            "ac_reference_absent": not ac_ok,
            "via_barrel_recompute_status": CLASS_NOT_COMPUTABLE,
        }
        entries.append(_case_entry(case, CLASS_APPROX, inputs, usable, recompute=recompute, extra=extra))
        per_case_details.append(
            {
                "case_id": cid,
                "shape": shape,
                "size_mm": size_mm,
                "variant": case.get("variant"),
                "turns_per_layer": n_turns,
                "total_turns": total_turns,
                "w_mm": w_mm,
                "s_mm": s_mm,
                "length_per_layer_m": l_layer,
                "total_trace_length_m": l_total,
                "r_dc_trace_l0_mohm": r_trace_mohm,
                "r_dc_jlc_analytic_pred_mohm": r_dc_pred,
                "rel_err_vs_jlc_analytic_pred_pct": err_pred,
                "r_dc_fasthenry_mohm": r_dc_fh,
                "rel_err_vs_fasthenry_rdc_pct": err_fh,
            }
        )

    pred_stats = _error_stats([v for _, v in error_rows_vs_pred], [c for c, _ in error_rows_vs_pred])
    fh_stats = _error_stats([v for _, v in error_rows_vs_fh], [c for c, _ in error_rows_vs_fh])
    by_shape: dict[str, Any] = {}
    for shape in ("rect", "circle"):
        rows_s = [r for r in per_case_details if r["shape"] == shape]
        if not rows_s:
            continue
        by_shape[shape] = {
            "n": len(rows_s),
            "vs_jlc_analytic_pred": _error_stats(
                [r["rel_err_vs_jlc_analytic_pred_pct"] for r in rows_s], [r["case_id"] for r in rows_s]
            ),
            "vs_fasthenry_rdc": _error_stats(
                [r["rel_err_vs_fasthenry_rdc_pct"] for r in rows_s], [r["case_id"] for r in rows_s]
            ),
        }

    stackup_readme = ctx.get("stackup_from_readme")
    discrepancy = ctx.get("discrepancy_note")
    summary: dict[str, Any] = {
        "dataset_id": did,
        "title": ds.get("title"),
        "source_repo": ds.get("source_repo"),
        "commit": ds.get("commit"),
        "license": ds.get("license"),
        "evidence_type": ds.get("evidence_type"),
        "case_count": len(cases),
        "verification_status": VERIFICATION_STATUS,
        "classification_counts": {CLASS_APPROX: len(entries)},
        "primary_usability": "PARTIAL_L0_APPROX_RDC_PLUS_FUTURE_3D_PEEC_REFERENCE",
        "usable_for": [U_RDC_APPROX, U_FUTURE_PEEC, U_TREND],
        "not_usable_for": GLOBAL_NOT_USABLE_FOR
        + ["L0_OR_L1_AC_LOSS_VALIDATION", "L0_INDUCTANCE_VALIDATION", "VIA_BARREL_RECOMPUTE", "FEM_VALIDATION"],
        "missing_inputs_summary": [
            "via finished diameter, effective barrel length and via count on the DC path (only 25 um plating and a single-via reference R are given)",
            "exact upstream spiral layout / inner-window convention / leads / layer transitions / corner geometry (manifest gives shape, outer size, turns, w, s, layers)",
            "dielectric gaps conflict between README (180/120/260/120/260/120/180 um) and results.json meta (130/260/130/260/130/260/130 um)",
        ],
        "inputs_context": {
            "layers": n_layers,
            "copper_thickness_um": cu_um[0],
            "copper_rho_20_ohm_m": rho20,
            "alpha_20_per_k": KICAD_ALPHA_20_PER_K,
            "temperature_c": temp_c,
            "via_plating_um": via_plating_um,
            "frequencies_hz": ctx.get("frequencies_hz"),
        },
        "stackup_dielectric_gap_discrepancy": {
            "readme_stated_gaps_um": [180.0, 120.0, 260.0, 120.0, 260.0, 120.0, 180.0],
            "results_meta_gaps_um": meta.get("stackup_dielectric_gaps_um"),
            "affects_dc_trace_approximation": False,
            "note": discrepancy or stackup_readme,
        },
        "via_accounting": {
            "reference_via_barrel_R_mohm": _pos(cases[0].get("via_barrel_R_mohm"), "via_barrel_R_mohm") if cases else None,
            "upstream_n_vias_values": sorted(set(n_vias_vals)),
            "upstream_via_barrels_in_series_values": sorted(set(via_series_vals)),
            "stored_total_minus_trace_over_via_barrel_R_min_max": [min(via_multipliers), max(via_multipliers)] if via_multipliers else None,
            "note": (
                "In the wrapped upstream results every case stores R_dc_pred_plus_vias - R_dc_pred = 1.0 x via_barrel_R, "
                "while the same cases list n_vias=9 and via_barrels_in_series=7. The DC-path via count is therefore ambiguous; "
                "the L0 trace approximation is compared with traces-only R_dc_pred and with FastHenry R_dc_fh (which includes vias)."
            ),
        },
        "l0_approx_trace_rdc": {
            "status": "APPROXIMATE_L0_NOT_VALIDATION",
            "n_cases": len(entries),
            "formula_rect": "L_layer = 4*N*(S - w - (w+s)*(N-1))",
            "formula_circle": "L_layer = pi*N*(D - w - (w+s)*(N-1))",
            "resistance_formula": "R_dc_trace = rho(T) * layers * L_layer / (w * t_cu); rho from analytical.conductor.copper_resistivity, R from foil_dc_resistance",
            "assumptions": [
                "ideal uniform-pitch square/rectangular or circular spiral per layer, all 8 layers identical and in series",
                "no leads, inter-layer transitions, vias, corner etching, inner-window offset or skin/proximity effect",
                "comparison vs R_dc_pred_mohm is like-for-like traces-only; comparison vs R_dc_fh_mohm includes the FastHenry via barrels (via share <= ~0.5%)",
            ],
            "vs_jlc_analytic_pred": pred_stats,
            "vs_fasthenry_rdc": fh_stats,
            "by_shape": by_shape,
            "per_case_recompute_location": "cases[].recompute (16 L0_APPROX_RECOMPUTED_RDC entries of this dataset)",
        },
        "ac_reference_available_cases": ac_available,
        "ac_reference_skipped_cases": len(ac_skipped_ids),
        "ac_skipped_case_ids": ac_skipped_ids,
        "notes": [
            "FastHenry 3.0.1 is 3-D magnetoquasistatic PEEC (not FEM, not measurement); values are the repo author's runs and were not re-run here.",
            "L and R_ac are not computed with L0: PM-DOS has no closed-form 3-D spiral inductance and 1-D infinite-foil Dowell is not applicable to air-core multi-layer coplanar spirals.",
            "L0 approximate errors are first-order geometry-idealisation errors, not a validation score; the upstream analytic model itself matches FastHenry R_dc to 0.80% mean abs (source summary).",
        ],
    }
    return summary, entries


def _recompute_p55_row(row: Mapping[str, Any], rho: float) -> dict[str, Any]:
    f = _pos(row.get("freq_hz"), "P55 freq_hz")
    delta_ratio = _pos(row.get("delta_ratio"), "P55 delta_ratio")
    fr_exact = _pos(row.get("fr_exact_fb"), "P55 fr_exact_fb")
    fr_dow_stored = _pos(row.get("fr_dowell_m10"), "P55 fr_dowell_m10")
    fr_m05_stored = row.get("fr_dowell_m05")
    thickness = delta_ratio * skin_depth(f, rho)
    fr_sym = slab_ac_resistance_factor(thickness / 2.0, f, rho_ohm_m=rho, mu_r=1.0)
    fr_dow = dowell_foil_factor(thickness, f, m_layers=1, rho_ohm_m=rho, mu_r=1.0)
    rel_sym = (fr_sym - fr_exact) / fr_exact
    rel_dow = (fr_dow - fr_dow_stored) / fr_dow_stored
    rec: dict[str, Any] = {
        "freq_hz": f,
        "delta_ratio": delta_ratio,
        "thickness_for_delta_m": thickness,
        "fr_symmetric_slab_l0": fr_sym,
        "fr_exact_fb_stored": fr_exact,
        "rel_diff_symmetric_l0_vs_exact_fb": rel_sym,
        "fr_dowell_m1_l0": fr_dow,
        "fr_dowell_m10_stored": fr_dow_stored,
        "rel_diff_dowell_m1_l0_vs_stored": rel_dow,
    }
    if fr_m05_stored is not None:
        rec["fr_dowell_m05_stored"] = _pos(fr_m05_stored, "P55 fr_dowell_m05")
    return rec


def _analyze_p66_p70(ds: Mapping[str, Any], cases: Sequence[Mapping[str, Any]], store: LocalFileStore) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    did = ds["dataset_id"]
    ctx = ds.get("context") or {}
    p55_block = ctx.get("p55_p64") if isinstance(ctx, Mapping) else None
    p55_rows_raw = p55_block.get("p55_analytic") if isinstance(p55_block, Mapping) else None
    if not isinstance(p55_rows_raw, list) or not p55_rows_raw:
        raise ExternalBenchmarkDataError(f"{did}: context.p55_p64.p55_analytic missing")
    rho_ref = KICAD_RHO_20_OHM_M  # h is reconstructed from Delta at this rho; F_R depends only on Delta.
    p55_recomputed = [_recompute_p55_row(r, rho_ref) for r in p55_rows_raw]
    for rec in p55_recomputed:
        if abs(rec["rel_diff_symmetric_l0_vs_exact_fb"]) > P55_MATCH_TOL:
            raise ExternalBenchmarkDataError(
                f"{did}: P55 symmetric slab recomputation at {rec['freq_hz']} Hz differs from stored exact value by "
                f"{rec['rel_diff_symmetric_l0_vs_exact_fb']:.3e} (tol {P55_MATCH_TOL})"
            )
        if abs(rec["rel_diff_dowell_m1_l0_vs_stored"]) > P55_MATCH_TOL:
            raise ExternalBenchmarkDataError(
                f"{did}: P55 Dowell m=1 recomputation at {rec['freq_hz']} Hz differs from stored value by "
                f"{rec['rel_diff_dowell_m1_l0_vs_stored']:.3e} (tol {P55_MATCH_TOL})"
            )
        if rec.get("fr_dowell_m05_stored") is not None:
            if abs(rec["fr_dowell_m05_stored"] - rec["fr_exact_fb_stored"]) > P55_MATCH_TOL * abs(rec["fr_exact_fb_stored"]):
                raise ExternalBenchmarkDataError(f"{did}: P55 stored m=0.5 Dowell and exact_fb values disagree at {rec['freq_hz']} Hz")
    p55_by_freq = {int(round(r["freq_hz"])): r for r in p55_recomputed}
    caveat_blob = " ".join(str(x) for x in ds.get("caveats", []))
    if any(c.get("paper") == "P67" and c.get("metric") == "R_dc" for c in cases):
        if not all(tok in caveat_blob for tok in P67_CAVEAT_TOKENS):
            raise ExternalBenchmarkDataError(f"{did}: P67 geometry caveat tokens not found; cannot justify P67 R_dc approximation")

    entries: list[dict[str, Any]] = []
    p67_recompute: dict[str, Any] | None = None
    for case in cases:
        _check_case_status(case)
        paper = case.get("paper")
        metric = case.get("metric")
        evidence = case.get("evidence_type")
        if paper == "P55":
            fkey = int(round(_pos(case.get("frequency_hz"), f"{case['case_id']}: frequency_hz")))
            if fkey not in p55_by_freq:
                raise ExternalBenchmarkDataError(f"{case['case_id']}: no P55 context row for {fkey} Hz")
            row = p55_by_freq[fkey]
            ref_value = _pos(case.get("reference_value"), f"{case['case_id']}: reference_value")
            rel_ref = (row["fr_symmetric_slab_l0"] - ref_value) / ref_value
            if abs(rel_ref) > P55_MATCH_TOL:
                raise ExternalBenchmarkDataError(
                    f"{case['case_id']}: recomputed symmetric-slab F_R {row['fr_symmetric_slab_l0']!r} != reference {ref_value!r}"
                )
            repo_val = case.get("repo_analytic_engine_value")
            rel_repo = ((row["fr_symmetric_slab_l0"] - float(repo_val)) / float(repo_val) * 100.0) if repo_val is not None else None
            recompute: dict[str, Any] = {
                "kind": "exact_L0_symmetric_slab_factor",
                "approximate": False,
                "validation": False,
                "quantity": "F_R",
                "dimensionless_factor_only": True,
                "formula": "eddy.slab_ac_resistance_factor(h/2, f, rho) with h = delta_ratio * skin_depth(f, rho); equals Re[(z/2)coth(z/2)] for z=(1+j)*delta_ratio",
                "freq_hz": row["freq_hz"],
                "delta_ratio": row["delta_ratio"],
                "thickness_for_delta_m": row["thickness_for_delta_m"],
                "fr_recomputed_l0": row["fr_symmetric_slab_l0"],
                "reference_value": ref_value,
                "rel_diff_vs_reference": rel_ref,
                "repo_analytic_engine_value": repo_val,
                "rel_diff_vs_repo_analytic_engine_pct": rel_repo,
                "dowell_m1_recomputed_l1": row["fr_dowell_m1_l0"],
                "dowell_m10_stored": row["fr_dowell_m10_stored"],
                "dowell_m1_rel_diff_vs_stored": row["rel_diff_dowell_m1_l0_vs_stored"],
            }
            if paper == "P55" and metric == "F_R_sec":
                recompute["note"] = (
                    "reference_value equals the exact 1-D double-sided (m=0.5) F_R at 2 MHz; the repo P-S-P layer-sequence "
                    "value (repo_analytic_engine_value) is a different model and is NOT reproduced by this single-slab check"
                )
            inputs = _inputs(
                geometry="NOT_REQUIRED",
                material="PARTIAL",
                frequency="COMPLETE",
                current="NOT_REQUIRED",
                turns="NOT_REQUIRED",
                length="NOT_REQUIRED",
                temperature="NOT_REQUIRED",
                reference_result="COMPLETE",
            )
            usable = [U_P55_SYM, U_P55_DOW] if metric == "F_R" else [U_P55_SYM]
            entries.append(_case_entry(case, CLASS_EXACT, inputs, usable, recompute=recompute))
        elif paper == "P67" and metric == "R_dc":
            g = P67_GEOMETRY
            rho25 = copper_resistivity(
                g["temperature_c"], rho20_ohm_m=g["rho_20_ohm_m"], alpha20_per_k=g["alpha_20_per_k"]
            )
            length = _spiral_layer_length_m(
                "rect", g["outer_side_m"], g["turns"], g["track_width_m"], g["spacing_m"]
            ) * g["layers"]
            r_ohm = foil_dc_resistance(length, g["track_width_m"], g["copper_thickness_m"], rho_ohm_m=rho25)
            ref_meas = _pos(case.get("reference_value"), f"{case['case_id']}: reference_value")
            fh_val = _pos(case.get("fasthenry_or_fem_value"), f"{case['case_id']}: fasthenry_or_fem_value")
            repo_val = _pos(case.get("repo_analytic_engine_value"), f"{case['case_id']}: repo_analytic_engine_value")
            recompute = {
                "kind": "approximate_L0_spiral_dc_resistance",
                "approximate": True,
                "validation": False,
                "formula": "L = 4*N*(S - w - (w+s)*(N-1)); R_dc = foil_dc_resistance(L, w, t_cu, copper_resistivity(T))",
                "geometry_source": "manifest dataset caveats: 1-layer 17-turn square spiral 51 mm OD, 1 mm w, 0.25 mm s, 140 um Cu; upstream_notes: 25 C IEC 60028 Cu",
                "geometry": g,
                "centerline_length_m": length,
                "rho_ohm_m": rho25,
                "r_dc_l0_ohm": r_ohm,
                "reference_measured_ohm": ref_meas,
                "rel_err_vs_reference_measured_pct": (r_ohm - ref_meas) / ref_meas * 100.0,
                "fasthenry_rdc_ohm": fh_val,
                "rel_err_vs_fasthenry_pct": (r_ohm - fh_val) / fh_val * 100.0,
                "repo_analytic_engine_ohm": repo_val,
                "rel_err_vs_repo_analytic_engine_pct": (r_ohm - repo_val) / repo_val * 100.0,
                "assumptions": [
                    "ideal uniform-pitch square spiral centreline; no terminal leads, etching or via/port geometry",
                    "R_dc is unaffected by the ground plane and skin effect in the 1-D idealisation",
                ],
            }
            p67_recompute = recompute
            inputs = _inputs(
                geometry="COMPLETE",
                material="PARTIAL",
                frequency="COMPLETE",
                current="NOT_REQUIRED",
                turns="COMPLETE",
                length="PARTIAL",
                temperature="PARTIAL",
                reference_result="COMPLETE",
            )
            entries.append(_case_entry(case, CLASS_APPROX, inputs, [U_RDC_APPROX], recompute=recompute))
        else:
            reasons: list[str] = []
            if paper == "P67":
                inputs = _inputs("COMPLETE", "PARTIAL", "COMPLETE", "NOT_REQUIRED", "COMPLETE", "MISSING", "PARTIAL")
                reasons = [R_NOL0, R_3DAC] + ([R_SEC] if evidence == "PAPER_SECONDARY_TRANSCRIPTION" else [])
            elif paper == "P69":
                inputs = _inputs("PARTIAL", "MISSING", "COMPLETE", "NOT_REQUIRED", "COMPLETE", "MISSING", "MISSING")
                if metric == "L":
                    reasons = [R_NOL0, R_MAT, R_SEC]
                else:
                    reasons = [R_3DAC, R_MAT, R_CUR]
            elif paper == "P70":
                inputs = _inputs("MISSING", "MISSING", "COMPLETE", "NOT_REQUIRED", "MISSING", "MISSING", "MISSING")
                reasons = ([R_NOL0] if metric in ("L_p", "L_s", "M") else [R_3DAC]) + [R_GEOM, R_MAT]
            elif paper == "P66":
                inputs = _inputs("MISSING", "MISSING", "COMPLETE", "NOT_REQUIRED", "MISSING", "MISSING", "MISSING")
                reasons = ([R_NOL0] if metric in ("L", "Q") else [R_3DAC]) + [R_GEOM, R_MAT]
            elif paper == "P68":
                inputs = _inputs("MISSING", "MISSING", "COMPLETE", "NOT_REQUIRED", "MISSING", "MISSING", "MISSING")
                reasons = [R_3DAC, R_GEOM, R_MAT]
            elif paper == "P64":
                inputs = _inputs("PARTIAL", "MISSING", "COMPLETE", "MISSING", "COMPLETE", "MISSING", "MISSING")
                reasons = [R_L1MISS, R_NOL0, R_MAT]
            else:
                raise ExternalBenchmarkDataError(f"{case['case_id']}: unsupported paper {paper!r} in {did}")
            entries.append(_case_entry(case, CLASS_NOT_COMPUTABLE, inputs, [U_TREND], reasons=reasons))

    evidence_counts = dict(sorted(Counter(str(c.get("evidence_type")) for c in cases).items()))
    max_sym = max(abs(r["rel_diff_symmetric_l0_vs_exact_fb"]) for r in p55_recomputed)
    max_dow = max(abs(r["rel_diff_dowell_m1_l0_vs_stored"]) for r in p55_recomputed)
    counts = Counter(e["classification"] for e in entries)
    summary: dict[str, Any] = {
        "dataset_id": did,
        "title": ds.get("title"),
        "source_repo": ds.get("source_repo"),
        "commit": ds.get("commit"),
        "license": ds.get("license"),
        "evidence_type": ds.get("evidence_type"),
        "case_count": len(cases),
        "evidence_type_counts": evidence_counts,
        "verification_status": VERIFICATION_STATUS,
        "classification_counts": dict(counts),
        "primary_usability": "MIXED_EXACT_L0_FACTOR_PLUS_APPROX_RDC_PLUS_SECONDARY_TREND_REFERENCE",
        "usable_for": [U_P55_SYM, U_P55_DOW, U_RDC_APPROX, U_TREND],
        "not_usable_for": GLOBAL_NOT_USABLE_FOR + ["L0_3D_INDUCTANCE_VALIDATION", "L0_OR_L1_WIDE_TRACE_AC_VALIDATION", "EXPERIMENTAL_VALIDATION"],
        "missing_inputs_summary": [
            "P67/P69/P70/P66/P68 rows are secondary paper transcriptions or repo FastHenry 3.0.1 runs (originals not re-read; paper Cu thickness/rho/temperature often absent)",
            "P69 S1-S5 give d1,d2,N,w,s only (no Cu thickness, stackup, temperature, current); P70/P66/P68 give no conductor geometry at all",
            "P64 has turns and stored ratios only; foil widths, thicknesses and layer currents needed by the L1 sequence model are not in the manifest",
        ],
        "p55_exact_recompute": {
            "status": "EXACT_1D_IDENTITY_NOT_VALIDATION",
            "rho_used_to_reconstruct_h_ohm_m": rho_ref,
            "note": "F_R depends only on Delta = h/delta, so the chosen rho cancels; h = delta_ratio * skin_depth(f, rho); symmetric slab uses eddy.slab_ac_resistance_factor(h/2, f, rho), one-sided m=1 uses dowell_foil_factor(h, f, 1, rho)",
            "n_rows": len(p55_recomputed),
            "max_abs_rel_diff_symmetric_l0_vs_exact_fb": max_sym,
            "max_abs_rel_diff_dowell_m1_l0_vs_stored": max_dow,
            "tolerance": P55_MATCH_TOL,
            "rows": p55_recomputed,
        },
        "p67_rdc_approx": p67_recompute,
        "notes": [
            "The three P55 case rows at 1 MHz, 5 MHz and 2 MHz (P-S-P centre layer reference) are exact 1-D analytical identities; the repo P-S-P layer-model value at 2 MHz is lower than the single-slab reference and is not reproduced here.",
            "P67 R_dc is a secondary transcription of a VNA paper measurement; the +2.47% difference vs the quoted 0.25 ohm is an ideal-spiral approximation result, not a validation claim.",
        ],
    }
    return summary, entries


def _analyze_published(ds: Mapping[str, Any], cases: Sequence[Mapping[str, Any]], store: LocalFileStore) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    did = ds["dataset_id"]
    entries: list[dict[str, Any]] = []
    ouyang_ratios: dict[str, Any] = {}
    spiral_sensitivity: dict[str, Any] | None = None
    for case in cases:
        _check_case_status(case)
        cid = case["case_id"]
        bid = case.get("benchmark_id")
        if bid in ("epc9149", "epc9174"):
            inputs = _inputs("PARTIAL", "PARTIAL", "COMPLETE", "COMPLETE", "MISSING", "MISSING", "MISSING")
            reasons = [R_GEOM, R_LEN, R_MAT, R_SEC]
            entries.append(_case_entry(case, CLASS_NOT_COMPUTABLE, inputs, [U_SYSTEM], reasons=reasons))
        elif isinstance(bid, str) and bid.startswith("ouyang2012"):
            rdc = _pos(case.get("ref_rdc_ohm"), f"{cid}: ref_rdc_ohm")
            rac = _pos(case.get("ref_rac_ohm"), f"{cid}: ref_rac_ohm")
            ouyang_ratios[bid] = {"ref_rdc_ohm": rdc, "ref_rac_ohm": rac, "rac_over_rdc": rac / rdc, "freq_hz": case.get("freq_hz")}
            inputs = _inputs("PARTIAL", "PARTIAL", "COMPLETE", "NOT_REQUIRED", "COMPLETE", "MISSING", "MISSING")
            reasons = [R_LEN, R_GEOM, R_MAT, R_SEC]
            entries.append(_case_entry(case, CLASS_NOT_COMPUTABLE, inputs, [U_TREND], reasons=reasons))
        elif bid == "spiral2l_20mm_5mhz":
            # Show why no unique L0 R_dc is claimed: spiral shape/convention is not recorded.
            outer = _pos(case.get("outer_diameter_m"), f"{cid}: outer_diameter_m")
            turns = _int_ge(case.get("turns_per_layer"), f"{cid}: turns_per_layer", 1)
            layers = _int_ge(case.get("num_layers"), f"{cid}: num_layers", 1)
            width = _pos(case.get("trace_width_m"), f"{cid}: trace_width_m")
            spacing = _nonneg(case.get("trace_spacing_m"), f"{cid}: trace_spacing_m")
            temp_c = _num(case.get("temp_c"), f"{cid}: temp_c")
            oz = _pos(case.get("copper_oz"), f"{cid}: copper_oz")
            t_cu = oz * 35.0e-6  # 1 oz = 35 um convention
            rho = copper_resistivity(temp_c, rho20_ohm_m=KICAD_RHO_20_OHM_M, alpha20_per_k=KICAD_ALPHA_20_PER_K)
            r_sq = foil_dc_resistance(_spiral_layer_length_m("rect", outer, turns, width, spacing) * layers, width, t_cu, rho_ohm_m=rho)
            r_ci = foil_dc_resistance(_spiral_layer_length_m("circle", outer, turns, width, spacing) * layers, width, t_cu, rho_ohm_m=rho)
            ref_rdc = _pos(case.get("ref_rdc_ohm"), f"{cid}: ref_rdc_ohm")
            spiral_sensitivity = {
                "status": CLASS_NOT_COMPUTABLE,
                "reason": "spiral shape (square vs circular) and turn/layer termination convention are not recorded; no unique honest L0 value",
                "assumed_copper_thickness_um": oz * 35.0,
                "rho_ohm_m": rho,
                "square_convention_rdc_ohm": r_sq,
                "square_convention_rel_err_pct": (r_sq - ref_rdc) / ref_rdc * 100.0,
                "circle_convention_rdc_ohm": r_ci,
                "circle_convention_rel_err_pct": (r_ci - ref_rdc) / ref_rdc * 100.0,
                "reference_rdc_ohm": ref_rdc,
                "note": "sensitivity only; the square convention matching the reference must NOT be selected post hoc",
            }
            inputs = _inputs("PARTIAL", "PARTIAL", "COMPLETE", "NOT_REQUIRED", "COMPLETE", "MISSING", "COMPLETE")
            reasons = [R_AMBIG, R_LEN, R_VIA]
            entries.append(_case_entry(case, CLASS_NOT_COMPUTABLE, inputs, [U_TREND], reasons=reasons))
        else:
            raise ExternalBenchmarkDataError(f"{cid}: unknown benchmark_id {bid!r} in {did}")
    counts = Counter(e["classification"] for e in entries)
    summary: dict[str, Any] = {
        "dataset_id": did,
        "title": ds.get("title"),
        "source_repo": ds.get("source_repo"),
        "commit": ds.get("commit"),
        "license": ds.get("license"),
        "evidence_type": ds.get("evidence_type"),
        "case_count": len(cases),
        "verification_status": VERIFICATION_STATUS,
        "classification_counts": dict(counts),
        "primary_usability": "EXTERNAL_TREND_AND_SYSTEM_LEVEL_REFERENCE_ONLY",
        "usable_for": [U_TREND, U_SYSTEM],
        "not_usable_for": GLOBAL_NOT_USABLE_FOR + ["L0_OR_L1_POINTWISE_VALIDATION", "EXPERIMENTAL_VALIDATION"],
        "missing_inputs_summary": [
            "EPC9149/EPC9174: vendor-document secondary estimates excluding proximity/fringing loss; no winding width/length/turns layering, Cu rho/temp or core loss data",
            "Ouyang 2012: secondary 50 kHz impedance-analyzer values; winding sequence and 8:4 turns given but not conductor widths/lengths, primary Cu thickness, temperature or current",
            "spiral2l_20mm_5mhz: secondary FastHenry 3.0.1 values; spiral shape/convention, via plating/barrel length and exact stackup order are not recorded",
        ],
        "ouyang2012_sequence_ratios": ouyang_ratios,
        "spiral2l_geometry_ambiguity_sensitivity": spiral_sensitivity,
        "notes": [
            "Ouyang R_ac/R_dc ratios (non-interleaved 4.92, PSPS 1.49, PSSP 1.63) are external interleaving-trend reference only; no L0/L1 computation attempted because foil widths/lengths/thicknesses are missing.",
            "EPC values are manufacturer-document estimates, not measurements; none of these rows is a substitute for PM-DOS solver validation.",
        ],
    }
    return summary, entries


def _parse_dataset_context_tab(tab: Mapping[str, Any], ctx: Mapping[str, Any], did: str) -> None:
    """Cross-check parsed .tab against optional dataset context fields when present."""
    if "header" in ctx and ctx["header"] != tab["header"]:
        raise ExternalBenchmarkDataError(f"{did}: context.header disagrees with parsed .tab header")
    if "numeric_rows" in ctx and ctx["numeric_rows"] != len(tab["rows"]):
        raise ExternalBenchmarkDataError(f"{did}: context.numeric_rows disagrees with parsed .tab row count")
    if "oz_values" in ctx:
        stored = [float(v) for v in ctx["oz_values"]]
        if sorted(int(v) for v in stored) != tab["oz_values"]:
            raise ExternalBenchmarkDataError(f"{did}: context.oz_values disagree with parsed .tab")
    if "points_per_oz" in ctx and ctx["points_per_oz"] != tab["points_per_oz"]:
        raise ExternalBenchmarkDataError(f"{did}: context.points_per_oz disagrees with parsed .tab")
    grid = tab["frequency_khz_grid"]
    if "frequency_khz_min" in ctx and abs(_num(ctx["frequency_khz_min"], f"{did}: frequency_khz_min") - grid[0]) > 1e-9 * max(1.0, abs(grid[0])):
        raise ExternalBenchmarkDataError(f"{did}: context.frequency_khz_min disagrees with parsed .tab")
    if "frequency_khz_max" in ctx and abs(_num(ctx["frequency_khz_max"], f"{did}: frequency_khz_max") - grid[-1]) > 1e-9 * max(1.0, abs(grid[-1])):
        raise ExternalBenchmarkDataError(f"{did}: context.frequency_khz_max disagrees with parsed .tab")
    for key, pick in (("first_row_loss_w_by_oz", 0), ("last_row_loss_w_by_oz", -1)):
        if key in ctx:
            mapping = ctx[key]
            if not isinstance(mapping, Mapping):
                raise ExternalBenchmarkDataError(f"{did}: context.{key} must be an object")
            for oz, stored in mapping.items():
                if int(oz) not in tab["by_oz"]:
                    raise ExternalBenchmarkDataError(f"{did}: context.{key} lists unknown oz {oz!r}")
                actual = tab["by_oz"][int(oz)][pick]["solid_loss_w"]
                if abs(_num(stored, f"{did}: {key}[{oz}]") - actual) > 1e-9 * max(1.0, abs(actual)):
                    raise ExternalBenchmarkDataError(f"{did}: context.{key}[{oz}] disagrees with parsed .tab ({stored} vs {actual})")


def _analyze_fbw(
    ds: Mapping[str, Any],
    cases: Sequence[Mapping[str, Any]],
    store: LocalFileStore,
    tab: Mapping[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    did = ds["dataset_id"]
    ctx = ds.get("context") or {}
    if not isinstance(ctx, Mapping):
        raise ExternalBenchmarkDataError(f"{did}: context must be an object")
    _parse_dataset_context_tab(tab, ctx, did)

    # Verify every selected manifest case is an exact row of the local .tab.
    rows_by_line = {r["line"]: r for r in tab["rows"]}
    selected_freqs: set[float] = set()
    matched = 0
    for case in cases:
        _check_case_status(case)
        cid = case["case_id"]
        line = _int_ge(case.get("tab_line"), f"{cid}: tab_line", 2)
        if line not in rows_by_line:
            raise ExternalBenchmarkDataError(f"{cid}: tab_line {line} not present in parsed .tab")
        row = rows_by_line[line]
        oz = _pos(case.get("copper_thickness_oz"), f"{cid}: copper_thickness_oz")
        fq = _pos(case.get("frequency_khz"), f"{cid}: frequency_khz")
        loss = _pos(case.get("solid_loss_w"), f"{cid}: solid_loss_w")
        if abs(oz - row["oz"]) > 1e-9:
            raise ExternalBenchmarkDataError(f"{cid}: copper_thickness_oz {oz} != .tab line {line} oz {row['oz']}")
        if abs(fq - row["freq_khz"]) > 1e-9 * max(1.0, abs(fq)):
            raise ExternalBenchmarkDataError(f"{cid}: frequency_khz {fq} != .tab line {line} frequency {row['freq_khz']}")
        if abs(loss - row["solid_loss_w"]) > 1e-9 * max(1.0, abs(loss)):
            raise ExternalBenchmarkDataError(f"{cid}: solid_loss_w {loss} != .tab line {line} value {row['solid_loss_w']}")
        if list(case.get("tab_header", [])) and list(case["tab_header"]) != FBW_TAB_HEADER:
            raise ExternalBenchmarkDataError(f"{cid}: tab_header disagrees with expected {FBW_TAB_HEADER}")
        selected_freqs.add(fq)
        matched += 1

    case_freqs = sorted(selected_freqs) if selected_freqs else [tab["frequency_khz_grid"][0], tab["frequency_khz_grid"][-1]]
    by_oz: list[dict[str, Any]] = []
    for oz, grp in tab["by_oz"].items():
        base = grp[0]
        losses = [r["solid_loss_w"] for r in grp]
        mn = min(grp, key=lambda r: r["solid_loss_w"])
        mx = max(grp, key=lambda r: r["solid_loss_w"])
        fr_map: dict[str, float] = {}
        for fq in case_freqs:
            hit = next((r for r in grp if abs(r["freq_khz"] - fq) <= 1e-9 * max(1.0, abs(fq))), None)
            if hit is None:
                raise ExternalBenchmarkDataError(f"{did}: oz={oz} has no grid point at selected frequency {fq} kHz")
            fr_map[repr(float(fq))] = hit["solid_loss_w"] / base["solid_loss_w"]
        by_oz.append(
            {
                "oz": oz,
                "n_points": len(grp),
                "first_freq_khz": base["freq_khz"],
                "first_loss_w": base["solid_loss_w"],
                "last_freq_khz": grp[-1]["freq_khz"],
                "last_loss_w": grp[-1]["solid_loss_w"],
                "min_loss_w": mn["solid_loss_w"],
                "min_loss_freq_khz": mn["freq_khz"],
                "max_loss_w": mx["solid_loss_w"],
                "max_loss_freq_khz": mx["freq_khz"],
                "fr_vs_first_at_selected_freqs": fr_map,
            }
        )
    all_losses = [r["solid_loss_w"] for r in tab["rows"]]
    tab_scan = {
        "header": tab["header"],
        "numeric_rows": len(tab["rows"]),
        "oz_values": tab["oz_values"],
        "points_per_oz": tab["points_per_oz"],
        "frequency_khz_min": tab["frequency_khz_grid"][0],
        "frequency_khz_max": tab["frequency_khz_grid"][-1],
        "frequency_grid_identical_across_oz": True,
        "frequency_grid_strictly_increasing": True,
        "solid_loss_w_min": min(all_losses),
        "solid_loss_w_max": max(all_losses),
        "selected_case_frequencies_khz": case_freqs,
        "selected_cases_verified_against_tab": matched,
        "by_oz": by_oz,
    }

    winding = "INT (interleaved winding)" if did.endswith("_int") else "FBW (field-balanced winding)"
    entries: list[dict[str, Any]] = []
    for case in cases:
        entries.append(
            _case_entry(
                case,
                CLASS_NOT_COMPUTABLE,
                _inputs("MISSING", "PARTIAL", "COMPLETE", "MISSING", "MISSING", "MISSING", "MISSING"),
                [U_TREND],
                reasons=[R_SOLVER, R_GEOM, R_LEN, R_CUR, R_MAT],
                extra={
                    "winding": case.get("winding"),
                    "reference_point": {
                        "copper_thickness_oz": case.get("copper_thickness_oz"),
                        "frequency_khz": case.get("frequency_khz"),
                        "solid_loss_w": case.get("solid_loss_w"),
                        "tab_line": case.get("tab_line"),
                    },
                },
            )
        )
    counts = Counter(e["classification"] for e in entries)
    summary: dict[str, Any] = {
        "dataset_id": did,
        "title": ds.get("title"),
        "source_repo": ds.get("source_repo"),
        "commit": ds.get("commit"),
        "license": ds.get("license"),
        "evidence_type": ds.get("evidence_type"),
        "case_count": len(cases),
        "verification_status": VERIFICATION_STATUS,
        "classification_counts": dict(counts),
        "primary_usability": "EXTERNAL_TREND_REFERENCE_ONLY_ANSYS_SOLIDLOSS_SWEEP",
        "usable_for": [U_TREND],
        "not_usable_for": GLOBAL_NOT_USABLE_FOR
        + ["DIRECT_COMPARISON_WITH_PM_DOS_3D", "REPRODUCTION_AS_L3_VALIDATION", "POINTWISE_LOSS_OR_RAC_COMPARISON"],
        "missing_inputs_summary": [
            "solver dimensionality and type (2-D/3-D, planar/axisymmetric, eddy-current setup) not documented in data/README.md",
            "winding geometry: conductor width/thickness/length, number of layers and turns, stackup and dielectric thicknesses absent",
            "excitation: current/voltage amplitude, waveform, terminals and boundary conditions absent",
            "mesh/adaptive passes/convergence and material temperature/conductivity absent",
            "only copper weight (integer oz 1-6), frequency (0.2-10000 kHz) and solid_loss_w [W] are provided; loss normalisation is Fr = P(f)/P(first point) in the upstream figure script",
        ],
        "winding": winding,
        "ansys_maxwell_solidloss_sweep_confirmed": True,
        "readme_evidence": {
            "path": FBW_README_REL,
            "sha256_verified": True,
            "quote_prefix": "`ansys_` | ANSYS Maxwell / Simplorer FEA simulations",
            "description_fbw": "FBW winding AC loss vs frequency + copper thickness",
            "description_int": "INT winding AC loss vs frequency + copper thickness",
        },
        "tab_scan": tab_scan,
        "conclusions": {
            "third_party_ansys_output_only": True,
            "pm_dos_solver_run": False,
            "reproducible_as_l3_validation": False,
            "directly_comparable_to_pm_dos_3d": False,
            "usable_only_as_external_trend_reference": True,
            "reason": (
                "The .tab files are third-party ANSYS Maxwell SolidLoss sweep exports for 1-6 oz and 0.2-10000 kHz, "
                "but geometry, excitation, dimensionality, stackup and mesh/convergence are undocumented; no same-geometry "
                "PM-DOS model can be built from the shipped data, so they are trend/order-of-magnitude reference only."
            ),
        },
        "notes": [
            "SolidLoss is absolute winding loss in W (not R_ac); without current and winding length it cannot be converted to R_ac or compared with PM-DOS foil coupons.",
            "At 0.2 kHz the SolidLoss scales almost exactly as 1/oz (P*oz nearly constant), i.e. the sweep changes copper thickness at fixed current/geometry; this is an observation from the table, not a validated scaling rule.",
            "Small low-frequency dips (<0.1%) mean the table is not strictly monotonic at every step; no smoothing or fitting was applied.",
        ],
    }
    return summary, entries


def _analyze_litzgen(ds: Mapping[str, Any], cases: Sequence[Mapping[str, Any]], store: LocalFileStore) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    did = ds["dataset_id"]
    ctx = ds.get("context") or {}
    params = ctx.get("paper_coil_parameters") if isinstance(ctx, Mapping) else None
    if not isinstance(params, Mapping):
        raise ExternalBenchmarkDataError(f"{did}: context.paper_coil_parameters missing")
    entries: list[dict[str, Any]] = []
    for case in cases:
        _check_case_status(case)
        entries.append(
            _case_entry(
                case,
                CLASS_NOT_COMPUTABLE,
                _inputs("PARTIAL", "PARTIAL", "COMPLETE", "NOT_REQUIRED", "COMPLETE", "MISSING", "MISSING"),
                [U_SECONDARY],
                reasons=[R_LITZ, R_LEN, R_MAT, R_SEC],
                extra={"quantity": case.get("quantity")},
            )
        )
    counts = Counter(e["classification"] for e in entries)

    # Internal arithmetic consistency of the secondary table (not a physical validation).
    def _by_quantity(q: str) -> Mapping[str, Any] | None:
        return next((c for c in cases if str(c.get("quantity", "")).lower() == q.lower()), None)

    q_ind = _by_quantity("inductance")
    q_esr = _by_quantity("esr")
    q_q = _by_quantity("q")
    q_band = _by_quantity("esr_frequency_band")
    q_consistency: dict[str, Any] = {}
    reference_values: dict[str, Any] = {}
    if q_ind and q_esr and q_q:
        f = _pos(q_ind.get("frequency_hz"), f"{did}: inductance frequency_hz")
        for label, l_key, r_key, q_key in (
            ("paper_measured", "paper_measured_uh", "paper_measured_mohm", "paper_measured_q"),
            ("paper_hfss", "paper_hfss_uh", "paper_hfss_mohm", "paper_hfss_q"),
            ("litzgen_predicted", "litzgen_predicted_uh", "litzgen_predicted_mohm", "litzgen_predicted_q"),
        ):
            L_uh = _pos(q_ind.get(l_key), f"{did}: {l_key}")
            esr = _pos(q_esr.get(r_key), f"{did}: {r_key}")
            q_rep = _pos(q_q.get(q_key), f"{did}: {q_key}")
            q_calc = 2.0 * math.pi * f * (L_uh * 1e-6) / (esr * 1e-3)
            reference_values[label] = {"L_uh": L_uh, "esr_mohm": esr, "q_reported": q_rep, "freq_hz": f}
            q_consistency[label] = {"q_from_2pi_f_L_over_esr": q_calc, "rel_diff_vs_reported_pct": (q_calc - q_rep) / q_rep * 100.0}
    band_summary: dict[str, Any] = {}
    if q_band:
        m0 = _pos(q_band.get("paper_measured_esr_start_mohm"), "esr band start")
        m1 = _pos(q_band.get("paper_measured_esr_end_mohm"), "esr band end")
        p0 = _pos(q_band.get("litzgen_predicted_esr_start_mohm"), "litzgen band start")
        p1 = _pos(q_band.get("litzgen_predicted_esr_end_mohm"), "litzgen band end")
        band_summary = {
            "frequency_start_hz": q_band.get("frequency_start_hz"),
            "frequency_end_hz": q_band.get("frequency_end_hz"),
            "paper_measured_change_pct_recomputed": (m1 - m0) / m0 * 100.0,
            "paper_measured_change_pct_stated": q_band.get("paper_measured_change_pct"),
            "litzgen_predicted_change_pct_recomputed": (p1 - p0) / p0 * 100.0,
            "litzgen_predicted_change_pct_stated": q_band.get("litzgen_predicted_change_pct"),
        }
    via_case = next((c for c in cases if c.get("record_type") == "via_barrel_model_parameter"), None)
    via_summary = None
    if via_case is not None:
        via_summary = {
            "resistance_per_via_mohm": via_case.get("resistance_per_via_mohm"),
            "evidence_type": "THIRD_PARTY_MODEL_VALUE",
            "source_row_text": via_case.get("source_row_text"),
            "l0_recompute_status": CLASS_NOT_COMPUTABLE,
            "missing_inputs": ["via_finished_diameter_vs_drill_convention", "per_via_barrel_length", "skin_correction_definition"],
            "reason": "third-party value includes a Dowell foil skin correction at 6.78 MHz; drill vs finished diameter and per-via barrel length are not stated, so a DC L0 barrel formula cannot reproduce it honestly",
        }

    summary: dict[str, Any] = {
        "dataset_id": did,
        "title": ds.get("title"),
        "source_repo": ds.get("source_repo"),
        "commit": ds.get("commit"),
        "license": ds.get("license"),
        "evidence_type": ds.get("evidence_type"),
        "case_count": len(cases),
        "verification_status": VERIFICATION_STATUS,
        "classification_counts": dict(counts),
        "primary_usability": "EXTERNAL_SECONDARY_REFERENCE_ONLY_MULTISTRAND_PCB_LITZ",
        "usable_for": [U_SECONDARY],
        "not_usable_for": GLOBAL_NOT_USABLE_FOR
        + ["L0_OR_L1_FOIL_COUPON_VALIDATION", "FEMM_2D_SINGLE_FOIL_COMPARISON", "PRIMARY_MEASUREMENT_EVIDENCE"],
        "missing_inputs_summary": [
            "values are secondary citations of Kale & Wicht (WPTCE 2026) via LitzGen docs; paper not re-read and raw measurement/HFSS files not present",
            "copper temperature/resistivity, current level, and full 4x4 strand routing / 944-via layout are not in the manifest; turn_gap is null",
            "third-party LitzGen model couples 3-D PEEC with axisymmetric eddy current and a skin-corrected via barrel model; not reproducible with L0/L1",
        ],
        "paper_coil_parameters": {
            "d_out_mm": params.get("d_out"),
            "d_in_mm": params.get("d_in"),
            "n_turns": params.get("n_turns"),
            "n_cols": params.get("n_cols"),
            "strand_width_mm": params.get("strand_width"),
            "strand_gap_mm": params.get("strand_gap"),
            "stackup": params.get("stackup"),
            "via": params.get("via"),
            "paper_reports_vias": 1140,
            "litzgen_generated_vias": 944,
            "turn_gap": params.get("turn_gap"),
        },
        "reference_values": reference_values,
        "q_internal_consistency": q_consistency,
        "esr_frequency_band": band_summary,
        "via_barrel_model": via_summary,
        "conclusions": {
            "l0_recomputable": False,
            "reason": "4-layer 4x4-strand PCB Litz coil with 944 blind/buried microvias at 6.78 MHz; geometry/multi-strand current sharing and self-resonance are outside L0/L1 foil formulas, and the values are secondary transcriptions",
        },
        "notes": [
            "Q consistency (2*pi*f*L/ESR vs reported Q) is an arithmetic check of the secondary table only, not a physical validation.",
            "Measured ESR rises +59% across 6.4-7.2 MHz while the quasi-static third-party model rises only +6%; the repo points to capacitive/self-resonance effects beyond quasi-static models.",
        ],
    }
    return summary, entries


def _analyze_pyetk(ds: Mapping[str, Any], cases: Sequence[Mapping[str, Any]], store: LocalFileStore) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    did = ds["dataset_id"]
    entries: list[dict[str, Any]] = []
    configs: list[dict[str, Any]] = []
    assertion: dict[str, Any] | None = None
    for case in cases:
        _check_case_status(case)
        cid = case["case_id"]
        if case.get("record_type") == "solver_input_config_reference":
            layers = case.get("layer_summary")
            if not isinstance(layers, list) or not layers:
                raise ExternalBenchmarkDataError(f"{cid}: layer_summary missing")
            total_turns = sum(_int_ge(l.get("turns"), f"{cid}: turns", 1) for l in layers)
            setup = case.get("analysis_setup") or {}
            sweep = setup.get("frequency_sweep") or {} if isinstance(setup, Mapping) else {}
            circuit = case.get("circuit") or {}
            excitation = circuit.get("excitation") if isinstance(circuit, Mapping) else None
            configs.append(
                {
                    "case_id": cid,
                    "core_model": (case.get("core") or {}).get("model"),
                    "core_material": (case.get("core") or {}).get("material"),
                    "num_layers": case.get("num_layers"),
                    "total_turns": total_turns,
                    "layer_widths_mm": sorted({l.get("width_mm") for l in layers}),
                    "layer_heights_mm": sorted({l.get("height_mm") for l in layers}),
                    "turns_spacing_mm": sorted({l.get("turns_distance_mm") for l in layers}),
                    "copper_conductivity_s_per_m": case.get("copper_conductivity_s_per_m"),
                    "excitation": excitation,
                    "frequency_start_hz": sweep.get("start_frequency"),
                    "frequency_stop_hz": sweep.get("stop_frequency"),
                    "frequency_samples": sweep.get("samples"),
                    "adaptive_frequency_hz": setup.get("adaptive_frequency"),
                    "number_passes": setup.get("number_passes"),
                    "percentage_error": setup.get("percentage_error"),
                    "solved_results_in_manifest": False,
                }
            )
            entries.append(
                _case_entry(
                    case,
                    CLASS_INPUT_ONLY,
                    _inputs("COMPLETE", "COMPLETE", "COMPLETE", "PARTIAL", "COMPLETE", "PARTIAL", "MISSING", "MISSING"),
                    [U_TEMPLATE],
                    reasons=[R_RESULT, R_MAT, R_UNIT],
                )
            )
        elif case.get("record_type") == "unit_test_expected_geometry_value":
            assertion = {
                "case_id": cid,
                "related_config": case.get("related_config"),
                "expected_winding_volume": case.get("expected_winding_volume"),
                "tolerance_expression": case.get("tolerance_expression"),
                "unit_note": case.get("unit_note"),
                "l0_recompute_status": CLASS_NOT_COMPUTABLE,
            }
            entries.append(
                _case_entry(
                    case,
                    CLASS_NOT_COMPUTABLE,
                    _inputs("PARTIAL", "NOT_REQUIRED", "NOT_REQUIRED", "NOT_REQUIRED", "COMPLETE", "MISSING", "NOT_REQUIRED", "PARTIAL"),
                    [U_GEOM_SANITY],
                    reasons=[R_UNIT, R_NOL0],
                )
            )
        else:
            raise ExternalBenchmarkDataError(f"{cid}: unsupported record_type {case.get('record_type')!r} in {did}")
    counts = Counter(e["classification"] for e in entries)
    summary: dict[str, Any] = {
        "dataset_id": did,
        "title": ds.get("title"),
        "source_repo": ds.get("source_repo"),
        "commit": ds.get("commit"),
        "license": ds.get("license"),
        "evidence_type": ds.get("evidence_type"),
        "case_count": len(cases),
        "verification_status": VERIFICATION_STATUS,
        "classification_counts": dict(counts),
        "primary_usability": "SOLVER_INPUT_TEMPLATE_ONLY_NO_REFERENCE_RESULT",
        "usable_for": [U_TEMPLATE, U_GEOM_SANITY],
        "not_usable_for": GLOBAL_NOT_USABLE_FOR + ["ANY_MODEL_VALIDATION_OR_CALIBRATION", "L0_OR_L1_LOSS_COMPARISON"],
        "missing_inputs_summary": [
            "no solved fields, losses, inductance, impedance or temperature rise are shipped in the repository fixtures",
            "units (mm, Hz, S/m) follow PyETK conventions but are not restated inside the JSON fields; running requires Ansys AEDT/PyETK",
            "expected winding volume 28.413999191615822 has no stated unit (likely mm^3) and PM-DOS has no equivalent winding-volume formula",
        ],
        "configs": configs,
        "unit_test_assertion": assertion,
        "conclusions": {
            "reference_results_present": False,
            "usable_as_validation_data": False,
            "usable_as_maxwell3d_input_template": True,
            "reason": "3 planar-transformer solver input configs + 1 geometry-unit-test assertion; no expected physical result to compare with PM-DOS",
        },
        "notes": [
            "The repository's whole-model Maxwell3D tests use a non-planar RM wound fixture; these planar configs are inputs only.",
            "Copper conductivity is 58 MS/m; align with PM-DOS rho=1.724e-8 ohm*m (58.0046 MS/m) before any future comparison.",
        ],
    }
    return summary, entries


# ---------------------------------------------------------------------------
# Cross-dataset assembly
# ---------------------------------------------------------------------------


def _fbw_cross_comparison(ds_summaries: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    fbw = ds_summaries.get("fbw_open_ansys_fr_vs_freq_fbw")
    intl = ds_summaries.get("fbw_open_ansys_fr_vs_freq_int")
    if not fbw or not intl:
        return None
    fbw_by_oz = {r["oz"]: r for r in fbw["tab_scan"]["by_oz"]}
    int_by_oz = {r["oz"]: r for r in intl["tab_scan"]["by_oz"]}
    freqs = fbw["tab_scan"]["selected_case_frequencies_khz"]
    rows: list[dict[str, Any]] = []
    base_ratios: list[float] = []
    for oz in sorted(set(fbw_by_oz) & set(int_by_oz)):
        a, b = fbw_by_oz[oz], int_by_oz[oz]
        ratios: dict[str, float] = {}
        for fq in freqs:
            key = repr(float(fq))
            if key in a["fr_vs_first_at_selected_freqs"] and key in b["fr_vs_first_at_selected_freqs"]:
                p_fbw = a["first_loss_w"] * a["fr_vs_first_at_selected_freqs"][key]
                p_int = b["first_loss_w"] * b["fr_vs_first_at_selected_freqs"][key]
                ratios[key] = p_int / p_fbw
        if freqs:
            base_ratios.append(ratios[repr(float(freqs[0]))])
        rows.append(
            {
                "oz": oz,
                "first_loss_w_fbw": a["first_loss_w"],
                "first_loss_w_int": b["first_loss_w"],
                "int_over_fbw_loss_ratio_at_selected_freqs": ratios,
            }
        )
    out: dict[str, Any] = {
        "selected_case_frequencies_khz": freqs,
        "by_oz": rows,
        "low_frequency_int_over_fbw_ratio_min": min(base_ratios) if base_ratios else None,
        "low_frequency_int_over_fbw_ratio_max": max(base_ratios) if base_ratios else None,
        "observation": (
            "At the first frequency (0.2 kHz) the INT table is a near-constant factor above FBW across oz, which suggests the two "
            "winding models differ in DC conductor geometry/series turns (undocumented); absolute cross-winding ratios are therefore "
            "not like-for-like either. Only within-table frequency/copper-weight trends and the qualitative relative shift with "
            "frequency are usable as external trend reference."
        ),
    }
    return out


def _validation_alignment(entries: Sequence[Mapping[str, Any]], datasets: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    def _count(pred) -> int:
        return sum(1 for e in entries if pred(e))

    return [
        {
            "pm_dos_capability": "L0_conductor_R_dc (foil + spiral-length approximation)",
            "tier": "L0",
            "usable_external_cases": _count(lambda e: U_RDC_APPROX in e["usable_for"]),
            "how_usable": "16 JLCPCB 8-layer spiral traces (ideal uniform-pitch length + foil_dc_resistance) and 1 P67 single-layer square spiral; approximate geometry check only",
            "limits": "no via barrels (diameter/barrel length missing); ideal length ignores leads/transitions/etching; errors are idealisation errors, not validation of external data",
        },
        {
            "pm_dos_capability": "L0_symmetric_slab_F_R and L1_Dowell_m1_factor",
            "tier": "L0/L1",
            "usable_external_cases": _count(lambda e: CLASS_EXACT == e["classification"]),
            "how_usable": "3 P55 exact 1-D rows (1 MHz, 5 MHz, 2 MHz centre-layer reference) reproduce to machine precision via eddy.slab_ac_resistance_factor(h/2,f,rho); 4 P55 context rows also reproduce Dowell m=1 via dowell_foil_factor",
            "limits": "dimensionless closed-form identity only; no absolute R_ac/loss (no thickness/width/length/current); not experimental evidence",
        },
        {
            "pm_dos_capability": "L1_Dowell multi-layer / arbitrary layer sequence",
            "tier": "L1",
            "usable_external_cases": 0,
            "how_usable": "none pointwise; P64 layer-sequence ratio and FBW vs INT interleaving trend are reference-only motivation",
            "limits": "P64 lacks foil widths/thicknesses/layer currents in the manifest; FBW lacks geometry/current/dimension; kicad multi-layer spirals are 3-D PEEC with AC skipped or known 1-D failure",
        },
        {
            "pm_dos_capability": "L2_FEMM_2D_DC_current_flow_and_via_crowding",
            "tier": "L2",
            "usable_external_cases": 0,
            "how_usable": "none: planar3d contains no qualifying PCB-via 3-D FEM or measured via current-crowding dataset",
            "limits": "litzgen 0.83 mOhm/via is a third-party model value with skin correction, not crowding data; JLC via geometry missing",
        },
        {
            "pm_dos_capability": "L2_FEMM_2D_AC_single_foil_probe",
            "tier": "L2",
            "usable_external_cases": 0,
            "how_usable": "none same-geometry; kicad P67/P69/P70 AC rows and litzgen ESR are different geometries (spirals/ground plane/Litz) and are external trend/motivation only",
            "limits": "no external single-foil 10x0.5 mm coupon at 0/100/400 kHz; FBW lacks geometry",
        },
        {
            "pm_dos_capability": "L3_Maxwell_3D_eddy_current/3D_winding",
            "tier": "L3",
            "usable_external_cases": 0,
            "how_usable": "none as reproducible validation; FBW-open .tab are third-party ANSYS SolidLoss sweeps with undocumented dimension/stackup/excitation/mesh; PyETK gives input configs only; litzgen values are secondary",
            "limits": "no same-geometry Maxwell 3-D benchmark with settings/mesh/convergence; do not label any of these as L3 validation",
        },
        {
            "pm_dos_capability": "L4_experiment",
            "tier": "L4",
            "usable_external_cases": 0,
            "how_usable": "secondary citations only: litzgen ESR/L/Q table (paper + HFSS + third-party model), P67 VNA / Ouyang 2012 impedance-analyzer transcriptions",
            "limits": "no primary raw measurement files; values remain UNVERIFIED_EXTERNAL_REFERENCE",
        },
        {
            "pm_dos_capability": "Future_FastHenry_3D_PEEC_crosscheck",
            "tier": "future 3-D PEEC (not PM-DOS tier)",
            "usable_external_cases": next(
                (d["case_count"] for d in datasets if d["dataset_id"] == "kicad_pcb_magnetics_jlcpcb_8l_fasthenry"), 0
            ),
            "how_usable": "16 JLCPCB air-core 8-layer spirals (L, R_dc, R_ac at 100 kHz/1 MHz/5 MHz where available) as geometry seeds for an independent 3-D PEEC cross-check after resolving via geometry/stackup discrepancies",
            "limits": "PEEC not FEM/measurement; external values not re-run; not applicable to cores/gaps/core loss",
        },
        {
            "pm_dos_capability": "Future_Maxwell_3D_input_template",
            "tier": "future L3 setup",
            "usable_external_cases": sum(1 for e in entries if U_TEMPLATE in e["usable_for"]),
            "how_usable": "PyETK EP20 / EI14 / RM12 planar-rectangular input configs (layers, widths, turns, sweep, conductivity, materials) as a starting point for solver-neutral geometry",
            "limits": "input templates only; units inferred; no solved results; requires explicit PM-DOS solver settings/mesh/convergence before any claim",
        },
    ]


def build_result(
    manifest: Mapping[str, Any],
    *,
    manifest_sha256: str,
    expected_sha256: str | None,
    manifest_label: str,
    store: LocalFileStore,
) -> dict[str, Any]:
    """Build the full assessment dict from a loaded, SHA-verified manifest (pure, read-only)."""
    datasets = manifest.get("datasets")
    cases = manifest.get("cases")
    if not isinstance(datasets, list) or not isinstance(cases, list):
        raise ExternalBenchmarkDataError("manifest must contain 'datasets' and 'cases' lists")
    ds_by_id: dict[str, Mapping[str, Any]] = {}
    for ds in datasets:
        if not isinstance(ds, Mapping) or not isinstance(ds.get("dataset_id"), str):
            raise ExternalBenchmarkDataError("every dataset entry needs a string dataset_id")
        did = ds["dataset_id"]
        if did in ds_by_id:
            raise ExternalBenchmarkDataError(f"duplicate dataset_id {did!r}")
        if did not in KNOWN_DATASETS:
            raise ExternalBenchmarkDataError(f"unrecognized dataset_id {did!r} in manifest")
        ds_by_id[did] = ds
    cases_by_ds: dict[str, list[Mapping[str, Any]]] = {did: [] for did in ds_by_id}
    for c in cases:
        if not isinstance(c, Mapping) or not isinstance(c.get("case_id"), str):
            raise ExternalBenchmarkDataError("every case needs a string case_id")
        did = c.get("dataset_id")
        if did not in cases_by_ds:
            raise ExternalBenchmarkDataError(f"case {c.get('case_id')!r} references unknown dataset_id {did!r}")
        cases_by_ds[did].append(c)
    for did, ds in ds_by_id.items():
        if ds.get("case_count") is not None and ds["case_count"] != len(cases_by_ds[did]):
            raise ExternalBenchmarkDataError(
                f"{did}: dataset.case_count {ds['case_count']} != number of cases {len(cases_by_ds[did])}"
            )

    # FBW auxiliary files (only when needed): README phrases confirm the third-party origin.
    parsed_tabs: dict[str, dict[str, Any]] = {}
    fbw_readme_text = ""
    if "fbw_open_ansys_fr_vs_freq_fbw" in ds_by_id or "fbw_open_ansys_fr_vs_freq_int" in ds_by_id:
        fbw_readme_text = store.read_text(FBW_README_REL)
        required_phrases = (
            "ANSYS Maxwell",
            "`ansys_`",
            "FBW winding AC loss vs frequency + copper thickness",
            "INT winding AC loss vs frequency + copper thickness",
        )
        missing = [p for p in required_phrases if p not in fbw_readme_text]
        if missing:
            raise ExternalBenchmarkDataError(f"FBW-open data_README.md lacks expected phrases: {missing}")
        for did, rel in FBW_TAB_RELS.items():
            if did in ds_by_id:
                parsed_tabs[did] = parse_fbw_tab(store.read_bytes(rel), rel)

    dataset_summaries: list[dict[str, Any]] = []
    all_entries: list[dict[str, Any]] = []
    for ds in datasets:
        did = ds["dataset_id"]
        ds_cases = cases_by_ds[did]
        if did == "kicad_pcb_magnetics_jlcpcb_8l_fasthenry":
            summary, entries = _analyze_jlc(ds, ds_cases, store)
        elif did == "kicad_pcb_magnetics_p66_p70_mhz_validation":
            summary, entries = _analyze_p66_p70(ds, ds_cases, store)
        elif did == "kicad_pcb_magnetics_published_benchmarks":
            summary, entries = _analyze_published(ds, ds_cases, store)
        elif did in FBW_TAB_RELS:
            summary, entries = _analyze_fbw(ds, ds_cases, store, parsed_tabs[did])
        elif did == "litzgen_paper_coil_validation":
            summary, entries = _analyze_litzgen(ds, ds_cases, store)
        elif did == "ansys_pyetk_planar_configs":
            summary, entries = _analyze_pyetk(ds, ds_cases, store)
        else:  # pragma: no cover - guarded above
            raise ExternalBenchmarkDataError(f"no analyzer for dataset_id {did!r}")
        if len(entries) != len(ds_cases):
            raise ExternalBenchmarkDataError(f"{did}: analyzer returned {len(entries)} entries for {len(ds_cases)} cases")
        dataset_summaries.append(summary)
        all_entries.extend(entries)

    if len(all_entries) != len(cases):
        raise ExternalBenchmarkDataError(f"classified {len(all_entries)} cases, expected {len(cases)}")
    if len({e["case_id"] for e in all_entries}) != len(all_entries):
        raise ExternalBenchmarkDataError("duplicate case_id in output")
    if any(e["verification_status"] != VERIFICATION_STATUS for e in all_entries):
        raise ExternalBenchmarkDataError("output case verification_status changed from UNVERIFIED_EXTERNAL_REFERENCE")

    class_counts = Counter(e["classification"] for e in all_entries)
    usable_counts = Counter(code for e in all_entries for code in e["usable_for"])
    reason_counts = Counter(
        code for e in all_entries if e["classification"] == CLASS_NOT_COMPUTABLE for code in e.get("not_computable_reasons", [])
    )
    input_only_reason_counts = Counter(
        code for e in all_entries if e["classification"] == CLASS_INPUT_ONLY for code in e.get("not_computable_reasons", [])
    )
    reason_by_ds: dict[str, dict[str, int]] = {}
    for ds_summary in dataset_summaries:
        did = ds_summary["dataset_id"]
        ds_entries = [e for e in all_entries if e["dataset_id"] == did]
        counter = Counter(
            code for e in ds_entries if e["classification"] == CLASS_NOT_COMPUTABLE for code in e.get("not_computable_reasons", [])
        )
        if counter:
            reason_by_ds[did] = dict(sorted(counter.items(), key=lambda kv: (-kv[1], kv[0])))

    ds_summary_by_id = {s["dataset_id"]: s for s in dataset_summaries}

    # Recompute summaries (references to dataset blocks, compact copies).
    jlc_summary = ds_summary_by_id.get("kicad_pcb_magnetics_jlcpcb_8l_fasthenry")
    p66_summary = ds_summary_by_id.get("kicad_pcb_magnetics_p66_p70_mhz_validation")
    pub_summary = ds_summary_by_id.get("kicad_pcb_magnetics_published_benchmarks")
    recompute_summary: dict[str, Any] = {
        "recomputed_case_count": int(class_counts.get(CLASS_EXACT, 0) + class_counts.get(CLASS_APPROX, 0)),
        "exact_case_count": int(class_counts.get(CLASS_EXACT, 0)),
        "approx_case_count": int(class_counts.get(CLASS_APPROX, 0)),
        "p55_exact_symmetric_slab": (p66_summary or {}).get("p55_exact_recompute"),
        "jlcpcb_trace_rdc_approx": None,
        "p67_rdc_approx": (p66_summary or {}).get("p67_rdc_approx"),
        "spiral2l_ambiguity_sensitivity": None,
    }
    if jlc_summary is not None:
        block = jlc_summary["l0_approx_trace_rdc"]
        recompute_summary["jlcpcb_trace_rdc_approx"] = {
            "status": block["status"],
            "n_cases": block["n_cases"],
            "vs_jlc_analytic_pred": block["vs_jlc_analytic_pred"],
            "vs_fasthenry_rdc": block["vs_fasthenry_rdc"],
            "by_shape": block["by_shape"],
        }
    if pub_summary is not None:
        recompute_summary["spiral2l_ambiguity_sensitivity"] = pub_summary.get("spiral2l_geometry_ambiguity_sensitivity")

    headline: list[str] = [
        f"{len(datasets)} datasets / {len(cases)} cases classified; "
        f"exact L0 factor {class_counts.get(CLASS_EXACT, 0)}, approximate L0 R_dc {class_counts.get(CLASS_APPROX, 0)}, "
        f"not computable with current L0 {class_counts.get(CLASS_NOT_COMPUTABLE, 0)}, input-only {class_counts.get(CLASS_INPUT_ONLY, 0)}.",
        "Only 20/114 cases admit an honest L0 recomputation (3 exact dimensionless P55 F_R identities, 16 approximate JLCPCB trace R_dc + 1 approximate P67 R_dc); none is validation of external data.",
        "FBW-open .tab files are confirmed third-party ANSYS Maxwell SolidLoss sweeps (1-6 oz x 143 frequencies, 0.2-10000 kHz) but lack geometry, excitation, dimension, stackup and mesh; external trend reference only, not L3 validation.",
        "litzgen (4-layer 4x4 PCB Litz, 944 microvias, secondary values) and PyETK (3 input configs + 1 unitless geometry assertion, no solved results) are reference/template only.",
        "No qualifying external dataset was found for PM-DOS L2 DC via-crowding, L2 single-foil AC or L3 Maxwell 3D validation; hardware remains NOT_RELEASED.",
    ]

    source_manifest: dict[str, Any] = {
        "path": manifest_label,
        "sha256": manifest_sha256,
        "expected_sha256": expected_sha256.strip().lower() if expected_sha256 else None,
        "sha256_matches_expected": (manifest_sha256 == expected_sha256.strip().lower()) if expected_sha256 else None,
        "schema_version": manifest.get("schema_version"),
        "manifest_id": manifest.get("manifest_id"),
        "generated_at": manifest.get("generated_at"),
        "retrieved_at": manifest.get("retrieved_at"),
        "dataset_count": len(datasets),
        "case_count": len(cases),
        "manifest_local_file_count": manifest.get("local_file_count"),
        "manifest_local_total_bytes": manifest.get("local_total_bytes"),
        "verified_local_files": store.verified_entries(),
    }

    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "assessment_id": ASSESSMENT_ID,
        "title": "External planar3d reference usability / computability assessment (V0.1.6)",
        "scope": (
            "Read-only classification of the V0.1.5 permissively licensed external planar3d reference manifest against current "
            "PM-DOS L0/L1 formula capabilities, with independent L0 recomputation only where inputs are complete and the formula "
            "is honest; approximate values are explicitly not validation."
        ),
        "source_manifest": source_manifest,
        "evidence_status": {
            "external_reference_status": VERIFICATION_STATUS,
            "all_source_cases_unverified_external_reference": all(
                c.get("verification_status") == VERIFICATION_STATUS for c in cases
            ),
            "source_case_count": len(cases),
            "hardware_status": HARDWARE_STATUS,
            "pm_dos_solver_run": False,
            "network_used": False,
            "source_files_modified": False,
        },
        "vocabulary": {
            "classification": CLASSIFICATIONS,
            "inputs": INPUT_VOCAB,
            "input_fields": INPUT_FIELDS,
            "reason_codes_used": sorted([R_GEOM, R_LEN, R_VIA, R_MAT, R_CUR, R_SOLVER, R_RESULT, R_UNIT, R_AMBIG, R_NOL0, R_3DAC, R_LITZ, R_SEC, R_L1MISS]),
            "usable_for_codes_used": sorted(usable_counts),
        },
        "summary": {
            "dataset_count": len(datasets),
            "case_count": len(cases),
            "classification_counts": {k: int(class_counts.get(k, 0)) for k in (CLASS_EXACT, CLASS_APPROX, CLASS_NOT_COMPUTABLE, CLASS_INPUT_ONLY)},
            "l0_recomputed_case_count": int(class_counts.get(CLASS_EXACT, 0) + class_counts.get(CLASS_APPROX, 0)),
            "exact_factor_case_count": int(class_counts.get(CLASS_EXACT, 0)),
            "approx_rdc_case_count": int(class_counts.get(CLASS_APPROX, 0)),
            "not_computable_reason_counts": dict(sorted(reason_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
            "input_only_reason_counts": dict(sorted(input_only_reason_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
            "not_computable_reason_counts_by_dataset": reason_by_ds,
            "usable_for_counts": dict(sorted(usable_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
            "dataset_primary_usability": {s["dataset_id"]: s["primary_usability"] for s in dataset_summaries},
            "all_external_records_unverified_reference": True,
            "hardware_status": HARDWARE_STATUS,
            "headline": headline,
        },
        "recompute_summary": recompute_summary,
        "fbw_open_cross_winding": _fbw_cross_comparison(ds_summary_by_id),
        "validation_alignment": _validation_alignment(all_entries, dataset_summaries),
        "datasets": dataset_summaries,
        "cases": all_entries,
        "limitations": [
            "This is a formula/input audit only: no FEMM, Maxwell/AEDT, FastHenry, HFSS or LitzGen run was performed; no external value was independently reproduced by its original solver.",
            "L0 R_dc recomputations for the 16 JLCPCB spirals and the P67 row are idealised-geometry approximations (uniform pitch, no leads/vias/corners); reported errors are approximation residuals, not validation scores or pass/fail tolerances.",
            "P55 recomputation is an exact dimensionless 1-D analytical identity; it does not validate any external measurement, solver or absolute loss.",
            "Via barrel resistance cannot be recomputed from the manifest (no finished/drilled diameter or effective barrel length); the upstream JLCPCB stored total adds 1x via_barrel_R while the layout metadata lists 9 vias / 7 in series.",
            "FBW-open tables lack dimensionality, stackup, excitation, winding geometry, mesh and convergence; they cannot be turned into PM-DOS L3 validation or compared pointwise with PM-DOS 3-D results.",
            "Secondary transcriptions (P66-P70, EPC, Ouyang, litzgen) were not re-read against original papers/vendor documents; litzgen ESR frequency-band rise (+59% vs model +6%) suggests self-resonance outside quasi-static models.",
            "P67/P69/P70/P66/P68 rows depend on a third-party repository's analytic/FastHenry runs and transcriptions; no original solver or paper was re-read.",
        ],
        "not_claimed": [
            "That any external reference is verified, converged, reproducible or validated by PM-DOS.",
            "That PM-DOS L0/L1/L2/L3 models agree with any external measurement or 3-D solver.",
            "That any dataset is suitable for training, calibration, surrogate targets or hardware release.",
            "That the FBW-open sweep is a Maxwell 3-D model; its dimensionality is undocumented.",
        ],
        "reproduce": [
            "python scripts/analyze_external_benchmarks_v016.py",
            "python -m unittest tests.test_analyze_external_benchmarks_v016 -v",
        ],
    }
    return result


def run_analysis(
    manifest_path: str | Path = DEFAULT_MANIFEST,
    out_json: str | Path = DEFAULT_OUT_JSON,
    out_md: str | Path = DEFAULT_OUT_MD,
    *,
    expected_sha256: str | None = PINNED_MANIFEST_SHA256,
    max_json_bytes: int = MAX_JSON_BYTES,
    verify_outputs_unchanged_inputs: bool = True,
) -> dict[str, Any]:
    """Load + verify the manifest, build the assessment, atomically write JSON + Markdown."""
    manifest_path = Path(manifest_path)
    out_json = Path(out_json)
    out_md = Path(out_md)
    if not manifest_path.is_file():
        raise FileNotFoundError(f"external benchmark manifest not found: {manifest_path}")
    if out_json.resolve() == out_md.resolve():
        raise ValueError("JSON and Markdown output paths must differ")
    if out_json.resolve() == manifest_path.resolve() or out_md.resolve() == manifest_path.resolve():
        raise ValueError("output paths must not overwrite the source manifest")

    manifest_before = _sha256_hex(manifest_path.read_bytes())
    manifest, digest = load_manifest(manifest_path, expected_sha256=expected_sha256)
    store = LocalFileStore(manifest, manifest_path.parent)
    result = build_result(
        manifest,
        manifest_sha256=digest,
        expected_sha256=expected_sha256,
        manifest_label=_rel_label(manifest_path),
        store=store,
    )
    markdown = build_markdown(result)
    payload = json.dumps(to_jsonable(result), ensure_ascii=False, indent=JSON_INDENT) + "\n"
    size = len(payload.encode("utf-8"))
    if size > max_json_bytes:
        raise ValueError(f"usability JSON would be {size} bytes, above the {max_json_bytes}-byte cap")
    write_json(out_json, result, indent=JSON_INDENT)
    write_text(out_md, markdown)
    actual = out_json.stat().st_size
    if actual > max_json_bytes:
        raise ValueError(f"written usability JSON is {actual} bytes, above the {max_json_bytes}-byte cap")
    if verify_outputs_unchanged_inputs:
        # Read-only guarantee for the pinned inputs actually consumed.
        if _sha256_hex(manifest_path.read_bytes()) != manifest_before:
            raise ExternalBenchmarkDataError("source manifest changed during analysis")
        for entry in store.verified_entries():
            raw = (manifest_path.parent / entry["path"]).read_bytes()
            if _sha256_hex(raw) != entry["sha256"]:
                raise ExternalBenchmarkDataError(f"input file changed during analysis: {entry['path']}")
    return result


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------


def _md_table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[str]:
    out = ["| " + " | ".join(str(h) for h in headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return out


def build_markdown(result: Mapping[str, Any]) -> str:
    src = result["source_manifest"]
    summary = result["summary"]
    rc = result["recompute_summary"]
    ds_by_id = {d["dataset_id"]: d for d in result["datasets"]}
    lines: list[str] = []
    a = lines.append

    a("# 外部平面磁件参考可用性 / 可计算性评估（V0.1.6）")
    a("")
    a(f"> 评估对象：`{src['path']}`（只读；SHA-256 `{src['sha256']}`，与固定值一致：{src['sha256_matches_expected']}）")
    a(f"> 生成脚本：`scripts/analyze_external_benchmarks_v016.py`；机器可读结果：`artifacts/validation/external_benchmark_usability_v016.json`")
    a(f"> 所有外部记录保持 `{VERIFICATION_STATUS}`；硬件 `{HARDWARE_STATUS}`。本评估不运行任何求解器、不联网、不修改输入；近似重算不是验证。")
    a("")
    a("## 0. 结论速览")
    a("")
    cc = summary["classification_counts"]
    a(f"- **{summary['dataset_count']} 个 dataset / {summary['case_count']} 条 case**：`{CLASS_EXACT}` {cc[CLASS_EXACT]}、"
      f"`{CLASS_APPROX}` {cc[CLASS_APPROX]}、`{CLASS_NOT_COMPUTABLE}` {cc[CLASS_NOT_COMPUTABLE]}、"
      f"`{CLASS_INPUT_ONLY}` {cc[CLASS_INPUT_ONLY]}。")
    a(f"- **可复算 {summary['l0_recomputed_case_count']}/{summary['case_count']}**，且全部只是 L0 公式层面的核对或一阶近似，不是对外部数据的验证：")
    p55 = rc.get("p55_exact_symmetric_slab") or {}
    if p55:
        a(f"  - 精确（{cc[CLASS_EXACT]} 条 P55，无量纲 F_R）：`eddy.slab_ac_resistance_factor(h/2, f, rho)` 由已发布 Δ 重建厚度，"
          f"{p55['n_rows']} 个 Δ 点最大相对差 {p55['max_abs_rel_diff_symmetric_l0_vs_exact_fb']:.3e}；"
          f"`dowell_foil_factor(h, f, m=1)` 与已存单面 Dowell 值最大相对差 {p55['max_abs_rel_diff_dowell_m1_l0_vs_stored']:.3e}。仅解析恒等式。")
    jlc = (ds_by_id.get("kicad_pcb_magnetics_jlcpcb_8l_fasthenry") or {}).get("l0_approx_trace_rdc")
    if jlc:
        sp = jlc["vs_jlc_analytic_pred"]; sf = jlc["vs_fasthenry_rdc"]
        a(f"  - 近似（{cc[CLASS_APPROX]} 条，均为走线 R_dc）：16 条 JLC PCB 8 层平面螺旋用理想均匀节距螺旋长度 + `foil_dc_resistance` 重算，"
          f"vs JLC 上游解析预测 mean abs {sp['mean_abs_pct']:.2f}% / max abs {sp['max_abs_pct']:.2f}%（{sp['max_abs_case_id']}）；"
          f"vs FastHenry R_dc（含过孔）mean abs {sf['mean_abs_pct']:.2f}% / max abs {sf['max_abs_pct']:.2f}%（{sf['max_abs_case_id']}）。")
    p67 = rc.get("p67_rdc_approx") or {}
    if p67:
        a(f"  - 近似（1 条 P67 R_dc）：理想单层方形螺旋 L={p67['centerline_length_m']:.3f} m → R_dc={p67['r_dc_l0_ohm']:.5f} Ω，"
          f"vs 实测转述 {p67['reference_measured_ohm']} Ω {_pretty(p67['rel_err_vs_reference_measured_pct'])}%，"
          f"vs FastHenry {p67['fasthenry_rdc_ohm']} Ω {_pretty(p67['rel_err_vs_fasthenry_pct'], 3)}%。")
    a("- **不可独立重算**：过孔桶阻（缺成品孔径/有效桶长，上游记录 `R_dc+via−R_dc` 恒为 1×via R，但布局写 9 孔/7 串联）、3-D 电感、3-D/地平面/共面 AC 电阻、Litz 多股、FBW 损耗、PyETK 输入配置。")
    a("- **FBW-open（48 条）**：`.tab` 确认为第三方 ANSYS Maxwell SolidLoss 扫频输出（1–6 oz × 143 频点，0.2–10000 kHz，各 858 行）；"
      "缺维度/叠层/几何/激励/网格，**仅可作外部趋势参考**，不能直接对比 PM-DOS 3-D 或复现为 L3 验证。")
    a("- **litzgen（5 条）**：4 层 4×4 股 PCB Litz、944 个微过孔，6.78 MHz 实测/HFSS 为二手转述 + 第三方模型值；超出 L0/L1 能力，仅外部参照。")
    a("- **PyETK（4 条）**：3 个 Maxwell 3-D 输入配置 + 1 个未注明单位的 EI 绕组体积单测断言，**无任何求解结果**；仅可作未来输入模板/待确认单位的几何 sanity。")
    a("- **对 PM-DOS 当前能力**：L0 R_dc 只有近似对照（弱）；L1 Dowell 有解析恒等核对但无多层外部真值验证；"
      "L2 2D DC 过孔拥挤、L2 AC 单箔、L3 Maxwell 3D 均无同几何可复现验证数据（见 §7）。")
    a("")

    a("## 1. 校验与分类口径")
    a("")
    a(f"- 主清单 SHA-256 校验通过；共校验并读取 {len(src['verified_local_files'])} 个本地辅助文件（对 `local_files` 中登记的字节数与 SHA-256 逐一核对）：")
    for f in src["verified_local_files"]:
        a(f"  - `{f['path']}`（{f['bytes']} B，`{f['sha256']}`）")
    a(f"- 主清单登记 {src['manifest_local_file_count']} 个本地文件、合计 {src['manifest_local_total_bytes']} B；其余文件本评估未读取。")
    a("- 输入完备性字段：" + "、".join(f"`{k}`" for k in INPUT_FIELDS) + "；取值 `COMPLETE / PARTIAL / MISSING / NOT_REQUIRED`（后者表示该参考量/所尝试重算不需要该项）。")
    a("- 每条 case 的分类：")
    for k, v in result["vocabulary"]["classification"].items():
        a(f"  - `{k}`：{v}")
    a("")

    a("## 2. 分类总表")
    a("")
    rows = []
    for d in result["datasets"]:
        c = d["classification_counts"]
        rows.append([
            f"`{d['dataset_id']}`", d["case_count"], c.get(CLASS_EXACT, 0), c.get(CLASS_APPROX, 0),
            c.get(CLASS_NOT_COMPUTABLE, 0), c.get(CLASS_INPUT_ONLY, 0), f"`{d['primary_usability']}`",
        ])
    lines.extend(_md_table(["dataset", "cases", "exact", "approx", "not_computable", "input_only", "primary usability"], rows))
    a("")
    a("各 dataset 的用途与缺输入（详见 JSON `datasets[]`）：")
    for d in result["datasets"]:
        a(f"- **`{d['dataset_id']}`**（{d['case_count']} 条）— 可用于：{', '.join('`' + u + '`' for u in d['usable_for'])}；"
          f"不可用于：{', '.join('`' + u + '`' for u in d['not_usable_for'])}。")
        for m in d["missing_inputs_summary"]:
            a(f"  - 缺/限制：{m}")
    a("")

    a("## 3. 可复算 case 与误差（近似，不是验证）")
    a("")
    if p55:
        a("### 3.1 精确 L0 公式核对：P55 对称双面 1-D（m=0.5）")
        a("")
        a("公式：`Delta = h/delta`；对称双面 `F_R = Re[(z/2)·coth(z/2)]`，`z=(1+j)Delta`，与 `eddy.slab_ac_resistance_factor(h/2, f, rho)` 恒等；"
          "单面 Dowell m=1 用 `dowell_foil_factor(h, f, 1, rho)`。h 由清单 context 的 `delta_ratio` × `skin_depth(f, rho)` 重建，`rho` 仅用于重建 h 并在 F_R 中消去。")
        a("")
        rows = []
        for r in p55["rows"]:
            rows.append([
                f"{r['freq_hz']/1e6:g} MHz", f"{r['delta_ratio']:.6f}", f"{r['fr_symmetric_slab_l0']:.9f}",
                f"{r['fr_exact_fb_stored']:.9f}", f"{r['rel_diff_symmetric_l0_vs_exact_fb']:.2e}",
                f"{r['fr_dowell_m1_l0']:.9f}", f"{r['fr_dowell_m10_stored']:.9f}", f"{r['rel_diff_dowell_m1_l0_vs_stored']:.2e}",
            ])
        lines.extend(_md_table(["f", "Delta", "F_R sym L0", "F_R exact stored", "rel diff", "Dowell m=1 L0", "Dowell m=1 stored", "rel diff"], rows))
        a("")
        a("- 4 个 Δ 点（0.5/1/2/5 MHz）最大相对差均为机器精度量级；3 条 P55 case（1 MHz、5 MHz、2 MHz 中心层参考）的 `reference_value` 与重算一致。")
        a("- 2 MHz 的 `P55_PSP_Sec_FR_2MHz` 的 `reference_value` 是对称双面精确值 1.02660（已复现），但仓库 P-S-P 层序模型值 1.02072 是另一个模型，"
          "本单层 1-D 核对**不**复现它（需要层序/电流输入，清单未给）。")
        a("- 这是解析恒等式核对，不是实验/求解器验证；无量纲 F_R 可算，但缺厚度/宽度/长度/电流，不能算绝对 R_ac 或损耗。")
        a("")
    if jlc:
        a("### 3.2 JLC PCB 8 层 2 oz 平面螺旋走线 R_dc 近似（16 条）")
        a("")
        a("公式（P = w+s；`rho(T)` 与 `foil_dc_resistance` 均调用 `planarmag.analytical.conductor`）：")
        a("- 矩形/方形（外边长 S）：`L_layer = 4·N·[S − w − P·(N−1)]`")
        a("- 圆形（外径 D）：`L_layer = π·N·[D − w − P·(N−1)]`")
        a("- `R_dc,trace = rho(20 °C) · 8 · L_layer / (w · 70 µm)`")
        a("")
        a("假设：理想均匀节距平面螺旋，8 层相同且串联；**不含**引出线、层间过渡/过孔、拐角蚀刻、内窗偏置、趋肤/邻近效应。"
          "上游 `R_dc_pred_mohm` 仅走线；FastHenry `R_dc_fh_mohm` 含过孔（占比 ≤0.5%）。")
        a("")
        rows = []
        for c in result["cases"]:
            if c["dataset_id"] != "kicad_pcb_magnetics_jlcpcb_8l_fasthenry" or "recompute" not in c:
                continue
            r = c["recompute"]
            rows.append([
                f"`{c['case_id'].split('__', 1)[-1]}`", c.get("shape"), f"{c.get('size_mm'):g}", r["turns_per_layer"],
                f"{r['total_trace_length_m']:.4f}", f"{r['r_dc_trace_l0_mohm']:.2f}", f"{r['r_dc_jlc_analytic_pred_mohm']:.2f}",
                _pretty(r["rel_err_vs_jlc_analytic_pred_pct"], 2), f"{r['r_dc_fasthenry_mohm']:.2f}", _pretty(r["rel_err_vs_fasthenry_rdc_pct"], 2),
            ])
        lines.extend(_md_table(["case", "shape", "size mm", "N/layer", "L_total m", "R_L0 mΩ", "R_pred mΩ", "err vs pred %", "R_FH mΩ", "err vs FH %"], rows))
        a("")
        sp = jlc["vs_jlc_analytic_pred"]; sf = jlc["vs_fasthenry_rdc"]
        a(f"- vs 上游解析预测：mean signed {_pretty(sp['mean_signed_pct'], 2)}%，mean abs {sp['mean_abs_pct']:.2f}%，"
          f"max abs {sp['max_abs_pct']:.2f}%（`{sp['max_abs_case_id']}`）。")
        a(f"- vs FastHenry R_dc：mean signed {_pretty(sf['mean_signed_pct'], 2)}%，mean abs {sf['mean_abs_pct']:.2f}%，"
          f"max abs {sf['max_abs_pct']:.2f}%（`{sf['max_abs_case_id']}`）；圆形的低匝数 lowDCR case 偏差最大（圆形理想长度假设偏短）。")
        for shape in ("rect", "circle"):
            bs = jlc["by_shape"].get(shape)
            if not bs or bs["n"] == 0:
                continue
            a(f"  - {shape}（{bs['n']} 条）：vs pred mean abs {bs['vs_jlc_analytic_pred']['mean_abs_pct']:.2f}% / max {bs['vs_jlc_analytic_pred']['max_abs_pct']:.2f}%；"
              f"vs FH mean abs {bs['vs_fasthenry_rdc']['mean_abs_pct']:.2f}% / max {bs['vs_fasthenry_rdc']['max_abs_pct']:.2f}%。")
        via = ds_by_id["kicad_pcb_magnetics_jlcpcb_8l_fasthenry"].get("via_accounting", {})
        a(f"- **过孔桶阻不可独立重算**：仅有 25 µm 孔铜与单孔参考值 {via.get('reference_via_barrel_R_mohm')} mΩ；"
          f"缺成品孔径、有效桶长；上游 layout metadata 记 `n_vias={via.get('upstream_n_vias_values')}`、`via_barrels_in_series={via.get('upstream_via_barrels_in_series_values')}`，"
          f"但存储的 `R_dc_pred_plus_vias − R_dc_pred` 恒为 {via.get('stored_total_minus_trace_over_via_barrel_R_min_max', [0.0])[0]:.6f}× via_barrel_R。")
        a(f"- 3 条大圆形 case（50/100 mm maxL、100 mm lowDCR）上游未给 AC 结果（manifest 中为 null）；本评估不计算 L 与 R_ac（`NOT_COMPUTABLE_WITH_CURRENT_L0`）。")
        a("- 误差是理想几何近似的残差，不是验证分数；上游自身的解析模型 vs FastHenry R_dc 平均绝对误差 0.80%（README 汇总），本近似误差更大属预期。")
        a("")
    if p67:
        a("### 3.3 P67 单层方形螺旋 R_dc 近似（1 条，二手转述）")
        a("")
        a("- 几何来自清单 dataset caveat（1 层、17 匝方形螺旋、51 mm OD、1 mm 线宽、0.25 mm 间距、140 µm Cu；upstream_notes 标 25 °C IEC 60028 Cu）。")
        a(f"- 理想中心线 L = {p67['centerline_length_m']:.4f} m；rho(25 °C) = {p67['rho_ohm_m']:.8e} Ω·m；R_dc = {p67['r_dc_l0_ohm']:.6f} Ω。")
        a(f"- vs 实测转述 {p67['reference_measured_ohm']} Ω：{_pretty(p67['rel_err_vs_reference_measured_pct'], 2)}%；"
          f"vs FastHenry {p67['fasthenry_rdc_ohm']} Ω：{_pretty(p67['rel_err_vs_fasthenry_pct'], 3)}%；"
          f"vs 仓库解析 {p67['repo_analytic_engine_ohm']} Ω：{_pretty(p67['rel_err_vs_repo_analytic_engine_pct'], 3)}%。")
        a("- 说明：R_dc 不受地平面/趋肤效应影响，单层理想方形螺旋近似在此足够；但该行是论文 VNA 表格的二手转述，未读原论文，且 +2.47% 只是近似残差，不是验证结论。")
        a("")
    sp2 = rc.get("spiral2l_ambiguity_sensitivity")
    if sp2:
        a("### 3.4 明确不计算的几何歧义示例：2 层 20 mm 5 匝螺旋（`spiral2l_20mm_5mhz`）")
        a("")
        a(f"- 状态 `{sp2['status']}`：清单未记螺旋形状（方形或圆形）及层间端接约定，不能选唯一诚实的 L0 值。")
        a(f"- 仅作敏感性展示（2 oz=70 µm、25 °C、2 层）：方形约定 {sp2['square_convention_rdc_ohm']:.5f} Ω（{_pretty(sp2['square_convention_rel_err_pct'], 2)}% vs 参考 {sp2['reference_rdc_ohm']} Ω）；"
          f"圆形约定 {sp2['circle_convention_rdc_ohm']:.5f} Ω（{_pretty(sp2['circle_convention_rel_err_pct'], 2)}%）。")
        a("- 绝不能让“方形恰好接近参考值”反过来作为选择几何约定的依据。")
        a("")

    a("## 4. FBW-open 专项结论（48 条 + 2 个原始 `.tab`）")
    a("")
    fbw = ds_by_id.get("fbw_open_ansys_fr_vs_freq_fbw"); intl = ds_by_id.get("fbw_open_ansys_fr_vs_freq_int")
    if fbw and intl:
        a("确认依据：`planar3d/sources/FBW-open/data_README.md`（已校验哈希）写明 `ansys_` 前缀 = ANSYS Maxwell / Simplorer FEA simulations，"
          "并称 `ansys_fr_vs_freq_fbw.tab` / `ansys_fr_vs_freq_int.tab` 为 FBW / INT winding AC loss vs frequency + copper thickness；"
          "`.tab` 表头逐字为 `\"oz []\"  \"Freq [kHz]\"  \"SolidLoss [W]\"`。两文件均独立解析并与清单 24 个选取点逐行核对一致。")
        a("")
        rows = []
        for d in (fbw, intl):
            t = d["tab_scan"]
            rows.append([
                f"`{d['dataset_id']}`", t["numeric_rows"], f"{t['oz_values'][0]:g}–{t['oz_values'][-1]:g}", t["points_per_oz"],
                f"{t['frequency_khz_min']:g}–{t['frequency_khz_max']:g}", f"{t['solid_loss_w_min']:.4f}–{t['solid_loss_w_max']:.4f}",
                t["selected_cases_verified_against_tab"], d["case_count"],
            ])
        lines.extend(_md_table(["dataset", "rows", "oz", "pts/oz", "freq kHz", "SolidLoss W range", "selected rows verified", "cases"], rows))
        a("")
        freqs = fbw["tab_scan"]["selected_case_frequencies_khz"]
        f_labels = [f"{f:g}" for f in freqs]
        a("各铜重首频点（0.2 kHz）损耗、所选频点归一化 `Fr = P(f)/P(首点)` 与 min/max：")
        a("")
        for label, d in (("FBW", fbw), ("INT", intl)):
            rows = []
            for r in d["tab_scan"]["by_oz"]:
                frs = [f"{r['fr_vs_first_at_selected_freqs'][repr(float(fq))]:.4f}" for fq in freqs]
                rows.append([r["oz"], f"{r['first_loss_w']:.6f}", *frs, f"{r['min_loss_w']:.6f}", f"{r['max_loss_w']:.6f} @ {r['max_loss_freq_khz']:g} kHz"])
            lines.extend(_md_table([f"{label} oz", "P(0.2 kHz) W", *[f"Fr@{x} kHz" for x in f_labels], "min W", "max W @ kHz"], rows))
            a("")
        cross = result.get("fbw_open_cross_winding")
        if cross:
            a(f"跨表观察：首个频点处 `INT/FBW` 损耗比在 1–6 oz 上为 {cross['low_frequency_int_over_fbw_ratio_min']:.4f}–{cross['low_frequency_int_over_fbw_ratio_max']:.4f}（近似常数），"
              "提示两模型直流导体几何/串联匝数可能不同（仓库未说明）；因此绝对跨表比较也非同几何。随频率升高 INT 相对 FBW 的比值显著增大（高频段 INT 损耗更大）。")
            a("")
        a("**缺失维度**（无法从仓库数据补齐）：ANSYS 求解维度/类型（2-D 或 3-D、planar/axisymmetric、涡流设置）、绕组几何（线宽/厚/长/层数/匝数）、"
          "完整叠层/介质、激励（电流/电压幅值、波形、端子、边界）、网格/自适应 pass/收敛、材料温度/电导率、损耗归一化定义（仅上游绘图脚本用 `Fr=P(f)/P(首点)`）。")
        a("")
        a("**结论**：仅可作**外部趋势参考**（损耗随铜厚/频率变化的定性趋势、FBW vs INT 相对变化）；"
          "不能直接与 PM-DOS 3-D 结果逐点对比，不能复现为 PM-DOS L3 验证，不能入训练集。SolidLoss 是绝对损耗 [W]，缺电流与长度无法换算为 R_ac。")
        a("")

    a("## 5. litzgen 专项结论（5 条）")
    a("")
    lz = ds_by_id.get("litzgen_paper_coil_validation")
    if lz:
        p = lz["paper_coil_parameters"]
        a(f"- 对象：{p['d_out_mm']} mm OD / {p['d_in_mm']} mm 内径、{p['n_turns']:g} 匝、{p['n_cols']} 列 × 4 层、股宽 {p['strand_width_mm']} mm / 间隙 {p['strand_gap_mm']} mm、"
          f"4 层 {p['stackup']['copper_thickness']} mm Cu、介质 {p['stackup']['dielectric']} mm；过孔 drill {p['via']['drill']} / pad {p['via']['pad']} / plating {p['via']['plating']} mm；"
          "论文报告 1140 孔，LitzGen 生成 944 个盲/埋孔。")
        a("")
        rows = []
        for label, vals in lz["reference_values"].items():
            q = lz["q_internal_consistency"][label]
            rows.append([label, f"{vals['L_uh']}", f"{vals['esr_mohm']:g}", f"{vals['q_reported']:g}", f"{q['q_from_2pi_f_L_over_esr']:.2f}", _pretty(q["rel_diff_vs_reported_pct"], 2)])
        lines.extend(_md_table(["来源（6.78 MHz）", "L µH", "ESR mΩ", "Q 报告", "2πfL/ESR", "rel diff %"], rows))
        a("")
        b = lz["esr_frequency_band"]
        a(f"- 频带：实测 ESR {b.get('frequency_start_hz', 0)/1e6:g}→{b.get('frequency_end_hz', 0)/1e6:g} MHz 变化 {_pretty(b['paper_measured_change_pct_recomputed'], 1)}%（陈述 {b.get('paper_measured_change_pct_stated')}%）；"
          f"LitzGen 准静态模型 {_pretty(b['litzgen_predicted_change_pct_recomputed'], 1)}%（陈述 {b.get('litzgen_predicted_change_pct_stated')}%）。")
        v = lz["via_barrel_model"]
        a(f"- 单孔值 {v['resistance_per_via_mohm']} mΩ 是第三方模型值（含 Dowell 箔片趋肤修正，6.78 MHz），非实测；drill 与成品孔径约定、单孔桶长缺，`NOT_COMPUTABLE_WITH_CURRENT_L0`。")
        a("- 结论：4 层 4×4 股 PCB Litz + 944 微过孔的实测/HFSS 均为论文表格二手转述，LitzGen 值是第三方模型；ESR 频带 +59% vs 模型 +6% 说明存在自电容/自谐振等准静态外效应。"
          "仅可作**外部参照**（未来若取得原始论文/测量文件可作 L4/3D 对照）；不能当箔片/L0/L1/FEMM 2-D coupon 验证，Q 一致性只是二手表格的算术自洽检查。")
        a("")

    a("## 6. PyETK 专项结论（4 条）")
    a("")
    py = ds_by_id.get("ansys_pyetk_planar_configs")
    if py:
        a("3 个输入配置摘要（`INPUT_ONLY_NO_REFERENCE_RESULT`，无求解结果）：")
        a("")
        rows = []
        for c in py["configs"]:
            rows.append([
                f"`{c['case_id']}`", f"{c['core_model']} / {c['core_material']}", c["num_layers"], c["total_turns"],
                "/".join(str(x) for x in c["layer_widths_mm"]), "/".join(str(x) for x in c["layer_heights_mm"]),
                f"{c['frequency_start_hz']:g}–{c['frequency_stop_hz']:g} Hz × {c['frequency_samples']}",
                c["number_passes"], c["percentage_error"], c["copper_conductivity_s_per_m"],
            ])
        lines.extend(_md_table(["case", "core/material", "layers", "turns", "widths mm", "heights mm", "sweep", "passes", "err %", "sigma S/m"], rows))
        a("")
        ast = py.get("unit_test_assertion") or {}
        a(f"- 单测断言 `{ast.get('case_id')}`：EI planar 配置 `winding.volume = {ast.get('expected_winding_volume')}`，"
          f"容差 `{ast.get('tolerance_expression')}`；{ast.get('unit_note')} → `NOT_COMPUTABLE_WITH_CURRENT_L0`。")
        a("- 3 个配置只有输入（层宽/厚/匝数/间距、磁芯尺寸与材料、电压激励、扫频/自适应设置、58 MS/m 铜、3F3/3C90 等）；"
          "仓库无任何已求解场/损耗/电感/阻抗结果，需 AEDT/PyETK 才能运行。单位（mm/Hz/S/m）来自约定而非 JSON 字段自述。")
        a("- 结论：`INPUT_ONLY_NO_REFERENCE_RESULT`（配置）+ `NOT_COMPUTABLE_WITH_CURRENT_L0`（体积断言）；仅可作未来 Maxwell 3-D 输入模板/单位确认后的几何 sanity，**不能作任何验证数值**。")
        a("")

    a("## 7. 与 PM-DOS L0–L4 能力对齐")
    a("")
    rows = []
    for v in result["validation_alignment"]:
        rows.append([f"`{v['pm_dos_capability']}`", v["tier"], v["usable_external_cases"], v["how_usable"], v["limits"]])
    lines.extend(_md_table(["PM-DOS 能力", "层级", "可用外部 case 数", "用途", "边界/局限"], rows))
    a("")
    a("说明：“可用外部 case 数”只是计数与用途，不代表误差门槛通过或验证成立；`L0/L1/L2/L3/L4` 证据层级不因外部数据自动扩展。")
    a("")

    a("## 8. 不可计算原因汇总")
    a("")
    rc_counts = summary["not_computable_reason_counts"]
    rows = [[f"`{k}`", v] for k, v in rc_counts.items()]
    lines.extend(_md_table(["reason code", "case count (multi-label, NOT_COMPUTABLE cases only)"], rows))
    a("")
    io_rc = summary.get("input_only_reason_counts") or {}
    if io_rc:
        a("`INPUT_ONLY_NO_REFERENCE_RESULT`（3 条 PyETK 输入配置，不计入上表）：" + "、".join(f"`{k}`×{v}" for k, v in io_rc.items()) + "。")
        a("")
    for did, counter in summary["not_computable_reason_counts_by_dataset"].items():
        a(f"- `{did}`：" + "、".join(f"`{k}`×{v}" for k, v in counter.items()))
    a("")
    a("主要不可计算原因：① FBW 48 条只有铜重/频率/SolidLoss，无几何/激励/维度/网格；② P66–P70 多为二手论文/FastHenry 转述或缺少 Cu 厚度、几何、温度、电流；"
      "③ JLC 的 L / R_ac / 过孔桶阻超出 L0 能力或缺过孔直径/桶长；④ litzgen 为多股 Litz + 944 微过孔且为二手值；⑤ published 6 条只有系统级/二手值或缺几何；⑥ PyETK 无求解结果。")
    a("")

    a("## 9. 限制与不声称")
    a("")
    for lim in result["limitations"]:
        a(f"- {lim}")
    a("")
    a("**不声称**：")
    for nc in result["not_claimed"]:
        a(f"- {nc}")
    a("")

    a("## 10. 复现")
    a("")
    a("```powershell")
    for cmd in result["reproduce"]:
        a(cmd)
    a("```")
    a("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only usability/computability assessment of planar3d_benchmarks_v015.json against current PM-DOS L0/L1 formulas. "
            "Verifies the pinned manifest SHA-256, runs no solver, uses no network and writes compact JSON + Markdown artifacts."
        )
    )
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST), help="source manifest JSON (read-only)")
    parser.add_argument("--out", default=str(DEFAULT_OUT_JSON), help="output usability JSON path")
    parser.add_argument("--md", default=str(DEFAULT_OUT_MD), help="output usability Markdown path")
    parser.add_argument(
        "--expected-sha256",
        default=PINNED_MANIFEST_SHA256,
        help="expected SHA-256 of the source manifest (default: pinned V0.1.5 manifest hash)",
    )
    parser.add_argument("--no-sha-check", action="store_true", help="skip the manifest SHA-256 pin (NOT for the delivered artifact)")
    args = parser.parse_args(argv)
    expected = None if args.no_sha_check else args.expected_sha256
    try:
        result = run_analysis(args.manifest, args.out, args.md, expected_sha256=expected)
    except (FileNotFoundError, ExternalBenchmarkDataError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    s = result["summary"]
    cc = s["classification_counts"]
    print(f"classified {s['case_count']} cases in {s['dataset_count']} datasets: {cc}")
    print(f"recomputed L0 cases: {s['l0_recomputed_case_count']} (exact {s['exact_factor_case_count']}, approx R_dc {s['approx_rdc_case_count']})")
    print(f"not computable reasons: {s['not_computable_reason_counts']}")
    print(f"wrote {args.out} ({Path(args.out).stat().st_size} bytes) and {args.md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
