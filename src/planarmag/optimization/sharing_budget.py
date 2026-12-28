"""BENCHMARK-001 via sharing-factor and barrel-loss budget assessment (teaching sensitivity).

Reads the existing N=20 real-FEMM L2 DC layout-scan artifacts
(``n20_layout_scan.csv`` plus each layout's solution JSON with ``via_currents_a``)
and converts the per-via currents into the dimensionless sharing (loss
non-uniformity) factor S and the corresponding DC via-barrel loss at the 66.64 A
RMS teaching current.

Formulas (SI units throughout):
    S     = N * sum(I_k^2) / I_total^2                  (S = 1 for equal sharing)
    R_s   = rho(T) * L / (pi * t * (d_finished + t))
    P     = R_s * sum(I_k^2) * (I_target / I_solve)^2
          = S * R_s * I_target^2 / N
    N_min = ceil(N0 * P_nonuniform(N0) / P_budget)      (assumes S is fixed)

All currents are RMS-equivalent: the FEMM coupon is a 1 A DC current-flow solve
and the scaling ``(I_target / I_solve)^2`` is applied to the 66.64 A RMS
teaching target.  Peak current is never mixed into the loss formula; a separate
maximum single-via current estimate is reported only as a scaled magnitude.

Scope: the FEMM coupon is 2-D DC current-flow only (0 Hz), via hole walls are
individual fixed-0 V electrodes and barrel resistance is added analytically.
S is a dimensionless shape factor of that approximation, not a measured
current-sharing value.  Every number here is a teaching sensitivity under the
existing approximation and NOT a physical/hardware result; physical designs
remain NOT_RELEASED.
"""

from __future__ import annotations

import csv
import json
import math
import numbers
from pathlib import Path
from typing import Any, Sequence

from planarmag.analytical.conductor import (
    copper_resistivity,
    min_vias_for_loss,
    parallel_via_loss,
    via_dc_resistance,
)
from planarmag.core.constants import (
    COPPER_ALPHA_20_PER_K,
    COPPER_RHO_20_OHM_M,
)
from planarmag.core.io import sha256_file

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SCAN_CSV = PROJECT_ROOT / "artifacts" / "data_factory" / "femm_layout_n20" / "n20_layout_scan.csv"

BENCHMARK_ID = "BENCHMARK-001"
N0_REFERENCE = 20
TARGET_CURRENT_RMS_A = 66.64
LOSS_BUDGET_W = 0.25
SOLVE_CURRENT_TOTAL_A = 1.0
FINISHED_DIAMETER_M = 0.30e-3
PLATING_THICKNESS_M = 25e-6
BARREL_LENGTH_M = 1.60e-3
TEMPERATURES_C = (20.0, 60.0)

_SCOPE_STATEMENT = (
    "Teaching sensitivity under the existing approximation only: L2 FEMM 2-D DC 1 A "
    "current-flow (fixed-0 V via electrodes, analytical barrel resistance) + L0 linear "
    "copper resistivity. NOT a physical/hardware result; NOT_RELEASED."
)


