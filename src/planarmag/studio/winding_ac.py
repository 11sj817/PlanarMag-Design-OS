"""Two-mesh FEMM AC section of a generated, single-post PCB winding.

Each turn is one series circuit with two opposite solid conductors at the
actual midplane cuts of the spiral. Block and terminal powers are compared
at the model depth. Only afterwards is each turn's W/m scaled to its length.
This extrapolation excludes local end turns, pads, barrels and core fields.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any

from planarmag.analytical.conductor import copper_resistivity
from planarmag.solvers.femm.ac_probe import _complex_from
from planarmag.studio import femm_runner as runner
from planarmag.studio import pcb_geometry

# Same current, power and F_R tolerances as run_femm_ac_multilayer.py.
# Limit the change of each layer, as well as the weighted winding total.
LIMITS = {
    "power_rel": 1e-5,
    "current_rel": 1e-5,
    "area_rel": 1e-5,
    "dc_shortfall_rel": 1e-6,
    "max_layer_mesh_rel": 0.03,
    "mesh_loss_rel": 0.02,
}


def _positive(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be positive and finite")
    return float(value)


def _routed_turns(route: dict, row: dict) -> list[dict]:
    """Measure the two cuts and four legs of each routed rectangular turn."""
    if any(route[k] != row[k] for k in ("name", "turns", "width_m", "thickness_m", "z_m", "length_m")):
        raise ValueError("routed winding and layer data disagree")
    path = route["path_m"]
    if len(path) != 4 * row["turns"] + 1:
        raise ValueError("expected a rectangular routed spiral")
    result = []
    for start in range(0, len(path) - 1, 4):
        points = path[start:start + 5]
        segments = list(zip(points, points[1:]))
        cuts = [a[0] for a, b in segments if a[1] * b[1] < 0 and a[0] == b[0]]
        if len(cuts) != 2 or not math.isclose(cuts[0], -cuts[1], abs_tol=1e-12):
            raise ValueError("winding section requires one symmetric outgoing/return pair per turn")
        result.append({"radius_m": abs(cuts[0]), "length_m": sum(math.dist(a, b) for a, b in segments)})
    return sorted(result, key=lambda turn: turn["radius_m"])


def _section_layer(row: dict, pcb: dict, winding: dict, route: dict | None = None) -> dict:
    name = pcb["winding_layer"]
    turns = pcb["turns"]
    if row["name"] != name or row["turns"] != turns or row["side"] != pcb["side_code"]:
        raise ValueError(f"{name}: generated PCB layer and winding disagree")
    for key, pcb_key in (("width_m", "track_width_m"), ("thickness_m", "thickness_m"), ("z_m", "z_m")):
        if not math.isclose(row[key], pcb[pcb_key], abs_tol=1e-12):
            raise ValueError(f"{name}: {key} differs from the PCB")
    rms = _positive(row.get("current_rms_a"), f"{name} RMS current")
    sign = row.get("direction")
    if (sign not in (-1, 1) or isinstance(sign, bool) or sign != winding["current_direction"][name]
            or sign != pcb["current_direction"]):
        raise ValueError(f"{name}: missing or conflicting current direction")
    if not math.isclose(rms, winding["layer_currents_a"][name]):
        raise ValueError(f"{name}: conflicting layer RMS currents")
    spiral = pcb["spiral"]
    if "per_post" in spiral:
        raise ValueError("winding_section supports one post only")
    return {
        "name": name, "side": row["side"], "turns": turns, "width_m": row["width_m"],
        "thickness_m": row["thickness_m"], "z_m": row["z_m"], "length_m": row["length_m"],
        "current_rms_a": rms, "current_sign": sign, "current_peak_a": sign * math.sqrt(2) * rms,
        "turns_data": _routed_turns(route, row) if route else _spiral_turns(pcb, row),
    }


def _spiral_turns(pcb: dict, row: dict) -> list[dict]:
    spiral = pcb["spiral"]
    # The y=0 plane intersects each turn twice. Going from inner to outer,
    # the two conductor centres are at ±(window/2 + width/2 + n*pitch).
    width = _positive(row["width_m"], "width_m")
    first = spiral["inner_window_half_extents_m"][0] + width / 2
    lengths = [0.0] * row["turns"]
    for polygon in pcb["polygons"]:
        if polygon["role"] != "winding":
            continue
        indices = polygon.get("connects_turns") or [polygon["turn_index"]]
        for index in indices:
            lengths[index - 1] += polygon["area_m2"] / (width * len(indices))
    # Rectangular turn area / width is its exact length. Normalize any
    # approximation of rounded corners to the generated spiral centreline.
    centreline = _positive(spiral["centerline_length_m"], "centreline length")
    scale = centreline / _positive(sum(lengths), "turn length sum")
    lengths = [length * scale for length in lengths]
    extra = _positive(row["length_m"], "length_m") - centreline
    if abs(extra) > 1e-12:
        leads = [lead for lead in pcb["leads"] if math.isclose(width, lead["width_m"])]
        distance = sum(math.dist(lead["terminal_m"], lead["port_m"]) for lead in leads)
        if extra < 0 or extra > distance + 1e-12:
            raise ValueError(f"{row['name']}: excess length outside PCB spiral and same-width leads")
        for lead in leads:
            end = 0 if lead["terminal"] == "inner" else -1
            lengths[end] += extra * math.dist(lead["terminal_m"], lead["port_m"]) / distance
    return [{"radius_m": first + i * spiral["pitch_m"], "length_m": length}
            for i, length in enumerate(lengths)]


def _mesh(layers: list[dict], rho: float, freq: float) -> dict:
    skin = math.sqrt(rho / (math.pi * freq * 4e-7 * math.pi))
    fine = min(skin, min(layer["thickness_m"] for layer in layers)) / 4
    outer = max(layer["turns_data"][-1]["radius_m"] + layer["width_m"] / 2 for layer in layers)
    height = max(abs(layer["z_m"]) + layer["thickness_m"] / 2 for layer in layers)
    span = max(outer, height)
    return {"fine_m": fine, "coarse_m": 2 * fine, "air_m": span / 8,
            "box_half_x_m": span * 3, "box_half_y_m": span * 2, "skin_depth_m": skin}


def validate_section(ac: dict, freq: float) -> None:
    if not re.fullmatch(r"[0-9a-f]{64}", str(ac.get("geometry_hash"))):
        raise ValueError("missing PCB geometry hash")
    layers = ac["layers"]
    if not layers or ac["depth_m"] != 1.0 or ac["limits"] != LIMITS or ac["model"] != "winding_section":
        raise ValueError("invalid layer count, depth or validation thresholds")
    names = set()
    previous_bottom = math.inf
    area = 0.0
    for layer in layers:
        name = layer["name"]
        if not re.fullmatch(r"[PS][1-9][0-9]*", name) or name in names or name[0] != layer["side"]:
            raise ValueError("invalid or duplicate winding layer name")
        names.add(name)
        width = _positive(layer["width_m"], "width_m")
        thickness = _positive(layer["thickness_m"], "thickness_m")
        z = layer["z_m"]
        if not math.isfinite(z) or z + thickness / 2 >= previous_bottom:
            raise ValueError("layers must be disjoint and ordered top to bottom")
        previous_bottom = z - thickness / 2
        rms = _positive(layer["current_rms_a"], "current_rms_a")
        sign = layer["current_sign"]
        if sign not in (-1, 1) or isinstance(sign, bool) or not math.isclose(layer["current_peak_a"], sign * math.sqrt(2) * rms):
            raise ValueError("invalid direction or RMS-to-peak conversion")
        turns = layer["turns_data"]
        if not turns or layer["turns"] != len(turns):
            raise ValueError("turn count and geometry disagree")
        edge = 0.0
        for turn in turns:
            radius = _positive(turn["radius_m"], "radius_m")
            if radius - width / 2 <= edge:
                raise ValueError("touching/overlapping conductors in winding section")
            edge = radius + width / 2
        length = sum(_positive(turn["length_m"], "length_m") for turn in turns)
        if not math.isclose(length, layer["length_m"], rel_tol=1e-10):
            raise ValueError("turn lengths and layer centreline disagree")
        area += 2 * len(turns) * width * thickness
    rho = copper_resistivity(ac["temperature_c"], 1 / _positive(ac["sigma_20_s_m"], "sigma_s_m"))
    if rho != ac["rho_ohm_m"] or ac["mesh"] != _mesh(layers, rho, freq):
        raise ValueError("inconsistent temperature, frequency, resistivity or mesh")
    if area / ac["mesh"]["fine_m"] ** 2 > 90000:
        raise ValueError("fine mesh exceeds 90000 copper mesh-size squares; partition the study")


def build_winding_case(design: dict, *, frequency_hz: float | None = None) -> dict:
    """Generate an auditable case for the existing Studio runner and sweep API."""
    project = design["project"]
    winding = project["winding"]
    geometry = design["geometry"]
    payload = {k: v for k, v in geometry.items() if k not in ("hash", "hash_algorithm", "hash_scope")}
    digest = pcb_geometry._sha256_text(pcb_geometry._canonical_json(payload))
    if digest != design["geometry_hash"] or geometry["hash"] != digest:
        raise ValueError("PCB geometry SHA-256 mismatch")
    routes = [None] * len(design["layers"])
    if project.get("routing") == "winding_board" or design.get("layout") is not None:
        layout = design["layout"]
        if pcb_geometry._sha256_text(pcb_geometry._canonical_json(layout)) != design["layout_hash"]:
            raise ValueError("routed winding SHA-256 mismatch")
        routes = layout["layers"]
    layers = [_section_layer(row, pcb, winding, route)
              for row, pcb, route in zip(design["layers"], geometry["layers"], routes, strict=True)]
    if not layers or "".join(layer["side"] for layer in layers) != winding["layer_sequence"]:
        raise ValueError("empty or inconsistent winding sequence")
    freq = _positive(project["frequency_hz"] if frequency_hz is None else frequency_hz, "frequency_hz")
    sigma = _positive(winding["sigma_s_m"], "sigma_s_m")
    temperature = winding.get("copper_temperature_c", 20.0)
    rho = copper_resistivity(temperature, 1 / sigma)
    mesh = _mesh(layers, rho, freq)
    ac = {
        "model": "winding_section", "geometry_hash": digest, "layers": layers,
        "sigma_20_s_m": sigma, "temperature_c": temperature, "rho_ohm_m": rho,
        "depth_m": 1.0, "mesh": mesh, "limits": dict(LIMITS),
    }
    if design.get("layout") is not None:
        ac["layout_hash"] = design["layout_hash"]
    return runner.validate_case({
        "case_id": f"winding-{digest[:12]}-{freq:.12g}Hz".replace("+", ""),
        "case_type": runner.CASE_TYPE_AC, "frequency_hz": freq, "ac": ac,
        "project_ref": runner._project_ref(project), "core": {"present": False},
        "solver": "FEMM 4.2 planar AC magnetics", "solver_api": "planarmag.studio.winding_ac",
        "geometry": {"geometry_hash": digest, "stack_order": "top_to_bottom", "depth_m": 1.0},
        "materials": {"conductor": {"sigma_s_per_m": 1 / rho, "temperature_c": temperature}},
        "current": {"current_basis": "signed real peak = sqrt(2) * direction * layer RMS"},
        "mesh": mesh, "layer_stack": layers, "live_supported": True, "may_enter_l2_dc_training": False,
        "assumptions": ["Sinusoidal layer currents at 0/180 degrees. Paired solid copper cuts in air, A=0 boundary.",
                        "Average both cuts in W/m per turn and scale by its share of layer centreline length."],
        "limitations": ["2D length extrapolation only. Ends, vias, pads, core, gap and 3D interactions excluded.",
                        "Two-mesh sensitivity at fixed air boundary. Hardware NOT_RELEASED."],
    })


def _bars(layers: list[dict]):
    for layer in layers:
        for index, turn in enumerate(layer["turns_data"], 1):
            yield f"{layer['name']}T{index}", layer, turn


def _solve(femm, case: dict, work: Path, name: str) -> dict:
    ac = case["ac"]
    mesh = ac["mesh"]
    t0 = time.perf_counter()
    copper_mm = mesh[f"{name}_m"] * 1e3
    bx, by = mesh["box_half_x_m"] * 1e3, mesh["box_half_y_m"] * 1e3
    femm.newdocument(0)
    femm.mi_probdef(case["frequency_hz"], "millimeters", "planar", 1e-9, ac["depth_m"] * 1e3, 30, 0)
    femm.mi_addmaterial("Cu", 1, 1, 0, 0, 1e-6 / ac["rho_ohm_m"])
    femm.mi_addmaterial("Air", 1, 1)
    femm.mi_drawrectangle(-bx, -by, bx, by)
    femm.mi_addboundprop("A0", 0, 0, 0, 0, 0, 0, 0, 0, 0)
    for x, y in [(0, -by), (bx, 0), (0, by), (-bx, 0)]:
        femm.mi_selectsegment(x, y)
    femm.mi_setsegmentprop("A0", 0, 0, 0, 0)
    femm.mi_clearselected()
    femm.mi_addblocklabel(0, 0.75 * by)
    femm.mi_selectlabel(0, 0.75 * by)
    femm.mi_setblockprop("Air", 0, mesh["air_m"] * 1e3, "<None>", 0, 0, 0)
    femm.mi_clearselected()
    for circuit, layer, turn in _bars(ac["layers"]):
        femm.mi_addcircprop(circuit, layer["current_peak_a"], 1)
        z = layer["z_m"] * 1e3
        hw, ht = layer["width_m"] * 500, layer["thickness_m"] * 500
        for side in (1, -1):
            x = side * turn["radius_m"] * 1e3
            femm.mi_drawrectangle(x - hw, z - ht, x + hw, z + ht)
            femm.mi_addblocklabel(x, z)
            femm.mi_selectlabel(x, z)
            femm.mi_setblockprop("Cu", 0, copper_mm, circuit, 0, 0, side)
            femm.mi_clearselected()
    femm.mi_saveas(str(work / f"{name}.fem"))
    femm.mi_analyze(1)
    femm.mi_loadsolution()
    info = list(femm.mo_getprobleminfo())
    if not math.isclose(info[1], case["frequency_hz"]) or not math.isclose(info[2], ac["depth_m"]):
        raise ValueError(f"FEMM frequency/depth readback mismatch: {info}")
    turns = []
    for circuit, layer, turn in _bars(ac["layers"]):
        current, voltage, _ = femm.mo_getcircuitproperties(circuit)
        current = _complex_from(current, "circuit current")
        voltage = _complex_from(voltage, "circuit voltage")
        blocks = []
        for side in (1, -1):
            femm.mo_selectblock(side * turn["radius_m"] * 1e3, layer["z_m"] * 1e3)
            loss = _complex_from(femm.mo_blockintegral(4), "Joule loss").real
            area = _complex_from(femm.mo_blockintegral(5), "area").real
            amps = _complex_from(femm.mo_blockintegral(7), "block current")
            femm.mo_clearblock()
            blocks.append({"side": side, "power_w": loss, "area_m2": area, "current_a": [amps.real, amps.imag]})
        turns.append({"name": circuit, "current_a": [current.real, current.imag],
                      "voltage_v": [voltage.real, voltage.imag], "blocks": blocks})
    result = {"name": name, "nodes": int(femm.mo_numnodes()), "elements": int(femm.mo_numelements()),
              "problem_info": info, "turns": turns, "mesh_m": mesh[f"{name}_m"],
              "input_hash": case["input_hash"], "elapsed_s": time.perf_counter() - t0}
    femm.mo_close()
    femm.mi_close()
    return result


def _metrics(case: dict, raw: dict) -> dict:
    """Compute power balance at common depth before weighting each turn by length."""
    ac = case["ac"]
    if raw["input_hash"] != case["input_hash"] or raw["mesh_m"] != ac["mesh"][raw["name"] + "_m"]:
        raise ValueError("mesh readback does not belong to this input")
    info = raw["problem_info"]
    if info[0] != 0 or not math.isclose(info[1], case["frequency_hz"]) or info[2:] != [ac["depth_m"], 0.001]:
        raise ValueError("expected planar FEMM model at specified Hz, depth and mm units")
    if min(raw["nodes"], raw["elements"]) <= 0:
        raise ValueError("empty FEMM mesh")
    power = joule = current_rel = area_rel = shortfall = dc_loss = 0.0
    layer_loss = {layer["name"]: 0.0 for layer in ac["layers"]}
    for (name, layer, turn), solved in zip(_bars(ac["layers"]), raw["turns"], strict=True):
        if solved["name"] != name:
            raise ValueError("turn readback order mismatch")
        peak = layer["current_peak_a"]
        area = layer["width_m"] * layer["thickness_m"]
        dc_per_m = layer["current_rms_a"] ** 2 * ac["rho_ohm_m"] / area
        dc_loss += dc_per_m * turn["length_m"]
        actual = complex(*solved["current_a"])
        voltage = complex(*solved["voltage_v"])
        power += 0.5 * (voltage * actual.conjugate()).real
        current_rel = max(current_rel, abs(actual - peak) / abs(peak))
        for side, block in zip((1, -1), solved["blocks"], strict=True):
            if side != block["side"]:
                raise ValueError("missing or duplicate return block")
            amps = complex(*block["current_a"])
            current_rel = max(current_rel, abs(amps - side * peak) / abs(peak))
            area_rel = max(area_rel, abs(block["area_m2"] / area - 1))
            loss = _positive(block["power_w"], "block loss")
            joule += loss
            watts_per_m = loss / ac["depth_m"]
            shortfall = max(shortfall, 1 - watts_per_m / dc_per_m)
            layer_loss[layer["name"]] += watts_per_m * turn["length_m"] / 2
    return {"power_rel": abs(power - joule) / joule, "current_rel": current_rel,
            "area_rel": area_rel, "dc_shortfall_rel": shortfall,
            "section_input_power_w": power, "section_joule_loss_w": joule,
            "copper_loss_w": sum(layer_loss.values()), "layer_loss_w": layer_loss, "dc_loss_w": dc_loss}


def validate_readback(case: dict, meshes: list[dict]) -> dict:
    """Replay the physics checks from raw terminal and block readings."""
    runner.validate_case(case)
    json.dumps(meshes, allow_nan=False)
    if [m["name"] for m in meshes] != ["coarse", "fine"]:
        raise ValueError("both coarse and fine meshes required in order")
    coarse, fine = meshes
    if fine["nodes"] <= coarse["nodes"] or fine["elements"] <= coarse["elements"]:
        raise ValueError("refined mesh has no node or element increase")
    for m in meshes:
        for key, value in _metrics(case, m).items():
            if m.get(key) != value:
                raise ValueError(f"{m['name']}: inconsistent derived {key}")
    errors = {key: max(coarse[key], fine[key]) for key in ("current_rel", "power_rel", "area_rel", "dc_shortfall_rel")}
    errors["mesh_loss_rel"] = abs(coarse["copper_loss_w"] / fine["copper_loss_w"] - 1)
    errors["max_layer_mesh_rel"] = max(abs(coarse["layer_loss_w"][k] / value - 1)
                                       for k, value in fine["layer_loss_w"].items())
    failed = [key for key, limit in LIMITS.items() if not (0 <= errors[key] <= limit)]
    return {**errors, "limits": dict(LIMITS), "passed": not failed, "failed": failed}


def _worker(work: Path, deadline: float, lock_wait_s: float) -> None:
    # Run in a separate Python process so a blocking COM call cannot hang
    # Studio. On deadline the worker retains the shared lock until it exits.
    case = runner.validate_case(json.loads((work / "case.json").read_text("utf-8")))
    timeout = deadline - time.monotonic()
    session = runner._open_session_bounded(deadline, timeout, lock_wait_s)
    try:
        for name in ("coarse", "fine"):
            runner._check_deadline(deadline, name, timeout)
            raw = _solve(session.femm, case, work, name)
            raw.update(_metrics(case, raw))
            runner._write_json_atomic(work / f"{name}.json", raw)
    finally:
        session.__exit__(None, None, None)


def _read_results(result: dict, work: Path) -> None:
    meshes = [json.loads((work / f"{name}.json").read_text("utf-8")) for name in ("coarse", "fine")]
    result["meshes"] = meshes
    validation = validate_readback(result["case_spec"], meshes)
    result["checks"] = result["validation"] = validation
    fine = meshes[-1]
    result["mesh"].update(nodes=fine["nodes"], elements=fine["elements"])
    result["metrics"].update(mesh_nodes=fine["nodes"], mesh_elements=fine["elements"],
                             loss_w=fine["copper_loss_w"], f_r=fine["copper_loss_w"] / fine["dc_loss_w"])
    expected = {"coarse.fem", "fine.fem", "coarse.ans", "fine.ans", "case.json", "coarse.json", "fine.json"}
    available = {item["path"] for item in result["raw_files"] if item["bytes"] > 0}
    if not expected.issubset(available):
        raise ValueError(f"incomplete raw FEMM evidence: {sorted(expected - available)}")
    if not validation["passed"]:
        raise ValueError(f"FEMM section checks failed: {validation['failed']}")
    result.update(ok=True, status="VERIFIED_LIVE_AC", eligible_for_rerank=True,
                  copper_loss_w=fine["copper_loss_w"], dc_loss_w=fine["dc_loss_w"])


def _retain_native(result: dict, output: Path, work: Path) -> None:
    """Keep a byte-for-byte portable copy after the solver has closed its files."""
    target = output / "native"
    if target != work:
        target.mkdir(exist_ok=False)
        for item in result["raw_files"]:
            source = work / item["path"]
            destination = target / item["path"]
            shutil.copyfile(source, destination)
            if destination.stat().st_size != item["bytes"] or runner._sha256_file(destination) != item["sha256"]:
                raise OSError(f"native FEMM copy mismatch: {source.name}")
        result["staging_dir"] = str(work)
    result.update(raw_dir=str(target), raw_relative_dir="native")


def execute_section(result: dict, output: Path, temp_root, start: float, lock_wait_s: float) -> None:
    """Run with fresh resource and ownership checks, keeping native files even on failure."""
    stage = "preflight"
    deadline = start + result["timeout_s"]
    try:
        if temp_root is None and str(output).isascii() and len(str(output)) < 180:
            temp_root = output
        root = runner._resolve_temp_root(temp_root).resolve()
        preflight = runner.preflight_femm(temp_root=root)
        result["preflight_summary"] = runner._compact_preflight(preflight)
        env = preflight["environment"]
        result["solver"]["version"] = runner._solver_version_string()
        result["solver"]["executable"] = env["femm_executable"]
        if not preflight["ok"] or env["processes"]["femm_running"]:
            raise RuntimeError(" / ".join(preflight["diagnostics"]))
        if not env["processes"]["available"]:
            # tasklist sometimes exceeds its five-second budget on busy hosts.
            # The optional local process API must establish ownership before COM.
            import psutil

            names = [p.info["name"] for p in psutil.process_iter(["name"])]
            if not names or None in names:
                raise RuntimeError("FEMM process ownership is undetermined")
            busy = any(name.lower() in ("femm", "femm.exe") for name in names)
            result["preflight_summary"]["process_fallback"] = {"source": "psutil", "femm_running": busy}
            if busy:
                raise RuntimeError("Detected existing FEMM process via psutil")
        if env["lock"]["exists"]:
            raise RuntimeError("FEMM shared lock is occupied")
        stage = "staging"
        if root == output:
            work = output / "native"
            work.mkdir(exist_ok=False)
        else:
            work = runner._prepare_temp_dir(root, "ac_" + result["run_id"])
        result["raw_dir"] = str(work)
        runner._write_json_atomic(work / "case.json", result["case_spec"])
        runner._check_deadline(deadline, stage, result["timeout_s"])
        log = work / "worker.log"
        stage = "worker"
        with log.open("xb") as stream:
            proc = subprocess.Popen(
                [sys.executable, "-B", "-m", "planarmag.studio.winding_ac", "--worker",
                 str(work), str(deadline), str(lock_wait_s)],
                cwd=Path(__file__).resolve().parents[2], stdout=stream, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            result["worker_pid"] = proc.pid
            try:
                code = proc.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired as exc:
                result["worker_state"] = "IN_FLIGHT_OR_UNKNOWN"
                result.update(executed=None, solver_invoked=None)
                raise TimeoutError(f"FEMM worker {proc.pid} exceeded {result['timeout_s']} s; inspect {work}") from exc
        result["raw_files"] = [
            {"path": file.name, "bytes": file.stat().st_size, "sha256": runner._sha256_file(file)}
            for file in sorted(work.iterdir()) if file.is_file() and (file.suffix in (".json", ".fem", ".ans")
                                                                       or file == log and file.stat().st_size)
        ]
        result["solver_invoked"] = result["executed"] = (work / "coarse.fem").is_file()
        _retain_native(result, output, work)
        if code:
            raise RuntimeError(log.read_text("utf-8", errors="replace")[-600:])
        stage = "validation"
        _read_results(result, Path(result["raw_dir"]))
    except Exception as exc:
        status = "BLOCKED" if stage == "preflight" else "FAILED"
        result.update(ok=False, status=status, eligible_for_rerank=False)
        result["errors"].append({"stage": stage, "type": type(exc).__name__, "message": str(exc)})
        if status == "BLOCKED":
            result["blocked_reason"] = str(exc)


def run_winding_ac(design: dict, out_dir: str | Path, *, execute: bool = False,
                   timeout_s: float = 120, temp_root: str | Path | None = None) -> dict:
    """Dry run by default; only eligible_for_rerank admits a verified section estimate."""
    start = time.perf_counter()
    try:
        case = build_winding_case(design)
    except (KeyError, TypeError, ValueError, IndexError, ArithmeticError) as exc:
        blocked = {"ok": False, "status": "BLOCKED", "eligible_for_rerank": False, "copper_loss_w": None,
                   "dc_loss_w": None, "validation": {}, "hardware": runner.HARDWARE, "solver_invoked": False,
                   "errors": [{"stage": "input", "type": type(exc).__name__, "message": str(exc)}],
                   "blocked_reason": str(exc)}
        if execute:
            run_id = runner._new_run_id("invalid-winding")
            output = runner._allocate_run_dir(out_dir, None, run_id, "invalid-winding")
            blocked.update(output_dir=str(output), run_id=run_id, timestamps_utc={"started": runner._utcnow()})
            return runner._finalize_result(blocked, output, start)
        return blocked
    return runner.run_femm_case(case, out_dir, allow_live=execute, timeout_s=timeout_s, temp_root=temp_root)


if __name__ == "__main__" and len(sys.argv) == 5 and sys.argv[1] == "--worker":
    _worker(Path(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4]))
