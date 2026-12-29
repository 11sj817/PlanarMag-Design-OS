#!/usr/bin/env python
"""Offline runtime strategy and quantitative estimator for LLC16K PLECS (V0.1.8).

This script is **planning only**.  It never imports or calls a network / RPC /
process / registry module, never launches or signals PLECS and never opens a
``.plecs`` file for writing.  It reads only already-written, read-only artifacts
inside this repository (structure JSON, V0.1.5/V0.1.6/V0.1.7 live-attempt JSONs
and the V0.1.7 compact summary) and produces:

* ``artifacts/plecs_live/runtime_strategy_v018.json`` (< 150 kB);
* ``artifacts/plecs_live/runtime_strategy_v018.md``;
* ``docs/research/plecs_strategy_v018.md``.

All step/tick/time numbers beyond the single observed 0.2 ms run are explicit
arithmetic or conditional scenarios inferred from recorded inputs; they are
labelled ``I`` (inference) in the documents and are not simulation results.
Hardware remains ``NOT_RELEASED`` and physical verification remains
``UNVERIFIED``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]

SCHEMA_VERSION = "plecs_runtime_strategy_v018"
JSON_REL = "artifacts/plecs_live/runtime_strategy_v018.json"
MD_REL = "artifacts/plecs_live/runtime_strategy_v018.md"
DOC_REL = "docs/research/plecs_strategy_v018.md"
JSON_MAX_BYTES = 150_000

SOURCE_MODEL_SHA256 = "8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7"
SOURCE_MODEL_SIZE_BYTES = 100_882
SOURCE_MODEL_NAME = "LLC16K.plecs"

TEMP_ROOT_ALLOWED = "D:/Temp/19863/opencode"

#: Read-only evidence files and their V0.1.8 pre-run hashes (size, sha256).
EXPECTED_INPUTS: dict[str, dict[str, Any]] = {
    "artifacts/plecs_llc16k_structure.json": {
        "size_bytes": 157_822,
        "sha256": "19dae52500ddd0ceee3417030e7114410bb4f9acf85fe836480efa7e290e3b16",
    },
    "artifacts/plecs_live/llc_sim_run_local_v017.json": {
        "size_bytes": 84_837,
        "sha256": "5781b253059459743684ec1f6535b5930b9f3310c3a96999ca3170a51a09abc2",
    },
    "artifacts/plecs_live/llc_sim_local_summary_v017.json": {
        "size_bytes": 33_813,
        "sha256": "d464564125f10d92df869420f61471b96de5888700e4c1441f416794cc969167",
    },
    "artifacts/plecs_live/llc16k_waveforms_local_v017.csv": {
        "size_bytes": 139_849,
        "sha256": "6e2b061a9659ae978d2c00907a3ceb0b5a859b98b2dc5ab0a94cd91addcf9246",
    },
    "artifacts/plecs_live/llc_sim_run_long_v016.json": {
        "size_bytes": 36_766,
        "sha256": "de2b661d6b07383eb3895e1ae2f9d42bc9bf9241811a59ccf40b8be18d0de800",
    },
    "artifacts/plecs_live/llc_sim_run_v015.json": {
        "size_bytes": 35_928,
        "sha256": "bada58e50fac90968303f1912597a28d8b03e620347bdb6f53a21e45499d3eb3",
    },
    "artifacts/plecs_live/llc_sim_run_partial_v015.json": {
        "size_bytes": 81_922,
        "sha256": "4cfba38b2836cc15bf1aff72dd121a9055b296e0dbcead25bc849061c78ea9a7",
    },
    "scripts/run_plecs_llc_sim.py": {
        "size_bytes": 98_350,
        "sha256": "ddd25b398a2b8efe01b4f71335279c53217aabf829434bcef1923e28fded4e6f",
    },
}

SCRIPT_OUTPUT_SAMPLES_DEFAULT = 1001
SCRIPT_OUTPUT_SAMPLES_MIN = 2
SCRIPT_OUTPUT_SAMPLES_MAX = 5000
SCRIPT_DEFAULT_RPC_CAP_S = 120.0
SCRIPT_EXTENDED_RPC_CAP_S = 620.0
SCRIPT_MAX_RESPONSE_BYTES = 64 * 1024 * 1024

#: Illustrative fixed-overhead scenarios F inside the 15.895 s `plecs.simulate`
#: elapsed time (seconds).  These are conditional scenarios, not measurements.
F_SCENARIOS_S = (0.0, 2.0, 5.0, 10.0, 15.0)

#: Predeclared planning heuristics (not physics/statistical tolerances).
LINEARITY_RESIDUAL_HEURISTIC = 0.20
ABLATION_REDUCTION_HEURISTIC = 0.35
ABLATION_NO_EFFECT_HEURISTIC = 0.80
STUB_MAJOR_SHARE_HEURISTIC = 0.50
TIMEOUT_MARGIN_FACTOR = 1.50


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def load_evidence(root: Path = ROOT) -> dict[str, Any]:
    """Load and hash the recorded inputs; fail loudly on any drift."""
    records: list[dict[str, Any]] = []
    raw: dict[str, Any] = {}
    for rel, expected in EXPECTED_INPUTS.items():
        path = root / rel
        if not path.is_file():
            raise RuntimeError(f"missing required evidence input: {rel}")
        size = path.stat().st_size
        digest = _sha256_file(path)
        if size != expected["size_bytes"] or digest != expected["sha256"]:
            raise RuntimeError(
                f"evidence input drifted: {rel} size={size} sha256={digest} "
                f"expected size={expected['size_bytes']} sha256={expected['sha256']}"
            )
        records.append({"path": rel, "size_bytes": size, "sha256": digest, "read_only": True})
        if rel.endswith(".json"):
            raw[rel] = _load_json(path)
    return {"records": records, "raw": raw}


def source_facts_from_structure(structure: dict[str, Any]) -> dict[str, Any]:
    hf = structure["header"]["fields"]
    rv = structure["initialization"]["resolved_values"]
    cs = next(c for c in structure["schematic"]["components"] if c["type"] == "CScript")
    script = cs["script"]
    large = script["large_text_fields"]
    comp_counts = structure["model_summary"]["component_type_counts"]
    c = float(rv["Csn1"])
    r2 = float(rv["Rsn2"])
    c2 = float(rv["Csn2"])
    r1 = float(rv["Rsn1"])
    tau1 = r1 * c
    tau2 = r2 * c2
    lr = float(rv["Lr"]) if "Lr" in rv else float(rv["L_ext"]) + float(rv["Lp3"]) + float(rv["L_stray"])
    cr = float(rv["C_r"])
    return {
        "source_model": {
            "basename": SOURCE_MODEL_NAME,
            "location": "external read-only source model (host path intentionally omitted)",
            "size_bytes": SOURCE_MODEL_SIZE_BYTES,
            "sha256": SOURCE_MODEL_SHA256,
            "mtime_utc_from_structure": structure["source"].get("mtime_utc"),
            "read_only": True,
            "modified_by_v018": False,
        },
        "header": {
            "Name": hf["Name"],
            "Version": hf["Version"],
            "CircuitModel": hf["CircuitModel"],
            "StartTime": hf["StartTime"],
            "TimeSpan_s": float(hf["TimeSpan"]),
            "Timeout_header": hf["Timeout"],
            "Solver": hf["Solver"],
            "MaxStep_s": float(hf["MaxStep"]),
            "InitStep_raw": hf["InitStep"],
            "FixedStep_raw": hf["FixedStep"],
            "Refine_raw": hf["Refine"],
            "ZCStepSize_s": float(hf["ZCStepSize"]),
            "RelTol": float(hf["RelTol"]),
            "AbsTol_raw": hf["AbsTol"],
            "MaxConsecutiveZCs": int(hf["MaxConsecutiveZCs"]),
            "SyncFixedStepTasks_raw": hf["SyncFixedStepTasks"],
            "UseSingleCommonBaseRate_raw": hf["UseSingleCommonBaseRate"],
            "TaskingMode_raw": hf["TaskingMode"],
            "DiscretizationMethod_raw": hf["DiscretizationMethod"],
            "EnableStateSpaceSplitting_raw": hf["EnableStateSpaceSplitting"],
            "ExtendedMatrixPrecision_raw": hf["ExtendedMatrixPrecision"],
            "MatrixSignificanceCheck_raw": hf["MatrixSignificanceCheck"],
            "AlgebraicLoopMethod_raw": hf["AlgebraicLoopMethod"],
            "AlgebraicLoopTolerance": float(hf["AlgebraicLoopTolerance"]),
            "InitialState_raw": hf["InitialState"],
            "note_on_raw_enums": "Raw enum values are recorded as found; their PLECS 4.7.5 internal semantics are UNVERIFIED (U).",
        },
        "timing_parameters": {
            "T_tick_s": float(rv["T_tick"]),
            "Pdel_s": float(rv["Pdel"]),
            "earliest_drive_bound_s": float(rv["Pdel"]) + float(rv["t_dead"]),
            "Bus_Td_s": float(rv["Bus_Td"]),
            "Bus_Tr_s": float(rv["Bus_Tr"]),
            "bus_ramp_end_s": float(rv["Bus_Td"]) + float(rv["Bus_Tr"]),
            "Watch_step_s": float(rv["Watch_step"]),
            "Watch_steady_s": float(rv["Watch_steady"]),
            "t_dead_s": float(rv["t_dead"]),
            "SR_on_s": float(rv["SR_on"]),
            "SR_off_s": float(rv["SR_off"]),
            "SR_blank_s": float(rv["SR_blank"]),
            "SR_min_s": float(rv["SR_min"]),
            "Start_delay_s": float(rv["Start_delay"]),
            "t_add_s": float(rv["t_add"]),
            "t_remove_s": float(rv["t_remove"]),
            "V_DC_V": float(rv["V_DC"]),
            "V_set_V": float(rv["V_set"]),
            "Vinitial_V": float(rv["Vinitial"]),
            "R_o_ohm": float(rv["R_o"]),
            "R_extra_ohm": float(rv["R_extra"]),
            "f_min_Hz": float(rv["f_min"]),
            "f_max_Hz": float(rv["f_max"]),
            "fSeed_Hz": float(rv["fSeed"]),
            "piSeed_Hz": float(rv["piSeed"]),
            "Ctl": float(rv["Ctl"]),
            "labHot": float(rv["labHot"]),
            "I_cut": float(rv["I_cut"]),
        },
        "cscript": {
            "name": script["name"],
            "line_range": [script["line"], script["end_line"]],
            "num_inputs": script["num_inputs"],
            "num_outputs": script["num_outputs"],
            "num_outputs_width_sum": script["num_outputs_width_sum"],
            "num_cont_states": script["num_cont_states"],
            "num_disc_states": script["num_disc_states"],
            "num_zc_signals": script["num_zc_signals"],
            "direct_feedthrough": script["direct_feedthrough"],
            "ts_expr": script["ts_expr"],
            "ts_resolved_s": script["ts_resolved"],
            "parameter_count": script["parameter_count"],
            "large_text_fields": {
                k: {"chars": large[k]["chars"], "sha256": large[k]["sha256"], "value_lines": large[k]["value_lines"]}
                for k in ("Declarations", "StartFcn", "OutputFcn", "UpdateFcn")
            },
            "decoded_static_text_proxy": {
                "note": "Static token counts from a read-only decode of source lines 1046-1317 (comments included); text proxies only, not executed operation counts.",
                "update_fcn": {"exp": 1, "fmin": 8, "fmax": 16, "fabs": 4, "floor": 2, "for": 1, "if": 56, "else": 11, "divide": 72, "multiply": 78, "and_and": 46, "or_or": 11},
                "output_fcn": {"for": 2, "if": 0, "divide": 3, "OutputSignal_calls_textual": 26, "and_and": 5, "or_or": 2},
            },
        },
        "circuit": {
            "components": structure["model_summary"]["component_count"],
            "connections": structure["model_summary"]["connection_count"],
            "type_counts": comp_counts,
            "transformers": structure["model_summary"].get("transformers", []),
            "initialization_parameter_count": structure["initialization"]["assignment_count"],
            "continuous_state_dimension": "UNKNOWN (not present in structure JSON; engine.json count not used)",
            "resonant_elements": {
                "Lr_H": lr,
                "C_r_F": cr,
                "f_r_Hz": 1.0 / (2.0 * math.pi * math.sqrt(lr * cr)),
                "L_m_H": float(rv["L_m"]),
                "C_o_F": float(rv["C_o"]),
                "ESR_ohm": float(rv["ESR"]),
                "Qsec_F": float(rv["Qsec"]),
                "C_pole_F": float(rv["C_pole"]),
            },
        },
        "snubbers": {
            "Rsn1_ohm": r1,
            "Csn1_F": c,
            "tau1_s": tau1,
            "corner_freq1_Hz": 1.0 / (2.0 * math.pi * tau1),
            "Rsn2_ohm": r2,
            "Csn2_F": c2,
            "tau2_s": tau2,
            "corner_freq2_Hz": 1.0 / (2.0 * math.pi * tau2),
        },
    }


def _sim_time_range_s(window_s: float, cost_model: dict[str, Any]) -> list[float]:
    sim0 = cost_model["measured_simulate_s"]
    t0 = cost_model["measured_window_s"]
    values = []
    for F in F_SCENARIOS_S:
        values.append(F + (sim0 - F) * (window_s / t0))
    return [round(min(values), 4), round(max(values), 4)]


def build_cost_model(observed_v017: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    sim0 = float(observed_v017["simulate_elapsed_s"])
    wall0 = float(observed_v017["wall_elapsed_s"])
    load0 = float(observed_v017["load_elapsed_s"])
    close0 = float(observed_v017["close_elapsed_s"])
    t0 = float(observed_v017["window_s"])
    ts = source["timing_parameters"]["T_tick_s"]
    maxstep = source["header"]["MaxStep_s"]
    full = source["header"]["TimeSpan_s"]
    overhead = wall0 - sim0
    ticks0 = t0 / ts
    steps0 = t0 / maxstep
    scenarios: dict[str, Any] = {}
    for F in F_SCENARIOS_S:
        slope = (sim0 - F) / t0
        row = {
            "fixed_overhead_F_s": F,
            "slope_s_per_simulated_s": round(slope, 2),
            "implied_tick_cost_us_if_tick_bound": round((sim0 - F) / ticks0 * 1e6, 2),
            "implied_maxstep_step_cost_ms_if_step_bound": round((sim0 - F) / steps0 * 1e3, 3),
            "simulate_s": {},
            "wall_s": {},
        }
        for T in (0.0001, 0.0002, 0.0005, 0.001, 0.002, full):
            label = f"{T:g}s"
            t_sim = F + slope * T
            row["simulate_s"][label] = round(t_sim, 4)
            row["wall_s"][label] = round(t_sim + overhead, 4)
        row["full_window_h"] = round(row["simulate_s"][f"{full:g}s"] / 3600.0, 3)
        scenarios[f"F={F:g}s"] = row
    f_threshold = ((sim0 / t0) * full - 600.0) / ((full / t0) - 1.0)
    return {
        "baseline_run": "v017_local_0p2ms",
        "measured_window_s": t0,
        "measured_simulate_s": sim0,
        "measured_wall_s": wall0,
        "load_s": load0,
        "close_s": close0,
        "load_plus_close_s": round(load0 + close0, 3),
        "non_simulate_wall_overhead_s": round(overhead, 3),
        "v017_ticks_in_window": int(round(ticks0)),
        "v017_maxstep_step_floor_in_window": int(round(steps0)),
        "v017_tick_throughput_tick_per_s": round(ticks0 / sim0, 2),
        "v017_step_throughput_step_per_s": round(steps0 / sim0, 2),
        "implied_tick_cost_full_window_upper_us": round(sim0 / ticks0 * 1e6, 2),
        "implied_maxstep_step_cost_full_window_upper_ms": round(sim0 / steps0 * 1e3, 3),
        "linear_model": "t_sim(T; F) = F + (t_sim(0.2ms) - F) * (T / 0.2ms); F in [0, 0.2ms simulate elapsed) is the unknown fixed per-call overhead inside plecs.simulate (initialization/code generation/compile etc.).",
        "F_scenario_note": "F = 0, 2, 5, 10, 15 s are illustrative conditional scenarios, not measured values. Only one non-zero window (0.2 ms) has been observed, so F and the marginal slope are not separately identifiable.",
        "F_scenarios": scenarios,
        "full_window_estimate_s_range": [
            min(v["simulate_s"][f"{full:g}s"] for v in scenarios.values()),
            max(v["simulate_s"][f"{full:g}s"] for v in scenarios.values()),
        ],
        "full_window_estimate_h_range": [
            min(v["full_window_h"] for v in scenarios.values()),
            max(v["full_window_h"] for v in scenarios.values()),
        ],
        "full_window_with_wall_overhead_s_range": [
            round(min(v["wall_s"][f"{full:g}s"] for v in scenarios.values()), 2),
            round(max(v["wall_s"][f"{full:g}s"] for v in scenarios.values()), 2),
        ],
        "full_window_le_600s_requires_F_ge_s": round(f_threshold, 3),
        "full_window_le_600s_requires_F_ge_fraction_of_simulate": round(f_threshold / sim0, 4),
        "full_window_600s_note": "Under the linear constant-overhead model, finishing 0.475 s within 600 s would require the unknown fixed overhead F >= this threshold (>= 98.45% of the entire 15.895 s v017 plecs.simulate call). Otherwise the linear prediction exceeds 600 s.",
        "v016_600s_failure_bound": {
            "required_avg_tick_throughput_tick_per_s": round((full / ts) / 600.0, 1),
            "required_avg_tick_cost_us": round(600.0 / (full / ts) * 1e6, 3),
            "observed_v017_tick_throughput_tick_per_s": round(ticks0 / sim0, 2),
            "note": "v016 did not complete 0.475 s in 600 s, so full-window effective throughput is below 158,333 tick/s (or the continuous solver alone exceeded 600 s); v017 throughput is for the pre-drive 0.2 ms window only.",
        },
        "fixed_overhead_estimator_from_0p1ms": {
            "formula_F_hat_s": "2 * t_sim(0.1ms) - t_sim(0.2ms)",
            "formula_slope_hat_s_per_s": "(t_sim(0.2ms) - t_sim(0.1ms)) / 0.0001",
            "predicted_simulate_0p1ms_s_range": _sim_time_range_s(0.0001, {"measured_simulate_s": sim0, "measured_window_s": t0}),
            "implied_F_hat_s_range_if_linear": [0.0, 15.0],
            "predicted_0p5ms_from_F_hat": "t_sim(0.5ms) = 2.5 * t_sim(0.2ms) - 1.5 * F_hat",
            "predicted_0p5ms_s_range": _sim_time_range_s(0.0005, {"measured_simulate_s": sim0, "measured_window_s": t0}),
            "linearity_residual_heuristic": LINEARITY_RESIDUAL_HEURISTIC,
        },
    }


def _phase_class(T: float, Pdel: float, Bus_Td: float, ramp_end: float, watch_step: float, watch_steady: float, full: float) -> str:
    if T <= Pdel:
        return "PRE_DRIVE_BUS_ZERO"
    if T <= Bus_Td:
        return "DRIVE_STARTED_BUS_ZERO"
    if T < ramp_end:
        return "BUS_RAMP_PARTIAL"
    if T < watch_step:
        return "POST_RAMP_PRE_WATCH"
    if T < watch_steady:
        return "WATCH_STEP_ACTIVE"
    if T < full:
        return "WATCH_STEADY_ACTIVE"
    return "FULL_MODEL_HEADER_WINDOW"


def build_windows(source: dict[str, Any], cost_model: dict[str, Any]) -> list[dict[str, Any]]:
    ts = source["timing_parameters"]["T_tick_s"]
    maxstep = source["header"]["MaxStep_s"]
    tp = source["timing_parameters"]
    full = source["header"]["TimeSpan_s"]
    specs: list[tuple[str, float, str, str]] = [
        ("W_0p1ms", 0.0001, "planned_E1", "smallest planned truly bounded window; cheapest second point to separate fixed overhead F from marginal slope"),
        ("W_0p2ms", 0.0002, "observed_v017_reference", "only live-returned window so far (v017); baseline for all scaling estimates"),
        ("W_0p5ms", 0.0005, "planned_E2", "linearity check at 2.5x the observed window; still pre-drive"),
        ("W_1ms", 0.001, "planned_E3", "linearity check at 5x; requires extended socket flag; still pre-drive"),
        ("W_2ms", 0.002, "planned_E4_optional", "linearity check at 10x; still pre-drive; expensive under F near 0"),
        ("REF_5ms", 0.005, "reference_not_planned", "enters <=1.78 ms of drive-enabled region (t >= Pdel) but bus ramp has not started; not in v018 budget"),
        ("REF_bus_ramp_end", tp["bus_ramp_end_s"], "reference_not_planned", "end of Bus_Td+Bus_Tr ramp; required coverage for startup-transient completion (G2)"),
        ("REF_watch_step", tp["Watch_step_s"], "reference_not_planned", "model observation window Watch_step"),
        ("REF_watch_steady", tp["Watch_steady_s"], "reference_not_planned", "model observation window Watch_steady"),
        ("REF_full_0p475s", full, "full_model_header_reference", "model header TimeSpan; NOT approved for any v018 run"),
    ]
    rows: list[dict[str, Any]] = []
    for wid, T, role, note in specs:
        ticks = T / ts
        steps = T / maxstep
        sim_range = _sim_time_range_s(T, cost_model) if T <= 0.002 else None
        wall_range = [round(x + cost_model["non_simulate_wall_overhead_s"], 4) for x in sim_range] if sim_range else None
        rows.append(
            {
                "id": wid,
                "window_s": T,
                "role": role,
                "note": note,
                "ticks_T_over_Ts": int(round(ticks)) if abs(ticks - round(ticks)) < 1e-6 else round(ticks, 3),
                "maxstep_step_floor_T_over_MaxStep": int(round(steps)) if abs(steps - round(steps)) < 1e-6 else round(steps, 3),
                "cycles_at_fmin": round(T * tp["f_min_Hz"], 2),
                "cycles_at_125k": round(T * tp["fSeed_Hz"], 2),
                "cycles_at_fmax": round(T * tp["f_max_Hz"], 2),
                "drive_enabled_any": T > tp["Pdel_s"],
                "drive_enabled_duration_s": round(max(0.0, T - tp["Pdel_s"]), 9),
                "bus_ramp_started": T > tp["Bus_Td_s"],
                "bus_ramp_progress": round(min(1.0, max(0.0, (T - tp["Bus_Td_s"]) / tp["Bus_Tr_s"])), 6),
                "covers_watch_steady": T >= tp["Watch_steady_s"],
                "covers_full_header_window": T >= full,
                "phase_class": _phase_class(T, tp["Pdel_s"], tp["Bus_Td_s"], tp["bus_ramp_end_s"], tp["Watch_step_s"], tp["Watch_steady_s"], full),
                "predicted_simulate_s_range_F0_to_F15": sim_range,
                "predicted_wall_s_range_F0_to_F15": wall_range,
            }
        )
    return rows


def build_parameter_sensitivity(source: dict[str, Any], windows: list[dict[str, Any]], cost_model: dict[str, Any]) -> list[dict[str, Any]]:
    tp = source["timing_parameters"]
    ts = tp["T_tick_s"]
    maxstep = source["header"]["MaxStep_s"]
    sim0 = cost_model["measured_simulate_s"]
    F_list = list(F_SCENARIOS_S)

    def scaled_time_range(factor_div: float) -> list[float]:
        # If the dominant cost scales as 1/factor_div (e.g. 10x fewer ticks or
        # 10x fewer MaxStep-floor steps), t(F) = F + (15.895 - F) / factor_div.
        vals = [F + (sim0 - F) / factor_div for F in F_list]
        return [round(min(vals), 4), round(max(vals), 4)]

    w02 = next(w for w in windows if w["id"] == "W_0p2ms")
    ticks02 = int(w02["ticks_T_over_Ts"])
    steps02 = int(w02["maxstep_step_floor_T_over_MaxStep"])
    tick_specs = [
        ("A2a_TICK_50NS", 5e-8, 10, [tp["SR_off_s"]], "SR_off (35 ns) is shorter than the 50 ns tick and cannot be represented"),
        ("A2b_TICK_500NS", 5e-7, 100, [tp["SR_off_s"], tp["t_dead_s"], tp["SR_on_s"], tp["SR_min_s"], tp["SR_blank_s"]], "all sub-microsecond timings collapse to 1-2 ticks"),
    ]
    tick_ablations = []
    for aid, new_ts, factor, broken, caveat in tick_specs:
        tick_ablations.append(
            {
                "id": aid,
                "new_T_tick_s": new_ts,
                "tick_factor": factor,
                "ticks_at_0p2ms": int(round(0.0002 / new_ts)),
                "predicted_simulate_0p2ms_s_if_tick_bound": scaled_time_range(float(factor)),
                "unchanged_simulate_0p2ms_if_not_tick_bound_s": sim0,
                "timings_below_or_near_new_tick_s": broken,
                "semantic_caveat": caveat + "; research-only cost calibration, never a model result",
            }
        )
    step_specs = [
        ("A3a_MAXSTEP_2US", 2e-6, 10, "MaxStep ~1/3-1/4 of nominal switching period (6.45-8.72 us); still pre-drive window"),
        ("A3b_MAXSTEP_20US", 2e-5, 100, "MaxStep exceeds nominal switching period; still pre-drive window; only interpretable as cost bound"),
    ]
    step_ablations = []
    for aid, new_ms, factor, caveat in step_specs:
        step_ablations.append(
            {
                "id": aid,
                "new_MaxStep_s": new_ms,
                "maxstep_factor": factor,
                "maxstep_step_floor_at_0p2ms": int(round(0.0002 / new_ms)),
                "predicted_simulate_0p2ms_s_if_step_bound": scaled_time_range(float(factor)),
                "unchanged_simulate_0p2ms_if_not_step_bound_s": sim0,
                "semantic_caveat": caveat + "; research-only cost calibration, never a model result",
            }
        )
    sn = source["snubbers"]
    return [
        {
            "id": "PARAM_01_CSCRIPT_TS",
            "parameter": "Startup_SR CScript Ts = T_tick = 5e-9 s (fixed-step discrete task)",
            "baseline": {"T_tick_s": ts, "ts_expr": source["cscript"]["ts_expr"]},
            "deterministic_counts": {
                "ticks_per_ms": int(round(0.001 / ts)),
                "ticks_0p2ms": ticks02,
                "ticks_full_0p475s": 95_000_000,
                "maxstep_floor_steps_0p2ms": steps02,
                "ratio_MaxStep_over_Ts": round(maxstep / ts, 6),
                "note": "A MaxStep-limited continuous step spans 40 CScript ticks; total work scales linearly with T for both quantities.",
            },
            "static_text_proxy": source["cscript"]["decoded_static_text_proxy"],
            "ablations": tick_ablations,
            "time_effect": "Unknown share of the 15.895 s until A1/A2 are measured. If tick-bound, 10x/100x fewer ticks predicts 1.59-15.09 s / 0.16-15.01 s across F=0..15 s; if runtime is unchanged, tick count is not the binding cost.",
            "cannot_conclude_without": "A2a/A2b ablation or PLECS scheduler phase accounting; enlarging Ts changes controller/SR timing semantics and cannot be used as a physical model.",
        },
        {
            "id": "PARAM_02_MAXSTEP",
            "parameter": "Solver MaxStep = 2.0e-7 s",
            "baseline": {"MaxStep_s": maxstep, "Solver": source["header"]["Solver"]},
            "deterministic_counts": {
                "step_floor_per_ms": int(round(0.001 / maxstep)),
                "step_floor_0p2ms": steps02,
                "step_floor_full_0p475s": 2_375_000,
                "nominal_switching_period_s": [round(1.0 / tp["f_max_Hz"], 9), round(1.0 / tp["f_min_Hz"], 9)],
                "maxstep_over_switching_period": [round(maxstep * tp["f_min_Hz"], 5), round(maxstep * tp["f_max_Hz"], 5)],
            },
            "ablations": step_ablations,
            "time_effect": "If accepted steps track the MaxStep cap, 10x/100x relaxation predicts 1.59-15.09 s / 0.16-15.01 s at 0.2 ms; if runtime stays near 15.9 s, the cap is not the binding cost (e.g. discrete-task alignment/sync or other overhead dominates).",
            "cannot_conclude_without": "A3a/A3b; internal solver step counts/step-size distribution are not present in any returned artifact (OutputTimes spacing is not solver steps).",
        },
        {
            "id": "PARAM_03_SOLVER_RELTOL_ZC",
            "parameter": "Solver radau, RelTol 1e-6, AbsTol -1 (auto semantics U), ZCStepSize 1e-10 s, MaxConsecutiveZCs 1000",
            "baseline": {
                "Solver": source["header"]["Solver"],
                "RelTol": source["header"]["RelTol"],
                "AbsTol_raw": source["header"]["AbsTol_raw"],
                "ZCStepSize_s": source["header"]["ZCStepSize_s"],
                "ZCStepSize_over_MaxStep": round(source["header"]["ZCStepSize_s"] / maxstep, 6),
                "MaxConsecutiveZCs": source["header"]["MaxConsecutiveZCs"],
            },
            "quantified_facts": {
                "a_priori_time_factor": None,
                "why": "Accepted-step count, Newton/Jacobian iterations and zero-crossing event count are not observable from the recorded artifacts; radau is an implicit stiff solver and each accepted step cost cannot be derived from static text.",
                "zc_activity_in_0p2ms": "No periodic switching ripple was observed in the 53 returned columns; gate drive is disabled before t = Pdel = 3.222857 ms and the bus ramp is 0 V before Bus_Td = 8.522857 ms. Event activity in 0..0.2 ms is therefore expected to be low (I), so ZCStepSize/RelTol ablations in a 0.2 ms window may be insensitive.",
                "RelTol_ablation": {"id": "A3c_RELTOL_1E4", "new_RelTol": 1e-4, "factor_looser": 100, "predicted_simulate_0p2ms_s_range": [0.5, sim0], "note": "range is a planning bracket, not an estimate; only measurable by A3c"},
                "ZCStepSize_ablation": {"id": "A4_ZCSTEP_1E8", "new_ZCStepSize_s": 1e-8, "factor": 100, "status": "DEFERRED", "reason": "no observed switching/zero-crossing activity in 0.2 ms; low information per run; needs a switching-active window (> 3.222857 ms) or solver event counters"},
            },
            "solver_alternative_note": "No alternative solver name or option value is proposed here: which solver identifiers PLECS 4.7.5 accepts via SolverOpts/model header is not verified in this repository, and guessing one would be unverifiable. Explicit solvers are in any case unfavourable for 0.594-0.82 ns snubber modes unless those modes are removed (changes physics).",
            "time_effect": "UNKNOWN a priori; only A3c (RelTol) and a deferred ZC experiment can measure it, and neither can be inferred from existing data.",
        },
        {
            "id": "PARAM_04_SNUBBERS",
            "parameter": "Two SR snubber branches: Rsn1=1.8 ohm, Csn1=330 pF; Rsn2=0.5 ohm, Csn2=1.64 nF",
            "baseline": {
                "tau1_s": sn["tau1_s"],
                "corner_freq1_Hz": round(sn["corner_freq1_Hz"], 1),
                "tau2_s": sn["tau2_s"],
                "corner_freq2_Hz": round(sn["corner_freq2_Hz"], 1),
                "MaxStep_over_tau": [round(maxstep / sn["tau1_s"], 1), round(maxstep / sn["tau2_s"], 1)],
                "Ts_over_tau": [round(ts / sn["tau1_s"], 2), round(ts / sn["tau2_s"], 2)],
                "nominal_switching_period_over_tau_range": [
                    round((1.0 / tp["f_max_Hz"]) / sn["tau2_s"], 0),
                    round((1.0 / tp["f_min_Hz"]) / sn["tau1_s"], 0),
                ],
            },
            "time_effect": "Snubber corner frequencies (267.9 MHz, 194.1 MHz) are ~1.7e3-2.3e3 times the nominal switching frequency (114.7-155 kHz); their time constants 0.594/0.82 ns are 7.9e3-1.47e4 times shorter than the nominal 6.45-8.72 us switching period, and MaxStep is 244-337x the time constants. They can drive implicit-solver stiffness and small steps when excited by switching edges. In the 0..0.2 ms pre-drive window they are probably not excited (I), so their runtime contribution there is likely small; do NOT infer that removing them is harmless or accurate.",
            "ablations": [
                {"id": "A5_SNUBBER_SCALE_OR_REMOVE", "status": "DEFERRED", "examples": "scale Rsn/Csn or remove branches in a temp copy", "reason": "changes circuit physics (ringing/voltage stress), unexcited in 0.2 ms pre-drive window; needs switching-active window (> 3.222857 ms) or offline eigenvalue analysis (S3) plus model-author approval"},
            ],
            "cannot_conclude_without": "switching-active data or offline linear/eigen analysis; an ablated snubber model is never LLC16K model validation.",
        },
        {
            "id": "PARAM_05_CIRCUIT_EVENT_SCALE",
            "parameter": "Switched circuit scale and event budget",
            "baseline": {
                "components": source["circuit"]["components"],
                "connections": source["circuit"]["connections"],
                "type_counts": source["circuit"]["type_counts"],
                "continuous_state_dimension": source["circuit"]["continuous_state_dimension"],
                "resonant_freq_Lr_Cr_Hz": round(source["circuit"]["resonant_elements"]["f_r_Hz"], 1),
                "CScript_disc_states": source["cscript"]["num_disc_states"],
                "CScript_outputs": source["cscript"]["num_outputs_width_sum"],
            },
            "quantified_facts": {
                "full_window_cycles_fmin_fmax": [round(0.475 * tp["f_min_Hz"], 0), round(0.475 * tp["f_max_Hz"], 0)],
                "full_window_cycles_after_Pdel_fmin_fmax": [round((0.475 - tp["Pdel_s"]) * tp["f_min_Hz"], 0), round((0.475 - tp["Pdel_s"]) * tp["f_max_Hz"], 0)],
                "estimated_switching_edges_full_window_at_4_to_8_per_cycle": [round(4 * 0.475 * tp["f_min_Hz"], 0), round(8 * 0.475 * tp["f_max_Hz"], 0)],
                "watch_0p471_to_0p475_cycles_fmin_fmax": [round((0.475 - tp["Watch_step_s"]) * tp["f_min_Hz"], 1), round((0.475 - tp["Watch_step_s"]) * tp["f_max_Hz"], 1)],
                "watch_0p474_to_0p475_cycles_fmin_fmax": [round((0.475 - tp["Watch_steady_s"]) * tp["f_min_Hz"], 1), round((0.475 - tp["Watch_steady_s"]) * tp["f_max_Hz"], 1)],
                "note": "Cycles and switching-edge counts are nominal fixed-frequency estimates using parameter bounds (f_min/f_max); actual frequency, event count and step-size distribution are UNKNOWN until a switching-active run is observed.",
            },
            "time_effect": "Event overhead scales with switching activity, which is zero in 0..0.2 ms. Any scaling law measured in pre-drive windows is therefore an optimistic lower-bound model for windows that include drive/switching (t > 3.222857 ms) and must not be extrapolated to steady state.",
        },
    ]


def build_output_sampling(source: dict[str, Any]) -> dict[str, Any]:
    tp = source["timing_parameters"]
    fmin, fseed, fmax = tp["f_min_Hz"], tp["fSeed_Hz"], tp["f_max_Hz"]
    windows = [("0.1ms", 0.0001), ("0.2ms", 0.0002), ("0.5ms", 0.0005), ("1ms", 0.001), ("2ms", 0.002), ("5ms", 0.005), ("0.475s", source["header"]["TimeSpan_s"])]
    cases: list[dict[str, Any]] = []
    for N in (SCRIPT_OUTPUT_SAMPLES_DEFAULT, SCRIPT_OUTPUT_SAMPLES_MAX):
        for label, T in windows:
            dt = T / (N - 1)
            cases.append(
                {
                    "window_label": label,
                    "window_s": T,
                    "samples": N,
                    "dt_s": dt,
                    "samples_per_cycle_at_fmin": round(1.0 / (fmin * dt), 3),
                    "samples_per_cycle_at_125k": round(1.0 / (fseed * dt), 3),
                    "samples_per_cycle_at_fmax": round(1.0 / (fmax * dt), 3),
                }
            )
    return {
        "script_limits": {
            "default_output_samples": SCRIPT_OUTPUT_SAMPLES_DEFAULT,
            "min_output_samples": SCRIPT_OUTPUT_SAMPLES_MIN,
            "max_output_samples": SCRIPT_OUTPUT_SAMPLES_MAX,
            "compact_csv_max_rows": 2000,
            "max_rpc_response_bytes": SCRIPT_MAX_RESPONSE_BYTES,
            "output_format_supported": "Plain (no signal names; positional signal_1..signal_N); MatFile binary not implemented",
        },
        "cases": cases,
        "alias_findings": {
            "full_window_1001_samples": "dt = 475 us = 1 sample per ~54-74 switching cycles (f_min..f_max); switching ripple, SR timing and losses cannot be resolved from a full-window 1001-point result.",
            "full_window_5000_samples": "dt = 95 us = 1 sample per ~11-15 switching cycles even at the script maximum; still insufficient for waveform/ripple/THD metrics.",
            "dense_steady_state_window_need": "Resolving switching waveforms requires a dense bounded sub-window around the steady-state region once the model can reach it (e.g. >=32 samples per switching period => <=~250 ns spacing at 125 kHz), or a PLECS log/scope-file export; neither is available from the current full-window RPC output plan.",
            "pre_drive_windows_note": "For pre-drive windows (0.1-2 ms) no switching is present (I), so output sampling is not a physical-resolution issue there; 1001 points keeps the RPC payload constant across the S1 scaling series.",
        },
    }


def build_observed_runs(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    raw = evidence["raw"]

    def sim_call(doc: dict[str, Any]) -> dict[str, Any]:
        for call in doc["execution"]["rpc_calls"]:
            if call["method"] == "plecs.simulate":
                return call
        raise KeyError("plecs.simulate call missing")

    v15 = raw["artifacts/plecs_live/llc_sim_run_v015.json"]
    c15 = sim_call(v15)
    v15p = raw["artifacts/plecs_live/llc_sim_run_partial_v015.json"]
    c15p = sim_call(v15p)
    v16 = raw["artifacts/plecs_live/llc_sim_run_long_v016.json"]
    c16 = sim_call(v16)
    v17 = raw["artifacts/plecs_live/llc_sim_run_local_v017.json"]
    c17 = sim_call(v17)
    s17 = raw["artifacts/plecs_live/llc_sim_local_summary_v017.json"]
    so15 = c15["params_summary"][1]["SolverOpts"]
    so15p = c15p["params_summary"][1]["SolverOpts"]
    so16 = c16["params_summary"][1]["SolverOpts"]
    so17 = c17["params_summary"][1]["SolverOpts"]
    return [
        {
            "id": "v015_full_75s",
            "artifact": "artifacts/plecs_live/llc_sim_run_v015.json",
            "status": v15["status"],
            "block_code": v15["block_code"],
            "requested_window": "OutputTimes 1001 pts 0.0..0.475 s (model header TimeSpan)",
            "timespan_field_sent": "TimeSpan" in so15,
            "solver_timeout_s": so15["Timeout"],
            "simulate_elapsed_s": c15["elapsed_s"],
            "fault_code": c15["fault_code"],
            "waveforms_received": bool(c15.get("result_received")),
        },
        {
            "id": "v015_partial_45s",
            "artifact": "artifacts/plecs_live/llc_sim_run_partial_v015.json",
            "status": v15p["status"],
            "block_code": v15p["block_code"],
            "requested_window": "recorded time_span_s=0.005, OutputTimes 2501 pts 0.0..0.005 s; SolverOpts has NO TimeSpan so the model header 0.475 s is solved (I, documented in diagnosis)",
            "timespan_field_sent": "TimeSpan" in so15p,
            "solver_timeout_s": so15p["Timeout"],
            "simulate_elapsed_s": c15p["elapsed_s"],
            "fault_code": c15p["fault_code"],
            "waveforms_received": bool(c15p.get("result_received")),
        },
        {
            "id": "v016_long_600s",
            "artifact": "artifacts/plecs_live/llc_sim_run_long_v016.json",
            "status": v16["status"],
            "block_code": v16["block_code"],
            "requested_window": "model header TimeSpan=0.475 s, OutputTimes 1001 pts 0.0..0.475 s",
            "timespan_field_sent": "TimeSpan" in so16,
            "solver_timeout_s": so16["Timeout"],
            "simulate_elapsed_s": c16["elapsed_s"],
            "wall_elapsed_s": v16["execution"].get("wall_elapsed_s"),
            "fault_code": c16["fault_code"],
            "waveforms_received": bool(c16.get("result_received")),
        },
        {
            "id": "v017_local_0p2ms",
            "artifact": "artifacts/plecs_live/llc_sim_run_local_v017.json",
            "status": s17["status"],
            "window_classification": s17["window_classification"],
            "requested_window": "explicit SolverOpts.TimeSpan=0.0002 s, OutputTimes 1001 pts 0.0..0.0002 s",
            "timespan_field_sent": "TimeSpan" in so17,
            "solver_opts_timespan_s": so17.get("TimeSpan"),
            "solver_timeout_s": so17["Timeout"],
            "simulate_elapsed_s": c17["elapsed_s"],
            "load_elapsed_s": next(c for c in v17["execution"]["rpc_calls"] if c["method"] == "plecs.load")["elapsed_s"],
            "close_elapsed_s": next(c for c in v17["execution"]["rpc_calls"] if c["method"] == "plecs.close")["elapsed_s"],
            "wall_elapsed_s": v17["execution"].get("wall_elapsed_s"),
            "fault_code": c17["fault_code"],
            "waveforms_received": bool(c17.get("result_received")),
            "output_points": s17["output"]["output_points"],
            "signal_count": s17["output"]["signal_count"],
            "time_first_s": s17["output"]["time_first_s"],
            "time_last_s": s17["output"]["time_last_s"],
            "time_step_min_s": s17["output"]["time_step_min_s"],
            "time_step_max_s": s17["output"]["time_step_max_s"],
            "validation_flags": s17["validation_flags"],
            "partial_window": s17["partial_window"],
            "physical_verification": s17["physical_verification"],
            "hardware_release": s17["hardware_release"],
        },
    ]


def build_signal_observations(summary: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    per = summary["statistics"]["per_signal"]
    constant = [s for s in per if s["min"] == s["max"]]
    zero_const = [s["signal"] for s in constant if s["start"] == 0.0]
    nonzero_const = [{"signal": s["signal"], "value": s["start"]} for s in constant if s["start"] != 0.0]
    stepped = []
    for s in per:
        if s["min"] != s["max"]:
            stepped.append(
                {
                    "signal": s["signal"],
                    "start": s["start"],
                    "end": s["end"],
                    "min": s["min"],
                    "max": s["max"],
                    "peak_index": s["peak_index"],
                    "peak_time_s": s["peak_time_s"],
                    "tail_rms_10pct": s["tail_rms_10pct"],
                }
            )
    tp = source["timing_parameters"]
    cs = source["cscript"]
    return {
        "signals_total": summary["output"]["signal_count"],
        "samples": summary["output"]["sample_count"],
        "time_window_s": [summary["output"]["time_first_s"], summary["output"]["time_last_s"]],
        "time_step_min_s": summary["output"]["time_step_min_s"],
        "time_step_max_s": summary["output"]["time_step_max_s"],
        "time_monotonic_non_decreasing": summary["output"]["time_monotonic_non_decreasing"],
        "time_finite_count": summary["output"]["time_finite_count"],
        "named_signals": False,
        "label_scheme": "positional signal_1..signal_N (Plain payload carries no signal names)",
        "constant_zero_count": len(zero_const),
        "constant_zero_signals": zero_const,
        "constant_nonzero": nonzero_const,
        "stepped_signals_count": len(stepped),
        "stepped_signals": stepped,
        "periodic_switching_ripple_observed": False,
        "startup_transient_complete": summary["startup_transient"]["startup_transient_complete"],
        "mapping_status": "UNVERIFIED",
        "unconfirmed_mapping_leads": [
            "Structure arithmetic: 12 Measurement probes + 34-wide Startup_SR output vector + 7 ThermalInputs probes = 53, equal to the returned signal count; this is a hypothesis only because PLECS terminal ordering could not be confirmed from static JSON.",
            "Value coincidence: signal_19 end value 12.109182537414966 equals resolved V_set exactly; signal_17 start 1.55 equals f_max/1e5 (155000/1e5); 999.0 matches StartFcn sentinels S(73)=S(77)=S(82)=999 and P(17) I_cut=999. These are leads for model-author confirmation, NOT a signal mapping and NOT to be used as physical quantities.",
            "F/1e5 after first UpdateFcn can exceed f_max because the C code clamps to P(87)=BMhi=350000 in the Ctl=0 branch; 2.0736386837142513*1e5 = 207,363.87 Hz is plausible as F/1e5 (I) but unconfirmed.",
        ],
        "gate_context": {
            "drive_disabled_before_Pdel_s": tp["Pdel_s"],
            "earliest_possible_drive_s": round(tp["earliest_drive_bound_s"], 9),
            "bus_ramp_starts_s": tp["Bus_Td_s"],
            "bus_ramp_full_s": round(tp["bus_ramp_end_s"], 9),
            "cscript_start_state_sentinels": "StartFcn sets S(73)=S(77)=999, S(82)=999, F=FMX, REF=STARTV (C_v_init=0)",
        },
    }


def _experiment_command(exp: dict[str, Any]) -> str:
    parts = [
        "python scripts/run_plecs_llc_sim.py",
        "--allow-rpc --execute",
        f"--time-span {exp['window_s']:g}",
        f"--output-samples {exp['output_samples']}",
        f"--plecs-timeout {exp['plecs_timeout_s']:g}",
        f"--sim-rpc-timeout {exp['sim_rpc_timeout_s']:g}",
    ]
    if exp["extended_timeout_flag_required"]:
        parts.append("--allow-extended-sim-timeout")
    parts += [
        f"--output {exp['planned_outputs']['run_json']}",
        f"--long-summary-output {exp['planned_outputs']['summary_json']}",
        f"--long-waveform-output {exp['planned_outputs']['waveform_csv']}",
        "--long-waveform-max-bytes 150000 --quiet",
    ]
    return " ".join(parts)


def _make_experiment(
    *,
    exp_id: str,
    strategy: str,
    window_s: float,
    variant: dict[str, Any] | None,
    purpose: str,
    plecs_timeout_s: float,
    sim_rpc_timeout_s: float,
    wrapper_wall_cap_s: float,
    predicted_range: list[float],
    cost_model: dict[str, Any],
    output_samples: int = 1001,
    tier: str,
    optional: bool = False,
    admission_rule: str,
    stop_rules: Sequence[str],
    command_template: str | None = None,
) -> dict[str, Any]:
    extended = sim_rpc_timeout_s > SCRIPT_DEFAULT_RPC_CAP_S
    wall_range = [round(x + cost_model["non_simulate_wall_overhead_s"], 4) for x in predicted_range]
    slug = exp_id.split("_", 1)[1].lower()
    exp: dict[str, Any] = {
        "id": exp_id,
        "strategy": strategy,
        "tier": tier,
        "optional": optional,
        "status": "PLANNED_NOT_EXECUTED",
        "kind": "live_rpc_bounded",
        "requires_user_approval": True,
        "window_s": window_s,
        "output_samples": output_samples,
        "output_dt_s": window_s / (output_samples - 1),
        "sends_timespan_field": True,
        "predicted_simulate_s_range": predicted_range,
        "predicted_wall_s_range": wall_range,
        "plecs_timeout_s": plecs_timeout_s,
        "sim_rpc_timeout_s": sim_rpc_timeout_s,
        "extended_timeout_flag_required": extended,
        "wrapper_wall_cap_s": wrapper_wall_cap_s,
        "timeout_margin_vs_worst_predicted": round(plecs_timeout_s / max(predicted_range), 3),
        "socket_minus_plecs_s": round(sim_rpc_timeout_s - plecs_timeout_s, 3),
        "max_rpc_calls": 3,
        "max_retries": 0,
        "max_simulate_calls": 1,
        "source_model_sha256": SOURCE_MODEL_SHA256,
        "temp_root": TEMP_ROOT_ALLOWED,
        "temp_copy_policy": "existing script creates unique <MODEL>_PMDOS_<run_id> temp copy, verifies SHA-256, deletes temp dir and records cleanup manifest",
        "expected_status_on_success": "UNVERIFIED_LIVE_PARTIAL_WAVEFORM",
        "expected_window_classification": "PARTIAL_WINDOW_SIMULATION_UNVERIFIED",
        "hardware_release": "NOT_RELEASED",
        "purpose": purpose,
        "admission_rule": admission_rule,
        "stop_rules": list(stop_rules),
        "planned_outputs": {
            "run_json": f"artifacts/plecs_live/llc_sim_run_partial_v018_{slug}.json",
            "summary_json": f"artifacts/plecs_live/llc_sim_summary_partial_v018_{slug}.json",
            "waveform_csv": f"artifacts/plecs_live/llc16k_waveforms_v018_{slug}.csv",
        },
        "variant": variant,
        "research_only_label": "EXPLORATORY_ONLY_NOT_MODEL_VALIDATION" if strategy == "S2_ABLATION_TEMP_COPY" else None,
    }
    if command_template is not None:
        exp["command_template"] = command_template.replace("{id}", exp_id)
    else:
        exp["command_template"] = None
    return exp


def build_experiments(cost_model: dict[str, Any]) -> list[dict[str, Any]]:
    common_stop = [
        "Any XML-RPC fault/timeout (-34000 etc.) -> record real fault/elapsed, stop the series, do not add timeout or retry without new approval.",
        "Missing SolverOpts.TimeSpan in recorded params_summary, or returned time axis last value != requested window (tolerance 1e-9 s), or non-monotone/non-finite time -> record negative result and stop.",
        "Source model SHA-256 before/after must remain 8b416f4b...e78b7; temp copy hash and cleanup manifest must be recorded; otherwise stop and report.",
        "Returned waveform is labelled UNVERIFIED_LIVE_PARTIAL_WAVEFORM / PARTIAL_WINDOW_SIMULATION_UNVERIFIED; no steady-state/convergence/loss/thermal claim.",
        "Budget cap reached or user withdraws approval -> stop; cleanup temp dir; no background or unattended runs.",
    ]
    exps: list[dict[str, Any]] = []

    # S1 (task item a): bounded TimeSpan windows 0.1 / 0.5 / 1 / 2 ms.
    s1_specs = [
        ("E1_span_0p1ms", 0.0001, 45.0, 70.0, 120.0, "A", False,
         "Cheapest second window: together with observed 0.2 ms solves F_hat = 2*t(0.1ms)-15.895 and marginal slope; tests whether wall time scales linearly in the pre-drive regime.",
         "First live run to approve after v017. Required before E2/E3/E4."),
        ("E2_span_0p5ms", 0.0005, 75.0, 100.0, 150.0, "A", False,
         "Linearity check at 2.5x observed window; measures whether t(0.5ms) matches F_hat + slope_hat*0.5ms within the predeclared 20% heuristic residual.",
         "Requires E1 returned without fault and residual <= 20%; otherwise stop and diagnose."),
        ("E3_span_1ms", 0.001, 120.0, 150.0, 210.0, "B", False,
         "Linearity check at 5x; first tier requiring --allow-extended-sim-timeout (socket 150 s > 120 s). Still pre-drive (t < Pdel=3.222857 ms).",
         "Requires E1 and E2 returned; E2 linearity residual <= 20%; separate user approval for extended flag."),
        ("E4_span_2ms", 0.002, 240.0, 270.0, 360.0, "B", True,
         "Optional 10x linearity check; adds no new physical regime (still t < Pdel) and can cost up to ~160 s simulate; only useful if earlier slope indicates a cheap full-window path or user wants the longest pre-drive point.",
         "Requires E1/E2/E3 returned with linear scaling; separate approval; skip by default unless budget is explicitly granted."),
    ]
    for eid, T, plecs, sock, wrap, tier, optional, purpose, admission in s1_specs:
        predicted = _sim_time_range_s(T, cost_model)
        exp = _make_experiment(
            exp_id=eid, strategy="S1_BOUNDED_TIMESPAN", window_s=T, variant=None, purpose=purpose,
            plecs_timeout_s=plecs, sim_rpc_timeout_s=sock, wrapper_wall_cap_s=wrap,
            predicted_range=predicted, cost_model=cost_model, tier=tier, optional=optional,
            admission_rule=admission, stop_rules=common_stop,
        )
        exp["command_template"] = _experiment_command(exp)
        exps.append(exp)

    # S2 (task item b): single-variable temp-copy ablations at fixed 0.2 ms window.
    ablation_stop = common_stop + [
        "Variant must carry source SHA-256, variant SHA-256, line-numbered unified diff and semantic-change statement before execution; otherwise do not run.",
        "All ablation outputs are EXPLORATORY_ONLY_NOT_MODEL_VALIDATION; they cannot be cited as LLC16K model behaviour, convergence, accuracy or hardware evidence.",
    ]
    ablation_specs = [
        ("A0_repeat_baseline", "A0", None, [15.895, 15.895], 45.0, 70.0, 120.0, False, False,
         "Repeat the semantic-identical 0.2 ms copy (unique Name only) to measure run-to-run timing variance before interpreting any ablation.",
         "First ablation run if S2 is approved; provides repeatability reference (G6 partial)."),
        ("A1_stub_cbody", "A1", {"mutation": "replace Startup_SR UpdateFcn/OutputFcn with minimal constant-output stubs; keep Ts=5e-9, NumDiscStates=125, port widths and all other bytes unchanged"}, [0.159, 15.895], 45.0, 70.0, 120.0, False, False,
         "Bound the share of C-body computation: if runtime drops to <50% of A0, per-tick C code is a major cost; if >=80%, it is not.",
         "Requires A0 returned; same window/SolverOpts as v017."),
        ("A2a_tick_50ns", "A2a", {"mutation": "only T_tick 5e-9 -> 5e-8 in InitializationCommands (10x coarser discrete tick); all other bytes unchanged"}, [1.5895, 15.895], 30.0, 50.0, 90.0, False, False,
         "Test tick-count sensitivity: tick-bound prediction 1.59-15.09 s; if >=80% of A0, tick count is not the binding cost. Semantic break: SR_off=35 ns < 50 ns tick.",
         "Requires A0 and A1 reviewed; research-only."),
        ("A2b_tick_500ns", "A2b", {"mutation": "only T_tick 5e-9 -> 5e-7 (100x coarser discrete tick)"}, [0.15895, 15.895], 30.0, 50.0, 90.0, False, True,
         "Optional 100x tick scaling; only useful if A2a reduced runtime materially (confirms tick-proportional trend). Severely breaks all sub-us timing semantics.",
         "Only if A2a time <= 0.35*A0 or user explicitly requests; separate approval."),
        ("A3a_maxstep_2us", "A3a", {"mutation": "only header MaxStep 2.0e-7 -> 2.0e-6 (10x larger cap); T_tick stays 5e-9"}, [1.5895, 15.895], 45.0, 70.0, 120.0, False, False,
         "Test MaxStep/step-count sensitivity: step-bound prediction 1.59-15.09 s; if >=80% of A0, the MaxStep cap is not binding (discrete sync/other overhead dominates).",
         "Requires A0 and A1 reviewed; research-only."),
        ("A3b_maxstep_20us", "A3b", {"mutation": "only header MaxStep 2.0e-7 -> 2.0e-5 (100x larger cap; exceeds nominal switching period)"}, [0.15895, 15.895], 45.0, 70.0, 120.0, False, True,
         "Optional 100x MaxStep relaxation; only useful if A3a reduced runtime materially. Still pre-drive window; cost calibration only.",
         "Only if A3a time <= 0.35*A0 or user explicitly requests; separate approval."),
        ("A3c_reltol_1e4", "A3c", {"mutation": "only header RelTol 1e-6 -> 1e-4 (100x looser); MaxStep unchanged"}, [0.5, 15.895], 45.0, 70.0, 120.0, False, True,
         "Optional check whether local error control (rather than MaxStep cap) limits step size. Effect unknown a priori; looser RelTol changes accuracy.",
         "Only if A3a indicates step-bound behaviour or user explicitly requests; separate approval."),
    ]
    for eid, code, variant_info, pred, plecs, sock, wrap, _unused, optional, purpose, admission in ablation_specs:
        if variant_info is None:
            variant = {
                "code": code,
                "mutation": "semantic-identical repeat: only the unique Name header/file name rename done by the existing script; no model equation/parameter change",
                "source_model_sha256": SOURCE_MODEL_SHA256,
                "variant_sha256": None,
                "unified_diff": None,
                "semantic_change_statement": "none (identical model semantics; repeatability baseline)",
                "research_only": True,
                "label": "EXPLORATORY_ONLY_NOT_MODEL_VALIDATION",
                "note": "A0 needs no mutation diff; the unique-Name temp copy SHA-256 is recorded by the existing script at run time.",
            }
        else:
            variant = {
                "code": code,
                "mutation": variant_info["mutation"],
                "source_model_sha256": SOURCE_MODEL_SHA256,
                "variant_sha256": None,
                "unified_diff": None,
                "semantic_change_statement": None,
                "research_only": True,
                "label": "EXPLORATORY_ONLY_NOT_MODEL_VALIDATION",
                "note": "variant_sha256 / unified_diff / semantic_change_statement are intentionally null in this plan; they MUST be filled from the actual temp-copy diff before any run (validator rejects null).",
            }
        exp = _make_experiment(
            exp_id=eid, strategy="S2_ABLATION_TEMP_COPY", window_s=0.0002, variant=variant, purpose=purpose,
            plecs_timeout_s=plecs, sim_rpc_timeout_s=sock, wrapper_wall_cap_s=wrap,
            predicted_range=pred, cost_model=cost_model, tier="S2_core" if code in ("A0", "A1", "A2a", "A3a") else "S2_optional",
            optional=optional, admission_rule=admission, stop_rules=ablation_stop,
        )
        if variant is not None:
            variant["mutation_short"] = f"{code} temp-copy single-variable mutation (see mutation field)"
        exps.append(exp)
    return exps


def build_dummy_preflight(experiments: Sequence[dict[str, Any]]) -> dict[str, Any]:
    dummy_records: list[dict[str, Any]] = []
    for exp in experiments:
        ok, violations = validate_run_plan(exp)
        opt_preview: dict[str, Any] = {
            "OutputFormat": "Plain",
            "SolverOpts": {
                "Timeout": exp["plecs_timeout_s"],
                "TimeSpan": exp["window_s"],
                "OutputTimes": f"<{exp['output_samples']} linspace points 0.0..{exp['window_s']:g} s>",
                "OutputTimesOption": "specified",
            },
        }
        dummy_records.append(
            {
                "experiment_id": exp["id"],
                "strategy": exp["strategy"],
                "dummy_status": "DUMMY_OFFLINE_NOT_EXECUTED",
                "rpc_attempted": False,
                "simulate_called": False,
                "live_simulation_executed": False,
                "solver_opts_preview": opt_preview,
                "validator_ok_for_post_approval_execution": ok,
                "validator_violations": violations,
                "note": "Placeholder record built without any socket/RPC/PLECS call; it validates budget/audit rules only and is NOT a simulation result.",
            }
        )
    return {
        "description": "Offline dummy preflight: validates planned SolverOpts shapes, timeout margins, flag gates and ablation provenance requirements without any socket, RPC, PLECS or model access.",
        "rpc_called": False,
        "plecs_interacted": False,
        "records": dummy_records,
        "planned_count": len(dummy_records),
        "planned_passed_validation": sum(1 for r in dummy_records if r["validator_ok_for_post_approval_execution"]),
        "planned_failed_validation": sum(1 for r in dummy_records if not r["validator_ok_for_post_approval_execution"]),
        "note": "S1 plans and the A0 repeat baseline are expected to pass offline policy validation; each mutation ablation (A1, A2a/A2b, A3a/A3b/A3c) is expected to FAIL until real variant_sha256, unified_diff and semantic_change_statement are filled from an actual temp-copy diff (intentional fail-closed provenance gate).",
    }


def _is_hex64(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(ch in "0123456789abcdef" for ch in value.lower())


def validate_run_plan(plan: dict[str, Any]) -> tuple[bool, list[str]]:
    """Fail-closed offline validator for a single live-RPC run plan.

    No network, no side effects.  Returns (ok, violation_codes).  It encodes the
    V0.1.8 planning policy only; passing it never authorises execution by itself.
    """
    violations: list[str] = []

    def bad(code: str) -> None:
        if code not in violations:
            violations.append(code)

    if plan.get("kind") != "live_rpc_bounded":
        bad("REJECTED_NOT_LIVE_RPC_PLAN")
        return False, violations
    if plan.get("strategy") not in ("S1_BOUNDED_TIMESPAN", "S2_ABLATION_TEMP_COPY"):
        bad("REJECTED_UNKNOWN_STRATEGY")
    if plan.get("requires_user_approval") is not True:
        bad("REJECTED_MISSING_USER_APPROVAL_FLAG")
    if plan.get("source_model_sha256") != SOURCE_MODEL_SHA256:
        bad("REJECTED_SOURCE_SHA_MISMATCH")
    temp_root = str(plan.get("temp_root") or "")
    if not temp_root.replace("\\", "/").startswith(TEMP_ROOT_ALLOWED):
        bad("REJECTED_TEMP_ROOT_OUTSIDE_APPROVED_LOCATION")
    if plan.get("max_retries") != 0 or plan.get("max_simulate_calls") != 1:
        bad("REJECTED_RETRY_OR_MULTI_SIMULATE_NOT_ALLOWED")
    if int(plan.get("max_rpc_calls", 0)) > 3:
        bad("REJECTED_TOO_MANY_RPC_CALLS")
    window_s = plan.get("window_s")
    full_window = 0.475
    if not isinstance(window_s, (int, float)) or not math.isfinite(window_s) or window_s <= 0:
        bad("REJECTED_INVALID_WINDOW")
        return False, violations
    if window_s >= full_window - 1e-12:
        bad("REJECTED_FULL_WINDOW_NOT_AUTHORIZED_V018")
    samples = plan.get("output_samples")
    if not isinstance(samples, int) or not (SCRIPT_OUTPUT_SAMPLES_MIN <= samples <= SCRIPT_OUTPUT_SAMPLES_MAX):
        bad("REJECTED_OUTPUT_SAMPLES_OUT_OF_RANGE")
    if plan.get("sends_timespan_field") is not True:
        bad("REJECTED_MISSING_TIMESPAN_FIELD")
    pred = plan.get("predicted_simulate_s_range") or []
    if len(pred) != 2 or not all(isinstance(x, (int, float)) and math.isfinite(x) and x >= 0 for x in pred) or pred[0] > pred[1]:
        bad("REJECTED_INVALID_PREDICTED_RANGE")
        worst = float("inf")
    else:
        worst = float(pred[1])
    plecs = plan.get("plecs_timeout_s")
    sock = plan.get("sim_rpc_timeout_s")
    wrap = plan.get("wrapper_wall_cap_s")
    if not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in (plecs, sock, wrap)):
        bad("REJECTED_INVALID_TIMEOUTS")
        return False, violations
    if plecs < TIMEOUT_MARGIN_FACTOR * worst:
        bad("REJECTED_INSUFFICIENT_PLECS_TIMEOUT_MARGIN")
    if sock < plecs + 15.0:
        bad("REJECTED_SOCKET_MARGIN_TOO_SMALL")
    extended = bool(plan.get("extended_timeout_flag_required"))
    if sock > SCRIPT_DEFAULT_RPC_CAP_S and not extended:
        bad("REJECTED_EXTENDED_FLAG_REQUIRED")
    if extended and sock > SCRIPT_EXTENDED_RPC_CAP_S:
        bad("REJECTED_EXCEEDS_EXTENDED_RPC_CAP")
    if wrap < sock + 15.0:
        bad("REJECTED_WRAPPER_CAP_TOO_SMALL")
    if plan.get("expected_status_on_success") != "UNVERIFIED_LIVE_PARTIAL_WAVEFORM":
        bad("REJECTED_WRONG_EXPECTED_STATUS")
    if plan.get("hardware_release") != "NOT_RELEASED":
        bad("REJECTED_WRONG_HARDWARE_RELEASE")
    if plan.get("strategy") == "S2_ABLATION_TEMP_COPY":
        if abs(float(window_s) - 0.0002) > 1e-12:
            bad("REJECTED_ABLATION_WINDOW_MUST_BE_0P2MS")
        if plan.get("research_only_label") != "EXPLORATORY_ONLY_NOT_MODEL_VALIDATION":
            bad("REJECTED_MISSING_RESEARCH_ONLY_LABEL")
        variant = plan.get("variant")
        if not isinstance(variant, dict):
            bad("REJECTED_MISSING_VARIANT_PROVENANCE")
        else:
            exp_code = str(variant.get("code") or "")
            if exp_code == "A0":
                pass  # identical-semantics repeat: no diff/hash required beyond source hash
            else:
                if variant.get("source_model_sha256") != SOURCE_MODEL_SHA256:
                    bad("REJECTED_VARIANT_SOURCE_SHA_MISMATCH")
                if not _is_hex64(variant.get("variant_sha256")):
                    bad("REJECTED_MISSING_VARIANT_SHA256")
                diff = variant.get("unified_diff")
                if not isinstance(diff, str) or len(diff.strip()) < 20:
                    bad("REJECTED_MISSING_UNIFIED_DIFF")
                stmt = variant.get("semantic_change_statement")
                if not isinstance(stmt, str) or len(stmt.strip()) < 10:
                    bad("REJECTED_MISSING_SEMANTIC_CHANGE_STATEMENT")
                if variant.get("label") != "EXPLORATORY_ONLY_NOT_MODEL_VALIDATION":
                    bad("REJECTED_MISSING_VARIANT_LABEL")
    return (len(violations) == 0), violations


def build_strategies(experiments: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {e["id"]: e for e in experiments}

    def ids(strategy: str, tier: str | None = None) -> list[str]:
        return [e["id"] for e in experiments if e["strategy"] == strategy and (tier is None or e["tier"] == tier)]

    return [
        {
            "id": "S1_BOUNDED_TIMESPAN",
            "maps_to_task_item": "a",
            "priority": 1,
            "mode": "LIVE_RPC_AFTER_EXPLICIT_APPROVAL",
            "title": "Truly bounded SolverOpts.TimeSpan scaling series (0.1 / 0.5 / 1 / 2 ms) with unchanged source model",
            "status_at_v018": "PLANNED_NOT_EXECUTED",
            "requires_user_approval": True,
            "experiments": ids("S1_BOUNDED_TIMESPAN"),
            "why_first": "Only one live window (0.2 ms, 15.895 s) exists; fixed per-call overhead F and marginal slope are confounded. The 0.1 ms window is the cheapest second point that separates them (F_hat = 2*t0.1 - 15.895). 0.5 ms then checks linearity at 2.5x; 1 ms and 2 ms are conditional tier B.",
            "purpose": "Measure empirical wall-time vs truly bounded TimeSpan in the pre-drive regime; validate TimeSpan field is honored for each window; characterize startup numerical health and fixed overhead.",
            "preconditions": ["G0 per-run approval + source SHA-256 unchanged", "127.0.0.1:1080 already listening (checked by script; never started by agent)", "Existing scripts/run_plecs_llc_sim.py unchanged (SHA ddd25b39...)", "SolverOpts.TimeSpan explicitly set and recorded for each partial window"],
            "stop_rules": [
                "Any timeout/fault -> stop the series; record fault and elapsed; no timeout escalation or retry without new approval.",
                "Timespan missing from recorded SolverOpts or returned time last != requested -> stop; record negative result.",
                "E2 residual vs F_hat/slope_hat prediction > 20% (planning heuristic) -> stop and reassess linearity before E3/E4.",
                "Tier B (E3/E4) only after separate approval; E4 skipped by default.",
            ],
            "can_prove": [
                "PLECS 4.7.5 honors SolverOpts.TimeSpan for each tested window and returns a bounded Time axis 0..T.",
                "Empirical t_sim(T) points in 0..2 ms (pre-drive) and, with E1+E2, a measured F_hat/slope_hat for that regime.",
                "Whether the 0.475 s linear extrapolation remains hours-scale (budget planning) - conditional on constant per-tick/step cost.",
            ],
            "cannot_prove": [
                "Any behaviour after t = Pdel = 3.222857 ms (gate drive, switching, SR timing), bus ramp (>= 8.522857 ms), soft-start, steady state (Watch 0.471/0.474 s), convergence, accuracy, energy balance, losses, thermal or hardware readiness.",
                "Signal identity of the 53 returned columns (mapping UNVERIFIED).",
                "That the switching regime has the same cost per tick/step as the pre-drive regime.",
            ],
            "audit_requirements": [
                "Record planned vs sent SolverOpts (TimeSpan present), full time vector stats, RPC elapsed/wall, source/temp SHA-256, temp cleanup manifest (relative path, bytes, SHA-256), status labels.",
                "No modification of source LLC16K.plecs, no registry/preferences/process operations, no repository commit/push.",
            ],
            "budget_summary": {
                "tier_A": {"experiments": ids("S1_BOUNDED_TIMESPAN", "A"), "expected_simulate_s_range": [round(sum(min(by_id[i]["predicted_simulate_s_range"]) for i in ids("S1_BOUNDED_TIMESPAN", "A")), 3), round(sum(max(by_id[i]["predicted_simulate_s_range"]) for i in ids("S1_BOUNDED_TIMESPAN", "A")), 3)], "plecs_timeout_cap_sum_s": sum(by_id[i]["plecs_timeout_s"] for i in ids("S1_BOUNDED_TIMESPAN", "A")), "wrapper_wall_cap_sum_s": sum(by_id[i]["wrapper_wall_cap_s"] for i in ids("S1_BOUNDED_TIMESPAN", "A")), "max_rpc_calls": 6},
                "tier_B": {"experiments": ids("S1_BOUNDED_TIMESPAN", "B"), "optional": True, "plecs_timeout_cap_sum_s": sum(by_id[i]["plecs_timeout_s"] for i in ids("S1_BOUNDED_TIMESPAN", "B")), "wrapper_wall_cap_sum_s": sum(by_id[i]["wrapper_wall_cap_s"] for i in ids("S1_BOUNDED_TIMESPAN", "B")), "max_rpc_calls": 6},
            },
        },
        {
            "id": "S4_GUI_MANUAL_TIMING",
            "maps_to_task_item": "d",
            "priority": 2,
            "mode": "GUI_MANUAL_ZERO_RPC_ZERO_AGENT_CONTROL",
            "title": "User-run PLECS GUI timing/progress observation on a manual temp copy (zero RPC, zero agent process control)",
            "status_at_v018": "PLANNED_NOT_EXECUTED",
            "requires_user_approval": True,
            "why_here": "Zero RPC and low setup cost; can run in parallel with approving S1 or as fallback if RPC is unavailable. Gives an independent t_sim vs wall-time slope and visible solver warnings for the original model settings.",
            "user_procedure": [
                "User manually copies the source model into a fresh temp folder under D:/Temp/19863/opencode/ (e.g. plecs_gui_v018_<tag>/) and records source + copy SHA-256; never open/save the source path.",
                "User opens the COPY in PLECS 4.7.5 GUI, leaves solver settings unchanged (TimeSpan 0.475, radau, MaxStep 2e-7, CScript Ts=5e-9), does not enable RPC for this run.",
                "User starts simulation manually and records at wall nodes 0/15/30/60/90/120 s: visible simulation time, progress %, step/event counters if shown, CPU/memory, warnings; writes 'not visible' honestly if absent.",
                "User stops manually at <=120 s or earlier on any abnormal warning/memory growth. Agent never operates GUI, starts/stops/kills PLECS or any process.",
            ],
            "optional_second_run": {
                "description": "If S1 E2 (0.5 ms RPC) is not approved or a cross-check is wanted: user makes a second temp copy whose header TimeSpan 0.475 -> 0.0005 is the ONLY change (record unified diff + variant SHA-256), runs it manually in GUI, records wall time to completion.",
                "label": "GUI_OBSERVATION_NOT_RPC_NOT_SOLVER_VALIDATION",
            },
            "budget": {"max_user_gui_wall_s_per_run": 120, "max_runs": 2, "max_user_time_min": 10, "rpc_calls": 0, "agent_gui_or_process_actions": 0},
            "can_prove": ["Visible GUI progress slope, approximate completion time for a GUI run, presence/absence of visible warnings (e.g. step-size/zero-crossing messages).", "Independent qualitative comparison against v017 RPC throughput."],
            "cannot_prove": ["Solver convergence, steady state, energy balance, signal mapping, physical validity or hardware readiness; GUI timing includes plotting overhead and differs from RPC timing.", "Screenshots/notes are diagnostic observations, not verification waveforms."],
            "safety_constraints": [
                "Manual user action only; no RPC; no registry/preferences edits; no PLECS process start/kill by agent; no source model save.",
                "No unattended or full-window run > 120 s; stop manually on warnings; temp copy cleanup with path/size/SHA-256 manifest or kept only under temp root with manifest.",
            ],
        },
        {
            "id": "S2_ABLATION_TEMP_COPY",
            "maps_to_task_item": "b",
            "priority": 3,
            "mode": "LIVE_RPC_ON_TEMP_COPIES_AFTER_SEPARATE_APPROVAL",
            "title": "Single-variable temp-copy ablations at fixed 0.2 ms window (research-only cost attribution)",
            "status_at_v018": "PLANNED_NOT_EXECUTED",
            "requires_user_approval": True,
            "experiments": ids("S2_ABLATION_TEMP_COPY"),
            "why_here": "Only needed if S1 scaling leaves the bottleneck ambiguous or a cheap runtime path is required. Every variant changes model semantics; none may be cited as LLC16K model validation.",
            "purpose": "Attribute the 0.2 ms runtime among CScript C-body work (A1), discrete tick count (A2a/A2b), MaxStep/step count (A3a/A3b), error control (A3c), after measuring run-to-run variance (A0).",
            "single_variable_rules": [
                "Each variant starts from a fresh temp copy under D:/Temp/19863/opencode/; source LLC16K.plecs is never modified.",
                "One variable per variant; record source SHA-256, variant SHA-256, line-numbered unified diff, purpose and semantic-change statement BEFORE running.",
                "Fixed window 0.2 ms (SolverOpts.TimeSpan=0.0002, 1001 OutputTimes), fixed budget per table; any fault stops the variant.",
                "All results labelled EXPLORATORY_ONLY_NOT_MODEL_VALIDATION; no convergence, loss, thermal or hardware claim.",
            ],
            "decision_heuristics": {
                "normalization": "r = t_sim(variant) / t_sim(A0 repeat baseline)",
                "A0_note": "timing variance is unknown until A0 is measured; if |t(A0)-15.895|/15.895 is large, widen heuristic bands before interpreting.",
                "A1_stub": f"r < {STUB_MAJOR_SHARE_HEURISTIC} => C-body work major; r >= {ABLATION_NO_EFFECT_HEURISTIC} => not C-body dominated; in between => partial share.",
                "A2a_tick_10x": f"r <= {ABLATION_REDUCTION_HEURISTIC} => tick-count-driven; r >= {ABLATION_NO_EFFECT_HEURISTIC} => not tick-count-driven.",
                "A3a_maxstep_10x": f"r <= {ABLATION_REDUCTION_HEURISTIC} => MaxStep/step-count-driven; r >= {ABLATION_NO_EFFECT_HEURISTIC} => not MaxStep-driven.",
                "thresholds_are_planning_heuristics_not_tests": True,
            },
            "deferred_variants": [
                {"id": "A4_ZCSTEP_1E8", "mutation": "ZCStepSize 1e-10 -> 1e-8", "status": "DEFERRED", "reason": "0.2 ms pre-drive window shows no switching ripple; zero-crossing activity expected low; defer until a switching-active window or solver event counters exist."},
                {"id": "A5_SNUBBER_SCALE_OR_REMOVE", "mutation": "scale/remove Rsn1/Csn1/Rsn2/Csn2 branches", "status": "DEFERRED", "reason": "changes circuit physics; snubbers are likely unexcited in the pre-drive window; needs switching-active window (>3.222857 ms) or offline eigenvalue analysis and model-author approval."},
                {"id": "A6_LABHOT_PREDEFINED_IC", "mutation": "explore labHot=1 predefined steady-state initial conditions (source comment line 140)", "status": "DEFERRED_REQUIRES_MODEL_AUTHOR", "reason": "changes initial conditions and bypasses cold-start interlocks; not a substitute for cold-start full-window validation; validity of predefined ICs must be defined by the model author before any budget is considered."},
            ],
            "can_prove": ["Empirical sensitivity of wall time to C-body, tick count, MaxStep cap or RelTol in the 0.2 ms pre-drive window (cost attribution only).", "Whether the cost bottleneck is tick/sync-related or continuous-step-related."],
            "cannot_prove": ["Any ablated variant is LLC16K; any physical accuracy, convergence, steady-state, losses or hardware conclusion.", "Cost behaviour in switching-active windows (A4/A5 deferred)."],
            "budget_summary": {
                "core": {"experiments": ids("S2_ABLATION_TEMP_COPY", "S2_core"), "plecs_timeout_cap_sum_s": sum(by_id[i]["plecs_timeout_s"] for i in ids("S2_ABLATION_TEMP_COPY", "S2_core")), "wrapper_wall_cap_sum_s": sum(by_id[i]["wrapper_wall_cap_s"] for i in ids("S2_ABLATION_TEMP_COPY", "S2_core")), "max_rpc_calls": 3 * len(ids("S2_ABLATION_TEMP_COPY", "S2_core"))},
                "optional": {"experiments": ids("S2_ABLATION_TEMP_COPY", "S2_optional"), "optional": True, "plecs_timeout_cap_sum_s": sum(by_id[i]["plecs_timeout_s"] for i in ids("S2_ABLATION_TEMP_COPY", "S2_optional")), "wrapper_wall_cap_sum_s": sum(by_id[i]["wrapper_wall_cap_s"] for i in ids("S2_ABLATION_TEMP_COPY", "S2_optional"))},
            },
        },
        {
            "id": "S3_REDUCED_ORDER_BLOCK",
            "maps_to_task_item": "c",
            "priority": 4,
            "mode": "OFFLINE_OR_NEW_FILES_MODEL_AUTHOR_REQUIRED_NO_SOURCE_MODEL_EDIT",
            "title": "Reduced-order / averaged models, controller C harness and block-wise verification (separate labelled deliverables)",
            "status_at_v018": "PROPOSED_NOT_STARTED",
            "requires_user_approval": True,
            "why_here": "Provides engineering insight that does not depend on making the full 0.475 s PLECS run tractable; runs offline/in parallel but requires new files, external inputs and model-author review. Never merged with LLC16K PLECS results.",
            "work_packages": [
                {
                    "id": "B1_CONTROLLER_C_HARNESS",
                    "title": "Standalone C test harness for Startup_SR logic (offline software-logic test only)",
                    "inputs_available": ["Declarations/StartFcn/OutputFcn/UpdateFcn hashes and char counts in structure JSON", "130-parameter list order", "source C text lines 1046-1317 (read-only)"],
                    "external_inputs_required": ["C compiler toolchain available on the workstation (not assumed installed)", "model-author-confirmed mapping of the 8 CScript inputs (Declarations comment: Ir, Vo, Ia, Ib, VdsA, VdsB, Iload, Istep) and 130-parameter values/initial conditions", "expected latch/trip/gate/SR timing vectors for synthetic tests"],
                    "checks": ["125 discrete states/StartFcn reset behaviour", "Pdel=3.222857 ms phase freeze, t_dead=150 ns, SR_on=170 ns, SR_off=35 ns, SR_blank=650 ns, SR_min=475 ns, t_trip=50 ns, t_cut=45 ns, OC_delay=120 ns", "OutputFcn 48-scalar output packing", "tick-quantization behaviour at Ts=5 ns"],
                    "label": "SOFTWARE_LOGIC_TEST_NOT_PLECS_NOT_HARDWARE",
                    "budget": "Offline; no PLECS time; author effort outside v018 live budget.",
                    "can_prove": "C logic consistency under synthetic inputs and 5 ns tick semantics; cannot prove PLECS codegen/execution, circuit interaction, accuracy or hardware behaviour.",
                },
                {
                    "id": "B2_OFFLINE_STIFFNESS_EIGEN",
                    "title": "Offline linear/eigenvalue stiffness analysis of the pre-drive network",
                    "inputs_available": ["structure JSON component parameters/connections (95 components, 70 connections)", "snubber RC 0.594/0.82 ns, Lr/Cr 149.3 kHz, Qsec/LsA ~11.9 MHz"],
                    "external_inputs_required": ["model-author-confirmed switch/diode off-state assumptions for 0 <= t < Pdel (gate drive disabled, bus ramp 0 V)", "netlist extraction or model-author netlist export (structure JSON alone not validated as complete circuit netlist)", "transformer/three-winding equivalent definition"],
                    "checks": ["eigenvalue spread / stiffness ratio", "which elements set fast poles (snubbers, C_pole etc.)", "whether the pre-drive circuit is quiescent, consistent with v017 flat signals"],
                    "label": "L0_OFFLINE_LINEAR_ANALYSIS_NOT_PLECS",
                    "budget": "Offline; no PLECS time.",
                    "can_prove": "Stiffness structure and candidate fast modes of the assumed linear pre-drive network; cannot prove switching-regime step sizes or PLECS internal cost.",
                },
                {
                    "id": "B3_FHA_AVERAGED_MODEL",
                    "title": "FHA / state-space averaged or event-driven reduced model for gain/frequency/loss trends",
                    "inputs_available": ["resolved model parameters: V_DC=48 V, V_set=12.109182537414966 V, R_o=1.425 ohm, R_extra=1.5999 ohm, L_m~11.9708 uH, Lr~3.44388 uH, Cr=0.33 uF, f_min..f_max=114.679..155 kHz, existing V0.1.7 analytical FHA budget script"],
                    "external_inputs_required": ["frozen operating point + loss/thermal assumptions with provenance (L0/L1/L4 kept separate)", "model-author review of reduced-model validity range", "if calibrated against original model: mapped waveforms from a future approved switching-active run"],
                    "label": "REDUCED_ORDER_L0_NOT_LLC16K_SIMULATION",
                    "budget": "Offline; no PLECS time.",
                    "can_prove": "Ideal/averaged trends (gain vs frequency/load, tank stress estimates, loss budget under stated assumptions); cannot replace LLC16K PLECS verification or hardware measurement.",
                },
                {
                    "id": "B4_BLOCK_POWER_STAGE",
                    "title": "New block-wise power-stage model with prescribed gate pulses and fixed bus",
                    "inputs_available": ["circuit parameters/snubbers/transformer ratios from structure JSON"],
                    "external_inputs_required": ["approved new model files (separate name/path; not editing source)", "prescribed gate-pulse definitions from B1 or model author", "bus precharge/initial condition definition", "overlap comparison only where original mapped waveform exists"],
                    "label": "BLOCK_MODEL_RESEARCH_ONLY_NOT_FULL_MODEL",
                    "budget": "New files + model-author review; any later live run requires its own approval and budget.",
                    "can_prove": "Power-stage tank/rectifier switching and energy relations under fixed gates/bus in its own scope; cannot validate controller/interlocks or cold-start full window.",
                },
            ],
            "can_prove": "Scoped offline/L0/block insights with explicit provenance; cannot substitute for LLC16K PLECS convergence or hardware validation.",
            "cannot_prove": "Original LLC16K full-window behaviour, steady state, losses or hardware readiness without separate approved runs and post-checks.",
        },
    ]


def build_gates(source: dict[str, Any], signals: dict[str, Any], sampling: dict[str, Any]) -> dict[str, Any]:
    tp = source["timing_parameters"]
    gates = [
        {
            "id": "G0_AUTHORIZATION_PROVENANCE",
            "title": "Explicit per-run authorization, provenance and containment",
            "required_for": ["any live run", "ablations", "GUI observation"],
            "requirement": [
                "Per-experiment user approval recorded before RPC/GUI run; bounded budget and stop rules from budget table accepted.",
                "Source model SHA-256 8b416f4b...e78b7 unchanged before/after; unique renamed temp copy; temp dir under approved temp root; cleanup manifest (path, bytes, SHA-256).",
                "No registry/preferences edits, no PLECS start/stop/kill, no turns on user-open models, no repo commit/push; statuses/labels reported truthfully.",
            ],
            "current_status": "SATISFIED_FOR_V018_OFFLINE_ONLY / LIVE_RUNS_NOT_APPROVED",
            "current_evidence": ["v018 script/artifacts are offline-only; v017 source unchanged and 580,293 B temp cleanup recorded"],
            "blocking": True,
        },
        {
            "id": "G1_SIGNAL_MAPPING",
            "title": "Confirmed mapping of returned signals to named physical quantities",
            "required_for": ["any physical interpretation", "energy/power balance", "steady-state assessment", "convergence of physical metrics"],
            "requirement": [
                "Model-author-confirmed mapping of every returned column (currently 53 positional signal_1..signal_53) to component/probe/physical quantity and unit; no guessing by index.",
                "Mapping verified by independent invariants: e.g. bus-ramp column must be 0 V before Bus_Td=8.522857 ms; gate columns 0 before Pdel=3.222857 ms; steady-state reference equals V_set=12.109182537414966 V.",
            ],
            "current_status": "UNVERIFIED",
            "current_evidence": [
                "v017 Plain payload has no signal names; 53 columns labelled positionally.",
                f"Observed columns: {signals['constant_zero_count']} constant 0; {signals['constant_nonzero']}; {signals['stepped_signals_count']} step once at sample index 1 and stay constant (no periodic switching ripple).",
                "Unconfirmed leads only: 12+34+7=53 structural arithmetic; signal_19 end 12.109182537414966 = V_set; signal_17 start 1.55 = f_max/1e5; 999.0 matches StartFcn sentinels. Not a mapping.",
            ],
            "how_to_satisfy": ["Obtain named-signal output (e.g. PLECS output format carrying names or model-author mapping export) without guessing; or approved temp-copy named probes; store mapping artifact with checks and model-author sign-off."],
            "blocking": True,
        },
        {
            "id": "G2_STARTUP_TRANSIENT_COMPLETION",
            "title": "Startup transient actually completed and periodic steady state reached",
            "required_for": ["steady state", "full-window claims", "energy balance over steady cycles"],
            "requirement": [
                f"Run covers t=0 through at least bus ramp end Bus_Td+Bus_Tr={tp['bus_ramp_end_s']:.9f} s and well beyond, into a declared steady-state observation window (model Watch_step=0.471 s, Watch_steady=0.474 s).",
                "Predeclared cycle-resolved metrics (output voltage mean/ripple, tank current envelope, SR conduction, switching period) show no monotonic drift over consecutive switching cycles within predeclared tolerance; startup sequence matches controller/SR design and model-author review.",
            ],
            "current_status": "UNVERIFIED",
            "current_evidence": [
                "Only 0..0.2 ms exists; no gate drive before Pdel=3.222857 ms; bus ramp output stays 0 V until Bus_Td=8.522857 ms and reaches final at 0.108362857 s.",
                "All planned v018 windows (0.1/0.2/0.5/1/2 ms) end before Pdel -> cannot satisfy G2; 5 ms would still be pre-bus-ramp.",
                "Watch 0.471..0.475 s contains ~459-620 nominal cycles; 0.474..0.475 s only ~115-155 cycles (f_min..f_max) - model-author must confirm adequacy.",
            ],
            "how_to_satisfy": ["A future approved long/full-window run plus mapped signals and transient-settling analysis; model-author confirmation of Watch window adequacy."],
            "blocking": True,
        },
        {
            "id": "G3_TIMESTEP_AND_SAMPLING_CONVERGENCE",
            "title": "Step-size/tolerance convergence with adequate output sampling",
            "required_for": ["convergence claims", "accuracy claims", "loss/energy metrics"],
            "requirement": [
                "Repeat the same declared steady window with tighter settings (at minimum MaxStep 2e-7 -> 1e-7 and RelTol 1e-6 -> 1e-7; CScript Ts 5e-9 -> 2.5e-9 if feasible) and compare predeclared key metrics within predeclared tolerances (means/RMS, peaks, SR timing, switching frequency, energies/losses).",
                "Output sampling resolves switching ripple in the comparison window (e.g. >= ~32 samples per switching period, predeclared) or a PLECS log-file export is used; OutputTimes spacing is not solver step size.",
            ],
            "current_status": "UNVERIFIED",
            "current_evidence": [
                "Single run only (MaxStep 2e-7, RelTol 1e-6, Ts 5 ns); no solver accepted-step counts, no step log, no repeat/tighter setting.",
                "Output sampling: with 1001 points over full 0.475 s, dt=475 us (~1 sample per 54-74 cycles); even script max 5000 points gives dt=95 us (~1 sample per 11-15 cycles) - full-window RPC output aliases switching and cannot resolve ripple/THD/SR timing.",
                "Pre-drive 0.2 ms output spacing was 200 ns (1 sample per ~32-44 cycles if switching existed, but no switching observed).",
            ],
            "how_to_satisfy": ["Tractable run path first (S1/S2), then a convergence matrix on a dense steady-state sub-window or log export; declare tolerances before runs."],
            "blocking": True,
        },
        {
            "id": "G4_NUMERICAL_HEALTH",
            "title": "Numerically clean solve (no warnings/NaN/ZC-limit/step-too-small)",
            "required_for": ["any convergence or accuracy claim", "full-window acceptance"],
            "requirement": [
                "Returned time monotone and finite; declared coverage exact; no NaN/Inf in mapped signals; no step-size-too-small, MaxConsecutiveZCs (1000), algebraic-loop or assertion warnings/errors.",
            ],
            "current_status": "UNVERIFIED",
            "current_evidence": [
                "v017: 1001 time points finite, monotone non-decreasing, 0..0.0002 s, no fault; returned step spacing 1.9999999999997776e-7..2.0000000000000486e-7 s is the OutputTimes grid, not solver steps.",
                "PLECS solver log/warning list, accepted step counts and zero-crossing counts were not captured -> cannot claim numerical health beyond transport/parse success.",
            ],
            "how_to_satisfy": ["Capture solver log/messages or extend result summary in a future approved script revision; inspect warnings for a switching-active run."],
            "blocking": True,
        },
        {
            "id": "G5_ENERGY_POWER_BALANCE",
            "title": "Energy/power balance closes on mapped signals over integer steady cycles",
            "required_for": ["energy/loss/efficiency claims", "physical validation"],
            "requirement": [
                "Using G1-confirmed voltage/current pairs, integrate v*i over an integer number of steady-state cycles (trapezoidal with declared sampling density); compare input energy with output energy plus every modeled loss term (ESR, Rds(on), diode, snubber, transformer/other modeled losses) within a predeclared tolerance of input power.",
                "Report residual and omitted loss paths explicitly; no unmodeled loss may be silently absorbed.",
            ],
            "current_status": "UNVERIFIED",
            "current_evidence": ["v017 validation_flags.energy_balance_checked=false; no mapped v/i pair; no loss integration; no switching cycles observed."],
            "how_to_satisfy": ["After G1/G2/G3/G4; use planarmag.solvers.plecs.waveform_analysis offline helpers only as calculation tools, not as evidence of convergence."],
            "blocking": True,
        },
        {
            "id": "G6_REPEATABILITY",
            "title": "Repeatability of runs and metrics",
            "required_for": ["all quantitative claims", "timing extrapolations"],
            "requirement": [
                "Repeat the same run/model/settings at least twice; key metrics agree within predeclared tolerance; timing variance recorded (used to interpret timing ablations).",
                "Source/temp hashes and settings identical across repeats; any nondeterminism explained.",
            ],
            "current_status": "UNVERIFIED",
            "current_evidence": ["v017 is a single 0.2 ms run; no repeat exists; run-to-run timing noise unknown (planned A0 repeat baseline under S2)."],
            "how_to_satisfy": ["A0 repeat (S2) or repeat of one S1 window with separate approval; future full-window repeats."],
            "blocking": True,
        },
        {
            "id": "G7_PHYSICAL_AND_MODEL_AUTHOR_REVIEW",
            "title": "Physical plausibility, tier-separated comparison and model-author sign-off",
            "required_for": ["any statement of physical validation", "design decisions"],
            "requirement": [
                "Startup sequence (UVLO, soft start, gate pulses at Pdel+dead-time, SR timing, protection latches) matches Startup_SR design and model-author expectation.",
                "Comparison to L0 FHA/analytical or L4 bench measurement is explicitly tiered and scoped; model author signs off on scope/limitations and Watch-window adequacy.",
                "Any positive result is limited to 'this model, this window, these post-checks'; hardware remains NOT_RELEASED (formal engineering review and low-energy test plan required separately).",
            ],
            "current_status": "UNVERIFIED",
            "current_evidence": ["No switching waveform, no mapped signals, no comparison, no model-author sign-off in v017/v018."],
            "how_to_satisfy": ["After G1-G6 on an approved switching/full run; document scope and reviewer."],
            "blocking": True,
        },
        {
            "id": "G8_FULL_WINDOW_ENTRY",
            "title": "Additional gate before attempting the full 0.475 s header window again",
            "required_for": ["any full-window request"],
            "requirement": [
                "S1 scaling measured at least at 0.1 ms and 0.5 ms with linearity residual within the predeclared heuristic; predicted full-window wall time from measured F_hat/slope_hat fits inside a new user-approved hard budget.",
                "Cost bottleneck understood (A1/A2/A3) or budget explicitly accepted with bounded hard cap; no blind timeout increase.",
                "Dense steady-state output/logging plan exists (full-window 1001 or 5000 points cannot resolve switching ripple) and G1 signal-mapping plan is defined.",
                "Separate full-window approval checklist; success would still only open G2-G7 work, not verify steady state or convergence by itself.",
            ],
            "current_status": "BLOCKED_UNVERIFIED",
            "current_evidence": [
                "Only one non-zero window (0.2 ms, 15.895 s); fixed overhead F unknown.",
                "Under constant-overhead linear model, full window estimates 2,140.6-37,750.6 s simulate (0.595-10.486 h for F=15..0 s); finishing in <=600 s would require fixed overhead F >= 15.649 s (>=98.45% of the whole v017 simulate call).",
                "v016 full-window 600 s attempt failed with fault -34000 and no waveforms.",
            ],
            "how_to_satisfy": ["Execute S1 tier A (with approval), interpret scaling, then decide; do not run full window in v018."],
            "blocking": True,
        },
    ]
    return {
        "gates": gates,
        "full_window_verdict": "NOT_READY: full 0.475 s window, steady state and convergence remain UNVERIFIED/BLOCKED; partial pre-drive windows 0.1-2 ms can never satisfy G1-G7.",
        "conditional_gate_summary": {
            "required_before_any_physical_interpretation": ["G0", "G1"],
            "required_before_steady_state_claim": ["G0", "G1", "G2", "G4", "G6", "G7"],
            "required_before_convergence_claim": ["G0", "G1", "G2", "G3", "G4", "G5", "G6", "G7"],
            "required_before_full_window_attempt": ["G0", "G8"],
        },
    }


def build_budget_table(experiments: Sequence[dict[str, Any]], cost_model: dict[str, Any]) -> dict[str, Any]:
    rows = []
    for e in experiments:
        rows.append(
            {
                "experiment_id": e["id"],
                "strategy": e["strategy"],
                "tier": e["tier"],
                "optional": e["optional"],
                "window_s": e["window_s"],
                "output_samples": e["output_samples"],
                "variant_code": (e["variant"] or {}).get("code"),
                "predicted_simulate_s_range": e["predicted_simulate_s_range"],
                "predicted_wall_s_range": e["predicted_wall_s_range"],
                "plecs_timeout_s": e["plecs_timeout_s"],
                "sim_rpc_timeout_s": e["sim_rpc_timeout_s"],
                "extended_timeout_flag_required": e["extended_timeout_flag_required"],
                "wrapper_wall_cap_s": e["wrapper_wall_cap_s"],
                "timeout_margin_vs_worst_predicted": e["timeout_margin_vs_worst_predicted"],
                "max_rpc_calls": e["max_rpc_calls"],
                "max_retries": e["max_retries"],
                "requires_user_approval": e["requires_user_approval"],
            }
        )
    return {
        "rows": rows,
        "totals": {
            "S1_tier_A_E1_E2": {
                "runs": 2,
                "expected_simulate_sum_s_if_F0_worst": round(sum(max(next(r for r in experiments if r["id"] == i)["predicted_simulate_s_range"]) for i in ("E1_span_0p1ms", "E2_span_0p5ms")), 3),
                "expected_simulate_sum_s_if_F15_best": round(sum(min(next(r for r in experiments if r["id"] == i)["predicted_simulate_s_range"]) for i in ("E1_span_0p1ms", "E2_span_0p5ms")), 3),
                "sum_plecs_timeout_caps_s": 120.0,
                "sum_wrapper_wall_caps_s": 270.0,
                "max_rpc_calls": 6,
            },
            "S1_tier_B_E3_E4_optional": {
                "runs": 2,
                "expected_simulate_sum_s_if_F0_worst": round(sum(max(next(r for r in experiments if r["id"] == i)["predicted_simulate_s_range"]) for i in ("E3_span_1ms", "E4_span_2ms")), 3),
                "expected_simulate_sum_s_if_F15_best": round(sum(min(next(r for r in experiments if r["id"] == i)["predicted_simulate_s_range"]) for i in ("E3_span_1ms", "E4_span_2ms")), 3),
                "sum_plecs_timeout_caps_s": 360.0,
                "sum_wrapper_wall_caps_s": 570.0,
                "max_rpc_calls": 6,
            },
            "S2_core_A0_A1_A2a_A3a": {
                "runs": 4,
                "sum_plecs_timeout_caps_s": 165.0,
                "sum_wrapper_wall_caps_s": 450.0,
                "max_rpc_calls": 12,
            },
            "S2_optional_A2b_A3b_A3c": {
                "runs": 3,
                "sum_plecs_timeout_caps_s": 120.0,
                "sum_wrapper_wall_caps_s": 330.0,
                "max_rpc_calls": 9,
            },
            "S4_GUI_manual": {"runs_max": 2, "rpc_calls": 0, "max_gui_wall_s_per_run": 120, "max_user_time_min": 10},
            "recommended_sequence": ["S1 tier A (E1 -> E2)", "S4 GUI optional parallel/zero-RPC cross-check", "S1 tier B only if linear and separately approved", "S2 core only if bottleneck attribution needed", "S3 offline work packages in parallel (no PLECS time)"],
        },
    }


def build_approval_block() -> dict[str, Any]:
    checklist = [
        {"id": "A1", "item": "Experiment ID, window T, exact CLI/command and output paths approved; planned JSON/MD/CSV paths are new and do not overwrite v015-v017 artifacts."},
        {"id": "A2", "item": "Explicitly authorize RPC (--allow-rpc --execute); acknowledge PLECS 4.7.5 RPC port 1080 must already be listening and is never started/stopped/killed by the agent."},
        {"id": "A3", "item": "Accept unique renamed temporary copy workflow: source LLC16K.plecs read-only unchanged (SHA 8b416f4b...e78b7), temp copy under D:/Temp/19863/opencode, cleanup manifest with relative path, bytes and SHA-256."},
        {"id": "A4", "item": "Accept budgets: exact --plecs-timeout, --sim-rpc-timeout, extended-timeout flag (only E3/E4/A-optional when listed), wrapper hard wall cap; single simulate call, zero retries, no blind timeout increase."},
        {"id": "A5", "item": "Accept stop rules: any fault/timeout (-34000 etc.), missing TimeSpan field, time-axis mismatch/NaN/non-monotonic, source hash drift or cleanup failure stops the series with no escalation."},
        {"id": "A6", "item": "Accept status labels: UNVERIFIED_LIVE_PARTIAL_WAVEFORM / PARTIAL_WINDOW_SIMULATION_UNVERIFIED; no steady-state, convergence, loss, thermal, stress, accuracy or hardware-release claim; hardware NOT_RELEASED."},
        {"id": "A7", "item": "For S2 ablations only: approve temp-copy mutations with recorded source SHA-256, variant SHA-256, line-numbered unified diff, semantic-change statement; accept EXPLORATORY_ONLY_NOT_MODEL_VALIDATION and zero model-validation value."},
        {"id": "A8", "item": "For S4 GUI only: user performs manual run and timing records; agent never operates GUI or processes; <=120 s per run, <=10 min user time, zero RPC, no source save."},
        {"id": "A9", "item": "Post-run audit accepted: inspect rpc_calls params_summary SolverOpts.TimeSpan, elapsed/wall, time grid, counts, cleanup manifest; record actual budget consumed."},
    ]
    return {
        "per_experiment_checklist": checklist,
        "batch_approval_policy": {
            "S1_tier_A": "Approve E1 and E2 as one bounded batch (max 6 RPC calls, PLECS timeout caps 45+75 s, wrapper caps 120+150 s). Review E1 before running E2 in the same approved batch.",
            "S1_tier_B": "Separate approval after tier A: E3 and (optional) E4; both need --allow-extended-sim-timeout; E4 skipped unless explicitly granted.",
            "S2_core": "Separate approval after tier A review (or concurrently if user accepts research-only mutations): A0, A1, A2a, A3a (max 12 RPC calls, caps 165 s PLECS / 450 s wrapper).",
            "S2_optional": "Separate approval per optional variant based on A0/A2a/A3a outcomes.",
            "S4_GUI": "User manual, zero RPC; independent of RPC approvals.",
            "S3_offline": "No PLECS time; requires approval for new files/tools and model-author review; no source model edits.",
        },
        "prohibitions": [
            "No RPC, model copy or live run is performed by the v018 offline artifact itself.",
            "No modification of source LLC16K.plecs or sibling files; no registry/preferences changes; no PLECS launch/termination/signaling; no interaction with user-open models.",
            "No git commit/push; no overwriting old artifacts (v015/v016/v017) or main DB; no absolute host username paths in new artifacts.",
            "No hardware, manufacturing, loss, thermal, stress, insulation or design-release claims; hardware stays NOT_RELEASED.",
        ],
    }


def build_artifact(root: Path = ROOT) -> dict[str, Any]:
    evidence = load_evidence(root)
    raw = evidence["raw"]
    structure = raw["artifacts/plecs_llc16k_structure.json"]
    run17 = raw["artifacts/plecs_live/llc_sim_run_local_v017.json"]
    summary17 = raw["artifacts/plecs_live/llc_sim_local_summary_v017.json"]
    source = source_facts_from_structure(structure)
    if source["source_model"]["sha256"] != structure["source"]["sha256"]:
        raise RuntimeError("structure JSON source hash mismatch with recorded SOURCE_MODEL_SHA256")
    if run17["model"]["sha256"] != SOURCE_MODEL_SHA256:
        raise RuntimeError("v017 run artifact source hash mismatch")
    if float(run17["simulation_window"]["time_span_s"]) != 0.0002:
        raise RuntimeError("unexpected v017 window")
    sim17 = next(c for c in run17["execution"]["rpc_calls"] if c["method"] == "plecs.simulate")
    load17 = next(c for c in run17["execution"]["rpc_calls"] if c["method"] == "plecs.load")
    close17 = next(c for c in run17["execution"]["rpc_calls"] if c["method"] == "plecs.close")
    observed = {
        "window_s": float(run17["simulation_window"]["time_span_s"]),
        "simulate_elapsed_s": float(sim17["elapsed_s"]),
        "wall_elapsed_s": float(run17["execution"]["wall_elapsed_s"]),
        "load_elapsed_s": float(load17["elapsed_s"]),
        "close_elapsed_s": float(close17["elapsed_s"]),
    }
    cost = build_cost_model(observed, source)
    windows = build_windows(source, cost)
    sensitivity = build_parameter_sensitivity(source, windows, cost)
    sampling = build_output_sampling(source)
    signals = build_signal_observations(summary17, source)
    experiments = build_experiments(cost)
    dummy = build_dummy_preflight(experiments)
    strategies = build_strategies(experiments)
    gates = build_gates(source, signals, sampling)
    budget = build_budget_table(experiments, cost)
    approval = build_approval_block()
    artifact: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _utc_now_iso(),
        "artifact_version": "v018",
        "status": "UNVERIFIED_PLANNING_ONLY",
        "planning_only": True,
        "live_simulation_executed": False,
        "rpc_called": False,
        "plecs_interacted": False,
        "model_modified": False,
        "source_model_read_only": True,
        "physical_verification": "UNVERIFIED",
        "hardware_release": "NOT_RELEASED",
        "scope": "Offline evaluation of next PLECS strategies for LLC16K using only read-only structure JSON and recorded v015/v016/v017 artifacts. No RPC, no PLECS process, no model copy/modification and no live simulation were performed.",
        "non_claims": [
            "This artifact is planning only; it is not a simulation result, not convergence/accuracy/energy-balance evidence and not signal-mapping evidence.",
            "All counts/steps beyond observed v017 numbers are arithmetic; time ranges for unobserved windows are conditional scenarios, not predictions or guarantees.",
            "Partial windows 0.1-2 ms lie in the pre-drive, zero-bus-ramp startup region; they cannot demonstrate switching, SR timing, steady state, loss or hardware behaviour.",
            "Hardware and manufacturing remain NOT_RELEASED.",
        ],
        "evidence_inputs": evidence["records"],
        "source_facts": source,
        "observed_runs": build_observed_runs(evidence),
        "deterministic_scaling": {
            "ts_s": source["timing_parameters"]["T_tick_s"],
            "max_step_s": source["header"]["MaxStep_s"],
            "ratio_MaxStep_over_Ts": round(source["header"]["MaxStep_s"] / source["timing_parameters"]["T_tick_s"], 6),
            "formulas": {
                "ticks": "N_tick = T / Ts, Ts = 5e-9 s",
                "maxstep_step_floor": "N_step_floor = T / MaxStep, MaxStep = 2e-7 s",
                "cycles_nominal": "N_cycle = T * f for f in {114678.899, 125000, 155000} Hz (fixed-frequency reference only)",
            },
            "windows": windows,
        },
        "cost_model": cost,
        "parameter_sensitivity": sensitivity,
        "output_sampling": sampling,
        "signal_observations_v017": signals,
        "strategies": strategies,
        "strategy_execution_order": [
            {"order": 0, "id": "S0_OFFLINE_V018", "status": "DONE_IN_V018", "note": "This offline estimator + dummy preflight; no RPC."},
            {"order": 1, "id": "S1_BOUNDED_TIMESPAN", "scope": "tier A E1 0.1 ms -> E2 0.5 ms", "requires_approval": True},
            {"order": 2, "id": "S4_GUI_MANUAL_TIMING", "scope": "optional parallel zero-RPC user observation", "requires_approval": True},
            {"order": 3, "id": "S1_BOUNDED_TIMESPAN", "scope": "tier B E3 1 ms -> optional E4 2 ms only if linear and separately approved", "requires_approval": True},
            {"order": 4, "id": "S2_ABLATION_TEMP_COPY", "scope": "core A0/A1/A2a/A3a only if bottleneck attribution needed", "requires_approval": True},
            {"order": 5, "id": "S3_REDUCED_ORDER_BLOCK", "scope": "offline/new-files work packages in parallel; model-author inputs required", "requires_approval": True},
        ],
        "experiments": experiments,
        "budget_table": budget,
        "offline_dummy_preflight": dummy,
        "preconditions": gates,
        "live_approval": approval,
        "limitations": [
            "Only one non-zero window (0.2 ms, 15.895 s simulate) has been observed; fixed overhead F and marginal slope cannot be separated from one point; linearity beyond 0.2 ms is unverified.",
            "F scenarios 0/2/5/10/15 s are illustrative; F is bounded only by [0, 15.895) s. The 0.475 s estimate range 0.595-10.486 h depends entirely on F and on constant per-tick/step cost.",
            "Switching-active regime (t > Pdel=3.222857 ms) has never been simulated; switching/event overhead may be higher per unit time than the pre-drive regime, so extrapolations there are optimistic lower-bound scenarios.",
            "53 returned columns are unmapped; observed quiescent signals cannot be interpreted physically; amplitude/units unknown.",
            "PLECS 4.7.5 internal scheduler semantics (whether continuous solver steps align with discrete ticks; enum meanings of SyncFixedStepTasks=2, UseSingleCommonBaseRate=2, etc.) and continuous state dimension are unknown.",
            "Timeout budgets use a 1.5x margin over the F=0 worst-case linear estimate; host load or nonlinear solver cost can still exhaust them; stop rules handle such faults without retry.",
            "Ablation predictions assume one-variable edits take effect without cache/compile artifacts; actual diff/compile/cleanup behavior is unverified; ablations have no model-validation value.",
            "Output-sampling alias analysis uses parameter-bound nominal frequencies; even the script maximum of 5000 output points over 0.475 s gives only ~1 sample per 11-15 switching cycles, so full-window ripple/convergence metrics need a dense sub-window or log export; actual switching frequency and sampling needs are unverified until a switching-active waveform is mapped.",
            "All S3 reduced-order/block work requires new files, external inputs (C compiler, netlist/eigen assumptions, model-author sign-off) that are not present in v018; nothing in S3 is a substitute for LLC16K PLECS validation.",
            "Hardware remains NOT_RELEASED; no loss, thermal, stress, insulation or design-release conclusion is possible from this artifact.",
        ],
    }
    return artifact


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------


def _fmt_int(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        if abs(value) >= 1000:
            return f"{value:,.0f}"
        return f"{value:.4g}"
    return str(value)


def _fmt_num(value: Any, nd: int = 4) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        if value == 0:
            return "0"
        if abs(value) >= 1e5 or abs(value) < 1e-3:
            return f"{value:.{nd}g}"
        s = f"{value:.{nd}f}".rstrip("0").rstrip(".")
        return s if s else "0"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_fmt_num(v, nd) for v in value) + "]"
    return str(value)


def _join_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return "；".join(str(v) for v in value)
    return str(value)


def _md_table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        out.append("| " + " | ".join(str(c).replace("|", "/") for c in row) + " |")
    return "\n".join(out)


def render_artifact_md(artifact: dict[str, Any]) -> str:
    w = {row["id"]: row for row in artifact["deterministic_scaling"]["windows"]}
    cost = artifact["cost_model"]
    lines: list[str] = []
    lines.append("# PLECS LLC16K 运行策略量化评估（v018）\n")
    lines.append(f"生成时间：{artifact['generated_at']}　schema：`{artifact['schema_version']}`　状态：**{artifact['status']}**（仅规划；未调用 RPC、未操作 PLECS、未修改模型）\n")
    lines.append("> 硬件/制造：**NOT_RELEASED**；物理验证：**UNVERIFIED**。所有未观测窗口的耗时均为条件算术情景（I），不是仿真结果或承诺。\n")
    lines.append("## 1. 结论摘要\n")
    lines.append(f"- 唯一非零窗口实测基线（仍为 UNVERIFIED 部分窗口）：v017 `SolverOpts.TimeSpan=0.0002 s` 返回 1001 点 × 53 列，`plecs.simulate` **15.895 s**（load 0.450 + close 0.492，脚本墙钟 17.043 s）；源模型 SHA-256 `8b416f4b…e78b7` 未变。")
    lines.append(f"- 0.475 s 完整窗口：2,375,000 个 MaxStep 步下界、**95,000,000 个 5 ns tick**（40×）。600 s 内跑完要求平均 ≤ {cost['v016_600s_failure_bound']['required_avg_tick_cost_us']} µs/tick（≥158,333 tick/s）；v017 的 0.2 ms 吞吐仅 {_fmt_num(cost['v017_tick_throughput_tick_per_s'])} tick/s。")
    lines.append(f"- 线性外推（固定开销 F=0…15 s 情景）：0.1 ms **{_fmt_num(cost['F_scenarios']['F=0s']['simulate_s']['0.0001s'])}–{_fmt_num(cost['F_scenarios']['F=15s']['simulate_s']['0.0001s'])} s**，0.5 ms {_fmt_num(cost['F_scenarios']['F=15s']['simulate_s']['0.0005s'])}–{_fmt_num(cost['F_scenarios']['F=0s']['simulate_s']['0.0005s'])} s，完整 0.475 s **{_fmt_num(cost['full_window_estimate_s_range'][0])}–{_fmt_num(cost['full_window_estimate_s_range'][1])} s**（{_fmt_num(cost['full_window_estimate_h_range'][0])}–{_fmt_num(cost['full_window_estimate_h_range'][1])} h）。完整窗口要在 600 s 内完成需 F ≥ {_fmt_num(cost['full_window_le_600s_requires_F_ge_s'])} s（≥{_fmt_num(cost['full_window_le_600s_requires_F_ge_fraction_of_simulate']*100, 3)}% 的 v017 simulate 时间都是固定开销）。")
    lines.append("- **0.1 ms 是最高性价比的下一个窗口**：与已观测 0.2 ms 联合可分离 F 与边际斜率（F̂ = 2·t(0.1 ms) − 15.895 s）；0.5 ms 检验线性（2.5×）；1 ms/2 ms 仅在获批后作为条件性 tier B；0.2 ms 已观测不重复（除非 S2 A0 重复性基线单独批准）。")
    lines.append("- 全部 0.1/0.2/0.5/1/2 ms 窗口均在 Pdel=3.222857 ms 之前、母线斜坡（Bus_Td=8.522857 ms 起）之前：只能验证 TimeSpan 生效、可步进性、启动数值健康与耗时缩放，**不能**证明开关、SR 时序、稳压、稳态、收敛、能量平衡或任何硬件结论。\n")
    lines.append("## 2. 量化窗口表（O 输入 → I 派生）\n")
    rows = []
    for wid in ("W_0p1ms", "W_0p2ms", "W_0p5ms", "W_1ms", "W_2ms", "REF_5ms", "REF_full_0p475s"):
        r = w[wid]
        rows.append([
            wid, _fmt_num(r["window_s"] * 1000, 4) + " ms" if r["window_s"] >= 0.001 else _fmt_num(r["window_s"] * 1e6, 3) + " µs",
            _fmt_int(r["ticks_T_over_Ts"]), _fmt_int(r["maxstep_step_floor_T_over_MaxStep"]),
            _fmt_num(r["cycles_at_fmin"], 1), _fmt_num(r["cycles_at_fmax"], 1), r["phase_class"],
            _fmt_num(r["predicted_simulate_s_range_F0_to_F15"]) if r["predicted_simulate_s_range_F0_to_F15"] else "—",
        ])
    lines.append(_md_table(["窗口", "时长", "CScript tick（Ts=5 ns）", "MaxStep 步下界（2e-7 s）", "周期@f_min", "周期@f_max", "阶段", "预计 simulate / s（F=0…15 s）"], rows))
    lines.append("")
    lines.append("时间轴（O，参数/代码）：Pdel=3.222857 ms 前相位冻结、无驱动；最早可能驱动 ≈ Pdel+t_dead=3.223007 ms；Bus_Td=8.522857 ms 前母线斜坡输出 0 V；Bus_Td+Bus_Tr=0.108362857 s 斜坡到终值；Watch_step=0.471 s、Watch_steady=0.474 s、模型头 TimeSpan=0.475 s。\n")
    lines.append("## 3. 固定开销 F 情景与完整窗口（I，条件算术）\n")
    frows = []
    for F in F_SCENARIOS_S:
        s = cost["F_scenarios"][f"F={F:g}s"]
        frows.append([f"{F:g}", _fmt_int(s["slope_s_per_simulated_s"]), _fmt_num(s["implied_tick_cost_us_if_tick_bound"], 1), _fmt_num(s["implied_maxstep_step_cost_ms_if_step_bound"], 3), _fmt_num(s["simulate_s"]["0.0001s"]), _fmt_num(s["simulate_s"]["0.0002s"]), _fmt_num(s["simulate_s"]["0.0005s"]), _fmt_num(s["simulate_s"]["0.001s"]), _fmt_num(s["simulate_s"]["0.002s"]), _fmt_num(s["simulate_s"]["0.475s"]), _fmt_num(s["full_window_h"], 3)])
    lines.append(_md_table(["F / s", "斜率 s/s", "tick 成本 µs", "MaxStep 步成本 ms", "0.1 ms", "0.2 ms（观测）", "0.5 ms", "1 ms", "2 ms", "0.475 s", "0.475 s / h"], frows))
    lines.append("")
    lines.append(f"- v017 实测：tick 吞吐 {_fmt_num(cost['v017_tick_throughput_tick_per_s'])} tick/s、{_fmt_num(cost['v017_step_throughput_step_per_s'])} 步/s；若 tick 主导，每 tick 综合成本上限 {_fmt_num(cost['implied_tick_cost_full_window_upper_us'])} µs；若步主导，每步上限 {_fmt_num(cost['implied_maxstep_step_cost_full_window_upper_ms'])} ms。单一窗口无法区分二者。")
    lines.append("- `plecs.load` 0.450 s + `plecs.close` 0.492 s + 脚本其他 ≈ 1.148 s 为非 simulate 固定开销；F 仅指 `plecs.simulate` 内部的初始化/代码生成/编译等固定开销，未知。")
    lines.append("- v017 返回信号呈静默样貌（46 列恒 0、2 列恒 999、5 列仅在首个输出步跳变一次）；若电路在 0–0.2 ms 确实近似静态，则 15.895 s 很可能主要由每 tick 离散任务/调度或每步固定开销主导（I），A1/A2/A3 消融可直接检验。\n")
    lines.append("## 4. 参数敏感性（量化）\n")
    srows = []
    for item in artifact["parameter_sensitivity"]:
        srows.append([item["id"], item["parameter"], item["time_effect"][:220]])
    lines.append(_md_table(["ID", "参数", "对时间/步数的影响（量化或 U）"], srows))
    lines.append("")
    lines.append("## 5. 输出采样与混叠（脚本上限 5000 点）\n")
    alias = artifact["output_sampling"]["alias_findings"]
    lines.append(f"- 完整窗口 1001 点：dt=475 µs，约每 54–74 个开关周期 1 点；即使用满 5000 点 dt=95 µs，仍约每 11–15 个周期 1 点 → **完整窗口 RPC 输出无法解析开关纹波、SR 时序或 THD**。")
    lines.append(f"- 仅 0.1 ms/1001 点（dt=100 ns）或 0.5 ms/5000 点（dt=100 ns）可达 ~64–87 点/周期；稳态验证需要密集子窗口或 PLECS 日志/Scope 导出。预驱动窗口无开关（I），1001 点足以做耗时缩放。\n")
    lines.append("## 6. 建议策略优先级与预算\n")
    for s in artifact["strategies"]:
        lines.append(f"### {s['priority']}. {s['id']}（任务项 {s['maps_to_task_item']}；{s['mode']}）\n")
        lines.append(f"- **{s['title']}**；状态：{s['status_at_v018']}；需用户批准：{_fmt_num(s['requires_user_approval'])}")
        if s.get("experiments"):
            lines.append(f"- 实验：{', '.join(s['experiments'])}")
        if s["id"] == "S2_ABLATION_TEMP_COPY":
            lines.append("- 所有消融结果标签：`EXPLORATORY_ONLY_NOT_MODEL_VALIDATION`（仅研究性成本归因，不验证模型、不用于物理结论）。")
        if s["id"] == "S3_REDUCED_ORDER_BLOCK":
            lines.append("- 需新文件/外部输入（C 编译器、网表/特征值假设、模型作者评审）；与 LLC16K 原模型结果严格分层。")
        lines.append("")
    brows = []
    for r in artifact["budget_table"]["rows"]:
        brows.append([r["experiment_id"], _fmt_num(r["window_s"] * 1000, 3) + " ms", _fmt_num(r["predicted_simulate_s_range"]), _fmt_int(r["plecs_timeout_s"]), _fmt_int(r["sim_rpc_timeout_s"]), _fmt_num(r["extended_timeout_flag_required"]), _fmt_int(r["wrapper_wall_cap_s"]), _fmt_num(r["timeout_margin_vs_worst_predicted"], 2), "yes" if r["requires_user_approval"] else "no"])
    lines.append("**预算表（仅计划；未执行）**\n")
    lines.append(_md_table(["实验", "窗口", "预计 simulate / s", "PLECS Timeout / s", "Socket / s", "extended", "Wrapper cap / s", "超时余量", "需批准"], brows))
    lines.append("")
    lines.append("## 7. 前置门禁（进入完整窗口/稳态/收敛前）\n")
    grows = []
    for g in artifact["preconditions"]["gates"]:
        grows.append([g["id"], g["current_status"], g["title"]])
    lines.append(_md_table(["门禁", "当前状态", "要求"], grows))
    lines.append("")
    lines.append(f"**判定**：{artifact['preconditions']['full_window_verdict']}\n")
    lines.append("## 8. 限制\n")
    for i, lim in enumerate(artifact["limitations"], 1):
        lines.append(f"{i}. {lim}")
    lines.append("")
    lines.append("完整证据字段、策略细则、逐实验批准清单与离线 dummy 预检见 `artifacts/plecs_live/runtime_strategy_v018.json`；研究说明见 `docs/research/plecs_strategy_v018.md`。\n")
    return "\n".join(lines) + "\n"


def render_research_doc(artifact: dict[str, Any]) -> str:
    w = {row["id"]: row for row in artifact["deterministic_scaling"]["windows"]}
    cost = artifact["cost_model"]
    src = artifact["source_facts"]
    sig = artifact["signal_observations_v017"]
    exps = {e["id"]: e for e in artifact["experiments"]}
    strategies = {s["id"]: s for s in artifact["strategies"]}
    lines: list[str] = []
    lines.append("# LLC16K PLECS 下一步可行策略评估（V0.1.8，只读/离线）\n")
    lines.append(f"日期：2026-12-29　文档版本：`plecs_strategy_v018`　schema：`{artifact['schema_version']}`　生成时间：{artifact['generated_at']}")
    lines.append("")
    lines.append(
        "> **范围与状态声明**：本文与配套 JSON/MD 为**只读/离线规划**产物。V0.1.8 未调用 RPC、未启动/关闭/修改 PLECS 或用户模型、未改注册表/首选项、未杀进程、未执行任何 live simulation、未修改旧 artifacts/主 DB；硬件与制造仍为 **NOT_RELEASED**，物理验证仍为 **UNVERIFIED**。文中严格区分：\n"
        ">\n"
        "> - **O（observation）**：本轮从既有 artifacts/structure JSON/脚本/源模型只读文件直接核对到的字段、数值、行号；\n"
        "> - **I（inference）**：由 O 经算术或已记录语义推出的估算/解释，未经本轮仿真验证；\n"
        "> - **U（unknown）**：材料中没有、不能安全推断的量。\n"
        ">\n"
        "> 所有未观测窗口的耗时均为条件算术情景（I），**不是**仿真结果、性能承诺或收敛/物理证据。"
    )
    lines.append("")
    lines.append("## 0. 结论摘要\n")
    lines.append(f"1. **唯一非零有界窗口实测数据点仍是 v017 的 0.2 ms（UNVERIFIED 部分窗口）**：`SolverOpts.TimeSpan=0.0002 s`，返回 1001 点 × 53 列；`plecs.simulate` 15.895 s（load 0.450 s + close 0.492 s；脚本墙钟 17.043 s）。v015 75 s、v015 “5 ms” 45 s、v016 600 s 三次均未发送 `TimeSpan` 且以 `-34000` 超时失败（O）。")
    lines.append(f"2. **步数/tick 下界（O 输入 → I 算术）**：完整 0.475 s = 2,375,000 个 MaxStep(2e-7 s) 步下界、95,000,000 个 CScript Ts(5 ns) tick，比值 40×；0.2 ms 窗口为 1,000 步 / 40,000 tick。600 s 完成完整窗口要求平均每 tick ≤6.316 µs（或 ≥158,333 tick/s）；v017 0.2 ms 实测 tick 吞吐仅 2,516.5 tick/s，若 tick 主导则每 tick 综合成本约 397.4 µs（含固定开销上界）。")
    lines.append(f"3. **固定开销 F 与边际斜率无法从单一窗口分离**：在 t_sim(T)=F+(15.895−F)·(T/0.2 ms) 的线性模型下，取 F=0/2/5/10/15 s 情景：0.1 ms 预计 7.95–15.45 s；0.5 ms 17.24–39.74 s；1 ms 19.48–79.48 s；2 ms 23.95–158.95 s；完整 0.475 s **2,140.6–37,750.6 s（0.595–10.486 h）**。完整窗口若要在 600 s 内完成，需 F ≥ **{cost['full_window_le_600s_requires_F_ge_s']} s**（占整个 15.895 s simulate 的 ≥{_fmt_num(cost['full_window_le_600s_requires_F_ge_fraction_of_simulate']*100, 2)}%）——即除极端“几乎全是固定开销”情形外，线性外推均超过 600 s。**继续加大超时不可取。**")
    lines.append("4. **0.1 ms 是最高性价比下一窗口**：t(0.1 ms) 与已观测 t(0.2 ms) 可直接解出 F̂=2·t(0.1 ms)−15.895 s 与边际斜率；0.5 ms 作为 2.5× 线性检验；1 ms/2 ms 为条件性 tier B（耗时大、信息增益低，且仍处于预驱动区）。所有 0.1/0.2/0.5/1/2 ms 窗口均满足 T < Pdel=3.222857 ms 且 < Bus_Td=8.522857 ms：**只能验证 TimeSpan 生效、可步进性、启动数值健康与耗时缩放；不能证明开关、SR 时序、稳压、稳态、收敛、能量平衡或任何设计结论。**")
    lines.append("5. **瓶颈归因尚未完成**：v017 返回的 53 列中有 46 列恒 0、2 列恒 999、5 列只在首个输出步跳变一次，窗口内无周期开关纹波（O）。若电路在预驱动段确实近似静态，则 15.895 s 很可能主要来自 CScript/离散任务每 tick 固定成本或 Radau/调度开销（I）；需 S2 的单变量消融（A0 重复基线、A1 C 桩、A2a T_tick×10、A3a MaxStep×10）区分，均在临时副本上、需单独批准、结果为 `EXPLORATORY_ONLY_NOT_MODEL_VALIDATION`。")
    lines.append("6. **信号映射与采样是硬门禁**：53 列无信号名，映射 `UNVERIFIED`；完整窗口 1001 点（dt=475 µs）甚至脚本上限 5000 点（dt=95 µs）都无法解析开关纹波（约每 54–74 / 11–15 个周期 1 点）。因此即使全窗口跑通，也不能直接用于稳态/收敛/能量平衡结论：必须先完成 G1 信号映射、G2 启动瞬态结束、G3 步长与采样收敛、G4 数值健康、G5 能量/功率平衡、G6 可重复性、G7 物理/模型作者评审（以及完整窗口前的 G8）。")
    lines.append("7. **建议执行顺序（均需单独批准）**：`S0` 离线估算+ dummy 预检（本 v018 已完成）→ `S1` 真 TimeSpan tier A：E1 0.1 ms → E2 0.5 ms → `S4` GUI 手动计时（零 RPC，可并行/兜底）→ `S1` tier B（E3 1 ms → 可选 E4 2 ms）→ `S2` 消融核心（仅当需归因瓶颈）→ `S3` 降阶/平均/分块验证（离线/新文件，需模型作者输入，与前述并行）。")
    lines.append("")
    lines.append("## 1. 只读证据与核对（O）\n")
    lines.append("本轮只读取以下既有仓库文件（哈希与大小在生成时逐一核对，写入 JSON `evidence_inputs`；无写入）：\n")
    for rec in artifact["evidence_inputs"]:
        lines.append(f"- `{rec['path']}`：{rec['size_bytes']:,} B，SHA-256 `{rec['sha256']}`")
    lines.append(f"- 外部源模型（只读哈希，不在仓库内；产物中省略主机路径）：`{src['source_model']['basename']}`，{src['source_model']['size_bytes']:,} B，SHA-256 `{src['source_model']['sha256']}`，`mtime_utc={src['source_model']['mtime_utc_from_structure']}`。")
    lines.append("")
    lines.append("### 1.1 既有运行记录（O）\n")
    orows = []
    for r in artifact["observed_runs"]:
        orows.append([r["id"], r["status"], _fmt_num(r["timespan_field_sent"]), _fmt_num(r["solver_timeout_s"]), _fmt_num(r["simulate_elapsed_s"]), _fmt_num(r.get("waveforms_received")), r["requested_window"][:95]])
    lines.append(_md_table(["运行", "状态", "发送 TimeSpan", "PLECS Timeout / s", "simulate / s", "收到波形", "请求/实际窗口"], orows))
    lines.append("")
    lines.append("- O：`llc_sim_run_v015.json` 与 `llc_sim_run_long_v016.json` 的 `execution.rpc_calls[1].params_summary[1].SolverOpts` 仅有 `Timeout/OutputTimes/OutputTimesOption`，无 `TimeSpan`；`llc_sim_run_partial_v015.json` 虽记录 `simulation_window.time_span_s=0.005`，其 `SolverOpts` 同样没有 `TimeSpan`，实际按模型头 0.475 s 求解（诊断文档 §2.2 同结论）。")
    lines.append("- O：`llc_sim_run_local_v017.json` 的 `simulation_window` 标记 `source=cli_override`、`time_span_s=0.0002`、`solver_opts_timespan_field_sent=true`、`solver_opts_timespan_s=0.0002`；`params_summary` 含 `SolverOpts.TimeSpan=0.0002`、`Timeout=150.0`、`OutputTimes=<1001 linspace 0..0.0002>`；status 由摘要为 `UNVERIFIED_LIVE_PARTIAL_WAVEFORM` / `PARTIAL_WINDOW_SIMULATION_UNVERIFIED`，`validation_flags` 5 项全 false，`hardware_release=NOT_RELEASED`。")
    lines.append("- O：v017 清理清单：临时目录 2 个文件 420,221 B（副本 100,912 B `75dd7dc6…`；原始 RPC 结果 319,309 B `090180d9…`），`deleted=true`；本地文档另记录工作目录 160,072 B 已删，合计 580,293 B。")
    lines.append("")
    lines.append("### 1.2 源模型/结构关键事实（O；数值来自结构 JSON 与 V0.1.7 诊断/源文件行）\n")
    hf = src["header"]
    tp = src["timing_parameters"]
    lines.append(f"- 头部：`CircuitModel={hf['CircuitModel']}`，`StartTime={hf['StartTime']}`，`TimeSpan={hf['TimeSpan_s']}` s，`Timeout` 空，`Solver={hf['Solver']}`，`MaxStep={hf['MaxStep_s']}` s，`ZCStepSize={hf['ZCStepSize_s']}` s，`RelTol={hf['RelTol']}`，`AbsTol={hf['AbsTol_raw']}`（自动语义 U），`MaxConsecutiveZCs={hf['MaxConsecutiveZCs']}`；`InitStep/FixedStep/Refine/SyncFixedStepTasks/UseSingleCommonBaseRate/TaskingMode/DiscretizationMethod/...` 原始值照录（`InitStep=1`、`FixedStep=1e-3`、`SyncFixedStepTasks=2`、`UseSingleCommonBaseRate=2`、`DiscretizationMethod=2`，枚举语义 U）。")
    lines.append(f"- `Startup_SR` CScript：`NumInputs={src['cscript']['num_inputs']}`，`NumOutputs={src['cscript']['num_outputs']}`（宽度和 {src['cscript']['num_outputs_width_sum']}），`NumContStates={src['cscript']['num_cont_states']}`，`NumDiscStates={src['cscript']['num_disc_states']}`，`NumZCSignals={src['cscript']['num_zc_signals']}`，`DirectFeedthrough={src['cscript']['direct_feedthrough']}`（“Signals are latched on the next tick.”），`Ts={src['cscript']['ts_expr']}→{src['cscript']['ts_resolved_s']} s`，参数 {src['cscript']['parameter_count']} 个。")
    lines.append(f"- CScript 大文本（结构 JSON `large_text_fields`）：`UpdateFcn` {src['cscript']['large_text_fields']['UpdateFcn']['chars']:,} 字符 SHA `{src['cscript']['large_text_fields']['UpdateFcn']['sha256'][:16]}…`；`OutputFcn` {src['cscript']['large_text_fields']['OutputFcn']['chars']} 字符 `{src['cscript']['large_text_fields']['OutputFcn']['sha256'][:16]}…`；`StartFcn` {src['cscript']['large_text_fields']['StartFcn']['chars']} 字符 `{src['cscript']['large_text_fields']['StartFcn']['sha256'][:16]}…`；`Declarations` {src['cscript']['large_text_fields']['Declarations']['chars']} 字符。")
    tx = src["cscript"]["decoded_static_text_proxy"]
    lines.append(f"- 静态文本 token 代理（I 文本计数，非执行操作数）：`UpdateFcn` 含 `exp(`×{tx['update_fcn']['exp']}、`fmin`×{tx['update_fcn']['fmin']}、`fmax`×{tx['update_fcn']['fmax']}、`fabs`×{tx['update_fcn']['fabs']}、`floor`×{tx['update_fcn']['floor']}、`for(`×{tx['update_fcn']['for']}、`if(`×{tx['update_fcn']['if']}、`/`×{tx['update_fcn']['divide']}、`*`×{tx['update_fcn']['multiply']}；`OutputFcn` 含 2 个 `for` 循环与 26 处 `OutputSignal(` 文本调用（展开为 48 个标量输出）。每 tick 执行一次 UpdateFcn/OutputFcn（I，按固定离散任务假设）。")
    lines.append(f"- 时间轴参数：`T_tick=5e-9 s`；`Pdel={tp['Pdel_s']} s`；`t_dead={tp['t_dead_s']} s` → 最早可能驱动 ≈ {tp['earliest_drive_bound_s']:.9f} s（且需 `!LOCK && !BURST && t>0.05 µs`，I）；`Bus_Td={tp['Bus_Td_s']} s`；`Bus_Tr={tp['Bus_Tr_s']} s` → 斜坡到终值 {tp['bus_ramp_end_s']:.9f} s；`Watch_step={tp['Watch_step_s']} s`，`Watch_steady={tp['Watch_steady_s']} s`；`t_add/t_remove=1.0/2.0 s`（0.475 s 内不激活）；`labHot={tp['labHot']:g}`（冷启动），`Ctl={tp['Ctl']:g}`（模拟控制估算分支）。")
    lines.append(f"- 线性参数：`V_DC={tp['V_DC_V']:g} V`，`V_set={tp['V_set_V']!r} V`，`Vinitial={tp['Vinitial_V']:g} V`，`f_min={tp['f_min_Hz']} Hz`，`f_max={tp['f_max_Hz']:g} Hz`，`fSeed={tp['fSeed_Hz']:g} Hz`；除 `T_tick` 外的关键时序常数：`SR_off={tp['SR_off_s']} s`、`SR_on={tp['SR_on_s']} s`、`t_dead={tp['t_dead_s']} s`、`SR_min={tp['SR_min_s']} s`、`SR_blank={tp['SR_blank_s']} s`。")
    lines.append(f"- 电路规模：组件 {src['circuit']['components']}、连接 {src['circuit']['connections']}；类型计数 `{json.dumps(src['circuit']['type_counts'], ensure_ascii=False)}`；CScript 125 个离散状态；**连续状态维数 U**（结构 JSON 无此字段；`engine.json.count=2018726` 含义未验证，不使用）。")
    sn = src["snubbers"]
    lines.append(
        f"- 吸收支路：`Rsn1={sn['Rsn1_ohm']} Ω`、`Csn1={sn['Csn1_F']} F` → `τ1={sn['tau1_s']} s`（f_c≈{_fmt_num(sn['corner_freq1_Hz']/1e6, 1)} MHz）；"
        f"`Rsn2={sn['Rsn2_ohm']} Ω`、`Csn2={sn['Csn2_F']} F` → `τ2={sn['tau2_s']} s`（f_c≈{_fmt_num(sn['corner_freq2_Hz']/1e6, 1)} MHz）；"
        f"`MaxStep/τ = 336.7 / 243.9`，`Ts/τ = 8.42 / 6.10`；`Lr={src['circuit']['resonant_elements']['Lr_H']} H`、`C_r={src['circuit']['resonant_elements']['C_r_F']} F` → f_r≈{_fmt_num(src['circuit']['resonant_elements']['f_r_Hz']/1e3, 1)} kHz。"
    )
    lines.append("")
    lines.append("## 2. 量化估算（O → I）\n")
    lines.append("### 2.1 步数、tick 与窗口阶段\n")
    lines.append("公式：`N_step_floor = T / MaxStep`（MaxStep=2e-7 s）；`N_tick = T / Ts`（Ts=5e-9 s）；`N_cycle = T·f`（固定频率参照）。`MaxStep/Ts = 40`：每个 MaxStep 上限步长对应 40 个 CScript tick（I）。\n")
    rows = []
    for wid in ("W_0p1ms", "W_0p2ms", "W_0p5ms", "W_1ms", "W_2ms", "REF_5ms", "REF_bus_ramp_end", "REF_watch_step", "REF_watch_steady", "REF_full_0p475s"):
        r = w[wid]
        rows.append([wid, _fmt_num(r["window_s"], 6), _fmt_int(r["ticks_T_over_Ts"]), _fmt_int(r["maxstep_step_floor_T_over_MaxStep"]), _fmt_num(r["cycles_at_fmin"], 1), _fmt_num(r["cycles_at_125k"], 1), _fmt_num(r["cycles_at_fmax"], 1), r["phase_class"], _fmt_num(r["drive_enabled_duration_s"] * 1e3, 3) + " ms"])
    lines.append(_md_table(["ID", "窗口 / s", "tick 数", "MaxStep 步下界", "周期@114.679 kHz", "周期@125 kHz", "周期@155 kHz", "阶段", "驱动使能时长"], rows))
    lines.append("")
    lines.append(f"- 全部计划窗口 0.1/0.2/0.5/1/2 ms 均为 `PRE_DRIVE_BUS_ZERO`：`drive_enabled_any=false`、`bus_ramp_started=false`；即使 2 ms 窗口也仍距 Pdel={tp['Pdel_s']} s 约 {_fmt_num((tp['Pdel_s']-0.002)*1e3, 3)} ms。5 ms 参考窗也仅含 ≤1.777 ms 驱动起点、母线仍未起坡；直到 Bus_Td+Bus_Tr=0.108362857 s 母线才到终值；模型自身观察窗在 0.471/0.474 s（最后 4 ms 约 459–620 个标称周期，最后 1 ms 约 115–155 个）。")
    lines.append("- 完整窗口有效驱动时长 = 0.475−Pdel ≈ 0.471777 s → 标称 54,103–73,125 个周期（f_min–f_max），全窗口 54,472–73,625 个周期；若每周期 4–8 次门极/SR/二极管换流边沿，则约 2.18×10^5–5.89×10^5 个开关边沿事件（I 量级估计；实际频率/事件数 U）。")
    lines.append("")
    lines.append("### 2.2 实测基线与固定开销 F 情景\n")
    lines.append(f"- v017 观测：0.2 ms = 40,000 tick / 1,000 MaxStep 步下界 / 15.895 s → tick 吞吐 {cost['v017_tick_throughput_tick_per_s']:,} tick/s、{cost['v017_step_throughput_step_per_s']} 步/s；含固定开销的每 tick 成本上界 {cost['implied_tick_cost_full_window_upper_us']} µs、每步上界 {cost['implied_maxstep_step_cost_full_window_upper_ms']} ms。")
    lines.append("- 模型：`t_sim(T;F)=F+(15.895−F)·(T/0.0002)`，F∈[0, 15.895) s 为未知的 `plecs.simulate` 内部固定开销（编译/初始化等）；F=0/2/5/10/15 s 仅为条件情景，不是测量。")
    frows = []
    for F in F_SCENARIOS_S:
        s = cost["F_scenarios"][f"F={F:g}s"]
        frows.append([f"{F:g}", _fmt_num(s["slope_s_per_simulated_s"], 0), _fmt_num(s["implied_tick_cost_us_if_tick_bound"], 1), _fmt_num(s["implied_maxstep_step_cost_ms_if_step_bound"], 3), _fmt_num(s["simulate_s"]["0.0001s"]), _fmt_num(s["simulate_s"]["0.0005s"]), _fmt_num(s["simulate_s"]["0.001s"]), _fmt_num(s["simulate_s"]["0.002s"]), _fmt_num(s["simulate_s"]["0.475s"]), _fmt_num(s["full_window_h"], 3)])
    lines.append("")
    lines.append(_md_table(["F / s", "斜率 s/s", "每 tick µs（若 tick 主导）", "每步 ms（若步主导）", "0.1 ms 预计 / s", "0.5 ms", "1 ms", "2 ms", "0.475 s", "0.475 s / h"], frows))
    lines.append("")
    lines.append(f"- 完整窗口线性外推区间：**{_fmt_num(cost['full_window_estimate_s_range'][0])}–{_fmt_num(cost['full_window_estimate_s_range'][1])} s**（{_fmt_num(cost['full_window_estimate_h_range'][0])}–{_fmt_num(cost['full_window_estimate_h_range'][1])} h；含 wall 固定开销 1.148 s 为 {_fmt_num(cost['full_window_with_wall_overhead_s_range'][0])}–{_fmt_num(cost['full_window_with_wall_overhead_s_range'][1])} s）。")
    lines.append(f"- 600 s 阈值：`F ≥ {cost['full_window_le_600s_requires_F_ge_s']} s`（{_fmt_num(cost['full_window_le_600s_requires_F_ge_fraction_of_simulate']*100, 2)}% 的 v017 simulate 时间）。只有固定开销占绝对主导、边际成本极低时才可能 600 s 内完成；否则线性外推超过 600 s（与 v016 600 s 失败一致）。")
    lines.append("- 0.2 ms 返回信号近似静态（见 §4）提示 F 可能不小，但也可能 15.895 s 是每 tick 处理/调度成本；仅靠 0.1 ms 或消融可区分。")
    lines.append("- v017 与 v016（600 s 失败）是不同模型设置/窗口下的记录：v016 说明完整窗口 95M tick 在 600 s 内未完成（平均吞吐 <158,333 tick/s 或连续求解器单独占满 600 s）；不能把 0.2 ms 吞吐直接当作完整窗口吞吐。")
    lines.append("")
    lines.append("### 2.3 参数敏感性（对步数/时间的量化影响）\n")
    for item in artifact["parameter_sensitivity"]:
        lines.append(f"**{item['id']} — {item['parameter']}**\n")
        lines.append(f"- {item['time_effect']}")
        if item.get("deterministic_counts"):
            dc = item["deterministic_counts"]
            lines.append(f"- 确定性计数：`{json.dumps(dc, ensure_ascii=False)}`")
        for ab in item.get("ablations", []):
            lines.append(f"- 消融 `{ab['id']}`：`{json.dumps({k: v for k, v in ab.items() if k not in ('semantic_caveat', 'timings_below_or_near_new_tick_s')}, ensure_ascii=False)}`；语义注意：{ab.get('semantic_caveat', ab.get('reason', ''))}")
        lines.append("")
    lines.append("## 3. 输出采样、混叠与稳态数据可得性（O 脚本限制 → I 计算）\n")
    lines.append("- 脚本限制（O，`scripts/run_plecs_llc_sim.py`）：`--output-samples` 2..5000（默认 1001）；紧凑 CSV 上限 2000 行（超出均匀抽样）；`OutputFormat=Plain` 无信号名；原始响应上限 64 MB；紧凑 CSV 只写 `.9g` 格式并仅当 <150,000 B 才保留。")
    rows = []
    for N in (1001, 5000):
        for label in ("0.1ms", "0.2ms", "0.5ms", "1ms", "2ms", "5ms", "0.475s"):
            c = next(x for x in artifact["output_sampling"]["cases"] if x["samples"] == N and x["window_label"] == label)
            rows.append([N, label, _fmt_num(c["dt_s"], 4) + " s", _fmt_num(c["samples_per_cycle_at_fmin"], 2), _fmt_num(c["samples_per_cycle_at_fmax"], 2)])
    lines.append("")
    lines.append(_md_table(["输出点数", "窗口", "dt_out", "点/周期 @114.679 kHz", "点/周期 @155 kHz"], rows))
    lines.append("")
    lines.append("- 关键结论：完整 0.475 s 用 1001 点 dt=475 µs（约每 54–74 个周期 1 点）；用满 5000 点 dt=95 µs（约每 11–15 个周期 1 点）。**完整窗口 RPC 输出无法分辨开关纹波、SR 时序、THD 或逐周期损耗**；要满足 G3/G5 需要密集的稳态子窗口（例如 ≤~250 ns 间隔，约每周期 ≥32 点）或 PLECS 日志/Scope 文件导出，且当前脚本不支持按偏移起点采样（`OutputTimes` 从 StartTime=0 到 TimeSpan），因此必须靠长跑到稳态后在末端密集输出，或新批准另一套采集方案。")
    lines.append("- 预驱动窗口无开关（I），1001 点足以测耗时缩放；固定 1001 点使各窗口 RPC 载荷一致，但输出间隔随窗口变化（0.1 ms→100 ns，2 ms→2 µs）；若怀疑输出插值成本，可在获批后用 5000 点做一次对照。")
    lines.append("")
    lines.append("## 4. v017 返回信号观察与信号映射（G1）\n")
    lines.append(f"- O：53 列全部按位置命名 `signal_1..signal_53`；{sig['constant_zero_count']} 列恒 0；恒非零 {len(sig['constant_nonzero'])} 列 {[(x['signal'], x['value']) for x in sig['constant_nonzero']]}；{sig['stepped_signals_count']} 列仅在索引 0→1（t=0→2e-7 s）发生一次跳变后恒定：")
    for s in sig["stepped_signals"]:
        lines.append(f"  - `{s['signal']}`：{s['start']!r} → {s['end']!r}（peak_index={s['peak_index']}, peak_time={s['peak_time_s']} s）")
    lines.append(f"- O：时间轴 0..0.0002 s，步长 min `{sig['time_step_min_s']!r}` s / max `{sig['time_step_max_s']!r}` s（即 OutputTimes 网格，不是内部求解步）；{sig['time_finite_count']}/{sig['samples']} 有限、单调非降={_fmt_num(sig['time_monotonic_non_decreasing'])}；窗口内无周期开关纹波。")
    lines.append("- I（仅线索，**不是映射**，不得据此赋物理量）：12 个 Measurements 探针 + Startup_SR 34 宽输出端口 + 7 个 ThermalInputs 探针 = 53，与返回列数相等，但静态 JSON 无法确认 PLECS 终端顺序/连接对应；数值巧合：`signal_19` 终值 `12.109182537414966` 与解析 `V_set` 完全相等；`signal_17` 初值 `1.55` 与 `f_max/1e5` 相等，其终值 ×1e5≈207,363.87 Hz（Ctl=0 分支 F 先限幅到 P(87)=BMhi=350 kHz 再进入下一 tick，可能合理但未证实）；`999.0` 与 `StartFcn` 哨兵 `S(73)=S(77)=S(82)=999` 及 `I_cut=999` 相同；`323` 与 `Rmx=323` 数值巧合。以上仅用于指导 G1 向模型作者核对，**不构成映射**。")
    lines.append("- G1 需要的证据：带名称的输出（例如模型作者导出列→信号映射，或获批临时副本加命名探针/输出日志），并用独立不变量验证（母线斜坡列在 t<8.522857 ms 应为 0；门极列在 t<Pdel 应为 0；稳态 REF 应等于 V_set 等）。在 G1 之前不得做任何物理量解释、能量积分或损耗计算。")
    lines.append("")
    lines.append("## 5. 策略 S1–S4（按优先级；全部未执行，live 需用户批准）\n")
    for sid in ("S1_BOUNDED_TIMESPAN", "S4_GUI_MANUAL_TIMING", "S2_ABLATION_TEMP_COPY", "S3_REDUCED_ORDER_BLOCK"):
        s = strategies[sid]
        lines.append(f"### {s['priority']}. {s['id']}（任务项 {s['maps_to_task_item']}，{s['mode']}）\n")
        lines.append(f"**{s['title']}**　状态：`{s['status_at_v018']}`；需批准：{_fmt_num(s['requires_user_approval'])}\n")
        if sid == "S1_BOUNDED_TIMESPAN":
            lines.append(f"- 为什么先做：{s['why_first']}")
            lines.append(f"- 目的：{s['purpose']}")
            lines.append("- 逐窗口顺序与预算：")
            for eid in s["experiments"]:
                e = exps[eid]
                lines.append(f"  - **{eid}**（tier {e['tier']}，{'可选' if e['optional'] else '必做'}）：窗口 {e['window_s']:g} s，{e['output_samples']} 点（dt={_fmt_num(e['output_dt_s'], 5)} s）；预计 simulate {_fmt_num(e['predicted_simulate_s_range'])} s；`--plecs-timeout {e['plecs_timeout_s']:g}`、`--sim-rpc-timeout {e['sim_rpc_timeout_s']:g}`、extended={_fmt_num(e['extended_timeout_flag_required'])}、wrapper cap {e['wrapper_wall_cap_s']:g} s；超时余量 {e['timeout_margin_vs_worst_predicted']}×；准入：{e['admission_rule']}")
                lines.append(f"    - 命令模板（未执行）：`{e['command_template']}`")
            lines.append(f"- 停止规则：{'；'.join(s['stop_rules'])}")
        elif sid == "S4_GUI_MANUAL_TIMING":
            lines.append(f"- 为什么在此：{s['why_here']}")
            lines.append("- 用户手工步骤：")
            for step in s["user_procedure"]:
                lines.append(f"  - {step}")
            lines.append(f"- 可选第二次运行：{s['optional_second_run']['description']}（标签 `{s['optional_second_run']['label']}`）")
            lines.append(f"- 预算：{json.dumps(s['budget'], ensure_ascii=False)}")
            lines.append(f"- 安全约束：{'；'.join(s['safety_constraints'])}")
        elif sid == "S2_ABLATION_TEMP_COPY":
            lines.append(f"- 为什么在此：{s['why_here']}")
            lines.append(f"- 目的：{s['purpose']}")
            lines.append("- 单变量规则：")
            for rule in s["single_variable_rules"]:
                lines.append(f"  - {rule}")
            lines.append("- 变体与预算：")
            for eid in s["experiments"]:
                e = exps[eid]
                v = e["variant"] or {}
                lines.append(f"  - **{eid}**（{e['tier']}，{'可选' if e['optional'] else '核心'}）：{v.get('mutation', 'semantic-identical repeat (unique Name rename only)')}；预计 simulate {_fmt_num(e['predicted_simulate_s_range'])} s；PLECS {e['plecs_timeout_s']:g} s / socket {e['sim_rpc_timeout_s']:g} s / wrapper {e['wrapper_wall_cap_s']:g} s；准入：{e['admission_rule']}")
            lines.append(f"- 判定启发式（规划用，非统计检验）：`{json.dumps(s['decision_heuristics'], ensure_ascii=False)}`")
            lines.append("- 暂缓变体：")
            for dv in s["deferred_variants"]:
                lines.append(f"  - `{dv['id']}`（{dv['status']}）：{dv['mutation']} — {dv['reason']}")
        elif sid == "S3_REDUCED_ORDER_BLOCK":
            lines.append(f"- 为什么在此：{s['why_here']}")
            for wp in s["work_packages"]:
                lines.append(f"- **{wp['id']} — {wp['title']}**")
                lines.append(f"  - 已有输入：{'；'.join(wp['inputs_available'])}")
                lines.append(f"  - 需要的外部输入：{'；'.join(wp['external_inputs_required'])}")
                if wp.get("checks"):
                    lines.append(f"  - 检查项：{'；'.join(wp['checks'])}")
                lines.append(f"  - 标签：`{wp['label']}`；预算：{wp['budget']}；能证明：{wp['can_prove']}")
        lines.append(f"- 能证明：{_join_text(s['can_prove'])}")
        lines.append(f"- 不能证明：{_join_text(s['cannot_prove'])}\n")
    lines.append("## 6. 每次 live 实验的用户批准清单与预算表\n")
    lines.append("### 6.1 逐实验清单（每次 RPC/GUI 运行逐项确认）\n")
    for c in artifact["live_approval"]["per_experiment_checklist"]:
        lines.append(f"- [ ] **{c['id']}** {c['item']}")
    lines.append("")
    lines.append("### 6.2 批量批准策略\n")
    for k, v in artifact["live_approval"]["batch_approval_policy"].items():
        lines.append(f"- **{k}**：{v}")
    lines.append("")
    lines.append("### 6.3 预算表（仅计划；全部未执行）\n")
    brows = []
    for r in artifact["budget_table"]["rows"]:
        brows.append([r["experiment_id"], _fmt_num(r["window_s"] * 1000, 3) + " ms", _fmt_num(r["predicted_simulate_s_range"]), _fmt_int(r["plecs_timeout_s"]), _fmt_int(r["sim_rpc_timeout_s"]), _fmt_num(r["extended_timeout_flag_required"]), _fmt_int(r["wrapper_wall_cap_s"]), _fmt_num(r["timeout_margin_vs_worst_predicted"], 2), r["max_rpc_calls"], "yes" if r["requires_user_approval"] else "no"])
    lines.append(_md_table(["实验", "窗口", "预计 simulate / s", "PLECS Timeout / s", "Socket / s", "extended", "Wrapper cap / s", "余量", "RPC 上限", "需批准"], brows))
    lines.append("")
    lines.append("### 6.4 汇总预算\n")
    for k, v in artifact["budget_table"]["totals"].items():
        lines.append(f"- `{k}`：{json.dumps(v, ensure_ascii=False)}")
    lines.append("")
    lines.append("### 6.5 禁止项\n")
    for p in artifact["live_approval"]["prohibitions"]:
        lines.append(f"- {p}")
    lines.append("")
    lines.append("## 7. 进入“完整窗口/稳态/收敛”前的先决门禁（全部当前 UNVERIFIED/未满足）\n")
    for g in artifact["preconditions"]["gates"]:
        lines.append(f"### {g['id']} — {g['title']}\n")
        lines.append(f"- 状态：**{g['current_status']}**；适用于：{'、'.join(g['required_for'])}")
        lines.append("- 要求：")
        for req in g["requirement"]:
            lines.append(f"  - {req}")
        lines.append("- 当前证据（O/I）：")
        for evd in g["current_evidence"]:
            lines.append(f"  - {evd}")
        if "how_to_satisfy" in g:
            lines.append(f"- 如何满足：{'；'.join(g['how_to_satisfy'])}")
        lines.append("")
    lines.append(f"**完整窗口判定**：{artifact['preconditions']['full_window_verdict']}\n")
    lines.append(f"**条件性门禁组合**：`{json.dumps(artifact['preconditions']['conditional_gate_summary'], ensure_ascii=False)}`\n")
    lines.append("## 8. 离线 dummy 预检（无 RPC）\n")
    dp = artifact["offline_dummy_preflight"]
    lines.append(f"- {dp['description']}")
    lines.append(f"- 计划记录 {dp['planned_count']} 条：通过校验 {dp['planned_passed_validation']} 条，未通过 {dp['planned_failed_validation']} 条。{dp['note']}")
    for rec in dp["records"]:
        lines.append(f"  - `{rec['experiment_id']}`：`{rec['dummy_status']}`，rpc_attempted={_fmt_num(rec['rpc_attempted'])}，validator_ok={_fmt_num(rec['validator_ok_for_post_approval_execution'])}，violations={rec['validator_violations']}")
    lines.append("")
    lines.append("## 9. 限制与未验证项（U）\n")
    for i, lim in enumerate(artifact["limitations"], 1):
        lines.append(f"{i}. {lim}")
    lines.append("")
    lines.append("## 10. 复现（只读/离线）\n")
    lines.append("```powershell")
    lines.append("python scripts/plecs_runtime_strategy_v018.py")
    lines.append("python -m unittest tests.test_plecs_runtime_strategy_v018 -v")
    lines.append("```")
    lines.append("")
    lines.append("脚本只读取 `evidence_inputs` 列出的仓库内只读文件并做哈希核对，不导入 socket/xmlrpc/http/subprocess/winreg 等模块，不访问 127.0.0.1:1080，不打开 `.plecs` 文件，不调用任何 RPC 或进程。")
    lines.append("")
    lines.append("## 11. 参考文档\n")
    lines.append("- `docs/research/plecs_runtime_diagnosis_v017.md`（v017 只读超时诊断；三次失败尝试、Step/Tick 下界、P1–P5 初版）")
    lines.append("- `docs/research/plecs_llc_local_attempt_v017.md`（v017 0.2 ms 有界局部窗口真实返回记录）")
    lines.append("- `docs/research/plecs_llc_long_attempt_v016.md`（v016 600 s 有界长预算失败与 TimeSpan 字段修订）")
    lines.append("- `artifacts/plecs_live/llc_sim_run_local_v017.json`、`artifacts/plecs_live/llc_sim_local_summary_v017.json`、`artifacts/plecs_live/llc16k_waveforms_local_v017.csv`")
    lines.append("- `artifacts/plecs_live/llc_sim_run_long_v016.json`、`artifacts/plecs_live/llc_sim_run_v015.json`、`artifacts/plecs_live/llc_sim_run_partial_v015.json`")
    lines.append("- `artifacts/plecs_llc16k_structure.json`、`scripts/run_plecs_llc_sim.py`")
    lines.append("")
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Offline V0.1.8 PLECS LLC16K runtime strategy estimator (planning only; no RPC/PLECS).")
    parser.add_argument("--output-json", type=Path, default=None, help=f"JSON output path (default: {JSON_REL} under repo root)")
    parser.add_argument("--output-md", type=Path, default=None, help=f"artifact Markdown path (default: {MD_REL})")
    parser.add_argument("--docs-md", type=Path, default=None, help=f"research Markdown path (default: {DOC_REL})")
    parser.add_argument("--quiet", action="store_true", help="do not print a console summary")
    return parser


def main(argv: Sequence[str] | None = None, root: Path = ROOT) -> int:
    args = build_parser().parse_args(argv)
    out_json = args.output_json if args.output_json is not None else root / JSON_REL
    out_md = args.output_md if args.output_md is not None else root / MD_REL
    docs_md = args.docs_md if args.docs_md is not None else root / DOC_REL
    artifact = build_artifact(root)
    json_text = json.dumps(artifact, ensure_ascii=False, indent=1) + "\n"
    json_bytes = len(json_text.encode("utf-8"))
    if json_bytes >= JSON_MAX_BYTES:
        raise RuntimeError(f"runtime strategy JSON too large: {json_bytes} bytes (limit {JSON_MAX_BYTES})")
    md_text = render_artifact_md(artifact)
    doc_text = render_research_doc(artifact)
    _write_text_atomic(out_json, json_text)
    _write_text_atomic(out_md, md_text)
    _write_text_atomic(docs_md, doc_text)
    if not args.quiet:
        print(f"wrote {out_json} ({json_bytes} bytes)")
        print(f"wrote {out_md} ({len(md_text.encode('utf-8'))} bytes)")
        print(f"wrote {docs_md} ({len(doc_text.encode('utf-8'))} bytes)")
        print("status=UNVERIFIED_PLANNING_ONLY planning_only=true live_simulation_executed=false rpc_called=false hardware_release=NOT_RELEASED")
        print(f"dummy_preflight: {artifact['offline_dummy_preflight']['planned_passed_validation']}/{artifact['offline_dummy_preflight']['planned_count']} planned records passed offline validation")
    return 0


if __name__ == "__main__":
    sys.exit(main())