def _require_real_finite(
    name: str,
    value: Any,
    *,
    positive: bool = False,
    nonnegative: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if positive and result <= 0.0:
        raise ValueError(f"{name} must be > 0, got {value!r}")
    if nonnegative and result < 0.0:
        raise ValueError(f"{name} must be >= 0, got {value!r}")
    return result


def _validate_currents(currents_a: Sequence[float]) -> tuple[float, ...]:
    if isinstance(currents_a, (str, bytes)):
        raise ValueError("currents_a must be a sequence of via currents")
    try:
        raw = list(currents_a)
    except TypeError as exc:
        raise ValueError("currents_a must be a sequence of via currents") from exc
    if not raw:
        raise ValueError("currents_a must contain at least one via current")
    return tuple(_require_real_finite(f"currents_a[{i}]", value) for i, value in enumerate(raw))


def _resolve_total(curr: tuple[float, ...], solve_total_current_a: float | None) -> float:
    if solve_total_current_a is None:
        total = math.fsum(curr)
    else:
        total = _require_real_finite("solve_total_current_a", solve_total_current_a)
    if not total > 0.0:
        raise ValueError(f"solve total current must be > 0, got {total!r}")
    return total


def _temp_key(temp_c: float) -> str:
    return f"{temp_c:g}"


def _temp_suffix(temp_c: float) -> str:
    key = _temp_key(temp_c)
    return key.replace(".", "p").replace("-", "m") + "c"


def _normalize_temperatures(temperatures_c: Sequence[float]) -> tuple[float, ...]:
    if isinstance(temperatures_c, (str, bytes)):
        raise ValueError("temperatures_c must be a sequence of temperatures in degC")
    try:
        values = tuple(_require_real_finite(f"temperatures_c[{i}]", t) for i, t in enumerate(temperatures_c))
    except TypeError as exc:
        raise ValueError("temperatures_c must be a sequence of temperatures in degC") from exc
    if not values:
        raise ValueError("temperatures_c must not be empty")
    keys = [_temp_key(t) for t in values]
    if len(set(keys)) != len(keys):
        raise ValueError(f"temperatures_c contains duplicates: {values!r}")
    return values


def _optional_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


def sharing_factor(currents_a: Sequence[float], total_current_a: float | None = None) -> float:
    """Dimensionless via-current sharing (loss non-uniformity) factor.

    S = N * sum(I_k^2) / I_total^2.  S = 1 for ideal equal sharing and S > 1 for
    non-uniform sharing; S also multiplies the ideal parallel-via loss:
    P = S * R_single * I_total^2 / N.  If ``total_current_a`` is omitted, the
    sum of ``currents_a`` is used as the total.
    """
    curr = _validate_currents(currents_a)
    total = _resolve_total(curr, total_current_a)
    sum_sq = math.fsum(i * i for i in curr)
    s_value = len(curr) * sum_sq / (total * total)
    if not math.isfinite(s_value) or s_value < 1.0 - 1e-9:
        raise ValueError(
            "sharing factor S=N*sum(I_k^2)/I_total^2 must be >= 1 for currents consistent "
            f"with the total current, got {s_value!r}"
        )
    return 1.0 if s_value < 1.0 else s_value


def via_group_loss_w(
    currents_a: Sequence[float],
    single_via_resistance_ohm: float,
    *,
    target_current_rms_a: float = TARGET_CURRENT_RMS_A,
    solve_total_current_a: float | None = None,
) -> float:
    """Scaled DC barrel loss P = R_single * sum(I_k^2) * (I_target / I_solve)^2 (W).

    ``currents_a`` are the per-via currents from the solve at total current
    ``solve_total_current_a`` (if omitted, their sum).  ``target_current_rms_a``
    is the RMS group current to scale to; all quantities are RMS-equivalent.
    """
    curr = _validate_currents(currents_a)
    r_single = _require_real_finite("single_via_resistance_ohm", single_via_resistance_ohm, positive=True)
    target = _require_real_finite("target_current_rms_a", target_current_rms_a, nonnegative=True)
    total = _resolve_total(curr, solve_total_current_a)
    sum_sq = math.fsum(i * i for i in curr)
    return r_single * sum_sq * (target / total) ** 2


def max_scaled_via_current_a(
    currents_a: Sequence[float],
    *,
    target_current_rms_a: float = TARGET_CURRENT_RMS_A,
    solve_total_current_a: float | None = None,
) -> float:
    """Largest single-via current magnitude (A) under linear current scaling."""
    curr = _validate_currents(currents_a)
    target = _require_real_finite("target_current_rms_a", target_current_rms_a, nonnegative=True)
    total = _resolve_total(curr, solve_total_current_a)
    return max(abs(i) for i in curr) * (target / total)


def min_vias_fixed_sharing_factor(n_vias: int, p_nonuniform_w: float, loss_budget_w: float) -> int:
    """N_min = ceil(N0 * P_nonuniform / P_budget) under a fixed-S assumption.

    The formula assumes the normalized sharing shape (and therefore S) does not
    change when the via count changes.  This is a teaching sensitivity only and
    must not be treated as a final design.
    """
    if isinstance(n_vias, bool) or not isinstance(n_vias, int) or n_vias < 1:
        raise ValueError(f"n_vias must be an integer >= 1, got {n_vias!r}")
    p_nonuniform = _require_real_finite("p_nonuniform_w", p_nonuniform_w, nonnegative=True)
    budget = _require_real_finite("loss_budget_w", loss_budget_w, positive=True)
    return max(1, int(math.ceil(n_vias * p_nonuniform / budget - 1e-12)))


def load_scan_rows(scan_csv: str | Path | None = None) -> tuple[Path, list[dict[str, str]]]:
    """Read the N=20 layout-scan CSV read-only and return ``(path, rows)``."""
    csv_path = Path(scan_csv) if scan_csv is not None else DEFAULT_SCAN_CSV
    if not csv_path.is_file():
        raise FileNotFoundError(f"N=20 layout scan CSV not found: {csv_path}")
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = set(reader.fieldnames or [])
        required = {"coupon_id", "artifact_dir"}
        missing = sorted(required - fieldnames)
        if missing:
            raise ValueError(f"layout scan CSV {csv_path} is missing required columns: {missing}")
        rows = [dict(row) for row in reader]
    if not rows:
        raise ValueError(f"layout scan CSV contains no layout rows: {csv_path}")
    return csv_path, rows


def load_layout_solution(scan_csv: str | Path, row: dict[str, Any]) -> tuple[dict[str, Any], Path]:
    """Load one layout's FEMM solution JSON referenced by a scan row (read-only)."""
    coupon_id = str(row.get("coupon_id") or "").strip()
    if not coupon_id:
        raise ValueError("layout scan row has an empty/missing coupon_id")
    artifact_dir = row.get("artifact_dir")
    if not artifact_dir:
        raise ValueError(f"layout scan row {coupon_id!r} is missing artifact_dir")
    csv_dir = Path(scan_csv).resolve().parent
    artifact_path = Path(str(artifact_dir))
    candidates = [artifact_path] if artifact_path.is_absolute() else [csv_dir / artifact_path, PROJECT_ROOT / artifact_path]
    checked: list[str] = []
    json_path: Path | None = None
    for directory in candidates:
        candidate = directory / f"{coupon_id}.json"
        checked.append(str(candidate))
        if candidate.is_file():
            json_path = candidate
            break
    if json_path is None:
        raise FileNotFoundError(f"FEMM solution JSON for layout {coupon_id!r} not found; checked: {checked}")
    data = json.loads(json_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"layout {coupon_id!r}: solution JSON must be an object: {json_path}")
    status = data.get("status")
    if status != "PASSED":
        raise ValueError(f"layout {coupon_id!r}: FEMM solution status is {status!r}, expected 'PASSED'")
    currents = data.get("via_currents_a")
    if not isinstance(currents, list) or not currents:
        raise ValueError(f"layout {coupon_id!r}: solution JSON is missing a non-empty via_currents_a list")
    curr = _validate_currents(currents)
    row_n = row.get("n_vias")
    if row_n not in (None, ""):
        try:
            expected_n = int(float(row_n))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"layout {coupon_id!r}: invalid n_vias in scan row: {row_n!r}") from exc
        if expected_n != len(curr):
            raise ValueError(
                f"layout {coupon_id!r}: scan row n_vias={expected_n} but via_currents_a has {len(curr)} entries"
            )
    coupon = data.get("coupon")
    if not isinstance(coupon, dict):
        raise ValueError(f"layout {coupon_id!r}: solution JSON is missing coupon metadata")
    for key in ("total_current_a", "finished_diameter_m", "plating_thickness_m", "barrel_length_m"):
        if key not in coupon:
            raise ValueError(f"layout {coupon_id!r}: solution coupon metadata is missing {key!r}")
    return data, json_path


