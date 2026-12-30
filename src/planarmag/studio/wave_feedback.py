"""Read back the R1.6K LLC hot window and bind its *three* winding currents.

Only the model in the PM020 receipt is supported. Flux/thermal qualification,
startup and other turn ratios require their own runs. All loss terms are SI.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import numpy as np

from planarmag.solvers.dowell.engine import foil_layer_loss
from planarmag.studio import plecs_cosim as pc
from planarmag.studio.design_state import copper_rho


DEFAULT_RUN = pc.PROJECT_ROOT / "artifacts/v1_studio/round2/plecs_20plus20"
PM020 = pc.PROJECT_ROOT / pc.RUN_REL
RECEIPT_SHA256 = "fa61e6c7316e25b47c2a17a2d8f75b46af5875c5d515a36247901387cf99712a"
TURNS_MEMBER = "T1_EF32/turns.json"
TURNS_SHA256 = "d3412a2bad47c2e5149cc4c633bbeb100805e5e2ba54dae0f1bfdf849519b8b9"
# Currents in the common MMF convention. T1's secondary reference directions
# are opposite: Ip = Ir - Im = Ia/na3 - Ib/nb3. R_wp carries Ir, not Ip.
BRANCH = {"P1": "Ir_A", "S1": "Ia_A", "S2": "Ib_A", "P2": "Ir_A"}
DIRECTION = {"P1": 1, "S1": -1, "S2": 1, "P2": 1}
TURNS = {"P1": 4, "S1": 4, "S2": 4, "P2": 5}


def r16k_project() -> dict:
    """Electrical port reference only. The physical T1 is a bobbin-wound EF32."""
    return {
        "schema_version": "1.0.0", "id": "R1.6K-eqA48_5-T1", "hardware": pc.HARDWARE,
        "topology": "LLC", "primary_bridge": "half_bridge", "input_voltage_v": 48,
        "output_voltage_v": 12, "output_power_w": 100,
        "core": {"shape": "EF32", "material": "N87", "gap_m": 0.001},
        "winding": {
            "primary_turns": 9, "primary_turns_total": 9,
            "secondary_turns": 8, "secondary_turns_total": 8, "secondary_turns_per_half": 4,
            "primary_series_parallel": "series", "secondary_series_parallel": "series",
            "parallel_primary": 1, "parallel_secondary": 1,
            "center_tap": True, "rectifier": "center_tapped_sr",
            "sequence": "PSSP", "layer_sequence": "PSSP", "layers": 4, "layer_count": 4,
            "turns_per_layer": dict(TURNS), "current_direction": dict(DIRECTION),
        },
        "plecs": {
            "model_sha256": pc.EXPECTED_MODEL_SHA256, "case": "eqA48_5",
            "scope": "R1.6K T1 three-winding port analysis, 9:4:4. Secondary total is end-to-end.",
            "terminals": {"P": [1, 7], "A": [14, 11], "B": [10, 8], "VOUT": [11, 10]},
            "sources_sha256": {
                "02_Maxwell/磁件设计与验收.md": "37993a64d51fd4c33b0e74dddd5b52e3be7a62faf758139f3cc46d9707fb0706",
                "04_PLECS/三绕组映射.json": "5a2f85a173668d338377cd5c7348dc9a2c682a26980e500ebcf9480314ccc6ca",
            },
        },
    }


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _digest(data: dict) -> str:
    return _sha(json.dumps(data, sort_keys=True, allow_nan=False).encode())


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _read_run(folder: Path):
    # The receipt pins the model, the 48 V seed overrides and the earlier
    # 16-cycle reference even when the external R1.6K project is offline.
    receipt = (PM020 / "receipt.json").read_bytes()
    _require(_sha(receipt) == RECEIPT_SHA256, "PM020 receipt hash mismatch")
    files = json.loads(receipt)["files"]
    rpc_raw = (PM020 / "rpc.json").read_bytes()
    _require(_sha(rpc_raw) == files["rpc.json"], "PM020 RPC hash mismatch")
    ref = json.loads(rpc_raw)
    name = ref["name"] + ".plecs"
    model = (PM020 / name).read_bytes()
    _require(_sha(model) == files[name], "PM020 .plecs hash mismatch")
    params = pc._parse_model_params_from_text(model.decode("utf8"))
    params.update(ref["params"])
    wave = (folder / "wave.npz").read_bytes()
    run_rpc = (folder / "rpc.json").read_bytes()
    rpc = json.loads(run_rpc)
    hashes = {"wave.npz": _sha(wave), "rpc.json": _sha(run_rpc), "PM020/receipt.json": RECEIPT_SHA256}
    _require([c["method"] for c in rpc["calls"]] == ["plecs.load", "plecs.simulate", "plecs.close"]
             and all(c["status"] == "VERIFIED_LIVE" for c in rpc["calls"]), "RPC order or status")
    if rpc == ref:
        _require(hashes["wave.npz"] == files["wave.npz"], "PM020 waveform hash mismatch")
        start, end, count = ref["output_times_s"]
        cycles = 16
    else:
        raw = (folder / "result.json").read_bytes()
        hashes["result.json"] = _sha(raw)
        result = json.loads(raw)
        _require(result["schema_version"] == pc.RUN_SCHEMA and result["status"] == "WAVEFORM_RETURNED"
                 and result["live_simulation_executed"] is True and result["rpc_called"] is True
                 and result["acceptance"]["status"] == "PASS_20PLUS20_HOT_START_NUMERICS_ONLY",
                 "Studio live run or 20+20 acceptance missing")
        _require(result["run_id"] == rpc["run_id"] and result["plan_hash"] == rpc["plan_hash"]
                 and all(c["called"] is True and c["verified_live"] is True for c in rpc["calls"])
                 and rpc["calls"][1]["params_summary"]["model"] == result["temp_copy"]["temp_model_name"]
                 and result["calls"] == rpc["calls"] and result["spec_summary"]["case"] == ref["case"],
                 "RPC and result come from different runs")
        source = result["source_model"]
        _require(source["sha256_before"] == source["sha256_after"] == pc.EXPECTED_MODEL_SHA256
                 and result["temp_copy"]["restored_source_sha256"] == pc.EXPECTED_MODEL_SHA256
                 and result["seed"]["sha256_actual"] == pc.EXPECTED_SEED_SHA256
                 and rpc["options_summary"]["ModelVars"] == ref["params"], "R1.6K model or hot-start seed mismatch")
        _require(hashes["wave.npz"] == result["waveform"]["sha256"], "Studio waveform hash mismatch")
        copy_info = result["temp_copy"]
        if "saved_input" in copy_info:
            saved = copy_info["saved_input"]
            _require(re.fullmatch(r"PM020_STEADY_[a-f0-9]{12}\.plecs", saved)
                     and saved == copy_info["temp_model_name"] + ".plecs", "Solver input name mismatch")
            model_copy = (folder / saved).read_bytes()
            hashes[saved] = _sha(model_copy)
            restored = model_copy.replace(f'"{copy_info["temp_model_name"]}"'.encode(),
                                          f'"{copy_info["source_model_name"]}"'.encode(), 1)
            _require(hashes[saved] == copy_info["copy_sha256"] and _sha(restored) == pc.EXPECTED_MODEL_SHA256,
                     "Solver input hash mismatch")
        grid = rpc["options_summary"]["SolverOpts"]
        start, end = grid["OutputTimes_first_s"], grid["OutputTimes_last_s"]
        count = grid["OutputTimes_count"]
        _require(end == grid["TimeSpan"] == ref["duration_s"], "Simulation time mismatch")
        cycles = 40
    with np.load(BytesIO(wave), allow_pickle=False) as arrays:
        t, values = arrays["t"], arrays["values"]
    _require(t.shape == (count,) and values.shape == (count, 53) and np.isfinite(values).all()
             and np.allclose(t, np.linspace(start, end, count), rtol=0, atol=1e-12)
             and np.all(np.diff(t) > 0), "Expected a finite, increasing 53-column eqA48_5 waveform")
    return t, values, params, cycles, hashes


def _power_budget(raw, duration, params):
    """Use the PM020 column mapping and the actual integer-window endpoints."""
    def mean_square(col):
        return float(np.mean(raw[col - 1, :-1] ** 2))

    # Each row is the one-based PLECS signal number, matching llc_window.py.
    loss = {
        "inlet": params["Rfeed"] * mean_square(47), "bus_bleed": mean_square(48) / 21000,
        "primary": params["R_wp"] * mean_square(1),
        "secondary_a": params["R_ws"] * mean_square(7), "secondary_b": params["R_ws"] * mean_square(8),
        "output_link": params["Rpath"] * mean_square(53), "bleed": mean_square(3) / params["Rbleed"],
        "output_esr": params["ESR"] * mean_square(49) + (params["Rdamp"] + params["ESRdam"]) * mean_square(50),
    }
    terms = {1: params["L_ext"] + params["Lp3"] + params["L_stray"], 2: params["Lmag3"],
             4: params["C_r"], 5: params["C_pole"], 7: params["La3"], 8: params["Lb3"],
             48: params["Cbus"], 51: params["Cdam"]}
    ends = raw[:, [0, -1]]
    energy = sum(0.5 * k * ends[col - 1] ** 2 for col, k in terms.items())
    energy += 0.5 * params["C_o"] * (ends[2] - params["ESR"] * ends[48]) ** 2
    return loss, float((energy[1] - energy[0]) / duration)


def _window(folder: Path) -> dict:
    t, values, params, cycles, hashes = _read_run(folder)
    result = pc.validate_waveform_arrays(t, values, params=params, cycles=cycles,
                                         samples_per_cycle=256, max_harmonic=31)
    _require(result["cycles_used"] == cycles and result["half_window_check"] == "PASS"
             and result["max_half_window_drift_pct"] < 1, "Window inactive, too short or drift >= 1%")
    if cycles == 40:
        _require(result["task_20plus20_status"] == "PASS", "Failed 20+20 steady-state check")
    edges = result["selected_edge_times_s"]
    hz = result["frequency_hz"]
    native = values[(t >= edges[0]) & (t <= edges[-1])]
    _require(params["f_min"] <= hz <= params["f_max"] and np.max(abs(np.diff(edges) * hz - 1)) < 0.02
             and np.max(np.diff(t)) * 256 <= min(np.diff(edges))
             and math.isclose(hz, float(native[:, 16].mean()) * 1e5, rel_tol=0.01), "Switching frequency or grid")
    _require(not np.any(native[:, 17]) and not np.any(native[:, 12] * native[:, 13] > 0.01)
             and not np.any(native[:, 14] * native[:, 15] > 0.01), "Trip or overlapping gate signals")
    power = result["power"]
    _require(power["pin_w"] >= power["pout_w"] > 0 and abs(power["pout_w"] - 100) <= 0.2
             and min(power["t1_in_w"], power["t1_out_w"]) > 0 and power["t1_balance_fraction"] <= 0.03
             and result["kcl"]["fraction"] <= 0.02, "Power, load or transformer KCL mismatch")
    grid = np.linspace(edges[0], edges[-1], 256 * cycles + 1)
    raw = np.array([np.interp(grid, t, v) for v in values.T])
    loss, stored = _power_budget(raw, edges[-1] - edges[0], params)
    residual = power["pin_w"] - power["pout_w"] - sum(loss.values()) - stored
    _require(abs(residual) <= 0.03 * power["pin_w"], "Unallocated power exceeds 3% of input power")
    _require(np.linalg.norm(raw[8] + raw[46]) <= 0.02 * np.linalg.norm(raw[8]), "Input current KCL")
    spectra = {}
    for name in ("Ir_A", "Ia_A", "Ib_A", "Ip_A", "Im_A"):
        data = result["harmonics"]["signals"][name]
        orders = [data["fundamental"], *data["orders"]]
        _require(data["rms"] > 0 and data["parseval_rel_error"] < 1e-9, f"{name} Parseval or inactive")
        retained = data["dc"] ** 2 + sum(o["rms_a"] ** 2 for o in orders)
        tail = max(0.0, data["rms"] ** 2 - retained)
        _require(tail < 0.01 * data["rms"] ** 2, f"{name} spectral residual exceeds 1% of mean square")
        spectra[name] = {
            "rms_a": data["rms"], "dc_a": data["dc"], "tail_a2": tail,
            "thd_2_31": data["thd_2_to_k"], "parseval_error": data["parseval_rel_error"],
            "complex_rms_a": [[o["complex_rms"]["re"], o["complex_rms"]["im"]] for o in orders],
        }
    # Reconstruct each constant-resistance branch independently of its time
    # average. The two rectified secondary currents have large DC components.
    branches = {}
    for key, channel, resistance in (("primary", "Ir_A", params["R_wp"]),
                                     ("secondary_a", "Ia_A", params["R_ws"]),
                                     ("secondary_b", "Ib_A", params["R_ws"])):
        spectrum = spectra[channel]
        terms = [resistance * spectrum["dc_a"] ** 2]
        terms.extend(resistance * abs(complex(*value)) ** 2 for value in spectrum["complex_rms_a"])
        tail_w = resistance * spectrum["tail_a2"]
        total = sum(terms) + tail_w
        _require(math.isclose(loss[key], total, rel_tol=1e-10), f"{channel} resistor power mismatch")
        branches[key] = {"channel": channel, "resistance_ohm": resistance,
                         "loss_by_order_w": terms, "residual_w": tail_w, "loss_w": total}
    return {
        "status": "PASS_20PLUS20" if cycles == 40 else "PASS_PM020_16_CYCLES_ONLY",
        "resistor_spectrum": branches,
        "cycles": cycles, "complete_cycles": result["available_complete_cycles"], "frequency_hz": hz,
        "window": result["resampled_window"], "phase_reference_s": edges[0],
        "max_drift_pct": result["max_half_window_drift_pct"], "steady_20plus20": result["task_20plus20_status"],
        "max_20plus20_change_pct": result["task_20plus20"].get("max_change_pct"),
        "currents": spectra, "center_tap_rms_a": float(np.sqrt(np.mean((raw[6, :-1] + raw[7, :-1]) ** 2))),
        "kcl_fraction": result["kcl"]["fraction"], "t1_in_w": power["t1_in_w"], "t1_out_w": power["t1_out_w"],
        "pin_w": power["pin_w"], "pout_w": power["pout_w"], "losses_w": loss,
        "voltages_rms_v": {k: result["signals"][k]["rms"] for k in ("Vp_V", "Va_V", "Vb_V", "Vload_V")},
        "winding_resistors_w": loss["primary"] + loss["secondary_a"] + loss["secondary_b"],
        "delta_energy_over_time_w": stored, "unallocated_w": residual,
        "unallocated_fraction": residual / power["pin_w"], "effective_ratios": [params["na3"], params["nb3"]],
        "source_sha256": hashes, "model_sha256": pc.EXPECTED_MODEL_SHA256, "case": "eqA48_5",
        "scope": "Hot-start numerical window. T1 power/KCL are model identities. Unallocated power is a residual.",
        "mapping": "Ir through R_wp, Ip=Ir-Im, Ia through RwA 3→4, Ib through RwB 6→5. Harmonic index 0 is order 1.",
        "loss_policy": "Replace R_wp and R_ws losses when postprocessing. No addition to the existing budget.",
    }


def _mismatches(project: dict) -> list[str]:
    mismatch = []
    ref = r16k_project()
    for name in ("topology", "primary_bridge", "input_voltage_v", "output_voltage_v", "output_power_w"):
        if project.get(name) != ref[name]:
            mismatch.append(f"{name} expected {ref[name]}")
    for group in ("winding", "plecs", "core"):
        actual = project.get(group) or {}
        for name, expected in ref[group].items():
            if name not in ("sources_sha256", "scope") and actual.get(name) != expected:
                mismatch.append(f"{group}.{name} expected {expected}")
    return mismatch


def apply_waveform(project: dict, run_dir: str | Path | None = None) -> dict:
    """Bind an offline R1.6K run to matching ports on a copy; reject stale evidence."""
    folder = DEFAULT_RUN if run_dir is None else Path(run_dir)
    result = {"schema_version": "1.0.0", "ok": False, "status": "BLOCKED", "project": None,
              "window": None, "run_dir": str(folder), "reasons": [], "hardware": pc.HARDWARE}
    try:
        window = _window(folder)
        result["window"] = window
        result["reasons"] = _mismatches(project)
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, BadZipFile, EOFError) as exc:
        result["reasons"] = [f"{type(exc).__name__}: {exc}"]
        return result
    if result["reasons"]:
        return result
    updated = copy.deepcopy(project)
    updated["frequency_hz"] = updated["switching_frequency_hz"] = window["frequency_hz"]
    updated["hardware"] = pc.HARDWARE
    winding = updated["winding"]
    winding["primary_current_rms_a"] = window["currents"]["Ir_A"]["rms_a"]
    winding["secondary_current_rms_a"] = window["center_tap_rms_a"]
    winding["layer_currents_a"] = {name: window["currents"][key]["rms_a"] for name, key in BRANCH.items()}
    updated["waveform_feedback"] = {"window": copy.deepcopy(window), "window_sha256": _digest(window)}
    result.update(ok=True, status="APPLIED_TO_R16K_PORTS", project=updated)
    return result


def _bound_window(project: dict) -> dict:
    winding = project["winding"]
    feedback = project["waveform_feedback"]
    window = feedback["window"]
    _require(_digest(window) == feedback["window_sha256"] and not _mismatches(project), "Stale waveform or port assignment")
    hz = window["frequency_hz"]
    _require(hz == project["frequency_hz"] == project["switching_frequency_hz"], "Stale frequency")
    _require(window["currents"]["Ir_A"]["rms_a"] == winding["primary_current_rms_a"]
             and window["center_tap_rms_a"] == winding["secondary_current_rms_a"], "Stale port RMS")
    for name, channel in BRANCH.items():
        _require(winding["layer_currents_a"][name] == window["currents"][channel]["rms_a"],
                 f"Stale layer RMS: {name}")
    return window


def r16k_square_reference(project: dict, *, sigma_s_m: float, temperature_c: float,
                          archive: str | Path | None = None) -> dict:
    """Integrate the 17 original Maxwell square turns with the hot-start branch RMS.

    These are stranded magnetostatic conductors. The equivalent full-section
    Rdc is a sensitivity reference. Actual strand fill, leads and AC losses
    require independent inputs. The caller supplies conductivity at 20 °C.
    """
    report = {"ok": False, "status": "BLOCKED", "hardware": pc.HARDWARE}
    try:
        window = _bound_window(project)
        if archive is None:
            model = pc._default_model_path()
            _require(model is not None, "R1.6K source not found")
            archive = model.parents[1] / "02_Maxwell" / "R16_T1_L1_Maxwell_2026R1.zip"
        with ZipFile(archive) as src:
            _require(src.getinfo(TURNS_MEMBER).file_size <= 65536, "T1 turns file too large")
            raw = src.read(TURNS_MEMBER)
        _require(_sha(raw) == TURNS_SHA256, "T1 turns hash mismatch")
        _require(type(sigma_s_m) in (int, float) and math.isfinite(sigma_s_m) and sigma_s_m > 0, "Conductivity")
        rho = copper_rho({"sigma_s_m": sigma_s_m}, temperature_c)
        turns = json.loads(raw)
        groups = {"Pri": "primary", "SecA": "secondary_a", "SecB": "secondary_b"}
        rows = []
        for turn in turns:
            length_mm = turn["length_mm"]
            square = turn["square_mm"]
            centerline_mm = 4 * (turn["x_inner_mm"] + turn["y_inner_mm"] + square)
            _require(math.isclose(centerline_mm, length_mm, rel_tol=1e-10), "T1 centerline mismatch")
            branch = groups[turn["group"]]
            channel = window["resistor_spectrum"][branch]["channel"]
            rms = window["currents"][channel]["rms_a"]
            rdc = rho * length_mm * 1e-3 / (square * 1e-3) ** 2
            rows.append(dict(turn, branch=branch, channel=channel, current_rms_a=rms,
                             rdc_ohm=rdc, p_rms_dc_w=rdc * rms**2))
        branches = {}
        for key in groups.values():
            members = [row for row in rows if row["branch"] == key]
            rdc = sum(row["rdc_ohm"] for row in members)
            ref = window["resistor_spectrum"][key]
            scale = rdc / ref["resistance_ohm"]
            by_order = [p * scale for p in ref["loss_by_order_w"]]
            tail = ref["residual_w"] * scale
            total = sum(row["p_rms_dc_w"] for row in members)
            _require(math.isclose(sum(by_order) + tail, total, rel_tol=1e-10), "T1 loss spectrum mismatch")
            branches[key] = {"turn_count": len(members), "length_mm": sum(row["length_mm"] for row in members),
                             "rdc_ohm": rdc, "p_rms_dc_w": total, "loss_by_order_w": by_order,
                             "residual_w": tail, "plecs_resistor_ohm": ref["resistance_ohm"],
                             "plecs_resistor_w": ref["loss_w"]}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, BadZipFile, EOFError) as exc:
        return dict(report, reason=f"{type(exc).__name__}: {exc}")
    return {
        "ok": True, "status": "EQUIVALENT_SECTION_RDC_ONLY", "hardware": pc.HARDWARE,
        "source_sha256": {**window["source_sha256"], TURNS_MEMBER: TURNS_SHA256},
        "archive": str(archive), "turns": rows, "branches": branches,
        "sigma_20_s_m": sigma_s_m, "temperature_c": temperature_c, "rho_ohm_m": rho,
        "frequency_hz": window["frequency_hz"], "cycles": window["cycles"],
        "p_rms_dc_w": sum(b["p_rms_dc_w"] for b in branches.values()),
        "plecs_resistor_w": window["winding_resistors_w"],
        "scope": "Magnetostatic T1 full square cross-section, SecA/SecB interleaved on the same radius. "
                 "Excludes strand fill, lead lengths, skin, proximity and fringing. Rdc assumed for all orders.",
    }


def harmonic_copper(design: dict, temperature_c: float | None = None) -> dict:
    """L1 strip estimate for explicitly supplied foil dimensions and R1.6K currents.

    A row with N coplanar turns is treated as N contiguous strips. Its jump
    in H is N*I/(N*w). As in design_state the two outside MMFs sum to zero.
    Edge, return, gap fringing and terminal loss require a separate field solve.
    """
    project = design["project"]
    winding = project["winding"]
    window = _bound_window(project)
    hz = window["frequency_hz"]
    layers = design["layers"]
    _require([layer["name"] for layer in layers] == list(BRANCH), "Expected inner P, A, B, outer P")
    temp = winding["copper_temperature_c"] if temperature_c is None else temperature_c
    sigma = winding["sigma_s_m"]
    _require(type(sigma) in (int, float) and math.isfinite(sigma) and sigma > 0, "Conductivity")
    rho = copper_rho(winding, temp)
    sheets, rows = [], []
    for layer in layers:
        name = layer["name"]
        spec = window["currents"][BRANCH[name]]
        _require(layer["side"] == name[0] and layer["turns"] == TURNS[name]
                 and layer["direction"] == DIRECTION[name]
                 and layer["current_rms_a"] == winding["layer_currents_a"][name] == spec["rms_a"],
                 f"Stale layer identity or excitation: {name}")
        _require(all(math.isfinite(layer[k]) and layer[k] > 0 for k in ("length_m", "width_m", "thickness_m")),
                 f"Invalid foil geometry: {name}")
        rdc = rho * layer["length_m"] / (layer["thickness_m"] * layer["width_m"])
        sheets.append([DIRECTION[name] * layer["turns"] * complex(*p) for p in spec["complex_rms_a"]])
        rows.append({"name": name, "r_dc_ohm": rdc, "p_dc_w": spec["dc_a"] ** 2 * rdc,
                     "p_tail_floor_w": spec["tail_a2"] * rdc, "p_rms_dc_w": spec["rms_a"] ** 2 * rdc,
                     "p_ac_w": 0.0})
    components = []
    for order, jumps in enumerate(zip(*sheets, strict=True), 1):
        mmf = -sum(jumps) / 2
        power = 0.0
        for row, layer, jump in zip(rows, layers, jumps, strict=True):
            span = layer["turns"] * layer["width_m"]
            per_m = foil_layer_loss(layer["thickness_m"], layer["width_m"], order * hz,
                                    mmf / span, (mmf + jump) / span, rho)
            loss = per_m * layer["length_m"]
            row["p_ac_w"] += loss
            power += loss
            mmf += jump
        components.append({"h": order, "frequency_hz": order * hz, "loss_w": power})
    for row in rows:
        row["p_harmonic_total_w"] = row["p_dc_w"] + row["p_ac_w"] + row["p_tail_floor_w"]
    total = sum(row["p_harmonic_total_w"] for row in rows)
    return {"ok": True, "status": "WARN", "hardware": pc.HARDWARE, "layers": rows, "components": components,
            "per_layer_applied": True, "per_layer_harmonic_totals_w": [row["p_harmonic_total_w"] for row in rows],
            "dc_loss_w": sum(row["p_dc_w"] for row in rows),
            "thd_by_channel_percent": {key: 100 * spec["thd_2_31"] for key, spec in window["currents"].items()},
            "frequency_hz": hz, "copper_temperature_c": temp, "rho_ohm_m": rho,
            "p_cu_harmonic_total_w": total, "total_copper_loss_w": total,
            "p_cu_dc_w": sum(row["p_rms_dc_w"] for row in rows),
            "p_tail_floor_w": sum(row["p_tail_floor_w"] for row in rows),
            "scope": "L1 foil study. Residual spectrum uses Rdc only. PLECS winding loss is replaced, never summed.",
            "source_sha256": window["source_sha256"], "geometry_hash": design.get("geometry_hash")}


def electrothermal(project: dict, loss_result: dict | None = None) -> dict:
    """Use the Studio network and re-evaluate geometry losses at each R2 iteration."""
    from planarmag.studio.thermal_coupled import iterate_electrothermal

    return iterate_electrothermal(project, loss_result=loss_result)
