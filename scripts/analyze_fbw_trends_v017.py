#!/usr/bin/env python
"""Offline trend / usability analysis of the FBW-open ANSYS SolidLoss sweeps (V0.1.7).

Scope
-----
Read-only, offline analysis of the MIT-licensed ``woutershans/FBW-open`` tables
already collected in ``datasets/external/planar3d_benchmarks_v015.json``:

* ``datasets/external/planar3d/sources/FBW-open/ansys_fr_vs_freq_fbw.tab``
* ``datasets/external/planar3d/sources/FBW-open/ansys_fr_vs_freq_int.tab``
* ``datasets/external/planar3d/sources/FBW-open/data_README.md``

The script:

1. verifies the SHA-256 of the pinned manifest, both raw ``.tab`` files and the
   upstream README against manifest entries *and* pinned hashes, then verifies
   the manifest contexts and all 48 selected structured cases against the raw
   rows;
2. independently parses the two 6 oz x 143 frequency (0.2-10000 kHz) tables and
   checks counts, missing/non-finite/duplicate cells, frequency-grid monotonicity
   and grid irregularities;
3. quantifies frequency behaviour (low-frequency dip, band power-law fits and
   high-frequency slopes), copper-weight behaviour (inverse-thickness scaling,
   normalized rise, best-oz transitions, 10 MHz plateau/outlier), and the
   ``INT/FBW`` loss ratio (including the V0.1.6 observation at 0.2 kHz);
4. compares only *dimensionless shape / ordinal trends* with the existing 1-D
   Dowell foil factor and symmetric-slab factor (``dowell_foil_factor`` /
   ``slab_ac_resistance_factor``);
5. separates direct data observations, interpretation assumptions and
   undecidable questions.

What this script does NOT do
---------------------------
* No solver (Maxwell/AEDT, FEMM, FastHenry, ...), no network, no input writes.
* It does NOT validate, reproduce or calibrate any Maxwell/FEMM/L3 model and does
  NOT treat the external data as a PM-DOS validation result.  The upstream
  README gives no solver dimensionality, excitation, current, geometry, stackup,
  layer count, mesh/convergence or temperature.  No missing geometry or
  excitation value is inferred or filled in (no oz -> micrometre conversion, no
  mapping of frequency to skin-depth ratio, no layer count).
* Every external record stays ``UNVERIFIED_EXTERNAL_REFERENCE``; hardware stays
  ``NOT_RELEASED``.  The 1-D comparison is qualitative trend context only.

Outputs (compact JSON < 200 KB, deterministic):
    artifacts/validation/fbw_external_trends_v017.json
    artifacts/validation/fbw_external_trends_v017.md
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

from planarmag.analytical.conductor import skin_depth  # noqa: E402
from planarmag.analytical.eddy import slab_ac_resistance_factor  # noqa: E402
from planarmag.core.constants import COPPER_RHO_20_OHM_M  # noqa: E402
from planarmag.core.io import to_jsonable, write_json, write_text  # noqa: E402
from planarmag.solvers.dowell.engine import dowell_foil_factor  # noqa: E402

SCHEMA_VERSION = "fbw-external-trends-v017"
ANALYSIS_ID = "fbw_external_trends_v017"
SOURCE_SCHEMA_VERSION = "planar3d-benchmarks-v015"
SOURCE_REL_PATH = "datasets/external/planar3d_benchmarks_v015.json"

# Hashes of the pinned V0.1.5 external-reference inputs (verified read-only).
PINNED_MANIFEST_SHA256 = "1f44ebd08c3238b07c2142ce13da2088bf6b3d466ea225aa6fe2384d548705a7"
PINNED_TAB_SHA256 = {
    "FBW": "28bda646353182b808053436adf2d4efd58626f233f46921172360e786c080f5",
    "INT": "81b4cdeeafb10fae83f9f853d19bee8b9f337dab046359a39e68a5c6f3cabb0e",
}
PINNED_README_SHA256 = "2a5913d6e3f8aa43c6b5f05eb48b5029e6219b483a0ce19b5bd167a9b4ccb298"

README_REL = "planar3d/sources/FBW-open/data_README.md"
FBW_TAB_RELS = {
    "FBW": "planar3d/sources/FBW-open/ansys_fr_vs_freq_fbw.tab",
    "INT": "planar3d/sources/FBW-open/ansys_fr_vs_freq_int.tab",
}
WINDING_SPECS = (
    {
        "key": "FBW",
        "dataset_id": "fbw_open_ansys_fr_vs_freq_fbw",
        "source_file": "data/ansys_fr_vs_freq_fbw.tab",
        "tab_rel": FBW_TAB_RELS["FBW"],
    },
    {
        "key": "INT",
        "dataset_id": "fbw_open_ansys_fr_vs_freq_int",
        "source_file": "data/ansys_fr_vs_freq_int.tab",
        "tab_rel": FBW_TAB_RELS["INT"],
    },
)
TAB_HEADER = ["oz []", "Freq [kHz]", "SolidLoss [W]"]
OZ_VALUES = (1, 2, 3, 4, 5, 6)
POINTS_PER_OZ = 143
NUMERIC_ROWS_PER_TABLE = 858
FREQ_MIN_KHZ = 0.2
FREQ_MAX_KHZ = 10000.0
CASES_PER_DATASET = 24
EXPECTED_SELECTED_FREQS_KHZ = (0.2, 100.237446725454, 1000.0, 10000.0)
THICKNESS_FIT_FREQS_KHZ = (0.2, 2.0, 20.0, 100.237446725454, 200.0, 1000.0, 2000.0, 10000.0)

# Nested bands are reported transparently; the low band contains the shallow dip,
# and the 1000-1002.374 kHz grid irregularity is noted when using the 1-10 MHz fit.
BANDS = (
    ("low_0p2_2khz", 0.2, 2.0),
    ("low_2_20khz", 2.0, 20.0),
    ("mid_20_200khz", 20.0, 200.0),
    ("mid_200_1000khz", 200.0, 1000.0),
    ("high_1_10mhz", 1000.0, 10000.0),
    ("high_2_10mhz", 2000.0, 10000.0),
)

# V0.1.6 rounded observation under review (external_benchmark_usability_v016.json).
V016_ROUNDED_AT_0P2_RANGE = (1.0915, 1.0922)

VERIFICATION_STATUS = "UNVERIFIED_EXTERNAL_REFERENCE"
HARDWARE_STATUS = "NOT_RELEASED"
ANALYSIS_STATUS = "EXTERNAL_TREND_ANALYSIS_ONLY_NOT_VALIDATION"
MAX_JSON_BYTES = 200 * 1024
JSON_INDENT = 1

DEFAULT_MANIFEST = ROOT / SOURCE_REL_PATH
DEFAULT_OUT_JSON = ROOT / "artifacts" / "validation" / "fbw_external_trends_v017.json"
DEFAULT_OUT_MD = ROOT / "artifacts" / "validation" / "fbw_external_trends_v017.md"

# One-dimensional reference grid: Delta = h / skin_depth is dimensionless.
ONE_D_REFERENCE_FREQ_HZ = 1.0
ONE_D_DELTAS = (0.1, 0.3, 1.0, 3.0, 10.0, 30.0)
ONE_D_DOWELL_M_VALUES = (1, 2, 4)

# Explicitly missing upstream metadata: values are never inferred/filled.
UPSTREAM_METADATA_GAPS = {
    "status": "NOT_DOCUMENTED_IN_PINNED_DATA_README",
    "missing_fields": [
        "solver_product_version_and_solver_type",
        "solver_dimensionality_2d_or_3d",
        "excitation_current_voltage_waveform_and_terminals",
        "conductor_width_length_and_turns",
        "copper_thickness_in_si_units",
        "number_of_layers_layer_order_and_stackup",
        "dielectric_and_core_geometry",
        "mesh_adaptive_passes_and_convergence_criteria",
        "material_temperature_conductivity_and_permeability",
        "boundary_conditions_and_loss_normalisation_definition",
    ],
    "inferred_values": {},
    "note": (
        "The pinned data/README.md only states that 'ansys_' files come from ANSYS Maxwell/Simplorer "
        "FEA and describes these tables as FBW/INT winding AC loss vs frequency + copper thickness. "
        "No geometry, stackup, layer count, excitation, solver dimensionality or mesh data exist in "
        "the pinned inputs; none is guessed here. oz is used only as an ordinal thickness proxy."
    ),
}

PROHIBITED_INFERENCES = [
    "DO_NOT_TREAT_AS_PM_DOS_VALIDATION_OR_ACCEPTANCE_EVIDENCE",
    "DO_NOT_REPRODUCE_OR_CALIBRATE_MAXWELL_L3_OR_FEMM_2D_FROM_THESE_TRENDS",
    "DO_NOT_USE_AS_TRAINING_DATA_SURROGATE_TARGET_OR_DESIGN_RELEASE_INPUT",
    "DO_NOT_COMPARE_ABSOLUTE_SOLIDLOSS_ACROSS_FBW_AND_INT_AS_LIKE_FOR_LIKE",
    "DO_NOT_ASSIGN_GEOMETRY_LAYERS_CURRENT_TEMPERATURE_OR_OZ_TO_UM_FROM_THIS_ANALYSIS",
    "DO_NOT_TREAT_MAXWELL_DIMENSIONALITY_AS_CONFIRMED_3D",
    "HARDWARE_IS_NOT_RELEASED",
]

LIMITATIONS = [
    "External third-party ANSYS Maxwell SolidLoss exports: not produced, rerun, reviewed or validated by PM-DOS; status stays UNVERIFIED_EXTERNAL_REFERENCE and hardware NOT_RELEASED.",
    "Solver dimensionality/type, excitation, current, terminals, conductor width/length/turns, layer count/order, stackup, mesh/convergence, temperature and conductivity are absent from the pinned README; SolidLoss [W] cannot be converted to R_ac and absolute comparison is impossible.",
    "No error bars, mesh-convergence or numerical-tolerance metadata are provided; tiny features (0.055-0.070% low-frequency dip, 0.0578% ratio spread at 0.2 kHz, 0.66-0.72% P*oz drift) cannot be separated into physics vs discretisation/solver effects.",
    "The 1-D Dowell/symmetric-slab comparison is dimensionless trend context only; no mapping from oz to thickness or from kHz to skin-depth ratio is performed, and no layer count/field arrangement is assumed.",
    "FBW and INT tables are probably not identical designs (0.2 kHz INT/FBW ratio about 1.092); cross-table ratios are descriptive data ratios, not efficiency ratios of equivalent windings.",
    "Only 1-6 oz and 0.2-10000 kHz are covered; no extrapolation, thermal/insulation/core-loss/3-D conclusion or hardware qualification follows.",
    "The result is not measurement data (L4), not FEMM 2-D AC validation (L2) and not Maxwell 3-D validation (L3).",
]


class FbwTrendDataError(ValueError):
    """Raised when the pinned FBW-open inputs fail structure/hash/content checks."""


# ---------------------------------------------------------------------------
# Hashing, manifest and verified local-file access
# ---------------------------------------------------------------------------


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise FbwTrendDataError(message)


def _isclose(a: float, b: float, rel_tol: float = 1e-12, abs_tol: float = 1e-15) -> bool:
    return math.isclose(float(a), float(b), rel_tol=rel_tol, abs_tol=abs_tol)


def load_manifest(
    path: str | Path, expected_sha256: str | None = PINNED_MANIFEST_SHA256
) -> tuple[dict[str, Any], str]:
    """Read the external-reference manifest read-only and verify its SHA-256."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"external benchmark manifest not found: {p}")
    raw = p.read_bytes()
    digest = sha256_bytes(raw)
    if expected_sha256 is not None and digest != expected_sha256.strip().lower():
        raise FbwTrendDataError(
            f"manifest SHA-256 mismatch for {p.name}: expected {expected_sha256.strip().lower()}, got {digest}"
        )
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FbwTrendDataError(f"manifest is not valid UTF-8 JSON: {p.name}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise FbwTrendDataError("manifest top level must be a JSON object")
    if manifest.get("schema_version") != SOURCE_SCHEMA_VERSION:
        raise FbwTrendDataError(
            f"unexpected manifest schema_version {manifest.get('schema_version')!r}; expected {SOURCE_SCHEMA_VERSION!r}"
        )
    for key in ("datasets", "cases", "local_files"):
        if not isinstance(manifest.get(key), list):
            raise FbwTrendDataError(f"manifest must contain a {key!r} list")
    return manifest, digest


def verify_local_file(
    manifest: Mapping[str, Any],
    base_dir: str | Path,
    rel_path: str,
    *,
    expected_sha256: str | None,
    label: str,
) -> dict[str, Any]:
    """Verify size/SHA-256 of a manifest local file against manifest and pin."""
    entries = manifest.get("local_files")
    _require(isinstance(entries, list), "manifest.local_files must be a list")
    rel = Path(rel_path)
    _require(not rel.is_absolute() and ".." not in rel.parts, f"unsafe local file path: {rel_path!r}")
    entry = next((e for e in entries if isinstance(e, Mapping) and e.get("path") == rel_path), None)
    _require(entry is not None, f"{label}: file is not listed in manifest.local_files: {rel_path}")
    path = Path(base_dir) / rel_path
    if not path.is_file():
        raise FileNotFoundError(f"{label}: listed local file is missing: {rel_path}")
    raw = path.read_bytes()
    actual_bytes = len(raw)
    expected_bytes = entry.get("bytes")
    _require(
        expected_bytes is None or actual_bytes == expected_bytes,
        f"{label}: byte size mismatch for {rel_path}: manifest {expected_bytes}, disk {actual_bytes}",
    )
    actual_sha = sha256_bytes(raw)
    manifest_sha = str(entry.get("sha256", "")).lower()
    _require(
        len(manifest_sha) == 64 and actual_sha == manifest_sha,
        f"{label}: SHA-256 mismatch for {rel_path}: manifest {manifest_sha}, disk {actual_sha}",
    )
    pinned = expected_sha256.strip().lower() if expected_sha256 is not None else None
    if pinned is not None:
        _require(
            actual_sha == pinned,
            f"{label}: SHA-256 mismatch for {rel_path}: pinned {pinned}, disk {actual_sha}",
        )
    return {
        "raw": raw,
        "rel_path": rel_path,
        "bytes": actual_bytes,
        "sha256": actual_sha,
        "manifest_sha256": manifest_sha,
        "pinned_sha256": pinned,
    }


def extract_readme_evidence(readme_text: str) -> dict[str, Any]:
    """Locate the three pinned README statements that identify the data origin."""
    lines = readme_text.splitlines()

    def find(predicate: Any, description: str) -> dict[str, Any]:
        for lineno, line in enumerate(lines, start=1):
            if predicate(line):
                return {"line": lineno, "text": line.strip()}
        raise FbwTrendDataError(f"data_README.md lacks expected {description} statement")

    return {
        "ansys_prefix": find(
            lambda line: "`ansys_`" in line and "ANSYS Maxwell / Simplorer FEA" in line,
            "ANSYS Maxwell/Simplorer FEA prefix",
        ),
        "fbw_table_description": find(
            lambda line: "`ansys_fr_vs_freq_fbw.tab`" in line and "FBW winding AC loss" in line,
            "FBW table description",
        ),
        "int_table_description": find(
            lambda line: "`ansys_fr_vs_freq_int.tab`" in line and "INT winding AC loss" in line,
            "INT table description",
        ),
    }


# ---------------------------------------------------------------------------
# Raw .tab parser and structural validation
# ---------------------------------------------------------------------------


def parse_tab_bytes(raw_bytes: bytes, label: str = "tab") -> dict[str, Any]:
    """Parse a 3-column ANSYS SolidLoss-vs-frequency ``.tab`` file (independent parser)."""
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FbwTrendDataError(f"{label}: not valid UTF-8 text") from exc
    lines = text.splitlines()
    if not lines:
        raise FbwTrendDataError(f"{label}: empty file")
    header = [cell.strip().strip('"') for cell in lines[0].split("\t")]
    if header != TAB_HEADER:
        raise FbwTrendDataError(f"{label}: unexpected header {header!r}; expected {TAB_HEADER!r}")
    rows: list[dict[str, Any]] = []
    seen: set[tuple[int, float]] = set()
    blank_lines = 0
    for lineno, line in enumerate(lines[1:], start=2):
        if not line.strip():
            blank_lines += 1
            continue
        parts = line.split("\t")
        if len(parts) != 3:
            raise FbwTrendDataError(f"{label}:{lineno}: expected 3 tab-separated fields, got {len(parts)}")
        cells = [part.strip() for part in parts]
        try:
            oz_f, freq_f, loss_f = (float(cell) for cell in cells)
        except ValueError as exc:
            raise FbwTrendDataError(f"{label}:{lineno}: non-numeric field ({exc})") from exc
        if not all(math.isfinite(v) for v in (oz_f, freq_f, loss_f)):
            raise FbwTrendDataError(f"{label}:{lineno}: non-finite value")
        if oz_f != int(oz_f) or int(oz_f) < 1:
            raise FbwTrendDataError(
                f"{label}:{lineno}: copper weight must be a positive integer oz, got {oz_f!r}"
            )
        if freq_f <= 0.0 or loss_f <= 0.0:
            raise FbwTrendDataError(f"{label}:{lineno}: frequency and SolidLoss must be > 0")
        oz = int(oz_f)
        if (oz, freq_f) in seen:
            raise FbwTrendDataError(f"{label}:{lineno}: duplicate (oz, frequency) pair ({oz}, {freq_f!r})")
        seen.add((oz, freq_f))
        rows.append({"line": lineno, "oz": oz, "freq_khz": freq_f, "solid_loss_w": loss_f})
    if not rows:
        raise FbwTrendDataError(f"{label}: no numeric rows")
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(row["oz"], []).append(row)
    by_oz: dict[int, dict[str, Any]] = {}
    for oz, group in sorted(grouped.items()):
        group_sorted = sorted(group, key=lambda r: r["freq_khz"])
        freqs = [r["freq_khz"] for r in group_sorted]
        losses = [r["solid_loss_w"] for r in group_sorted]
        if any(b <= a for a, b in zip(freqs, freqs[1:])):
            raise FbwTrendDataError(f"{label}: oz={oz} frequency grid is not strictly increasing")
        by_oz[oz] = {
            "frequencies_khz": freqs,
            "solid_loss_w": losses,
            "source_lines": [r["line"] for r in group_sorted],
        }
    return {
        "label": label,
        "header": header,
        "rows": rows,
        "by_oz": by_oz,
        "oz_values": sorted(by_oz),
        "blank_lines_skipped": blank_lines,
    }


def validate_table_structure(
    table: Mapping[str, Any],
    label: str,
    *,
    expected_oz: Sequence[int] = OZ_VALUES,
    expected_points_per_oz: int = POINTS_PER_OZ,
    expected_total_rows: int = NUMERIC_ROWS_PER_TABLE,
    require_frequency_bounds: bool = True,
) -> dict[str, Any]:
    """Enforce the expected 6 oz x 143 point structure and identical monotonic grids."""
    oz_values = list(table.get("oz_values", []))
    _require(oz_values == list(expected_oz), f"{label}: oz values {oz_values} != expected {list(expected_oz)}")
    rows = table.get("rows", [])
    _require(
        len(rows) == expected_total_rows,
        f"{label}: expected {expected_total_rows} numeric rows, got {len(rows)}",
    )
    ref_grid: list[float] | None = None
    for oz in oz_values:
        curve = table["by_oz"][oz]
        grid = curve["frequencies_khz"]
        losses = curve["solid_loss_w"]
        _require(
            len(grid) == expected_points_per_oz and len(losses) == expected_points_per_oz,
            f"{label}: oz={oz} has {len(grid)} points, expected {expected_points_per_oz}",
        )
        _require(all(b > a for a, b in zip(grid, grid[1:])), f"{label}: oz={oz} frequency grid is not strictly increasing")
        if ref_grid is None:
            ref_grid = grid
        else:
            _require(
                all(_isclose(a, b, rel_tol=1e-12, abs_tol=1e-12) for a, b in zip(ref_grid, grid)),
                f"{label}: oz={oz} frequency grid differs from the reference oz grid",
            )
    assert ref_grid is not None
    if require_frequency_bounds:
        _require(
            _isclose(ref_grid[0], FREQ_MIN_KHZ, rel_tol=1e-12, abs_tol=1e-15),
            f"{label}: first frequency {ref_grid[0]!r} != {FREQ_MIN_KHZ} kHz",
        )
        _require(
            _isclose(ref_grid[-1], FREQ_MAX_KHZ, rel_tol=1e-12, abs_tol=1e-12),
            f"{label}: last frequency {ref_grid[-1]!r} != {FREQ_MAX_KHZ} kHz",
        )
    return {
        "oz_values": oz_values,
        "points_per_oz": expected_points_per_oz,
        "numeric_rows": len(rows),
        "frequency_khz_min": ref_grid[0],
        "frequency_khz_max": ref_grid[-1],
        "frequency_grid_identical_across_oz": True,
        "frequency_grid_strictly_increasing": True,
    }


def check_manifest_consistency(
    manifest: Mapping[str, Any], parsed: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    """Check manifest contexts, dataset metadata and all 48 selected structured cases."""
    datasets = manifest.get("datasets")
    cases = manifest.get("cases")
    _require(isinstance(datasets, list) and isinstance(cases, list), "manifest datasets/cases must be lists")
    datasets_by_id = {
        d.get("dataset_id"): d for d in datasets if isinstance(d, Mapping) and isinstance(d.get("dataset_id"), str)
    }
    provenance_values: list[tuple[str, str, str, str]] = []
    context_summary: dict[str, Any] = {}
    for spec in WINDING_SPECS:
        key = spec["key"]
        ds = datasets_by_id.get(spec["dataset_id"])
        _require(ds is not None, f"manifest datasets lacks {spec['dataset_id']}")
        assert isinstance(ds, Mapping)
        _require(ds.get("license") == "MIT", f"{spec['dataset_id']}: expected MIT license")
        repo = str(ds.get("source_repo", ""))
        commit = str(ds.get("commit", ""))
        evidence_type = str(ds.get("evidence_type", ""))
        _require(bool(repo) and len(commit) == 40, f"{spec['dataset_id']}: missing repo/commit provenance")
        provenance_values.append((repo, commit, str(ds.get("license")), evidence_type))
        _require(ds.get("case_count") == CASES_PER_DATASET, f"{spec['dataset_id']}: case_count != {CASES_PER_DATASET}")
        ctx = ds.get("context")
        _require(isinstance(ctx, Mapping), f"{spec['dataset_id']}: missing context")
        assert isinstance(ctx, Mapping)
        table = parsed[key]
        _require(ctx.get("source_file") == spec["source_file"], f"{spec['dataset_id']}: context source_file mismatch")
        _require(list(ctx.get("header", [])) == TAB_HEADER, f"{spec['dataset_id']}: context header mismatch")
        _require(ctx.get("numeric_rows") == NUMERIC_ROWS_PER_TABLE, f"{spec['dataset_id']}: numeric_rows mismatch")
        _require(list(ctx.get("oz_values", [])) == list(OZ_VALUES), f"{spec['dataset_id']}: oz_values mismatch")
        _require(ctx.get("points_per_oz") == POINTS_PER_OZ, f"{spec['dataset_id']}: points_per_oz mismatch")
        _require(_isclose(ctx.get("frequency_khz_min", -1), FREQ_MIN_KHZ), f"{spec['dataset_id']}: min freq mismatch")
        _require(_isclose(ctx.get("frequency_khz_max", -1), FREQ_MAX_KHZ), f"{spec['dataset_id']}: max freq mismatch")
        first_ctx = ctx.get("first_row_loss_w_by_oz")
        last_ctx = ctx.get("last_row_loss_w_by_oz")
        _require(isinstance(first_ctx, Mapping) and isinstance(last_ctx, Mapping), f"{spec['dataset_id']}: first/last row context missing")
        assert isinstance(first_ctx, Mapping) and isinstance(last_ctx, Mapping)
        for oz in OZ_VALUES:
            curve = table["by_oz"][oz]
            _require(
                _isclose(first_ctx.get(str(oz), float("nan")), curve["solid_loss_w"][0], rel_tol=1e-11, abs_tol=1e-12),
                f"{spec['dataset_id']}: first_row_loss_w_by_oz[{oz}] disagrees with raw .tab",
            )
            _require(
                _isclose(last_ctx.get(str(oz), float("nan")), curve["solid_loss_w"][-1], rel_tol=1e-11, abs_tol=1e-12),
                f"{spec['dataset_id']}: last_row_loss_w_by_oz[{oz}] disagrees with raw .tab",
            )
        context_summary[key] = {
            "dataset_id": spec["dataset_id"],
            "numeric_rows_match": True,
            "oz_values_match": True,
            "points_per_oz_match": True,
            "first_row_loss_match": True,
            "last_row_loss_match": True,
            "header_match": True,
        }
    _require(len(set(provenance_values)) == 1, "FBW and INT datasets disagree in source repo/commit/license/evidence_type")
    repo, commit, license_name, evidence_type = provenance_values[0]

    allowed_case_ids = {spec["dataset_id"]: spec for spec in WINDING_SPECS}
    case_counts: Counter[str] = Counter()
    coverage: dict[tuple[str, int, int], int] = {}
    selected_freqs_seen: dict[str, set[float]] = {spec["key"]: set() for spec in WINDING_SPECS}
    for case in cases:
        if not isinstance(case, Mapping):
            continue
        did = case.get("dataset_id")
        if did not in allowed_case_ids:
            continue
        spec = allowed_case_ids[did]
        key = spec["key"]
        case_counts[key] += 1
        _require(case.get("license") == "MIT", f"{case.get('case_id')}: expected MIT license")
        _require(
            case.get("verification_status") == VERIFICATION_STATUS,
            f"{case.get('case_id')}: verification_status must stay {VERIFICATION_STATUS}",
        )
        _require(case.get("source_repo") == repo, f"{case.get('case_id')}: source_repo mismatch")
        table = parsed[key]
        oz_raw = case.get("copper_thickness_oz")
        _require(isinstance(oz_raw, (int, float)) and not isinstance(oz_raw, bool), f"{case.get('case_id')}: bad oz")
        assert isinstance(oz_raw, (int, float))
        _require(float(oz_raw) == int(oz_raw) and int(oz_raw) in table["by_oz"], f"{case.get('case_id')}: oz out of range")
        oz = int(oz_raw)
        freq = case.get("frequency_khz")
        loss = case.get("solid_loss_w")
        _require(
            isinstance(freq, (int, float)) and not isinstance(freq, bool) and math.isfinite(float(freq)),
            f"{case.get('case_id')}: bad frequency",
        )
        _require(
            isinstance(loss, (int, float)) and not isinstance(loss, bool) and math.isfinite(float(loss)),
            f"{case.get('case_id')}: bad solid_loss_w",
        )
        curve = table["by_oz"][oz]
        matches = [i for i, f in enumerate(curve["frequencies_khz"]) if _isclose(f, float(freq), rel_tol=1e-11, abs_tol=1e-12)]
        _require(len(matches) == 1, f"{case.get('case_id')}: frequency {freq!r} not found uniquely in raw .tab")
        idx = matches[0]
        _require(
            _isclose(float(loss), curve["solid_loss_w"][idx], rel_tol=1e-11, abs_tol=1e-12),
            f"{case.get('case_id')}: solid_loss_w disagrees with raw .tab",
        )
        coverage[(key, oz, idx)] = coverage.get((key, oz, idx), 0) + 1
        selected_freqs_seen[key].add(curve["frequencies_khz"][idx])

    for key in ("FBW", "INT"):
        _require(case_counts[key] == CASES_PER_DATASET, f"{key}: expected {CASES_PER_DATASET} selected cases, got {case_counts[key]}")
        grid = parsed[key]["by_oz"][1]["frequencies_khz"]
        expected_idx = {find_grid_index(grid, target, f"{key} selected frequency") for target in EXPECTED_SELECTED_FREQS_KHZ}
        _require(
            len(selected_freqs_seen[key]) == len(EXPECTED_SELECTED_FREQS_KHZ)
            and all(any(_isclose(v, e, rel_tol=1e-11, abs_tol=1e-12) for e in EXPECTED_SELECTED_FREQS_KHZ) for v in selected_freqs_seen[key]),
            f"{key}: selected-case frequencies differ from the expected four V0.1.5 sample frequencies",
        )
        for oz in OZ_VALUES:
            for idx in expected_idx:
                _require(coverage.get((key, oz, idx)) == 1, f"{key}: selected case coverage missing/duplicate at oz={oz}, grid index={idx}")
        _require(
            all(count == 1 for (ck, _oz, _idx), count in coverage.items() if ck == key),
            f"{key}: duplicate selected cases found",
        )

    return {
        "datasets_checked": [spec["dataset_id"] for spec in WINDING_SPECS],
        "case_counts_by_dataset": {spec["dataset_id"]: case_counts[spec["key"]] for spec in WINDING_SPECS},
        "selected_cases_checked": sum(case_counts.values()),
        "selected_case_mismatches": 0,
        "selected_frequencies_khz": [float(f) for f in EXPECTED_SELECTED_FREQS_KHZ],
        "contexts_by_winding": context_summary,
        "manifest_context_and_48_selected_cases_consistent": True,
        "provenance": {
            "source_repo": repo,
            "commit": commit,
            "license": license_name,
            "evidence_type": evidence_type,
            "source_paths": {spec["key"]: spec["source_file"] for spec in WINDING_SPECS},
            "retrieved_at": manifest.get("retrieved_at"),
            "manifest_generated_at": manifest.get("generated_at"),
            "doc_ref": manifest.get("doc_ref"),
            "upstream_verification_status": manifest.get("status"),
        },
    }


# ---------------------------------------------------------------------------
# Pure statistics helpers
# ---------------------------------------------------------------------------


def loglog_fit(x: Sequence[float], y: Sequence[float]) -> dict[str, float | int]:
    """OLS fit log10(y) = a + b * log10(x); returns y ~= prefactor * x**slope."""
    if len(x) != len(y):
        raise ValueError("x and y must have the same length")
    if len(x) < 2:
        raise ValueError("at least two points are required for a power-law fit")
    xv = [float(v) for v in x]
    yv = [float(v) for v in y]
    if any((not math.isfinite(v)) or v <= 0.0 for v in xv + yv):
        raise ValueError("power-law fit requires positive finite values")
    lx = [math.log10(v) for v in xv]
    ly = [math.log10(v) for v in yv]
    mx = statistics.fmean(lx)
    my = statistics.fmean(ly)
    sxx = sum((a - mx) ** 2 for a in lx)
    if sxx <= 0.0:
        raise ValueError("x values must not all be equal")
    sxy = sum((a - mx) * (b - my) for a, b in zip(lx, ly))
    slope = sxy / sxx
    intercept = my - slope * mx
    pred = [intercept + slope * a for a in lx]
    ss_res = sum((b - p) ** 2 for b, p in zip(ly, pred))
    ss_tot = sum((b - my) ** 2 for b in ly)
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0.0 else 1.0
    return {
        "slope": slope,
        "prefactor": 10.0**intercept,
        "r2": r2,
        "n": len(xv),
        "x_min": xv[0],
        "x_max": xv[-1],
    }


def curve_shape_summary(freqs: Sequence[float], losses: Sequence[float]) -> dict[str, Any]:
    """Frequency-monotonicity, shallow-dip and endpoint summary for one loss curve."""
    if len(freqs) != len(losses):
        raise ValueError("freqs and losses must have the same length")
    if len(freqs) < 3:
        raise ValueError("at least three points are required")
    fv = [float(v) for v in freqs]
    lv = [float(v) for v in losses]
    if any(b <= a for a, b in zip(fv, fv[1:])):
        raise ValueError("frequencies must be strictly increasing")
    diffs = [b - a for a, b in zip(lv, lv[1:])]
    increasing = sum(1 for d in diffs if d > 0.0)
    decreasing = sum(1 for d in diffs if d < 0.0)
    equal = len(diffs) - increasing - decreasing
    turning: list[dict[str, Any]] = []
    for i in range(1, len(lv) - 1):
        left = lv[i] - lv[i - 1]
        right = lv[i + 1] - lv[i]
        if left * right < 0.0:
            turning.append(
                {
                    "index": i,
                    "freq_khz": fv[i],
                    "loss_w": lv[i],
                    "kind": "local_min" if left < 0.0 else "local_max",
                }
            )
    imin = min(range(len(lv)), key=lambda i: (lv[i], i))
    imax = max(range(len(lv)), key=lambda i: (lv[i], i))
    after_min = lv[imin:]
    before_min = lv[: imin + 1]
    return {
        "n_points": len(fv),
        "first_loss_w": lv[0],
        "last_loss_w": lv[-1],
        "first_to_last_ratio": lv[-1] / lv[0],
        "first_to_last_log_slope": math.log10(lv[-1] / lv[0]) / math.log10(fv[-1] / fv[0]),
        "min_loss_w": lv[imin],
        "min_freq_khz": fv[imin],
        "max_loss_w": lv[imax],
        "max_freq_khz": fv[imax],
        "dip_below_first_pct": (1.0 - lv[imin] / lv[0]) * 100.0,
        "strictly_increasing": decreasing == 0 and equal == 0,
        "strictly_decreasing": increasing == 0 and equal == 0,
        "increasing_steps": increasing,
        "decreasing_steps": decreasing,
        "equal_steps": equal,
        "turning_points": turning,
        "strictly_decreasing_before_min": all(b < a for a, b in zip(before_min, before_min[1:])),
        "strictly_increasing_after_min": all(b > a for a, b in zip(after_min, after_min[1:])),
    }


def frequency_grid_regularity(freqs: Sequence[float]) -> dict[str, Any]:
    """Describe spacing of a frequency grid without assuming it is uniform."""
    fv = [float(v) for v in freqs]
    if len(fv) < 2 or any(v <= 0.0 or not math.isfinite(v) for v in fv):
        raise ValueError("need at least two positive finite frequencies")
    steps = [math.log10(fv[i + 1] / fv[i]) for i in range(len(fv) - 1)]
    if any(step <= 0.0 for step in steps):
        raise ValueError("frequencies must be strictly increasing")
    median_step = statistics.median(steps)
    tolerance = 1e-6 * max(1.0, abs(median_step))
    irregular = []
    regular_count = 0
    for i, step in enumerate(steps):
        if abs(step - median_step) <= tolerance:
            regular_count += 1
        else:
            irregular.append(
                {
                    "from_khz": fv[i],
                    "to_khz": fv[i + 1],
                    "log10_step": step,
                    "ratio_to_median_step": step / median_step,
                }
            )
    imin = min(range(len(steps)), key=lambda i: steps[i])
    return {
        "n_points": len(fv),
        "n_intervals": len(steps),
        "strictly_increasing": True,
        "median_log10_step": median_step,
        "approx_points_per_decade": 1.0 / median_step,
        "n_regular_intervals": regular_count,
        "irregular_intervals": irregular,
        "min_log10_step": {
            "from_khz": fv[imin],
            "to_khz": fv[imin + 1],
            "log10_step": steps[imin],
            "freq_ratio": fv[imin + 1] / fv[imin],
            "freq_gap_pct": (fv[imin + 1] / fv[imin] - 1.0) * 100.0,
            "near_duplicate": steps[imin] < 0.2 * median_step,
        },
    }


def _average_ranks(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg_rank
        i = j + 1
    return ranks


def spearman_rank_correlation(x: Sequence[float], y: Sequence[float]) -> float:
    if len(x) != len(y) or len(x) < 2:
        raise ValueError("Spearman correlation needs equal-length sequences of length >= 2")
    rx = _average_ranks([float(v) for v in x])
    ry = _average_ranks([float(v) for v in y])
    mx = statistics.fmean(rx)
    my = statistics.fmean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    if den == 0.0:
        raise ValueError("Spearman correlation undefined for constant input")
    return num / den


def find_grid_index(freqs: Sequence[float], target_khz: float, label: str = "frequency") -> int:
    matches = [i for i, f in enumerate(freqs) if _isclose(f, target_khz, rel_tol=1e-11, abs_tol=1e-12)]
    if len(matches) != 1:
        raise FbwTrendDataError(f"{label}: target {target_khz!r} kHz not found uniquely on grid")
    return matches[0]


# ---------------------------------------------------------------------------
# Curve analyses (pure functions on parsed curves)
# ---------------------------------------------------------------------------


def band_power_law_fits(
    freqs: Sequence[float], losses: Sequence[float], bands: Sequence[tuple[str, float, float]] = BANDS
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name, lo, hi in bands:
        idx = [
            i
            for i, f in enumerate(freqs)
            if lo * (1.0 - 1e-12) <= f <= hi * (1.0 + 1e-12)
        ]
        if len(idx) < 2:
            raise ValueError(f"band {name} has fewer than two grid points")
        fit = loglog_fit([freqs[i] for i in idx], [losses[i] for i in idx])
        fit.update({"freq_min_khz": float(lo), "freq_max_khz": float(hi), "band": name})
        out[name] = fit
    return out


def thickness_transitions(freqs: Sequence[float], curves: Mapping[int, Sequence[float]], oz_values: Sequence[int]) -> list[dict[str, Any]]:
    """Frequencies at which the raw-loss-minimising copper weight changes."""
    transitions: list[dict[str, Any]] = []
    for i, freq in enumerate(freqs):
        best_oz = min(oz_values, key=lambda oz: (curves[oz][i], oz))
        if not transitions or transitions[-1]["best_oz"] != best_oz:
            transitions.append({"since_freq_khz": float(freq), "best_oz": int(best_oz)})
    return transitions


def cross_winding_ratio_analysis(
    fbw_curves: Mapping[int, Sequence[float]],
    int_curves: Mapping[int, Sequence[float]],
    freqs: Sequence[float],
    oz_values: Sequence[int],
    selected_freqs_khz: Sequence[float],
) -> dict[str, Any]:
    """Quantify R = INT/FBW over frequency and copper weight."""
    ozs = list(oz_values)
    fv = [float(f) for f in freqs]
    ratios: dict[int, list[float]] = {}
    for oz in ozs:
        if len(fbw_curves[oz]) != len(fv) or len(int_curves[oz]) != len(fv):
            raise ValueError("curve lengths must match the frequency grid")
        ratios[oz] = [float(b) / float(a) for a, b in zip(fbw_curves[oz], int_curves[oz])]
    idx_first = 0
    all_entries = [
        {"oz": oz, "index": i, "freq_khz": fv[i], "ratio": ratios[oz][i]}
        for oz in ozs
        for i in range(len(fv))
    ]
    min_entry = min(all_entries, key=lambda e: e["ratio"])
    max_entry = max(all_entries, key=lambda e: e["ratio"])

    def index_for(target: float) -> int:
        return find_grid_index(fv, target, "ratio selected frequency")

    selected: list[dict[str, Any]] = []
    for target in selected_freqs_khz:
        idx = index_for(target)
        values = [ratios[oz][idx] for oz in ozs]
        oz_min = min(ozs, key=lambda oz: ratios[oz][idx])
        oz_max = max(ozs, key=lambda oz: ratios[oz][idx])
        selected.append(
            {
                "freq_khz": fv[idx],
                "by_oz": {str(oz): ratios[oz][idx] for oz in ozs},
                "min": min(values),
                "max": max(values),
                "oz_at_min": oz_min,
                "oz_at_max": oz_max,
                "max_over_min_m1_pct": (max(values) / min(values) - 1.0) * 100.0,
                "strictly_increasing_with_oz": all(values[i] < values[i + 1] for i in range(len(values) - 1)),
            }
        )

    v0 = [ratios[oz][idx_first] for oz in ozs]
    v0_min, v0_max = min(v0), max(v0)
    v0_mean = statistics.fmean(v0)
    v0_round_min, v0_round_max = round(v0_min, 4), round(v0_max, 4)
    at_first = {
        "frequency_khz": fv[idx_first],
        "by_oz": {str(oz): ratios[oz][idx_first] for oz in ozs},
        "min": v0_min,
        "max": v0_max,
        "range": v0_max - v0_min,
        "mean": v0_mean,
        "range_pct_of_mean": (v0_max - v0_min) / v0_mean * 100.0,
        "max_over_min_m1_pct": (v0_max / v0_min - 1.0) * 100.0,
        "strictly_increasing_with_oz": all(v0[i] < v0[i + 1] for i in range(len(v0) - 1)),
        "numerically_nonconstant": (v0_max - v0_min) > 0.0,
        "v016_observation_check": {
            "v016_rounded_4dp_range": list(V016_ROUNDED_AT_0P2_RANGE),
            "observed_rounded_4dp_range": [v0_round_min, v0_round_max],
            "matches_v016_rounded_range": v0_round_min == V016_ROUNDED_AT_0P2_RANGE[0]
            and v0_round_max == V016_ROUNDED_AT_0P2_RANGE[1],
            "finding": (
                "Nonconstant confirmed in the raw data: the ratio increases monotonically with oz at 0.2 kHz "
                f"by {(v0_max - v0_min) / v0_mean * 100.0:.4f}% of its mean "
                f"(absolute range {v0_max - v0_min:.6g}), so it is numerically nonzero but tiny."
            ),
        },
    }

    by_oz: dict[str, Any] = {}
    min_freq_by_oz: dict[str, float] = {}
    max_freq_by_oz: dict[str, float] = {}
    rho_by_oz: dict[str, float] = {}
    endpoint_ratios: dict[str, float] = {}
    for oz in ozs:
        series = ratios[oz]
        imin = min(range(len(series)), key=lambda i: (series[i], i))
        imax = max(range(len(series)), key=lambda i: (series[i], i))
        rho = spearman_rank_correlation(fv, series)
        endpoint = series[-1] / series[idx_first]
        by_oz[str(oz)] = {
            "min_ratio": series[imin],
            "min_freq_khz": fv[imin],
            "max_ratio": series[imax],
            "max_freq_khz": fv[imax],
            "ratio_at_first_freq": series[idx_first],
            "ratio_at_10mhz": series[-1],
            "ratio_10mhz_over_first_freq": endpoint,
            "spearman_freq_vs_ratio": rho,
            "decreasing_steps": sum(1 for a, b in zip(series, series[1:]) if b < a),
            "increasing_steps": sum(1 for a, b in zip(series, series[1:]) if b > a),
        }
        min_freq_by_oz[str(oz)] = fv[imin]
        max_freq_by_oz[str(oz)] = fv[imax]
        rho_by_oz[str(oz)] = rho
        endpoint_ratios[str(oz)] = endpoint

    spreads: list[dict[str, Any]] = []
    for i in range(len(fv)):
        vals = [ratios[oz][i] for oz in ozs]
        spreads.append(
            {
                "freq_khz": fv[i],
                "min": min(vals),
                "max": max(vals),
                "oz_at_min": min(ozs, key=lambda oz: ratios[oz][i]),
                "oz_at_max": max(ozs, key=lambda oz: ratios[oz][i]),
                "max_over_min_m1_pct": (max(vals) / min(vals) - 1.0) * 100.0,
            }
        )
    max_spread = max(spreads, key=lambda e: e["max_over_min_m1_pct"])
    return {
        "definition": "R(oz, f) = SolidLoss_INT(oz, f) / SolidLoss_FBW(oz, f), same tabulated oz and frequency",
        "ratios_by_oz": {str(oz): ratios[oz] for oz in ozs},
        "global": {
            "min_ratio": min_entry["ratio"],
            "min_oz": min_entry["oz"],
            "min_freq_khz": min_entry["freq_khz"],
            "max_ratio": max_entry["ratio"],
            "max_oz": max_entry["oz"],
            "max_freq_khz": max_entry["freq_khz"],
            "max_over_min_m1_pct": (max_entry["ratio"] / min_entry["ratio"] - 1.0) * 100.0,
        },
        "at_0p2khz": at_first,
        "selected_freqs": selected,
        "by_oz": by_oz,
        "frequency_dependence": {
            "all_oz_min_ratio_at_first_frequency": all(_isclose(fv[0], float(min_freq_by_oz[str(oz)])) for oz in ozs),
            "min_freq_khz_by_oz": min_freq_by_oz,
            "max_freq_khz_by_oz": max_freq_by_oz,
            "spearman_rho_by_oz": rho_by_oz,
            "spearman_rho_range": [min(rho_by_oz.values()), max(rho_by_oz.values())],
            "ratio_10mhz_over_first_freq_by_oz": endpoint_ratios,
            "ratio_10mhz_over_first_freq_range": [min(endpoint_ratios.values()), max(endpoint_ratios.values())],
            "varies_with_frequency_for_every_oz": all(
                max(ratios[oz]) > min(ratios[oz]) and ratios[oz][-1] > ratios[oz][idx_first] for oz in ozs
            ),
        },
        "copper_weight_dependence": {
            "varies_with_copper_weight_at_first_frequency": (v0_max - v0_min) > 0.0,
            "strictly_increasing_with_oz_at_first_frequency": at_first["strictly_increasing_with_oz"],
            "max_cross_oz_spread_all_freqs": max_spread,
            "cross_oz_spread_at_selected_freqs_pct": {
                str(item["freq_khz"]): item["max_over_min_m1_pct"] for item in selected
            },
            "varies_with_copper_weight": any(item["max"] > item["min"] for item in selected),
        },
    }


def one_d_shape_reference() -> dict[str, Any]:
    """Dimensionless 1-D Dowell and symmetric-slab reference table (no geometry mapping)."""
    delta_skin = skin_depth(ONE_D_REFERENCE_FREQ_HZ, COPPER_RHO_20_OHM_M)
    table: list[dict[str, Any]] = []
    for delta in ONE_D_DELTAS:
        h = delta * delta_skin
        row: dict[str, Any] = {"delta_h_over_skin_depth": delta}
        for m in ONE_D_DOWELL_M_VALUES:
            fr = dowell_foil_factor(h, ONE_D_REFERENCE_FREQ_HZ, m_layers=m)
            row[f"dowell_m{m}_fr"] = fr
            row[f"dowell_m{m}_raw_shape_fr_over_delta"] = fr / delta
        sym_fr = slab_ac_resistance_factor(0.5 * h, ONE_D_REFERENCE_FREQ_HZ)
        row["symmetric_slab_fr"] = sym_fr
        row["symmetric_slab_raw_shape_fr_over_delta"] = sym_fr / delta
        table.append(row)

    grid_n = 500
    log_lo, log_hi = math.log10(0.02), math.log10(100.0)
    dense = [10.0 ** (log_lo + (log_hi - log_lo) * i / (grid_n - 1)) for i in range(grid_n)]
    minima: dict[str, Any] = {}
    for m in ONE_D_DOWELL_M_VALUES:
        best = min(
            dense,
            key=lambda d: dowell_foil_factor(d * delta_skin, ONE_D_REFERENCE_FREQ_HZ, m_layers=m) / d,
        )
        minima[f"dowell_m{m}"] = {
            "delta_at_minimum": best,
            "raw_shape_min": dowell_foil_factor(best * delta_skin, ONE_D_REFERENCE_FREQ_HZ, m_layers=m) / best,
        }
    sym_best = min(dense, key=lambda d: slab_ac_resistance_factor(0.5 * d * delta_skin, ONE_D_REFERENCE_FREQ_HZ) / d)
    minima["symmetric_slab"] = {
        "delta_at_minimum": sym_best,
        "raw_shape_min": slab_ac_resistance_factor(0.5 * sym_best * delta_skin, ONE_D_REFERENCE_FREQ_HZ) / sym_best,
    }
    monotonic = {
        "dowell_m1": all(table[i + 1]["dowell_m1_fr"] > table[i]["dowell_m1_fr"] for i in range(len(table) - 1)),
        "dowell_m2": all(table[i + 1]["dowell_m2_fr"] > table[i]["dowell_m2_fr"] for i in range(len(table) - 1)),
        "dowell_m4": all(table[i + 1]["dowell_m4_fr"] > table[i]["dowell_m4_fr"] for i in range(len(table) - 1)),
        "symmetric_slab": all(
            table[i + 1]["symmetric_slab_fr"] > table[i]["symmetric_slab_fr"] for i in range(len(table) - 1)
        ),
    }
    return {
        "status": "DIMENSIONLESS_QUALITATIVE_REFERENCE_ONLY",
        "mapping_performed": False,
        "absolute_validation_performed": False,
        "maxwell_or_femm_reproduction_claimed": False,
        "definitions": {
            "delta": "Delta = h / skin_depth(f) = h * sqrt(pi * f * mu0 * mu_r / rho)",
            "dowell_m": "engine.dowell_foil_factor: m-layer block, one-sided classical Dowell field",
            "symmetric_slab": "eddy.slab_ac_resistance_factor(h/2, f) = Re[(z/2)*coth(z/2)] with fields +-K/2 on both faces",
            "raw_shape": "F_R / Delta is proportional to fixed-current raw loss versus thickness at fixed frequency",
            "reference_constants": {
                "reference_frequency_hz": ONE_D_REFERENCE_FREQ_HZ,
                "rho_ohm_m": COPPER_RHO_20_OHM_M,
                "mu_r": 1.0,
                "note": "Used only to evaluate dimensionless F_R(Delta); no observed oz or kHz is mapped to Delta.",
            },
        },
        "table": table,
        "asymptotic_properties": {
            "fr_strictly_increasing_with_delta_on_reference_table": monotonic,
            "dowell_high_delta_fr_per_delta": {"m1": 1.0, "m2": 3.0, "m4": 11.0},
            "symmetric_high_delta_fr_per_delta": 0.5,
            "high_frequency_fr_log10_slope_in_strong_skin_limit": 0.5,
            "raw_loss_shape_FR_over_delta_minimum": minima,
        },
    }


# ---------------------------------------------------------------------------
# Core analysis from parsed tables
# ---------------------------------------------------------------------------


def analyze_parsed_tables(parsed: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Compute all trend/ratio/1-D-comparison sections from validated parsed tables."""
    fbw_table = parsed["FBW"]
    int_table = parsed["INT"]
    ozs = list(fbw_table["oz_values"])
    freqs = fbw_table["by_oz"][ozs[0]]["frequencies_khz"]

    # Cross-table grid identity.
    for key in ("FBW", "INT"):
        for oz in ozs:
            grid = parsed[key]["by_oz"][oz]["frequencies_khz"]
            _require(
                len(grid) == len(freqs) and all(_isclose(a, b, rel_tol=1e-12, abs_tol=1e-12) for a, b in zip(freqs, grid)),
                f"{key} oz={oz}: frequency grid differs across tables",
            )

    fbw_curves = {oz: fbw_table["by_oz"][oz]["solid_loss_w"] for oz in ozs}
    int_curves = {oz: int_table["by_oz"][oz]["solid_loss_w"] for oz in ozs}
    curves = {"FBW": fbw_curves, "INT": int_curves}

    table_stats: dict[str, Any] = {}
    for key in ("FBW", "INT"):
        all_losses = [x for oz in ozs for x in curves[key][oz]]
        lo_oz, lo_i = min(((oz, i) for oz in ozs for i in range(len(freqs))), key=lambda t: curves[key][t[0]][t[1]])
        hi_oz, hi_i = max(((oz, i) for oz in ozs for i in range(len(freqs))), key=lambda t: curves[key][t[0]][t[1]])
        table_stats[key] = {
            "numeric_rows": len(parsed[key]["rows"]),
            "oz_values": ozs,
            "points_per_oz": len(freqs),
            "frequency_khz_min": freqs[0],
            "frequency_khz_max": freqs[-1],
            "solid_loss_w_min": min(all_losses),
            "solid_loss_w_min_at": {"oz": lo_oz, "freq_khz": freqs[lo_i]},
            "solid_loss_w_max": max(all_losses),
            "solid_loss_w_max_at": {"oz": hi_oz, "freq_khz": freqs[hi_i]},
        }

    # --- Frequency grid and curve shape ------------------------------------
    grid = frequency_grid_regularity(freqs)
    grid["identical_across_oz_and_tables"] = True
    freq_by_table: dict[str, Any] = {}
    dip_ranges: dict[str, list[float]] = {}
    min_freq_ranges: dict[str, list[float]] = {}
    for key in ("FBW", "INT"):
        summaries = {str(oz): curve_shape_summary(freqs, curves[key][oz]) for oz in ozs}
        dips = [summaries[str(oz)]["dip_below_first_pct"] for oz in ozs]
        min_freqs = [summaries[str(oz)]["min_freq_khz"] for oz in ozs]
        freq_by_table[key] = {
            "by_oz": summaries,
            "all_curves_have_single_local_minimum": all(
                len(summaries[str(oz)]["turning_points"]) == 1
                and summaries[str(oz)]["turning_points"][0]["kind"] == "local_min"
                for oz in ozs
            ),
            "all_curves_strictly_increasing_after_minimum": all(
                summaries[str(oz)]["strictly_increasing_after_min"] for oz in ozs
            ),
            "all_curves_strictly_decreasing_before_minimum": all(
                summaries[str(oz)]["strictly_decreasing_before_min"] for oz in ozs
            ),
        }
        dip_ranges[key] = [min(dips), max(dips)]
        min_freq_ranges[key] = [min(min_freqs), max(min_freqs)]
    frequency_trends = {
        "grid": grid,
        "by_table": freq_by_table,
        "dip_below_first_pct_range": dip_ranges,
        "min_freq_khz_range": min_freq_ranges,
        "all_12_curves_have_one_local_minimum_then_strict_rise": all(
            freq_by_table[key]["all_curves_have_single_local_minimum"]
            and freq_by_table[key]["all_curves_strictly_increasing_after_minimum"]
            for key in ("FBW", "INT")
        ),
    }

    # --- Band power-law fits ------------------------------------------------
    band_by_table: dict[str, Any] = {}
    for key in ("FBW", "INT"):
        band_by_table[key] = {str(oz): band_power_law_fits(freqs, curves[key][oz]) for oz in ozs}
    band_fits = {
        "definitions": [
            {"name": name, "freq_min_khz": lo, "freq_max_khz": hi} for name, lo, hi in BANDS
        ],
        "model": "log10(SolidLoss_w) = intercept + slope * log10(freq_khz) over grid points inside each band",
        "by_table": band_by_table,
    }

    # --- Copper-thickness trends -------------------------------------------
    thickness_fits: list[dict[str, Any]] = []
    for key in ("FBW", "INT"):
        for target in THICKNESS_FIT_FREQS_KHZ:
            idx = find_grid_index(freqs, target, f"{key} thickness-fit frequency")
            values = [curves[key][oz][idx] for oz in ozs]
            fit = loglog_fit([float(oz) for oz in ozs], values)
            thickness_fits.append(
                {
                    "table": key,
                    "freq_khz": freqs[idx],
                    "exponent": fit["slope"],
                    "prefactor": fit["prefactor"],
                    "r2": fit["r2"],
                    "n_oz": fit["n"],
                    "p_1oz_w": values[0],
                    "p_6oz_w": values[-1],
                    "p_1oz_over_p_6oz": values[0] / values[-1],
                    "argmin_oz": min(ozs, key=lambda oz: curves[key][oz][idx]),
                    "argmax_oz": max(ozs, key=lambda oz: curves[key][oz][idx]),
                }
            )

    first_idx = 0
    p_times_oz: dict[str, Any] = {}
    for key in ("FBW", "INT"):
        vals = [curves[key][oz][first_idx] * oz for oz in ozs]
        p_times_oz[key] = {
            "frequency_khz": freqs[first_idx],
            "values_w_oz_by_oz": {str(oz): vals[i] for i, oz in enumerate(ozs)},
            "drift_first_to_last_pct": (vals[-1] / vals[0] - 1.0) * 100.0,
        }

    normalized_after_first = [f for f in EXPECTED_SELECTED_FREQS_KHZ if not _isclose(f, freqs[0])]
    normalized_rise: dict[str, Any] = {}
    for key in ("FBW", "INT"):
        per_freq: dict[str, Any] = {}
        for target in normalized_after_first:
            idx = find_grid_index(freqs, target, f"{key} normalized-rise frequency")
            vals = [curves[key][oz][idx] / curves[key][oz][first_idx] for oz in ozs]
            per_freq[str(freqs[idx])] = {
                "freq_khz": freqs[idx],
                "by_oz": {str(oz): vals[i] for i, oz in enumerate(ozs)},
                "strictly_increasing_with_oz": all(vals[i] < vals[i + 1] for i in range(len(vals) - 1)),
            }
        normalized_rise[key] = per_freq

    transitions = {key: thickness_transitions(freqs, curves[key], ozs) for key in ("FBW", "INT")}
    end_idx = len(freqs) - 1
    ten_mhz: dict[str, Any] = {}
    for key in ("FBW", "INT"):
        vals = {str(oz): curves[key][oz][end_idx] for oz in ozs}
        vals_all = [curves[key][oz][end_idx] for oz in ozs]
        vals_2_6 = [curves[key][oz][end_idx] for oz in ozs if oz >= 2]
        best = min(ozs, key=lambda oz: curves[key][oz][end_idx])
        worst = max(ozs, key=lambda oz: curves[key][oz][end_idx])
        ten_mhz[key] = {
            "freq_khz": freqs[end_idx],
            "by_oz": vals,
            "argmin_oz": best,
            "argmax_oz": worst,
            "spread_2_6oz_max_over_min_m1_pct": (max(vals_2_6) / min(vals_2_6) - 1.0) * 100.0,
            "spread_all_oz_max_over_min_m1_pct": (max(vals_all) / min(vals_all) - 1.0) * 100.0,
            "oz1_over_oz6_m1_pct": (curves[key][1][end_idx] / curves[key][6][end_idx] - 1.0) * 100.0,
            "oz1_over_min_all_oz_m1_pct": (curves[key][1][end_idx] / min(vals_all) - 1.0) * 100.0,
        }
    copper_trends = {
        "oz_role": "ordinal thickness proxy only; 1 oz is NOT converted to micrometres",
        "selected_frequency_thickness_fits": thickness_fits,
        "p_times_oz_at_first_frequency": p_times_oz,
        "normalized_rise_vs_first_frequency": normalized_rise,
        "best_oz_transitions": transitions,
        "ten_mhz_endpoint": ten_mhz,
    }

    # --- Cross-winding ratio ------------------------------------------------
    ratio = cross_winding_ratio_analysis(fbw_curves, int_curves, freqs, ozs, EXPECTED_SELECTED_FREQS_KHZ)
    at_first_ratio = ratio["at_0p2khz"]

    # Convenience metrics for comparisons / anomalies / observations.
    def fit_at(table: str, freq: float) -> dict[str, Any]:
        return next(
            row for row in thickness_fits if row["table"] == table and _isclose(row["freq_khz"], freq)
        )

    fbw_0p2, int_0p2 = fit_at("FBW", 0.2), fit_at("INT", 0.2)
    fbw_band = band_by_table["FBW"]
    int_band = band_by_table["INT"]
    high2_fbw = {oz: fbw_band[str(oz)]["high_2_10mhz"]["slope"] for oz in ozs}
    high2_int = {oz: int_band[str(oz)]["high_2_10mhz"]["slope"] for oz in ozs}
    high1_fbw = {oz: fbw_band[str(oz)]["high_1_10mhz"]["slope"] for oz in ozs}
    high1_int = {oz: int_band[str(oz)]["high_1_10mhz"]["slope"] for oz in ozs}
    one_d = one_d_shape_reference()
    minima = one_d["asymptotic_properties"]["raw_loss_shape_FR_over_delta_minimum"]

    # --- 1-D qualitative comparisons ---------------------------------------
    comparisons = [
        {
            "id": "C1",
            "topic": "low_frequency_inverse_thickness_scaling",
            "assessment": "DIRECTIONALLY_CONSISTENT",
            "data_evidence": (
                f"At 0.2 kHz, log-log exponent vs oz: FBW {fbw_0p2['exponent']:+.4f} (R2 {fbw_0p2['r2']:.6f}), "
                f"INT {int_0p2['exponent']:+.4f} (R2 {int_0p2['r2']:.6f}); P(1oz)/P(6oz) = "
                f"{fbw_0p2['p_1oz_over_p_6oz']:.4f} (FBW) / {int_0p2['p_1oz_over_p_6oz']:.4f} (INT). "
                f"Residual P*oz drift oz1->oz6: {p_times_oz['FBW']['drift_first_to_last_pct']:+.3f}% (FBW), "
                f"{p_times_oz['INT']['drift_first_to_last_pct']:+.3f}% (INT)."
            ),
            "one_d_expectation": (
                "1-D DC limit (Delta<<1): F_R -> 1 and fixed-current loss rho*L*I^2/(w*h) scales as h^-1 "
                "(oz^-1), so thicker copper lowers raw loss; ideal 1-D DC scaling keeps P*oz constant."
            ),
            "can_quantitatively_validate": False,
            "note": "Inverse-thickness direction agrees; the small P*oz drift is not explained by ideal 1-D DC scaling and its cause is undecidable.",
        },
        {
            "id": "C2",
            "topic": "normalized_ac_penalty_increases_with_copper_weight",
            "assessment": "DIRECTIONALLY_CONSISTENT",
            "data_evidence": (
                "Normalized rise P(f)/P(0.2 kHz) at 10 MHz is strictly increasing with oz: FBW "
                + ", ".join(f"{oz}oz={normalized_rise['FBW'][str(freqs[-1])]['by_oz'][str(oz)]:.4f}" for oz in ozs)
                + "; INT "
                + ", ".join(f"{oz}oz={normalized_rise['INT'][str(freqs[-1])]['by_oz'][str(oz)]:.4f}" for oz in ozs)
                + "."
            ),
            "one_d_expectation": (
                "At fixed frequency and current, Dowell F_R(Delta) and symmetric-slab F_R(Delta) are strictly "
                "increasing with Delta = h/skin_depth; thicker copper therefore has a larger relative AC penalty."
            ),
            "can_quantitatively_validate": False,
            "note": "Ordinal direction agrees for both tables; magnitudes are not mapped because absolute thickness/frequency-to-Delta scale is unknown.",
        },
        {
            "id": "C3",
            "topic": "minimum_raw_loss_copper_weight_shifts_thinner_with_frequency",
            "assessment": "DIRECTIONALLY_CONSISTENT_ORDINAL_ONLY",
            "data_evidence": (
                "Best (minimum raw SolidLoss) oz transitions: FBW "
                + " -> ".join(f"{e['best_oz']}oz@{e['since_freq_khz']:.6g}kHz" for e in transitions["FBW"])
                + "; INT "
                + " -> ".join(f"{e['best_oz']}oz@{e['since_freq_khz']:.6g}kHz" for e in transitions["INT"])
                + f". At 10 MHz best oz is FBW {ten_mhz['FBW']['argmin_oz']}oz and INT {ten_mhz['INT']['argmin_oz']}oz."
            ),
            "one_d_expectation": (
                "For fixed current, the fixed-frequency raw-loss shape F_R(Delta)/Delta has an interior minimum at "
                f"finite Delta (Dowell m=1: {minima['dowell_m1']['delta_at_minimum']:.3f}, m=2: "
                f"{minima['dowell_m2']['delta_at_minimum']:.3f}, m=4: {minima['dowell_m4']['delta_at_minimum']:.3f}; "
                f"symmetric slab: {minima['symmetric_slab']['delta_at_minimum']:.3f}). As f rises, Delta=h/delta(f) "
                "rises, so the loss-minimising thickness shifts thinner roughly as f^-1/2."
            ),
            "can_quantitatively_validate": False,
            "note": "Transition ordering agrees qualitatively with Dowell-type proximity/plateau behaviour; absolute transition frequencies are not predicted because Delta(kHz,oz) is not mapped. Slab/m=1 minima are shallow.",
        },
        {
            "id": "C4",
            "topic": "high_frequency_power_law_slope",
            "assessment": "PARTIALLY_CONSISTENT",
            "data_evidence": (
                "OLS slopes over 2-10 MHz (FBW): "
                + ", ".join(f"{oz}oz={high2_fbw[oz]:.3f}" for oz in ozs)
                + "; (INT): "
                + ", ".join(f"{oz}oz={high2_int[oz]:.3f}" for oz in ozs)
                + ". 1-10 MHz slopes (FBW): "
                + ", ".join(f"{oz}oz={high1_fbw[oz]:.3f}" for oz in ozs)
                + "; (INT): "
                + ", ".join(f"{oz}oz={high1_int[oz]:.3f}" for oz in ozs)
                + "."
            ),
            "one_d_expectation": (
                "In the strong-skin limit (Delta>>1) both Dowell and symmetric-slab F_R scale as Delta ~ sqrt(f), "
                "so the log-log frequency slope approaches 0.5 for every thickness; finite-Delta curves are flatter."
            ),
            "can_quantitatively_validate": False,
            "note": (
                "Thicker-copper subsets sit near 0.5 (FBW 5-6 oz; INT 2-6 oz at 2-10 MHz) which is directionally "
                "consistent, but FBW 1-3 oz and INT 1 oz are far below 0.5 and no Delta scale is available to check "
                "whether that is finite-Delta behaviour or another effect."
            ),
        },
        {
            "id": "C5",
            "topic": "high_frequency_raw_loss_plateau_across_thickness",
            "assessment": "MIXED_INT_PARTIAL_CONSISTENT_FBW_OZ1_NOT_EXPLAINED",
            "data_evidence": (
                f"At 10 MHz, INT 2-6 oz span {ten_mhz['INT']['spread_2_6oz_max_over_min_m1_pct']:.3f}% "
                f"(1 oz is {abs(ten_mhz['INT']['oz1_over_oz6_m1_pct']):.2f}% below 6 oz); FBW 2-6 oz span "
                f"{ten_mhz['FBW']['spread_2_6oz_max_over_min_m1_pct']:.3f}% while FBW 1 oz is "
                f"{ten_mhz['FBW']['oz1_over_oz6_m1_pct']:+.2f}% vs 6 oz and "
                f"{ten_mhz['FBW']['oz1_over_min_all_oz_m1_pct']:+.2f}% vs the all-oz minimum. "
                "10 MHz raw SolidLoss by oz: FBW "
                + ", ".join(f"{oz}oz={ten_mhz['FBW']['by_oz'][str(oz)]:.4f}" for oz in ozs)
                + " W; INT "
                + ", ".join(f"{oz}oz={ten_mhz['INT']['by_oz'][str(oz)]:.4f}" for oz in ozs)
                + " W."
            ),
            "one_d_expectation": (
                "At fixed current, strong-skin loss becomes independent of thickness (P ~ I^2*rho*L*C/(w*delta) ~ sqrt(f)); "
                "thinner foils not yet asymptotic should sit at or below the plateau, not above it."
            ),
            "can_quantitatively_validate": False,
            "note": "INT 2-6 oz plateau with 1 oz below is directionally consistent; the FBW 1 oz value above all thicker foils is not explained by simple fixed-current 1-D thickness scaling. Cause is undecidable (undocumented geometry/excitation/2-D/3-D effects possible).",
        },
        {
            "id": "C6",
            "topic": "frequency_monotonicity_and_low_band_dip",
            "assessment": "SMALL_SYSTEMATIC_DEVIATION_FROM_SIMPLE_1D",
            "data_evidence": (
                f"All 12 curves have exactly one local minimum at {min_freq_ranges['INT'][0]:.4g}-"
                f"{min_freq_ranges['FBW'][1]:.4g} kHz and then rise strictly to 10 MHz; dip below the 0.2 kHz value is "
                f"{dip_ranges['FBW'][0]:.4f}-{dip_ranges['FBW'][1]:.4f}% (FBW) and "
                f"{dip_ranges['INT'][0]:.4f}-{dip_ranges['INT'][1]:.4f}% (INT)."
            ),
            "one_d_expectation": (
                "At fixed thickness, Dowell/symmetric-slab F_R increases monotonically with frequency from its DC value; "
                "no low-frequency loss dip is predicted."
            ),
            "can_quantitatively_validate": False,
            "note": "The dip is shallow (0.06-0.07%) and systematic across all curves; because no mesh/tolerance metadata exist, physics vs numerical/solver effects cannot be distinguished.",
        },
        {
            "id": "C7",
            "topic": "fbw_vs_int_relative_frequency_rise",
            "assessment": "DESCRIPTIVE_ONLY_NOT_A_1D_TEST",
            "data_evidence": (
                f"R=INT/FBW ranges from {ratio['global']['min_ratio']:.6f} ({ratio['global']['min_oz']} oz, "
                f"{ratio['global']['min_freq_khz']:g} kHz) to {ratio['global']['max_ratio']:.6f} "
                f"({ratio['global']['max_oz']} oz, {ratio['global']['max_freq_khz']:g} kHz); at 10 MHz by oz: "
                + ", ".join(f"{oz}oz={ratio['ratios_by_oz'][str(oz)][-1]:.4f}" for oz in ozs)
                + f". 10 MHz/0.2 kHz ratio-of-R spans {ratio['frequency_dependence']['ratio_10mhz_over_first_freq_range'][0]:.3f}-"
                f"{ratio['frequency_dependence']['ratio_10mhz_over_first_freq_range'][1]:.3f}."
            ),
            "one_d_expectation": (
                "A single 1-D slab has no FBW/INT configuration; Dowell m-layer F_R depends on layer count and field "
                "distribution, which are not documented or mapped."
            ),
            "can_quantitatively_validate": False,
            "note": "FBW's relative frequency rise is smaller than INT's for the same oz, compatible with a lower proximity/field-balance penalty, but that remains an interpretation; the 0.2 kHz R offset (~1.092) shows the tables are not like-for-like.",
        },
        {
            "id": "C8",
            "topic": "absolute_loss_or_skin_depth_ratio_mapping",
            "assessment": "NOT_TESTABLE_UNDECIDABLE",
            "data_evidence": (
                "Only (oz, Freq [kHz], SolidLoss [W]) are tabulated; no geometry, current, turns, layer count, stackup, "
                "solver dimensionality, mesh/convergence or temperature is present."
            ),
            "one_d_expectation": (
                "Absolute P/R_ac or Delta mapping needs thickness h, current I_rms, length/width, layer number/order "
                "and boundary fields; none is available."
            ),
            "can_quantitatively_validate": False,
            "note": "Assigning 1 oz = 35 um, a layer count, or mapping kHz to Delta would fabricate missing inputs; explicitly not done. No L3/FEMM reproduction is claimed.",
        },
    ]
    assessment_counts = dict(Counter(c["assessment"] for c in comparisons))
    one_d_section = {
        "status": "DIMENSIONLESS_QUALITATIVE_TREND_COMPARISON_ONLY_NOT_VALIDATION",
        "absolute_validation_allowed": False,
        "mapping_of_oz_to_thickness_or_khz_to_delta_performed": False,
        "feemm_or_maxwell_l3_reproduction_claimed": False,
        "theoretical_reference": one_d,
        "comparisons": comparisons,
        "assessment_counts": assessment_counts,
        "all_comparisons_quantitative_validation": False,
    }

    # --- Anomalies / notes --------------------------------------------------
    anomalies = [
        {
            "id": "AN-01",
            "severity": "NOTE",
            "kind": "FREQUENCY_GRID_IRREGULARITY",
            "summary": "Grid is not uniformly 30 points/decade: three intervals differ from the median log-step, including the near-duplicate pair 1000.0 and 1002.37446725455 kHz.",
            "evidence": {
                "n_points": grid["n_points"],
                "median_log10_step": grid["median_log10_step"],
                "n_regular_intervals": grid["n_regular_intervals"],
                "irregular_intervals": grid["irregular_intervals"],
                "identical_in_both_tables": True,
            },
        },
        {
            "id": "AN-02",
            "severity": "NOTE",
            "kind": "SHALLOW_LOW_FREQUENCY_LOSS_DIP",
            "summary": "Every curve dips by 0.055-0.070% from 0.2 kHz to a single local minimum at 1.26-3.70 kHz, then rises strictly to 10 MHz; data are not frequency-monotonic over the full sweep.",
            "evidence": {
                "min_freq_khz_range": min_freq_ranges,
                "dip_below_first_pct_range": dip_ranges,
                "all_curves_single_local_minimum_then_rise": frequency_trends["all_12_curves_have_one_local_minimum_then_strict_rise"],
            },
        },
        {
            "id": "AN-03",
            "severity": "NOTE",
            "kind": "SMALL_P_TIMES_OZ_DRIFT_AT_LOW_FREQUENCY",
            "summary": "At 0.2 kHz P*oz is not exactly constant across copper weights: it rises slightly from oz1 to oz6 in both tables.",
            "evidence": {
                "FBW_drift_pct": p_times_oz["FBW"]["drift_first_to_last_pct"],
                "INT_drift_pct": p_times_oz["INT"]["drift_first_to_last_pct"],
            },
        },
        {
            "id": "AN-04",
            "severity": "NOTE",
            "kind": "FBW_1OZ_HIGH_FREQUENCY_OUTLIER",
            "summary": "At 10 MHz FBW 1 oz loss is above all thicker FBW entries (and above the 2-6 oz cluster), unlike the fixed-current 1-D plateau expectation and unlike INT where 1 oz is below the 2-6 oz cluster.",
            "evidence": {
                "FBW_10mhz_by_oz_w": ten_mhz["FBW"]["by_oz"],
                "FBW_1oz_vs_6oz_pct": ten_mhz["FBW"]["oz1_over_oz6_m1_pct"],
                "FBW_1oz_vs_all_oz_min_pct": ten_mhz["FBW"]["oz1_over_min_all_oz_m1_pct"],
                "INT_10mhz_by_oz_w": ten_mhz["INT"]["by_oz"],
                "INT_1oz_vs_6oz_pct": ten_mhz["INT"]["oz1_over_oz6_m1_pct"],
            },
        },
        {
            "id": "AN-05",
            "severity": "NOTE",
            "kind": "NONCONSTANT_BUT_TINY_RATIO_AT_0P2KHZ",
            "summary": "INT/FBW at 0.2 kHz is numerically nonconstant and strictly increasing with oz, matching the V0.1.6 rounded range 1.0915-1.0922, but its total span is only 0.0578% of the mean.",
            "evidence": {
                "by_oz": at_first_ratio["by_oz"],
                "range": at_first_ratio["range"],
                "range_pct_of_mean": at_first_ratio["range_pct_of_mean"],
                "strictly_increasing_with_oz": at_first_ratio["strictly_increasing_with_oz"],
                "v016_observation_check": at_first_ratio["v016_observation_check"],
            },
        },
    ]

    # --- Direct observations / assumptions / undecidable -------------------
    direct_observations = [
        {
            "id": "OBS-01",
            "statement": "Each table has 858 numeric rows = 6 oz x 143 frequencies, 0.2-10000 kHz; FBW and INT share the same strictly increasing frequency grid; no non-finite, non-positive, duplicate (oz,f) or missing cells were found.",
            "evidence": "integrity / data_summary; parsed raw .tab rows",
        },
        {
            "id": "OBS-02",
            "statement": (
                f"The grid has {grid['n_regular_intervals']} of {grid['n_intervals']} intervals at median log10 step "
                f"{grid['median_log10_step']:.8f} (~{grid['approx_points_per_decade']:.1f} pts/decade); the 1000.0 -> "
                f"{grid['min_log10_step']['to_khz']:.6f} kHz interval is only {grid['min_log10_step']['freq_gap_pct']:.4f}% wide."
            ),
            "evidence": "frequency_trends.grid / anomalies[AN-01]",
        },
        {
            "id": "OBS-03",
            "statement": (
                f"All 12 loss curves are non-monotonic in frequency: each falls by {min(dip_ranges['FBW'][0], dip_ranges['INT'][0]):.4f}-"
                f"{max(dip_ranges['FBW'][1], dip_ranges['INT'][1]):.4f}% to a single minimum at "
                f"{min(min_freq_ranges['INT'][0], min_freq_ranges['FBW'][0]):.4f}-{max(min_freq_ranges['INT'][1], min_freq_ranges['FBW'][1]):.4f} kHz, "
                "then rises strictly to 10 MHz."
            ),
            "evidence": "frequency_trends.by_table / anomalies[AN-02]",
        },
        {
            "id": "OBS-04",
            "statement": (
                f"At 0.2 kHz raw loss scales nearly as oz^-1 (FBW exponent {fbw_0p2['exponent']:+.4f}, INT {int_0p2['exponent']:+.4f}); "
                f"P*oz drifts by {p_times_oz['FBW']['drift_first_to_last_pct']:+.3f}% (FBW) and {p_times_oz['INT']['drift_first_to_last_pct']:+.3f}% (INT) from oz1 to oz6."
            ),
            "evidence": "copper_thickness_trends / anomalies[AN-03]",
        },
        {
            "id": "OBS-05",
            "statement": (
                "At 10 MHz the normalized rise P/P(0.2 kHz) increases monotonically with oz: FBW "
                f"{normalized_rise['FBW'][str(freqs[-1])]['by_oz']['1']:.4f} (1 oz) to {normalized_rise['FBW'][str(freqs[-1])]['by_oz']['6']:.4f} (6 oz); INT "
                f"{normalized_rise['INT'][str(freqs[-1])]['by_oz']['1']:.4f} (1 oz) to {normalized_rise['INT'][str(freqs[-1])]['by_oz']['6']:.4f} (6 oz)."
            ),
            "evidence": "copper_thickness_trends.normalized_rise_vs_first_frequency",
        },
        {
            "id": "OBS-06",
            "statement": (
                "The raw-loss-minimising copper weight shifts thinner as frequency rises: FBW "
                + " -> ".join(str(e["best_oz"]) for e in transitions["FBW"])
                + " oz; INT "
                + " -> ".join(str(e["best_oz"]) for e in transitions["INT"])
                + f" oz. At 10 MHz FBW 1 oz is {ten_mhz['FBW']['oz1_over_min_all_oz_m1_pct']:+.2f}% above the all-oz minimum, while INT 2-6 oz span only {ten_mhz['INT']['spread_2_6oz_max_over_min_m1_pct']:.3f}%."
            ),
            "evidence": "copper_thickness_trends.best_oz_transitions / ten_mhz_endpoint / anomalies[AN-04]",
        },
        {
            "id": "OBS-07",
            "statement": (
                f"R=INT/FBW at 0.2 kHz is {at_first_ratio['min']:.6f} (1 oz) to {at_first_ratio['max']:.6f} (6 oz): nonconstant, "
                f"strictly increasing with oz, rounded range {at_first_ratio['v016_observation_check']['observed_rounded_4dp_range']} "
                f"(matches V0.1.6: {at_first_ratio['v016_observation_check']['matches_v016_rounded_range']}), total span "
                f"{at_first_ratio['range']:.6g} = {at_first_ratio['range_pct_of_mean']:.4f}% of mean."
            ),
            "evidence": "cross_winding_ratio_int_over_fbw.at_0p2khz / anomalies[AN-05]",
        },
        {
            "id": "OBS-08",
            "statement": (
                f"R varies strongly with frequency and copper weight: minimum {ratio['global']['min_ratio']:.6f} at "
                f"{ratio['global']['min_oz']} oz/{ratio['global']['min_freq_khz']:g} kHz, maximum {ratio['global']['max_ratio']:.6f} at "
                f"{ratio['global']['max_oz']} oz/{ratio['global']['max_freq_khz']:g} kHz; at 10 MHz it spans "
                f"{min(ratio['ratios_by_oz'][str(oz)][-1] for oz in ozs):.4f}-{max(ratio['ratios_by_oz'][str(oz)][-1] for oz in ozs):.4f} across oz."
            ),
            "evidence": "cross_winding_ratio_int_over_fbw",
        },
        {
            "id": "OBS-09",
            "statement": "Both raw .tab files, README and manifest match their pinned SHA-256 values; manifest dataset contexts and all 48 selected structured cases match the raw tables.",
            "evidence": "source / integrity / data_summary.manifest_consistency",
        },
    ]
    assumptions = [
        {
            "id": "ASM-01",
            "assumption": "Integer oz (1-6) is used only as an ordered thickness proxy (thicker oz means thicker copper).",
            "supported_by_pinned_source": False,
            "why_needed": "To discuss thickness trends without converting oz to SI thickness.",
            "if_false_or_different": "Thickness ordering/interpretation would change; no oz-to-mm conclusion is drawn.",
        },
        {
            "id": "ASM-02",
            "assumption": "Within each table, the undocumented excitation/current and winding layout are identical across oz and frequency, so Watts may be compared across the sweep.",
            "supported_by_pinned_source": False,
            "why_needed": "To read raw SolidLoss versus oz/f as a thickness/frequency response rather than a changed excitation.",
            "if_false_or_different": "Raw cross-oz/cross-frequency comparisons could mix geometry/excitation changes; within-table trend conclusions would weaken.",
        },
        {
            "id": "ASM-03",
            "assumption": "The FBW and INT tables are treated as two different winding arrangements without assuming identical conductor geometry, turns or normalization.",
            "supported_by_pinned_source": False,
            "why_needed": "The 0.2 kHz ratio ~1.092 already indicates non-identical DC loss scaling.",
            "if_false_or_different": "Cross-table R remains a data ratio, never an efficiency or same-geometry comparison regardless.",
        },
        {
            "id": "ASM-04",
            "assumption": "The SolidLoss column is the copper winding AC/eddy loss of the simulated winding, as described by 'winding AC loss' in the pinned README; no core/other loss is assumed.",
            "supported_by_pinned_source": True,
            "why_needed": "To interpret the column as winding loss at all.",
            "if_false_or_different": "The column could include other loss contributions; only the tabulated number itself remains certain.",
        },
        {
            "id": "ASM-05",
            "assumption": "1-D Dowell/symmetric-slab theory is applied only through dimensionless Delta and fixed-current shim-free foil assumptions for ordinal/trend comparison.",
            "supported_by_pinned_source": False,
            "why_needed": "To contextualize signs and high-frequency slopes without claiming an absolute model match.",
            "if_false_or_different": "Trend comparisons are qualitative context only and are not used as validation either way.",
        },
    ]
    undecidable = [
        {
            "id": "UND-01",
            "question": "Is the external data a Maxwell 2-D or 3-D solve, what excitation/mesh/convergence/temperature produced it, and can any L3 or FEMM 2-D model be reproduced or validated from it?",
            "why": "The pinned README provides none of these settings; absolute loss/R_ac and field topology are unavailable. NOT_TESTABLE.",
        },
        {
            "id": "UND-02",
            "question": "What absolute copper thickness, layer count/order, width/length, current, or Delta=h/skin_depth corresponds to each (oz, kHz)?",
            "why": "No geometry or current metadata; converting oz to micrometres or fitting a Delta scale would be fabrication/calibration without authority.",
        },
        {
            "id": "UND-03",
            "question": "Is the 0.055-0.070% low-frequency dip physical (2-D/3-D redistribution, temperature, etc.) or a numerical/mesh artifact?",
            "why": "No error bars, mesh-convergence or repeat-run data are present.",
        },
        {
            "id": "UND-04",
            "question": "Why is FBW 1 oz loss at 10 MHz above all thicker FBW entries (41.5% above the 2 oz minimum) while INT 2-6 oz form a tight plateau?",
            "why": "Could reflect undocumented geometry/excitation differences, 2-D/3-D effects, layer/field-balance details or solver setup; cannot be attributed from the table alone.",
        },
        {
            "id": "UND-05",
            "question": "What causes the 0.0578% oz-dependence of INT/FBW at 0.2 kHz, the 0.66-0.72% P*oz drift, and deviations from simple 1-D slopes?",
            "why": "The tiny variations are numerically real in the data but have no uncertainty estimate or documented setup; physics vs numerical/model-configuration differences cannot be separated.",
        },
        {
            "id": "UND-06",
            "question": "Is FBW intrinsically lower-loss than INT for equivalent designs?",
            "why": "0.2 kHz R~1.092 indicates non-identical normalization/geometry; only descriptive same-table ratios are available.",
        },
        {
            "id": "UND-07",
            "question": "Do these trends generalize to other copper weights, frequencies, temperatures, cores, waveforms or hardware?",
            "why": "Only 1-6 oz, 0.2-10000 kHz, sinusoidal/undocumented excitation, one undocumented temperature/material state exist; hardware is NOT_RELEASED.",
        },
    ]

    return {
        "data_summary": {"tables": table_stats},
        "frequency_trends": frequency_trends,
        "band_power_law_fits": band_fits,
        "copper_thickness_trends": copper_trends,
        "cross_winding_ratio_int_over_fbw": ratio,
        "one_d_dowell_symmetric_comparison": one_d_section,
        "anomalies": anomalies,
        "epistemic_classification": {
            "direct_observations": direct_observations,
            "interpretation_assumptions": assumptions,
            "undecidable_or_not_testable": undecidable,
            "prohibited_inferences": list(PROHIBITED_INFERENCES),
            "counts": {
                "direct_observations": len(direct_observations),
                "interpretation_assumptions": len(assumptions),
                "undecidable_or_not_testable": len(undecidable),
            },
        },
    }


# ---------------------------------------------------------------------------
# Report assembly, integrity and outputs
# ---------------------------------------------------------------------------


def build_report(
    manifest_path: str | Path,
    *,
    expected_manifest_sha256: str | None = PINNED_MANIFEST_SHA256,
    expected_tab_sha256: Mapping[str, str | None] | None = None,
    expected_readme_sha256: str | None = PINNED_README_SHA256,
) -> tuple[dict[str, Any], str]:
    """Verify inputs, run the analysis and return ``(json_report, markdown)`` without writing."""
    manifest_path = Path(manifest_path)
    manifest, manifest_sha = load_manifest(manifest_path, expected_manifest_sha256)
    base_dir = manifest_path.parent
    tab_pins: Mapping[str, str | None] = PINNED_TAB_SHA256 if expected_tab_sha256 is None else expected_tab_sha256

    readme_rec = verify_local_file(
        manifest, base_dir, README_REL, expected_sha256=expected_readme_sha256, label="data_README.md"
    )
    try:
        readme_text = readme_rec["raw"].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FbwTrendDataError("data_README.md is not valid UTF-8 text") from exc
    readme_evidence = extract_readme_evidence(readme_text)

    parsed: dict[str, dict[str, Any]] = {}
    file_records: dict[str, dict[str, Any]] = {}
    structure_summaries: dict[str, dict[str, Any]] = {}
    for spec in WINDING_SPECS:
        key = spec["key"]
        rec = verify_local_file(
            manifest,
            base_dir,
            spec["tab_rel"],
            expected_sha256=tab_pins.get(key),
            label=f"{key} .tab",
        )
        table = parse_tab_bytes(rec["raw"], key)
        structure_summaries[key] = validate_table_structure(table, key)
        parsed[key] = table
        file_records[key] = rec

    # FBW and INT must share exactly the same frequency grid.
    fbw_grid = parsed["FBW"]["by_oz"][1]["frequencies_khz"]
    for oz in OZ_VALUES:
        int_grid = parsed["INT"]["by_oz"][oz]["frequencies_khz"]
        _require(
            len(int_grid) == len(fbw_grid)
            and all(_isclose(a, b, rel_tol=1e-12, abs_tol=1e-12) for a, b in zip(fbw_grid, int_grid)),
            f"INT oz={oz}: frequency grid differs from FBW table",
        )
    consistency = check_manifest_consistency(manifest, parsed)
    core = analyze_parsed_tables(parsed)

    # Confirm inputs did not change while the analysis was running.
    unchanged = sha256_file(manifest_path) == manifest_sha
    for key in ("FBW", "INT"):
        unchanged = unchanged and (
            sha256_file(base_dir / FBW_TAB_RELS[key]) == file_records[key]["sha256"]
        )
    unchanged = unchanged and (sha256_file(base_dir / README_REL) == readme_rec["sha256"])
    _require(unchanged, "one or more read-only inputs changed during analysis")

    checks: list[dict[str, Any]] = [
        {
            "check": "manifest_sha256",
            "passed": True,
            "expected": expected_manifest_sha256.strip().lower() if expected_manifest_sha256 else None,
            "observed": manifest_sha,
        },
        {
            "check": "manifest_schema",
            "passed": True,
            "expected": SOURCE_SCHEMA_VERSION,
            "observed": manifest.get("schema_version"),
        },
    ]
    for key in ("FBW", "INT"):
        rec = file_records[key]
        checks.append(
            {
                "check": f"{key.lower()}_tab_sha256_manifest_and_pinned",
                "passed": True,
                "observed": rec["sha256"],
                "manifest_sha256": rec["manifest_sha256"],
                "pinned_sha256": rec["pinned_sha256"],
                "bytes": rec["bytes"],
            }
        )
        s = structure_summaries[key]
        checks.append(
            {
                "check": f"{key.lower()}_tab_structure",
                "passed": True,
                "numeric_rows": s["numeric_rows"],
                "oz_values": s["oz_values"],
                "points_per_oz": s["points_per_oz"],
                "frequency_khz_min": s["frequency_khz_min"],
                "frequency_khz_max": s["frequency_khz_max"],
                "frequency_grid_identical_across_oz": s["frequency_grid_identical_across_oz"],
                "frequency_grid_strictly_increasing": s["frequency_grid_strictly_increasing"],
            }
        )
    checks.extend(
        [
            {
                "check": "data_readme_sha256_manifest_and_pinned",
                "passed": True,
                "observed": readme_rec["sha256"],
                "manifest_sha256": readme_rec["manifest_sha256"],
                "pinned_sha256": readme_rec["pinned_sha256"],
                "bytes": readme_rec["bytes"],
            },
            {
                "check": "frequency_grids_identical_across_oz_and_tables",
                "passed": True,
                "n_points": len(fbw_grid),
            },
            {
                "check": "manifest_contexts_and_48_selected_cases",
                "passed": True,
                "selected_cases_checked": consistency["selected_cases_checked"],
            },
            {
                "check": "input_files_unchanged_after_analysis",
                "passed": True,
                "files_checked": 4,
            },
        ]
    )

    checks_by_key = {c["check"]: c for c in checks}
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "analysis_id": ANALYSIS_ID,
        "title": "FBW-open ANSYS Maxwell SolidLoss sweeps: independent external-reference trend and usability analysis (V0.1.7)",
        "status": VERIFICATION_STATUS,
        "verification_status": VERIFICATION_STATUS,
        "analysis_status": ANALYSIS_STATUS,
        "pm_dos_validation": False,
        "hardware_status": HARDWARE_STATUS,
        "scope": (
            "Read-only offline re-analysis of the MIT-licensed FBW-open ANSYS SolidLoss sweeps already "
            "collected in planar3d_benchmarks_v015.json. External reference trend analysis only; no solver, "
            "network, input modification, training use, Maxwell/FEMM reproduction or hardware release is claimed."
        ),
        "source": {
            "verification_status": VERIFICATION_STATUS,
            "manifest": {
                "path": SOURCE_REL_PATH,
                "schema_version": manifest.get("schema_version"),
                "sha256": manifest_sha,
                "pinned_sha256": checks_by_key["manifest_sha256"]["expected"],
                "sha256_ok": True,
            },
            "files": {
                "FBW_tab": {
                    "path": FBW_TAB_RELS["FBW"],
                    "bytes": file_records["FBW"]["bytes"],
                    "sha256": file_records["FBW"]["sha256"],
                    "manifest_sha256": file_records["FBW"]["manifest_sha256"],
                    "pinned_sha256": file_records["FBW"]["pinned_sha256"],
                    "sha256_ok": True,
                    "verification_status": VERIFICATION_STATUS,
                },
                "INT_tab": {
                    "path": FBW_TAB_RELS["INT"],
                    "bytes": file_records["INT"]["bytes"],
                    "sha256": file_records["INT"]["sha256"],
                    "manifest_sha256": file_records["INT"]["manifest_sha256"],
                    "pinned_sha256": file_records["INT"]["pinned_sha256"],
                    "sha256_ok": True,
                    "verification_status": VERIFICATION_STATUS,
                },
                "data_readme": {
                    "path": README_REL,
                    "bytes": readme_rec["bytes"],
                    "sha256": readme_rec["sha256"],
                    "manifest_sha256": readme_rec["manifest_sha256"],
                    "pinned_sha256": readme_rec["pinned_sha256"],
                    "sha256_ok": True,
                    "documented_statements": readme_evidence,
                    "verification_status": VERIFICATION_STATUS,
                },
            },
            "provenance": consistency["provenance"],
        },
        "integrity": {
            "status": "PASS_WITH_NOTES",
            "checks": checks,
            "missing_or_invalid": {
                "expected_numeric_rows_per_table": NUMERIC_ROWS_PER_TABLE,
                "observed_numeric_rows": {
                    "FBW": structure_summaries["FBW"]["numeric_rows"],
                    "INT": structure_summaries["INT"]["numeric_rows"],
                },
                "expected_points_per_oz": POINTS_PER_OZ,
                "observed_points_per_oz": {
                    "FBW": structure_summaries["FBW"]["points_per_oz"],
                    "INT": structure_summaries["INT"]["points_per_oz"],
                },
                "missing_cells": 0,
                "nonfinite_values": 0,
                "nonpositive_frequency_or_loss_values": 0,
                "duplicate_oz_frequency_pairs": 0,
                "blank_lines_skipped": parsed["FBW"]["blank_lines_skipped"] + parsed["INT"]["blank_lines_skipped"],
                "frequency_bounds_checked_khz": [FREQ_MIN_KHZ, FREQ_MAX_KHZ],
            },
            "anomalies": core["anomalies"],
            "input_files_unchanged_after_analysis": True,
        },
        "upstream_metadata_gaps": dict(UPSTREAM_METADATA_GAPS),
        "data_summary": {
            **core["data_summary"],
            "manifest_consistency": consistency,
        },
        "frequency_trends": core["frequency_trends"],
        "band_power_law_fits": core["band_power_law_fits"],
        "copper_thickness_trends": core["copper_thickness_trends"],
        "cross_winding_ratio_int_over_fbw": core["cross_winding_ratio_int_over_fbw"],
        "one_d_dowell_symmetric_comparison": core["one_d_dowell_symmetric_comparison"],
        "epistemic_classification": core["epistemic_classification"],
        "limitations": list(LIMITATIONS),
        "prohibited_inferences": list(PROHIBITED_INFERENCES),
        "reproduce": {
            "analysis": "python scripts/analyze_fbw_trends_v017.py",
            "tests": "python -m unittest tests.test_analyze_fbw_trends_v017 -v",
            "writes": "only artifacts/validation/fbw_external_trends_v017.json and .md; source .tab/README/manifest are read-only",
        },
    }
    report = to_jsonable(report)
    markdown = render_markdown(report)
    return report, markdown


def _md_table(headers: Sequence[Any], rows: Sequence[Sequence[Any]]) -> list[str]:
    def cell(value: Any) -> str:
        return str(value).replace("|", "\\|").replace("\n", " ")

    out = ["| " + " | ".join(cell(h) for h in headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for row in rows:
        out.append("| " + " | ".join(cell(v) for v in row) + " |")
    return out


def _f(value: float, digits: int = 6) -> str:
    return f"{value:.{digits}f}"


def _signed_pct(value: float, digits: int = 3) -> str:
    return f"{value:+.{digits}f}%"


def render_markdown(report: Mapping[str, Any]) -> str:
    """Render a compact deterministic Markdown report from the JSON report."""
    lines: list[str] = []
    a = lines.append

    a("# FBW-open ANSYS Maxwell SolidLoss 扫频外部参考：趋势与可用性分析（V0.1.7）")
    a("")
    a(f"- 分析 ID：`{report['analysis_id']}`；schema：`{report['schema_version']}`")
    a(f"- **证据状态**：`{report['status']}`（第三方外部参考，**不是** PM-DOS 求解/验证）；分析状态：`{report['analysis_status']}`；硬件：`{report['hardware_status']}`")
    a("- 范围：只读、离线；未运行 Maxwell/FEMM/任何求解器、未联网、未修改源外部数据。")
    a("")

    src = report["source"]
    man = src["manifest"]
    files = src["files"]
    prov = src["provenance"]
    a("## 1. 输入与 SHA-256")
    a("")
    rows = [
        ["manifest", f"`{man['path']}`", man["pinned_sha256"][:16] + "…", man["sha256"][:16] + "…", "PASS" if man["sha256_ok"] else "FAIL"],
        ["FBW .tab", f"`{files['FBW_tab']['path']}`", files["FBW_tab"]["pinned_sha256"][:16] + "…", files["FBW_tab"]["sha256"][:16] + "…", "PASS" if files["FBW_tab"]["sha256_ok"] else "FAIL"],
        ["INT .tab", f"`{files['INT_tab']['path']}`", files["INT_tab"]["pinned_sha256"][:16] + "…", files["INT_tab"]["sha256"][:16] + "…", "PASS" if files["INT_tab"]["sha256_ok"] else "FAIL"],
        ["data README", f"`{files['data_readme']['path']}`", files["data_readme"]["pinned_sha256"][:16] + "…", files["data_readme"]["sha256"][:16] + "…", "PASS" if files["data_readme"]["sha256_ok"] else "FAIL"],
    ]
    lines.extend(_md_table(["输入", "相对路径", "pin SHA-256 (前 16)", "实算 (前 16)", "核对"], rows))
    a("")
    a(f"- 来源：`{prov['source_repo']}` @ `{prov['commit']}`，许可证 `{prov['license']}`，manifest 检索时间 `{prov.get('retrieved_at')}`，证据类型 `{prov['evidence_type']}`。")
    a(f"- README 证据行：L{files['data_readme']['documented_statements']['ansys_prefix']['line']}（`ansys_` = ANSYS Maxwell / Simplorer FEA）；"
      f"L{files['data_readme']['documented_statements']['fbw_table_description']['line']} / L{files['data_readme']['documented_statements']['int_table_description']['line']}（FBW / INT winding AC loss vs frequency + copper thickness）。")
    a(f"- manifest 上下文与 48 条结构化选取点已逐条回查原始表：{report['data_summary']['manifest_consistency']['selected_cases_checked']} 条，0 不一致；完整性状态 `{report['integrity']['status']}`。")
    a("")

    a("## 2. 数据形态与一致性")
    a("")
    rows = []
    for key, label in (("FBW", "FBW"), ("INT", "INT")):
        t = report["data_summary"]["tables"][key]
        rows.append(
            [
                label,
                t["numeric_rows"],
                f"{t['oz_values'][0]}–{t['oz_values'][-1]}",
                t["points_per_oz"],
                f"{t['frequency_khz_min']:g}–{t['frequency_khz_max']:g}",
                f"{_f(t['solid_loss_w_min'])} @ {t['solid_loss_w_min_at']['oz']}oz/{t['solid_loss_w_min_at']['freq_khz']:.4g}kHz",
                f"{_f(t['solid_loss_w_max'])} @ {t['solid_loss_w_max_at']['oz']}oz/{t['solid_loss_w_max_at']['freq_khz']:.4g}kHz",
            ]
        )
    lines.extend(_md_table(["表", "数值行", "oz", "点/oz", "频率 kHz", "SolidLoss 最小 W", "SolidLoss 最大 W"], rows))
    a("")
    grid = report["frequency_trends"]["grid"]
    irr = "; ".join(
        f"{item['from_khz']:.6g}→{item['to_khz']:.6g} kHz (log10 step {item['log10_step']:.6f})"
        for item in grid["irregular_intervals"]
    )
    a(f"- 点数/缺失：两表各 `{NUMERIC_ROWS_PER_TABLE}` 行（`{POINTS_PER_OZ}` 点/oz × {len(OZ_VALUES)} oz），无缺失单元、无非有限/非正/重复 `(oz,f)`；FBW/INT 频率网格完全一致且严格递增。")
    a(f"- 网格形状：中位 log10 步长 `{grid['median_log10_step']:.8f}`（约 {grid['approx_points_per_decade']:.1f} 点/十倍频），{grid['n_regular_intervals']}/{grid['n_intervals']} 个区间规则；不规则区间：{irr}。")
    a(f"- 异常提示：1000.0→{grid['min_log10_step']['to_khz']:.6f} kHz 仅相差 {grid['min_log10_step']['freq_gap_pct']:.4f}%（近重复 1 MHz 点）；未发现缺失行，但这些是网格/数据模式说明，不影响行数核对。")
    a("")
    a("异常/备注（详见 JSON `integrity.anomalies`）：")
    for item in report["integrity"]["anomalies"]:
        a(f"- `{item['id']}` [{item['kind']}]：{item['summary']}")
    a("")

    ft = report["frequency_trends"]
    a("## 3. 频率趋势：低频浅谷、高频幂律斜率")
    a("")
    a("每条曲线并非全频段严格单调：所有 12 条曲线各有 1 个局部极小值，随后严格上升至 10 MHz。")
    a("")
    rows = []
    for key in ("FBW", "INT"):
        for oz in OZ_VALUES:
            c = ft["by_table"][key]["by_oz"][str(oz)]
            tp = c["turning_points"][0] if c["turning_points"] else None
            rows.append(
                [
                    key,
                    f"{oz}",
                    _f(c["first_loss_w"]),
                    _f(c["min_loss_w"]),
                    f"{c['min_freq_khz']:.5g}",
                    f"{c['dip_below_first_pct']:.4f}",
                    _f(c["last_loss_w"]),
                    f"{c['first_to_last_ratio']:.5f}",
                    f"{len(c['turning_points'])} ({tp['kind'] if tp else '-'})",
                    "是" if c["strictly_increasing_after_min"] else "否",
                ]
            )
    lines.extend(_md_table(["表", "oz", "P@0.2kHz W", "Pmin W", "f_min kHz", "低于首点 %", "P@10MHz W", "P10/P0", "拐点", "谷后严格升"], rows))
    a("")
    bdefs = report["band_power_law_fits"]["definitions"]
    a("分频段 OLS 幂律拟合 `P_w ≈ A·(f_kHz)^s`（斜率 s；每格为 s / R²）：")
    a("")
    rows = []
    for key in ("FBW", "INT"):
        for oz in OZ_VALUES:
            fits = report["band_power_law_fits"]["by_table"][key][str(oz)]
            cells = [key, str(oz)]
            cells += [f"{fits[b['name']]['slope']:+.4f} / {fits[b['name']]['r2']:.3f}" for b in bdefs]
            rows.append(cells)
    lines.extend(_md_table(["表", "oz"] + [b["name"] for b in bdefs], rows))
    a("")
    a("- 低频段（0.2–2 kHz）斜率约 `-0.0002`、R²≈0.71–0.75，仅反映约 0.06% 的平滑浅谷；单一幂律在含谷底的低频段不是好的物理模型。")
    a("- 高频段斜率随铜厚增大：2–10 MHz OLS 斜率 FBW 为 " + ", ".join(f"{oz}oz={report['band_power_law_fits']['by_table']['FBW'][str(oz)]['high_2_10mhz']['slope']:.3f}" for oz in OZ_VALUES)
      + "；INT 为 " + ", ".join(f"{oz}oz={report['band_power_law_fits']['by_table']['INT'][str(oz)]['high_2_10mhz']['slope']:.3f}" for oz in OZ_VALUES) + "。")
    a("- 厚铜子集接近强趋肤极限的 √f 斜率 0.5（如 FBW 5–6 oz、INT 2–6 oz），但 FBW 1–3 oz 与 INT 1 oz 明显更平；这只是无量纲方向对照，不用于反推几何或层数。")
    a("")

    ct = report["copper_thickness_trends"]
    a("## 4. 铜厚趋势：低频反比、归一化上升、最优铜厚随频率变薄")
    a("")
    a("`oz` 仅作有序厚度代理，不做 oz→µm 换算。固定频率下 `P_w ≈ A·oz^b` 的拟合指数 b：")
    a("")
    rows = []
    for freq in THICKNESS_FIT_FREQS_KHZ:
        cells: list[Any] = [f"{freq:.6g}"]
        for key in ("FBW", "INT"):
            row = next(r for r in ct["selected_frequency_thickness_fits"] if r["table"] == key and _isclose(r["freq_khz"], freq))
            cells += [f"{row['exponent']:+.4f}", f"{row['r2']:.4f}", f"{row['argmin_oz']}oz", f"{row['argmax_oz']}oz"]
        rows.append(cells)
    lines.extend(_md_table(["频率 kHz", "FBW b", "FBW R²", "FBW 最小oz", "FBW 最大oz", "INT b", "INT R²", "INT 最小oz", "INT 最大oz"], rows))
    a("")
    for key in ("FBW", "INT"):
        pz = ct["p_times_oz_at_first_frequency"][key]
        a(f"- {key} 在 0.2 kHz 的 `P·oz` 从 oz1 到 oz6 漂移 `{pz['drift_first_to_last_pct']:+.3f}%`；虽近似 1/oz，但并非理想常数。")
    a("- 10 MHz 相对首点归一化上升 `P(10MHz)/P(0.2kHz)` 随铜厚严格单调增大：")
    for key in ("FBW", "INT"):
        vals = ct["normalized_rise_vs_first_frequency"][key][str(next(f for f in EXPECTED_SELECTED_FREQS_KHZ if _isclose(f, 10000.0)))]
        a(f"  - {key}: " + ", ".join(f"{oz}oz={vals['by_oz'][str(oz)]:.4f}" for oz in OZ_VALUES))
    a("")
    rows = []
    for key in ("FBW", "INT"):
        for e in ct["best_oz_transitions"][key]:
            rows.append([key, f"{e['since_freq_khz']:.6g}", f"{e['best_oz']} oz"])
    lines.extend(_md_table(["表", "从该频率起 kHz", "原始损耗最小 oz"], rows))
    a("")
    t10 = ct["ten_mhz_endpoint"]
    rows = []
    for oz in OZ_VALUES:
        rows.append(
            [
                f"{oz}",
                _f(t10["FBW"]["by_oz"][str(oz)]),
                f"{next(r for r in ct['normalized_rise_vs_first_frequency']['FBW'][str(next(f for f in EXPECTED_SELECTED_FREQS_KHZ if _isclose(f, 10000.0)))]['by_oz'].items() if r[0] == str(oz))[1]:.4f}",
                _f(t10["INT"]["by_oz"][str(oz)]),
                f"{next(r for r in ct['normalized_rise_vs_first_frequency']['INT'][str(next(f for f in EXPECTED_SELECTED_FREQS_KHZ if _isclose(f, 10000.0)))]['by_oz'].items() if r[0] == str(oz))[1]:.4f}",
                f"{report['cross_winding_ratio_int_over_fbw']['ratios_by_oz'][str(oz)][-1]:.5f}",
            ]
        )
    lines.extend(_md_table(["oz", "FBW P@10MHz W", "FBW P10/P0", "INT P@10MHz W", "INT P10/P0", "R(10MHz)=INT/FBW"], rows))
    a("")
    a(f"- 10 MHz 原始损耗：FBW 2–6 oz 极差仅 {t10['FBW']['spread_2_6oz_max_over_min_m1_pct']:.3f}%，但 FBW 1 oz 高于 6 oz `{t10['FBW']['oz1_over_oz6_m1_pct']:+.2f}%`（高于全 oz 最小 {t10['FBW']['oz1_over_min_all_oz_m1_pct']:+.2f}%）；"
      f"INT 2–6 oz 极差 `{t10['INT']['spread_2_6oz_max_over_min_m1_pct']:.3f}%`，1 oz 低于 6 oz `{t10['INT']['oz1_over_oz6_m1_pct']:+.2f}%`。")
    a("")

    ratio = report["cross_winding_ratio_int_over_fbw"]
    a("## 5. FBW vs INT 比值 `R = INT/FBW`（同表列 oz 与频率逐点相除）")
    a("")
    a("### 5.1 0.2 kHz 比值核查（V0.1.6 观察 1.0915–1.0922）")
    a("")
    at0 = ratio["at_0p2khz"]
    rows = [[f"{oz}", f"{at0['by_oz'][str(oz)]:.6f}", f"{at0['by_oz'][str(oz)] - at0['min']:+.6f}"] for oz in OZ_VALUES]
    lines.extend(_md_table(["oz", "R(0.2 kHz)", "相对最小增量"], rows))
    a("")
    obs_check = at0["v016_observation_check"]
    a(f"- 数值上**非常数**：{at0['min']:.6f}–{at0['max']:.6f}，随 oz 严格递增；四舍五入到 4 位为 `{obs_check['observed_rounded_4dp_range']}`，与 V0.1.6 的 `{obs_check['v016_rounded_4dp_range']}` 一致（`{obs_check['matches_v016_rounded_range']}`）。")
    a(f"- 幅度：绝对极差 `{at0['range']:.6g}`，仅为均值的 `{at0['range_pct_of_mean']:.4f}%`（max/min−1 = `{at0['max_over_min_m1_pct']:.4f}%`）；无误差棒，因此“非零”可确认，但其物理显著性**不可判定**。")
    a("")
    a("### 5.2 随频率与铜厚的变化")
    a("")
    rows = []
    for item in ratio["selected_freqs"]:
        vals = " / ".join(f"{item['by_oz'][str(oz)]:.4f}" for oz in OZ_VALUES)
        rows.append([f"{item['freq_khz']:.6g}", vals, f"{item['min']:.6f}", f"{item['max']:.6f}", f"{item['max_over_min_m1_pct']:.3f}%", f"{item['oz_at_min']}/{item['oz_at_max']}"])
    lines.extend(_md_table(["频率 kHz", "oz1..6 的 R", "min", "max", "跨 oz 极差 (max/min−1)", "min/max 所在 oz"], rows))
    a("")
    rows = []
    for oz in OZ_VALUES:
        s = ratio["by_oz"][str(oz)]
        rows.append([f"{oz}", f"{s['ratio_at_first_freq']:.6f}", f"{s['min_ratio']:.6f} @ {s['min_freq_khz']:.4g}", f"{s['max_ratio']:.6f} @ {s['max_freq_khz']:.4g}", f"{s['ratio_at_10mhz']:.5f}", f"{s['ratio_10mhz_over_first_freq']:.4f}", f"{s['spearman_freq_vs_ratio']:.4f}"])
    lines.extend(_md_table(["oz", "R@0.2kHz", "R 最小@kHz", "R 最大@kHz", "R@10MHz", "R10M/R0.2", "Spearman(f,R)"], rows))
    a("")
    g = ratio["global"]
    a(f"- 全表范围：`{g['min_ratio']:.6f}`（oz {g['min_oz']}，{g['min_freq_khz']:g} kHz）至 `{g['max_ratio']:.6f}`（oz {g['max_oz']}，{g['max_freq_khz']:g} kHz），max/min−1 = `{g['max_over_min_m1_pct']:.2f}%`。")
    a("- 随频率：每个 oz 的最小 R 都出现在 0.2 kHz，Spearman ρ(f,R) 为 "
      + ", ".join(f"oz{oz}={ratio['frequency_dependence']['spearman_rho_by_oz'][str(oz)]:.4f}" for oz in OZ_VALUES)
      + "；10 MHz/0.2 kHz 的 R 上升倍数为 "
      + ", ".join(f"oz{oz}={ratio['frequency_dependence']['ratio_10mhz_over_first_freq_by_oz'][str(oz)]:.3f}" for oz in OZ_VALUES) + "。")
    a(f"- 随铜厚：0.2 kHz 变化极小；随频率升高跨 oz 差异扩大，最大跨 oz 极差 {ratio['copper_weight_dependence']['max_cross_oz_spread_all_freqs']['max_over_min_m1_pct']:.2f}%（{ratio['copper_weight_dependence']['max_cross_oz_spread_all_freqs']['freq_khz']:.6g} kHz，oz {ratio['copper_weight_dependence']['max_cross_oz_spread_all_freqs']['oz_at_min']} min / oz {ratio['copper_weight_dependence']['max_cross_oz_spread_all_freqs']['oz_at_max']} max）；10 MHz 时 oz 排序非单调（oz2 最大）。")
    a("")

    od = report["one_d_dowell_symmetric_comparison"]
    a("## 6. 与 1-D Dowell / 对称板理论的无量纲形状对比（非验证）")
    a("")
    a(f"状态：`{od['status']}`；未做 oz→厚度或 kHz→Δ 映射，未做绝对验证，不声称 FEMM/Maxwell L3 复现。")
    a("")
    a("`Delta = h/delta`；`dowell_m*_fr` 为 `dowell_foil_factor` 的无量纲 `F_R`；`sym_slab_fr = Re[(z/2)coth(z/2)]`（两侧 ±K/2 场）。`raw shape = F_R/Delta` 与固定电流下单位厚度基准的原始损耗成正比：")
    a("")
    ref_rows = []
    for row in od["theoretical_reference"]["table"]:
        ref_rows.append(
            [
                f"{row['delta_h_over_skin_depth']:g}",
                f"{row['dowell_m1_fr']:.5f}",
                f"{row['dowell_m2_fr']:.5f}",
                f"{row['dowell_m4_fr']:.5f}",
                f"{row['symmetric_slab_fr']:.5f}",
                f"{row['dowell_m2_raw_shape_fr_over_delta']:.4f}",
                f"{row['symmetric_slab_raw_shape_fr_over_delta']:.4f}",
            ]
        )
    lines.extend(_md_table(["Δ", "Dowell m=1 F_R", "Dowell m=2 F_R", "Dowell m=4 F_R", "对称板 F_R", "m=2 F_R/Δ", "对称板 F_R/Δ"], ref_rows))
    a("")
    minima = od["theoretical_reference"]["asymptotic_properties"]["raw_loss_shape_FR_over_delta_minimum"]
    a(f"- 无量纲性质：`F_R` 随 Δ 严格增大（所有考察模型）；高 Δ 时 Dowell F_R/Δ → 1 (m=1)、3 (m=2)、11 (m=4)，对称板 → 0.5，均对应 F_R∝√f 的强趋肤斜率 0.5。")
    a(f"- 固定电流原始损耗形状 `F_R/Δ` 的极小值位置：Dowell m=1 Δ≈{minima['dowell_m1']['delta_at_minimum']:.3f}（很浅）、m=2 Δ≈{minima['dowell_m2']['delta_at_minimum']:.3f}、m=4 Δ≈{minima['dowell_m4']['delta_at_minimum']:.3f}，对称板 Δ≈{minima['symmetric_slab']['delta_at_minimum']:.3f}。因此频率升高（δ 减小）时最优厚度向薄铜移动。")
    a("")
    for c in od["comparisons"]:
        a(f"**`{c['id']}` {c['topic']} — `{c['assessment']}`**")
        a(f"- 数据观察（外部表）：{c['data_evidence']}")
        a(f"- 1-D 期望（无量纲）：{c['one_d_expectation']}")
        a(f"- 说明：{c['note']}")
        a("")
    a("上述判断仅为方向/量级定性对照：`" + "`、`".join(sorted(od["assessment_counts"].keys())) + "`；没有任何一项是 PM-DOS 验证或模型校准。")
    a("")

    ep = report["epistemic_classification"]
    a("## 7. 证据分类：直接观察 / 假设 / 不可判定")
    a("")
    a(f"计数：直接观察 {ep['counts']['direct_observations']} 条，解释假设 {ep['counts']['interpretation_assumptions']} 条，不可判定 {ep['counts']['undecidable_or_not_testable']} 条。")
    a("")
    a("### 7.1 数据直接观察")
    for item in ep["direct_observations"]:
        a(f"- `{item['id']}` {item['statement']}（依据：`{item['evidence']}`）")
    a("")
    a("### 7.2 解释假设（未被上游文档确认，仅用于解释）")
    for item in ep["interpretation_assumptions"]:
        a(f"- `{item['id']}` {item['assumption']}（上游直接支持：`{item['supported_by_pinned_source']}`；若失败：{item['if_false_or_different']}）")
    a("")
    a("### 7.3 不可判定 / 不可测试")
    for item in ep["undecidable_or_not_testable"]:
        a(f"- `{item['id']}` {item['question']} —— {item['why']}")
    a("")
    a("### 7.4 禁止推论")
    for item in ep["prohibited_inferences"]:
        a(f"- `{item}`")
    a("")

    a("## 8. 未记录的缺失几何/求解信息（未推断、未填充）")
    a("")
    gaps = report["upstream_metadata_gaps"]
    a(f"状态：`{gaps['status']}`；`inferred_values = {{}}`（无任何推断值）。缺失字段：")
    for field in gaps["missing_fields"]:
        a(f"- `{field}`")
    a("")
    a(gaps["note"])
    a("")

    a("## 9. 限制与复现")
    a("")
    for lim in report["limitations"]:
        a(f"- {lim}")
    a("")
    a("```powershell")
    a(report["reproduce"]["analysis"])
    a(report["reproduce"]["tests"])
    a("```")
    a("")
    return "\n".join(lines)


def run_analysis(
    manifest_path: str | Path,
    out_json: str | Path,
    out_md: str | Path,
    *,
    expected_sha256: str | None = PINNED_MANIFEST_SHA256,
    max_json_bytes: int = MAX_JSON_BYTES,
) -> dict[str, Any]:
    """Build the report and atomically write compact JSON + Markdown outputs."""
    manifest_path = Path(manifest_path)
    out_json = Path(out_json)
    out_md = Path(out_md)
    protected = {
        manifest_path.resolve(),
        (manifest_path.parent / README_REL).resolve(),
        (manifest_path.parent / FBW_TAB_RELS["FBW"]).resolve(),
        (manifest_path.parent / FBW_TAB_RELS["INT"]).resolve(),
    }
    for target in (out_json, out_md):
        if target.resolve() in protected:
            raise FbwTrendDataError(f"refusing to overwrite read-only input via output path: {target}")
    if out_json.resolve() == out_md.resolve():
        raise FbwTrendDataError("out_json and out_md must be different files")

    report, markdown = build_report(manifest_path, expected_manifest_sha256=expected_sha256)
    payload = json.dumps(to_jsonable(report), ensure_ascii=False, indent=JSON_INDENT) + "\n"
    size = len(payload.encode("utf-8"))
    if size > max_json_bytes:
        raise FbwTrendDataError(f"JSON report is {size} bytes, exceeding the {max_json_bytes} byte cap")
    write_json(out_json, report, indent=JSON_INDENT)
    write_text(out_md, markdown)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Independent offline trend/usability analysis of the MIT-licensed FBW-open ANSYS SolidLoss sweeps. "
            "Verifies pinned SHA-256 hashes, runs no solver, uses no network, writes compact JSON + Markdown only."
        )
    )
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST), help="pinned V0.1.5 external manifest (read-only)")
    parser.add_argument("--out", default=str(DEFAULT_OUT_JSON), help="output JSON artifact path")
    parser.add_argument("--md", default=str(DEFAULT_OUT_MD), help="output Markdown artifact path")
    parser.add_argument(
        "--expected-sha256",
        default=PINNED_MANIFEST_SHA256,
        help="expected SHA-256 of the source manifest (default: pinned V0.1.5 manifest hash)",
    )
    args = parser.parse_args(argv)
    try:
        report = run_analysis(args.manifest, args.out, args.md, expected_sha256=args.expected_sha256)
    except (FileNotFoundError, FbwTrendDataError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    ft = report["data_summary"]["tables"]
    at0 = report["cross_winding_ratio_int_over_fbw"]["at_0p2khz"]
    print(
        f"FBW rows={ft['FBW']['numeric_rows']} INT rows={ft['INT']['numeric_rows']} "
        f"oz={ft['FBW']['oz_values'][0]}-{ft['FBW']['oz_values'][-1]} "
        f"freq_khz={ft['FBW']['frequency_khz_min']:g}-{ft['FBW']['frequency_khz_max']:g} "
        f"pts/oz={ft['FBW']['points_per_oz']}"
    )
    print(
        f"INT/FBW at 0.2 kHz: {at0['min']:.6f}-{at0['max']:.6f} "
        f"(nonconstant={at0['numerically_nonconstant']}, span={at0['range_pct_of_mean']:.4f}% of mean, "
        f"v016_rounded_match={at0['v016_observation_check']['matches_v016_rounded_range']})"
    )
    print(f"wrote {args.out} ({Path(args.out).stat().st_size} bytes) and {args.md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