def assess_layout_loss(
    currents_a: Sequence[float],
    *,
    layout_meta: dict[str, Any] | None = None,
    solve_total_current_a: float | None = None,
    target_current_rms_a: float = TARGET_CURRENT_RMS_A,
    loss_budget_w: float = LOSS_BUDGET_W,
    finished_diameter_m: float = FINISHED_DIAMETER_M,
    plating_thickness_m: float = PLATING_THICKNESS_M,
    barrel_length_m: float = BARREL_LENGTH_M,
    temperatures_c: Sequence[float] = TEMPERATURES_C,
    rho20_ohm_m: float = COPPER_RHO_20_OHM_M,
    alpha20_per_k: float = COPPER_ALPHA_20_PER_K,
    source_json: str | None = None,
    source_json_sha256: str | None = None,
) -> dict[str, Any]:
    """Assess one layout's per-via currents against the barrel-loss budget."""
    meta = dict(layout_meta or {})
    curr = _validate_currents(currents_a)
    n_vias = len(curr)
    expected_n = _optional_int(meta.get("n_vias"))
    if expected_n is not None and expected_n != n_vias:
        raise ValueError(f"layout metadata n_vias={expected_n} does not match {n_vias} per-via currents")
    layout_id = str(meta.get("layout_id") or meta.get("coupon_id") or "unlabeled-layout")

    target = _require_real_finite("target_current_rms_a", target_current_rms_a, nonnegative=True)
    budget = _require_real_finite("loss_budget_w", loss_budget_w, positive=True)
    rho20 = _require_real_finite("rho20_ohm_m", rho20_ohm_m, positive=True)
    alpha = _require_real_finite("alpha20_per_k", alpha20_per_k, positive=True)
    d_finished = _require_real_finite("finished_diameter_m", finished_diameter_m, positive=True)
    t_plating = _require_real_finite("plating_thickness_m", plating_thickness_m, positive=True)
    length = _require_real_finite("barrel_length_m", barrel_length_m, positive=True)

    total = _resolve_total(curr, solve_total_current_a)
    current_sum = math.fsum(curr)
    if abs(current_sum - total) > 1e-6 * abs(total):
        raise ValueError(
            f"layout {layout_id!r}: per-via currents sum to {current_sum!r} A but solve total current is {total!r} A"
        )

    temps = _normalize_temperatures(temperatures_c)
    s_value = sharing_factor(curr, total)
    scale = target / total
    max_abs = max(abs(i) for i in curr)
    max_scaled = max_abs * scale
    mean_via = total / n_vias

    temperature_results: dict[str, dict[str, Any]] = {}
    for temp_c in temps:
        rho = copper_resistivity(temp_c, rho20_ohm_m=rho20, alpha20_per_k=alpha)
        r_single = via_dc_resistance(d_finished, t_plating, length, rho)
        p_loss = via_group_loss_w(curr, r_single, target_current_rms_a=target, solve_total_current_a=total)
        n_min = min_vias_fixed_sharing_factor(n_vias, p_loss, budget)
        temperature_results[_temp_key(temp_c)] = {
            "temp_c": temp_c,
            "rho_ohm_m": rho,
            "r_single_ohm": r_single,
            "p_loss_w": p_loss,
            "budget_ok": bool(p_loss <= budget + 1e-12),
            "budget_margin_w": budget - p_loss,
            "budget_utilization": p_loss / budget,
            "n_min_fixed_S_assumption": n_min,
            "max_via_current_at_n_min_fixed_s_a": max_scaled * n_vias / n_min,
        }

    result: dict[str, Any] = {
        "layout_id": layout_id,
        "coupon_id": meta.get("coupon_id") or layout_id,
        "run_id": meta.get("run_id"),
        "rows": _optional_int(meta.get("rows")),
        "cols": _optional_int(meta.get("cols")),
        "pattern": meta.get("pattern"),
        "pitch_mm": _optional_float(meta.get("pitch_mm")),
        "rank_by_k_geom": _optional_int(meta.get("rank_by_k_geom")),
        "n_vias": n_vias,
        "solve_total_current_a": total,
        "target_current_rms_a": target,
        "current_scale_factor": scale,
        "current_scale_factor_squared": scale * scale,
        "via_currents_a": list(curr),
        "via_current_min_a": min(curr),
        "via_current_max_a": max(curr),
        "via_current_mean_a": mean_via,
        "via_current_max_over_mean": max_abs / mean_via,
        "max_via_current_scaled_a": max_scaled,
        "sharing_factor_S": s_value,
        "loss_nonuniformity_factor_S": s_value,
        "barrel_geometry_m": {
            "finished_diameter_m": d_finished,
            "plating_thickness_m": t_plating,
            "barrel_length_m": length,
        },
        "rho20_ohm_m": rho20,
        "loss_budget_w": budget,
        "temperatures": temperature_results,
    }
    for key, entry in temperature_results.items():
        suffix = key.replace(".", "p").replace("-", "m") + "c"
        result[f"r_single_{suffix}_ohm"] = entry["r_single_ohm"]
        result[f"p_loss_{suffix}_w"] = entry["p_loss_w"]
        result[f"budget_ok_{suffix}"] = entry["budget_ok"]
        result[f"n_min_fixed_S_assumption_{suffix}"] = entry["n_min_fixed_S_assumption"]
    if source_json is not None:
        result["source_json"] = source_json
    if source_json_sha256 is not None:
        result["source_json_sha256"] = source_json_sha256
    return result


def _coupon_float(coupon: dict[str, Any], key: str, coupon_id: str) -> float:
    if key not in coupon:
        raise ValueError(f"layout {coupon_id!r}: solution coupon metadata is missing {key!r}")
    return _require_real_finite(f"layout {coupon_id!r} coupon.{key}", coupon[key], positive=True)


def assess_n20_loss_budget(
    scan_csv: str | Path | None = None,
    *,
    target_current_rms_a: float = TARGET_CURRENT_RMS_A,
    loss_budget_w: float = LOSS_BUDGET_W,
    temperatures_c: Sequence[float] = TEMPERATURES_C,
    alpha20_per_k: float = COPPER_ALPHA_20_PER_K,
) -> dict[str, Any]:
    """Assess every layout in ``n20_layout_scan.csv`` (or a parameterized CSV).

    Only reads the CSV and the solution JSON files it references; writes nothing.
    Results are teaching sensitivities under the existing FEMM approximation.
    """
    csv_path, rows = load_scan_rows(scan_csv)
    temps = _normalize_temperatures(temperatures_c)
    target = _require_real_finite("target_current_rms_a", target_current_rms_a, nonnegative=True)
    budget = _require_real_finite("loss_budget_w", loss_budget_w, positive=True)
    alpha = _require_real_finite("alpha20_per_k", alpha20_per_k, positive=True)

    layouts: list[dict[str, Any]] = []
    rho20_values: set[float] = set()
    for row in rows:
        coupon_id = str(row.get("coupon_id") or "").strip()
        status = str(row.get("status") or "").strip()
        if status and status != "PASSED":
            raise ValueError(f"layout {coupon_id!r} scan status is {status!r}, expected 'PASSED'")
        data, json_path = load_layout_solution(csv_path, row)
        coupon = data["coupon"]
        coupon_id_json = coupon.get("coupon_id")
        if coupon_id_json is not None and str(coupon_id_json) != coupon_id:
            raise ValueError(
                f"layout scan coupon_id {coupon_id!r} does not match solution JSON coupon_id {coupon_id_json!r}"
            )
        rho20 = _require_real_finite(
            f"layout {coupon_id!r} coupon.rho_ohm_m",
            coupon.get("rho_ohm_m", COPPER_RHO_20_OHM_M),
            positive=True,
        )
        solve_temp = _require_real_finite(f"layout {coupon_id!r} coupon.temp_c", coupon.get("temp_c", 20.0))
        if abs(solve_temp - 20.0) > 1e-9:
            raise ValueError(
                f"layout {coupon_id!r}: FEMM coupon temp_c={solve_temp!r} is not 20 degC; "
                "coupon.rho_ohm_m cannot be treated as rho20"
            )
        meta = {
            "layout_id": coupon_id,
            "coupon_id": coupon_id,
            "run_id": row.get("run_id") or data.get("run_id"),
            "rows": row.get("rows") or coupon.get("n_rows"),
            "cols": row.get("cols") or coupon.get("n_cols"),
            "pattern": row.get("pattern") or coupon.get("pattern"),
            "pitch_mm": row.get("pitch_mm"),
            "n_vias": row.get("n_vias"),
            "rank_by_k_geom": row.get("rank_by_k_geom"),
        }
        result = assess_layout_loss(
            data["via_currents_a"],
            layout_meta=meta,
            solve_total_current_a=_coupon_float(coupon, "total_current_a", coupon_id),
            target_current_rms_a=target,
            loss_budget_w=budget,
            finished_diameter_m=_coupon_float(coupon, "finished_diameter_m", coupon_id),
            plating_thickness_m=_coupon_float(coupon, "plating_thickness_m", coupon_id),
            barrel_length_m=_coupon_float(coupon, "barrel_length_m", coupon_id),
            temperatures_c=temps,
            rho20_ohm_m=rho20,
            alpha20_per_k=alpha,
            source_json=_display_path(json_path),
            source_json_sha256=sha256_file(json_path),
        )
        rho20_values.add(rho20)
        layouts.append(result)

    geometry_variants: list[dict[str, float]] = []
    for layout in layouts:
        geometry = layout["barrel_geometry_m"]
        if geometry not in geometry_variants:
            geometry_variants.append(geometry)
    solve_totals = sorted({layout["solve_total_current_a"] for layout in layouts})
    geometry_summary: dict[str, float] | list[dict[str, float]] = (
        geometry_variants[0] if len(geometry_variants) == 1 else geometry_variants
    )
    solve_total_summary: float | list[float] = solve_totals[0] if len(solve_totals) == 1 else solve_totals
    rho20_summary: float | list[float] = next(iter(rho20_values)) if len(rho20_values) == 1 else sorted(rho20_values)

    inputs = {
        "scan_csv": _display_path(csv_path),
        "scan_csv_sha256": sha256_file(csv_path),
        "n_layout_rows": len(layouts),
        "target_current_rms_a": target,
        "loss_budget_w": budget,
        "temperatures_c": list(temps),
        "solve_total_current_a": solve_total_summary,
        "barrel_geometry_m": geometry_summary,
        "rho20_ohm_m": rho20_summary,
        "alpha20_per_k": alpha,
        "copper_resistivity_model": (
            "planarmag.analytical.conductor.copper_resistivity: "
            "rho(T) = rho20 * (1 + alpha20_per_k * (T - 20 degC))"
        ),
    }

    summary: dict[str, Any] = {
        "n_layouts": len(layouts),
        "loss_budget_w": budget,
        "target_current_rms_a": target,
        "status_scope": _SCOPE_STATEMENT,
    }
    s_min_layout = min(layouts, key=lambda item: (item["sharing_factor_S"], item["layout_id"]))
    s_max_layout = max(layouts, key=lambda item: (item["sharing_factor_S"], item["layout_id"]))
    summary.update(
        {
            "sharing_factor_S_min": s_min_layout["sharing_factor_S"],
            "sharing_factor_S_min_layout": s_min_layout["layout_id"],
            "sharing_factor_S_max": s_max_layout["sharing_factor_S"],
            "sharing_factor_S_max_layout": s_max_layout["layout_id"],
        }
    )
    max_i_min_layout = min(layouts, key=lambda item: (item["max_via_current_scaled_a"], item["layout_id"]))
    max_i_max_layout = max(layouts, key=lambda item: (item["max_via_current_scaled_a"], item["layout_id"]))
    summary.update(
        {
            "max_via_current_scaled_a_min": max_i_min_layout["max_via_current_scaled_a"],
            "max_via_current_scaled_a_min_layout": max_i_min_layout["layout_id"],
            "max_via_current_scaled_a_max": max_i_max_layout["max_via_current_scaled_a"],
            "max_via_current_scaled_a_max_layout": max_i_max_layout["layout_id"],
        }
    )
    budget_fields: list[str] = []
    for temp_c in temps:
        suffix = _temp_suffix(temp_c)
        p_field = f"p_loss_{suffix}_w"
        b_field = f"budget_ok_{suffix}"
        n_field = f"n_min_fixed_S_assumption_{suffix}"
        budget_fields.append(b_field)
        p_min_layout = min(layouts, key=lambda item: (item[p_field], item["layout_id"]))
        p_max_layout = max(layouts, key=lambda item: (item[p_field], item["layout_id"]))
        n_ok = sum(1 for layout in layouts if layout[b_field])
        n_min_values = [int(layout[n_field]) for layout in layouts]
        summary.update(
            {
                f"p_loss_{suffix}_w_min": p_min_layout[p_field],
                f"p_loss_{suffix}_w_min_layout": p_min_layout["layout_id"],
                f"p_loss_{suffix}_w_max": p_max_layout[p_field],
                f"p_loss_{suffix}_w_max_layout": p_max_layout["layout_id"],
                f"n_budget_ok_{suffix}": n_ok,
                f"none_pass_0p25W_at_{suffix}": n_ok == 0,
                f"n_min_fixed_S_assumption_{suffix}_min": min(n_min_values),
                f"n_min_fixed_S_assumption_{suffix}_max": max(n_min_values),
            }
        )
    summary["none_pass_0p25W_with_current_approx"] = all(
        not layout[field] for layout in layouts for field in budget_fields
    )

    first = layouts[0]
    geometry0 = first["barrel_geometry_m"]
    rho20_first = first["rho20_ohm_m"]
    n0 = first["n_vias"]
    r_single_ref = via_dc_resistance(
        geometry0["finished_diameter_m"],
        geometry0["plating_thickness_m"],
        geometry0["barrel_length_m"],
        copper_resistivity(20.0, rho20_ohm_m=rho20_first, alpha20_per_k=alpha),
    )
    ideal_loss = parallel_via_loss(target, n0, r_single_ref, 1.0)
    ideal_n_min = min_vias_for_loss(target, r_single_ref, budget, 1.0)
    summary["ideal_equal_sharing_reference"] = {
        "n_vias": n0,
        "sharing_factor_S": 1.0,
        "r_single_20c_ohm": r_single_ref,
        "p_loss_20c_w": ideal_loss,
        "budget_ok_20c": bool(ideal_loss <= budget + 1e-12),
        "n_min_ideal_20c": int(ideal_n_min),
    }

    return {
        "schema_version": "1.0",
        "benchmark": BENCHMARK_ID,
        "generated_by": "planarmag.optimization.sharing_budget.assess_n20_loss_budget",
        "tier": "TEACHING_SENSITIVITY (L2 DC shape factor + L0 analytical barrel R); NOT a physical/hardware result; NOT_RELEASED",
        "scope": _SCOPE_STATEMENT,
        "inputs": inputs,
        "formula": {
            "sharing_factor_S": "S = N * sum(I_k^2) / I_total^2  (S = 1 for equal sharing; loss non-uniformity factor)",
            "via_group_loss": (
                "P = R_single * sum(I_k^2) * (I_target / I_solve)^2 = S * R_single * I_target^2 / N  "
                "[all currents RMS-equivalent; no peak current mixed in]"
            ),
            "single_via_resistance": "R_single(T) = rho(T) * L / (pi * t * (d_finished + t))",
            "copper_resistivity": (
                "rho(T) = rho20 * (1 + alpha20_per_k * (T - 20 degC)), alpha20_per_k = 0.00393 / K"
            ),
            "current_scaling": (
                "(I_target / I_solve)^2 with I_target = 66.64 A RMS via-group teaching current and "
                "I_solve = 1.0 A nominal total DC FEMM solve current"
            ),
            "max_via_current_estimate": "max(|I_k|) * (I_target / I_solve)  [linear scaling of the DC sharing shape]",
            "n_min_fixed_S_assumption": (
                "N_min = ceil(N0 * P_nonuniform / P_budget)  [assumes S does not change with N]"
            ),
        },
        "assumptions_and_warnings": [
            "S is a dimensionless shape factor from the existing L2 FEMM 2-D DC 1 A solve "
            "(via holes as individual fixed-0 V electrodes, barrel resistance added analytically); "
            "it is an approximation, not a measured or physical current-sharing result.",
            "Loss uses RMS-equivalent currents throughout: P = R_single * sum(I_k^2) * (I_target / I_solve)^2; "
            "peak current is never mixed with RMS current.",
            "N_min_fixed_S_assumption = ceil(N0 * P_nonuniform / P_budget) assumes S is fixed as N changes "
            "(same normalized sharing shape). Real arrays redistribute current when N/layout changes; "
            "this N_min is a teaching sensitivity only and NOT a final design.",
            "60 degC losses use the linear copper resistivity model rho(T) = rho20 * (1 + 0.00393/K * (T - 20)) "
            "from conductor.copper_resistivity; no thermal feedback, self-heating or temperature-dependent "
            "current redistribution is modeled.",
            "No AC skin/proximity/eddy-current, 3-D barrel/pad geometry, interconnect impedance or thermal "
            "qualification is included. 66.64 A is the BENCHMARK-001 via-group RMS teaching assumption, "
            "not DC output current. All designs remain NOT_RELEASED.",
        ],
        "layouts": layouts,
        "summary": summary,
    }
