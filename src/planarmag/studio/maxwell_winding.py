"""Studio candidate to Maxwell AC Magnetic, in SI up to the native boundary.

Only --execute starts a worker. A solver return is SOLVED, never VERIFIED.
The port currents drive separate windings via four external faces. The
terminal extensions therefore contribute to SolidLoss and the impedance matrix.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
from itertools import combinations, pairwise
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import traceback

from planarmag.analytical.conductor import copper_resistivity
from planarmag.studio import maxwell_design as md
from planarmag.studio.pcb_geometry import _min_dist_poly_rect, _offset_polyline_ribbon, _segment_distance
from planarmag.studio.winding_board import build_winding_layout


SCHEMA = "studio_routed_maxwell_v1"
ROOT = Path(__file__).resolve().parents[3]
FIXTURE_EXTENSION_M = 0.001


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _save(path: Path, data: dict):
    md._atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def _check(value, reason):
    if not value:
        raise ValueError(reason)


def _same(a, b, name):
    _check(not isinstance(a, bool) and not isinstance(b, bool) and math.isclose(a, b, abs_tol=1e-12),
           f"{name} differs from resolved PCB design ({a} vs {b})")


def _check_design(design: dict):
    project = design["project"]
    geom = design["geometry"]
    geom_body = {k: v for k, v in geom.items() if k not in ("hash", "hash_algorithm", "hash_scope")}
    _check(md.canonical_sha256(geom_body) == design["geometry_hash"] == geom["hash"], "PCB geometry hash mismatch")
    winding = project["winding"]
    vias = project["vias"]
    _check(project.get("design_schema") == "PM-V1-R2", "Call design_state.resolve_design first")
    _check(md.canonical_sha256(project) == design["project_hash"], "project hash mismatch")
    _check(not md._validate_project(project), "Invalid project values")
    _same(geom["layer_stack"]["dielectric_thickness_m"], winding["dielectric_thickness_m"], "dielectric thickness")
    _same(geom["layer_stack"]["total_thickness_m"], vias["length_m"], "PTH span")
    _same(vias.get("sigma_s_m", winding["sigma_s_m"]), winding["sigma_s_m"], "barrel and foil conductivity")
    _same(project.get("switching_frequency_hz", project["frequency_hz"]), project["frequency_hz"], "frequency")
    _same(geom["core"]["gap_m"], project["core"]["gap_m"], "gap")
    _same(geom["core"]["post"]["area_m2"], project["core"]["ae_m2"], "post area")
    for layer, row in zip(geom["layers"], design["layers"], strict=True):
        name = row["name"]
        _check(name == layer["winding_layer"] and row["side"] == layer["side_code"], "PCB sequence mismatch")
        _same(row["turns"], layer["turns"], f"{name} turns")
        _same(row["width_m"], layer["track_width_m"], f"{name} width")
        _same(row["thickness_m"], layer["thickness_m"], f"{name} copper")
        _same(row["thickness_m"], winding["foil_thickness_m"], f"{name} uniform foil")
        _same(row["z_m"], layer["z_m"], f"{name} elevation")
        _same(row["direction"], winding["current_direction"][name], f"{name} direction")
        _same(row["dot_polarity"], winding["dot_polarity"][name], f"{name} dot")
        _same(row["current_rms_a"], winding["layer_currents_a"][name], f"{name} RMS")
        expected = winding["primary_current_rms_a"] if row["side"] == "P" else winding["secondary_current_rms_a"] / 2
        _same(row["current_rms_a"], expected, f"{name} signed branch magnitude")


def project_stage_inputs(project: dict, baseline: dict) -> dict:
    """Resolve an ordinary Studio project without recursively asking for stage specs."""
    from planarmag.studio.design_state import resolve_design

    design = resolve_design(project)
    _check(md.canonical_sha256(project) == design["project_hash"], "stale Studio project; resolve inputs again")
    _check_design(design)
    layout = design.get("layout") or build_winding_layout(design)
    return _project_inputs(design, layout, baseline)


def _project_inputs(design: dict, layout: dict, baseline: dict) -> dict:
    """Overlay the generated XY dimensions. Board Z still comes from the stack."""
    project = copy.deepcopy(design["project"])
    geom = design["geometry"]
    winding = project["winding"]
    core = geom["core"]
    outer, leg, post = core["outer"], core["legs"][0], core["post"]
    wind_box = core["winding_region_local"]
    bore_x, bore_y = wind_box["inner_window_half_extents_m"]
    winding.update(outer_x_m=outer["width_m"] - 2 * leg["width_m"], outer_y_m=outer["height_m"],
                   bore_x_m=2 * bore_x, bore_y_m=2 * bore_y, clearance_m=wind_box["post_clearance_m"],
                   slot_m=geom["layer_stack"]["spacing_m"], return_leg_m=leg["width_m"],
                   lead_extension_m=FIXTURE_EXTENSION_M)
    winding.setdefault("yoke_m", core["plate_thickness_schematic_m"])
    cfg = project["maxwell_design"] = project.get("maxwell_design") or {}
    groups = {}
    for via in layout["vias"]:
        groups.setdefault(via["group"], []).append(via)
    projection = cfg["winding_projection"] = {
        "geometry_hash": design["geometry_hash"], "layout_hash": md.canonical_sha256(layout),
        "terminals": layout["ports"], "via_groups": groups,
        "tracks": layout["tracks"], "board": layout["board"], "terminal_geometry": layout["terminal_geometry"],
        "layer_fields": {row["name"]: {k: row[k] for k in ("turns", "width_m", "thickness_m", "length_m")}
                         for row in layout["layers"]},
    }
    # The XY geometry does not define the vertical window. Retain the explicit
    # height or the identified PM020 teaching assumption, with provenance.
    window = winding.get("window_height_m", baseline.get("window_height_m"))
    projection["core_source"] = "PCB post/legs/gap, teaching yokes, full window from " + (
        "winding.window_height_m" if "window_height_m" in winding else md.REL_BASELINE_WINDING)
    envelope = dict(outer_x_m=outer["width_m"], outer_y_m=outer["height_m"],
                    center_leg_x_m=post["width_m"], center_leg_y_m=post["height_m"],
                    return_leg_x_m=leg["width_m"], return_leg_y_m=leg["height_m"], gap_m=core["gap_m"],
                    yoke_m=winding["yoke_m"],
                    window_height_m=window)
    inputs = cfg["inputs"] = cfg.get("inputs") or {}
    stage_c = inputs.setdefault("C", {})
    _check(isinstance(stage_c, dict), "maxwell_design.inputs.C must be an object")
    if "core_geometry" in stage_c:
        override = stage_c["core_geometry"]
        projection["core_source"] = "project.maxwell_design.inputs.C.core_geometry checked against PCB"
        try:
            for key, expected in envelope.items():
                if key in ("yoke_m", "window_height_m"):
                    _check(md._is_number(override[key]) and override[key] > 0, "C." + key)
                else:
                    _same(override[key], expected, "C." + key)
            winding.update(yoke_m=override["yoke_m"], window_height_m=override["window_height_m"])
        except (KeyError, TypeError, ValueError) as exc:
            projection["core_error"] = "C.core_geometry: " + str(exc)
    else:
        stage_c["core_geometry"] = envelope
    return project


def _connectivity(layout: dict) -> list[str]:
    """Exact round-ended XY track contacts, including pad annuli on unused layers."""
    reasons = set()
    components = []
    layers = {row["name"]: [] for row in layout["layers"]}
    for track in layout["tracks"]:
        for a, b in pairwise(track["path_m"]):
            if a != b:
                layers[track["layer"]].append((len(components), track["net"], a, b, track["width_m"] / 2))
                components.append(len(components))
    for pin in layout["ports"] + layout["vias"]:
        point = (pin["x_m"], pin["y_m"])
        radius = (pin["pad_m"] if "pad_m" in pin else pin["diameter_m"]) / 2
        for layer in ([pin["layer"]] if "layer" in pin else layers):
            layers[layer].append((len(components), pin["net"], point, point, radius))
        components.append(len(components))

    def root(i):
        while components[i] != i:
            i = components[i]
        return i

    for name, items in layers.items():
        for i, net, a, b, r in items:
            if any(_min_dist_poly_rect([a, b], box) <= r for box in layout["cutouts"]):
                reasons.add(f"COPPER_INTERSECTS_CORE:{name}:{net}")
        for (i, net, a, b, r), (j, other, c, d, s) in combinations(items, 2):
            separation = _segment_distance(a, b, c, d) - (r + s)
            if net != other and separation <= 1e-10:
                reasons.add("PRIMARY_SECONDARY_SHORT:" + name)
            elif net == other and separation < -1e-10:
                components[root(i)] = root(j)
    for net in ("P", "S"):
        groups = {root(i) for items in layers.values() for i, side, *_ in items if side == net}
        if len(groups) != 1:
            reasons.add(f"DISCONNECTED:{net}:{len(groups)}")
    return sorted(reasons)


def _contact_checks(layout: dict, stage: dict) -> list[str]:
    reasons = []
    faces = {1: layout["layers"][0]["name"], -1: layout["layers"][-1]["name"]}
    core = stage["geometry"].get("core")
    # Four fixture fingers extend in -Y between exterior copper and yokes.
    # This avoids a fictitious terminal cutting a hole through the core.
    half_window = core["window_half_height_m"] if core else stage["geometry"]["dimensions"]["window_height_m"] / 2
    top_z = layout["stackup"]["board_top_z_m"]
    thickness = layout["layers"][0]["thickness_m"]
    face_y = layout["board"]["bbox_m"]["y_min_m"] - FIXTURE_EXTENSION_M
    stage["geometry"]["fixture"] = {"z_m": (top_z + half_window) / 2, "thickness_m": thickness, "face_y_m": face_y}
    if half_window - top_z <= thickness or (core and core["gap_m"] >= 2 * half_window):
        reasons.append("CORE_WINDOW_OR_GAP_INVALID")
    names = {p["name"] for p in layout["ports"]}
    if names != {"P_IN", "P_OUT", "S_IN", "S_OUT"} or len(layout["ports"]) != 4:
        reasons.append("MISSING_OR_DUPLICATE_TERMINALS")
    for port in layout["ports"]:
        if port["normal"][:2] != [0, 0] or faces.get(port["normal"][2]) != port["layer"]:
            reasons.append("NO_EXTERNAL_CONTACT:" + port["name"])
        radius = port["diameter_m"] / 2
        for hole in layout["cutouts"]:
            if (hole["x_min_m"] - radius <= port["x_m"] <= hole["x_max_m"] + radius and
                    port["y_m"] + radius >= hole["y_min_m"]):
                reasons.append("CONTACT_INTERSECTS_CORE:" + port["name"])
    for left, right in combinations(layout["ports"], 2):
        if left["normal"] == right["normal"] and abs(left["x_m"] - right["x_m"]) <= (left["diameter_m"] + right["diameter_m"]) / 2:
            reasons.append(f"FIXTURE_OVERLAP:{left['name']}/{right['name']}")
    return reasons


def _plan(design: dict) -> tuple[dict, dict]:
    _check_design(design)
    layout = build_winding_layout(design)
    if design.get("layout"):
        _check(md.canonical_sha256(design["layout"]) == design["layout_hash"] == md.canonical_sha256(layout), "stale routed layout")
    for row, route in zip(design["layers"], layout["layers"], strict=True):
        source_key = "length_m" if design.get("layout") else "original_length_m"
        _same(row["length_m"], route[source_key], row["name"] + " path length")
    project = design["project"]
    winding = project["winding"]
    sigma = 1 / copper_resistivity(winding["copper_temperature_c"], 1 / winding["sigma_s_m"])
    specs = md.maxwell_stage_specs(project)
    _check(specs["ok"], str(specs.get("errors")))
    stages = {key: specs["by_stage"][key] for key in ("B", "C")}
    blockers = _connectivity(layout)
    for stage in stages.values():
        _check(stage["geometry"].get("geometry_hash") == design["geometry_hash"],
               "stale or inconsistent candidate: " + str(stage["missing_inputs"]))
        _check(stage["geometry"].get("layout_hash") == md.canonical_sha256(layout), "routed paths differ from project")
        dims = stage["geometry"]["dimensions"]
        _same(dims["stack_height_m"], project["vias"]["length_m"], "stack thickness")
        _same(dims["via_bore_m"], project["vias"]["finished_diameter_m"], "finished drill")
        _same(dims["via_plating_m"], project["vias"]["plating_m"], "plating")
        _same(stage["materials"]["copper"]["sigma_s_m"], sigma, "conductivity at temperature")
        for copper, row in zip(stage["geometry"]["layer_stack"], design["layers"], strict=True):
            _same(copper["z_center_m"], row["z_m"], "stack Z")
            _same(stage["parameters"]["values"]["layer_currents_signed_rms_a"][row["name"]],
                  row["direction"] * row["current_rms_a"], "signed current")
        stage["spec_hash"] = md.canonical_sha256(stage)
        stage["native_blockers"] = list(stage["blocked_reasons"]) + stage["missing_inputs"] + blockers
        if not stage["native_blockers"]:
            stage["native_blockers"].extend(_contact_checks(layout, stage))
        if not stage["native_blockers"]:
            stage["solid_hash"] = md.canonical_sha256(_solids(layout, stage))
            stage["field_sections"] = _sections(layout, stage)
            stage["limits"] = {"power_fraction": .02, "volume_fraction": .02,
                               "terminal_fraction": .02, "layer_fraction": .02,
                               "via_sum_fraction": .05, "annulus_fraction": .02,
                               "reciprocity": 1e-5, "mesh_fraction": .05}
    plan = {
        "schema_version": SCHEMA, "hardware": "NOT_RELEASED", "units": "SI", "status": "PLANNED",
        "project_sha256": md.canonical_sha256(design["project"]), "geometry_hash": design["geometry_hash"],
        "layout_hash": md.canonical_sha256(layout), "layout": layout, "stages": stages,
        "solver": {"aedt": "2026.1", "pyaedt": "1.9.0", "cores": md.MAXWELL_CORES},
        "assumptions": [
            "Four exterior posts and -Y fixture fingers to the region boundary. Matrix and SolidLoss include fixture.",
            "Full-height PTH barrels with four annular pads. Current shares and crowding need field extraction.",
            "C uses PCB post, gap, legs and teaching yokes. Default full window from PM020 unless overridden.",
            "Single-frequency linear AC magnetic; neither nonsinusoidal waveforms nor core loss included.",
        ],
    }
    return plan, project


def _solids(layout: dict, stage: dict) -> dict:
    """Construct CSG inputs used verbatim by the native builder, all lengths in m."""
    stack = layout["stackup"]
    layers = {layer["winding_layer"]: layer for layer in stack["copper_layers"]}
    parts = {"P": [], "S": []}
    drills = {"P": [], "S": []}
    discs = {}
    walls = []
    fixture = stage["geometry"]["fixture"]
    ports = {}

    def cylinder(x, y, radius, z0, z1):
        return dict(center_m=[x, y], radius_m=radius, z_m=z0, height_m=z1 - z0)

    def box(rect, z0, z1):
        return dict(origin_m=[rect["x_min_m"], rect["y_min_m"], z0],
                    size_m=[rect["x_max_m"] - rect["x_min_m"], rect["y_max_m"] - rect["y_min_m"], z1 - z0])

    def disc(net, layer, x, y, radius):
        key = net, layer, x, y
        discs[key] = max(discs.get(key, 0), radius)

    for track in layout["tracks"]:
        layer = layers[track["layer"]]
        net, radius = track["net"], track["width_m"] / 2
        for a, b in pairwise(track["path_m"]):
            if math.dist(a, b) < 1e-9:
                continue
            quad = _offset_polyline_ribbon([a, b], radius)
            parts[net].append(dict(polygon_m=quad, z_m=layer["z_bottom_m"], height_m=layer["thickness_m"]))
            for x, y in (a, b):
                disc(net, track["layer"], x, y, radius)

    z0, z1 = stack["board_bottom_z_m"], stack["board_top_z_m"]
    for via in layout["vias"]:
        net, x, y = via["net"], via["x_m"], via["y_m"]
        r = via["drill_m"] / 2
        wall = cylinder(x, y, r + via["plating_m"], z0, z1)
        parts[net].append(wall)
        walls.append(wall)
        drills[net].append(cylinder(x, y, r, z0 - 1e-5, z1 + 1e-5))
        for name in layers:
            disc(net, name, x, y, via["pad_m"] / 2)
    for port in layout["ports"]:
        net, x, y = port["net"], port["x_m"], port["y_m"]
        d, sign = port["diameter_m"], port["normal"][2]
        disc(net, port["layer"], x, y, d / 2)
        z = sign * fixture["z_m"]
        surface = z1 if sign == 1 else z0
        parts[net].append(cylinder(x, y, d / 2, min(surface, z), max(surface, z)))
        t = fixture["thickness_m"]
        parts[net].append(dict(origin_m=[x - d / 2, fixture["face_y_m"], z - t / 2],
                               size_m=[d, y - fixture["face_y_m"], t]))
        ports[port["name"]] = [x, fixture["face_y_m"], z]
    for (net, name, x, y), radius in discs.items():
        layer = layers[name]
        parts[net].append(cylinder(x, y, radius, layer["z_bottom_m"], layer["z_top_m"]))

    sheets = [box(layout["board"]["bbox_m"], layer["z_bottom_m"], layer["z_top_m"])
              for layer in stack["dielectric_layers"]]
    cuts = [box(rect, z0, z1) for rect in layout["cutouts"]] + walls
    core = stage["geometry"].get("core")
    ferrite = []
    if core:
        post, left, right = layout["cutouts"]
        h = core["window_half_height_m"]
        outer = dict(x_min_m=-core["outer_x_m"] / 2, x_max_m=core["outer_x_m"] / 2,
                     y_min_m=-core["outer_y_m"] / 2, y_max_m=core["outer_y_m"] / 2)
        ferrite.extend(box(outer, *span) for span in core["yoke_z_ranges_m"])
        ferrite.extend(box(leg, -h, h) for leg in (left, right))
        ferrite.extend(box(post, *span) for span in core["centre_post_z_ranges_m"])
        # Leave the centre gap as vacuum within the region.
    return {"copper": parts, "drills": drills, "sheets": sheets, "dielectric_cuts": cuts,
            "linear_core": ferrite, "face_centers_m": ports}


def _build(app, stage: dict, solids: dict, mesh: str) -> dict:
    """Build in a fresh, worker-owned AC Magnetic design. No ambient-session lookup."""
    from ansys.aedt.core.modules.boundary.maxwell_boundary import MatrixACMagnetic, SourceACMagnetic
    from planarmag.solvers.maxwell.terminal import require

    m = app.modeler
    m.model_units = "mm"
    _check(m.model_units == "mm", "unexpected native model length unit")
    sigma = stage["materials"]["copper"]["sigma_s_m"]
    cards = {"pm_cu": {"conductivity": sigma, "permeability": 1},
             "pm_diel": {"conductivity": 0, "permittivity": stage["materials"]["dielectric"]["epsilon_r"]}}
    if solids["linear_core"]:
        cards["pm_core"] = {"conductivity": 0, "permeability": stage["materials"]["core"]["mu_r"]}
    for name, fields in cards.items():
        material = require(app.materials.add_material(name), name)
        for key, value in fields.items():
            setattr(material, key, value)
        material.update()
        for key, value in fields.items():
            _same(float(getattr(material, key).value), value, name + "." + key)

    def mm(xyz):
        return [round(x * 1000, 9) for x in xyz]

    def create(prefix, group, material):
        names = []
        for i, part in enumerate(group):
            name = f"{prefix}_{i}"
            if "origin_m" in part:
                item = m.create_box(mm(part["origin_m"]), mm(part["size_m"]), name=name, material=material)
            elif "radius_m" in part:
                origin = mm([*part["center_m"], part["z_m"]])
                item = m.create_cylinder("Z", origin, part["radius_m"] * 1000, part["height_m"] * 1000,
                                         name=name, material=material)
            else:
                points = [mm([x, y, part["z_m"]]) for x, y in part["polygon_m"]]
                face = m.create_polyline(points, close_surface=True, cover_surface=True, name=name, material=material)
                item = m.sweep_along_vector(require(face, name).name, mm([0, 0, part["height_m"]]))
            require(item, name)
            names.append(name)
        return names

    for net in ("P", "S"):
        bodies = create("Copper" + net, solids["copper"][net], "pm_cu")
        require(m.unite(bodies), "union " + net)
        m[bodies[0]].name = net
        drills = create("Drill" + net, solids["drills"][net], "vacuum")
        require(m.subtract(net, drills, keep_originals=False), "drill " + net)
    sheets = create("Sheet", solids["sheets"], "pm_diel")
    cuts = create("Cut", solids["dielectric_cuts"], "vacuum")
    require(m.subtract(sheets, cuts, keep_originals=False), "board windows and PTH cutouts")
    create("Core", solids["linear_core"], "pm_core")
    pad = 1000 * max(stage["geometry"]["dimensions"][k] for k in ("outer_x_m", "outer_y_m"))
    region = require(m.create_region(pad_value=[pad, pad, pad, 0, pad, pad], pad_type="Absolute Offset"), "region")
    bounds = list(map(float, region.bounding_box))
    _check(abs(bounds[1] - 1000 * stage["geometry"]["fixture"]["face_y_m"]) < 1e-6, "external face plane")
    require(app.eddy_effects_on(["P", "S"], enable_eddy_effects=True, enable_displacement_current=False), "eddy")
    sources, terms, face_ids = [], {}, set()
    for excitation in stage["excitations"]:
        if not excitation.get("port"):
            continue
        name = excitation["port"]
        sources.append(SourceACMagnetic(name))
        for outlet, key in ((False, "terminal"), (True, "return_terminal")):
            terminal = excitation[key]
            pos = mm(solids["face_centers_m"][terminal])
            face = require(m.get_faceid_from_position(pos, assignment=terminal[0]), terminal)
            face_ids.add(face)
            amp = excitation["amplitude_peak_a"]
            phase = excitation["phase_deg"]
            drive = app.assign_current([face], amplitude=f"{amp:.12g}A", phase=f"{phase:.12g}deg", solid=True,
                                       swap_direction=outlet, name=name + ("_return" if outlet else ""))
            props = dict(require(drive, terminal).props)
            _check(props["Faces"] == [face] and props["IsSolid"] and bool(props["Point out of terminal"]) == outlet,
                   "terminal face and direction")
            _same(float(props["Current"].removesuffix("A")), amp, "peak current")
            _same(float(props["Phase"].removesuffix("deg")), phase, "phase")
            terms[terminal] = props
    _check(len(face_ids) == 4, "four distinct faces required")
    require(app.assign_matrix(MatrixACMagnetic(signal_sources=sources, matrix_name="Matrix1")), "port matrix")
    settings = stage["mesh_adaptive"]["mesh"][mesh]
    require(app.mesh.assign_length_mesh(["P", "S"], inside_selection=True,
            maximum_length=f"{settings['max_length_m'] * 1000:.12g}mm", maximum_elements=settings["max_elements"],
            name="CopperLength"), "copper mesh")
    materials = {name: m[name].material_name for name in m.solid_names}
    for material, count in (("pm_cu", 2), ("pm_diel", 3), ("pm_core", len(solids["linear_core"]))):
        _check(sum(value.lower() == material for value in materials.values()) == count, "native solids: " + material)
    return {"materials": cards, "terminal_properties": terms, "solid_hash": stage["solid_hash"],
            "region_mm": bounds, "mesh": settings, "model_unit": m.model_units,
            "solids": materials}


def _sections(layout: dict, stage: dict) -> list[dict]:
    """Positive current follows the PCB path from IN to OUT, viewed from +Z."""
    fixture = stage["geometry"]["fixture"]
    sections = []
    for port in layout["ports"]:
        sections.append(dict(name=port["name"], kind="terminal", component="ScalarY",
                             center_m=[port["x_m"], fixture["face_y_m"] + FIXTURE_EXTENSION_M / 2,
                                       port["normal"][2] * fixture["z_m"]],
                             span_m=[port["diameter_m"], 0, fixture["thickness_m"]],
                             samples=[128, 1, 20], sign=1 if port["name"].endswith("IN") else -1))
    layers = layout["layers"]
    indices = {row["name"]: i for i, row in enumerate(layers)}
    for layer in layers:
        # Every CCW turn crosses y=0 once at positive x and once at negative x.
        crossings = [(a, b) for a, b in pairwise(layer["path_m"]) if a[1] * b[1] < 0]
        _check(len(crossings) == 2 * layer["turns"], layer["name"] + " turn count mismatch")
        for i, (a, b) in enumerate(crossings):
            _check(a[0] == b[0] and a[0] * (b[1] - a[1]) > 0, layer["name"] + " polarity mismatch")
            sections.append(dict(name=f"turn_{layer['name']}_{i}", layer=layer["name"], kind="turn",
                                 component="ScalarY", center_m=[a[0], 0, layer["z_m"]],
                                 span_m=[layer["width_m"], 0, layer["thickness_m"]],
                                 samples=[256, 1, 20], sign=1 if a[0] > 0 else -1))
    for i, via in enumerate(layout["vias"]):
        a, b = indices[via["start_layer"]], indices[via["end_layer"]]
        # Choose an actual inter-layer dielectric, even when the midpoint
        # between the contacts lands on a third copper sheet.
        z = layout["stackup"]["dielectric_layers"][min(a, b)]["z_m"]
        d = via["drill_m"] + 2 * via["plating_m"]
        sign = 1 if a > b else -1
        if via["group"].endswith("OUT"):
            sign *= -1
        sections.append(dict(name=f"via{i}", group=via["group"], kind="via", component="ScalarZ",
                             center_m=[via["x_m"], via["y_m"], z], span_m=[d, d, 0],
                             samples=[160, 160, 1], sign=sign, bore_m=via["drill_m"],
                             branch=via["end_layer"] if via["net"] == "S" else "P1"))
    core = stage["geometry"].get("core")
    if core:
        z = (core["window_half_height_m"] + core["gap_m"] / 2) / 2
        sections.append(dict(name="post", kind="flux", component="ScalarZ", center_m=[0, 0, z],
                             span_m=[core["center_leg_x_m"], core["center_leg_y_m"], 0],
                             samples=[100, 80, 1], sign=1))
    return sections


def _read_sections(app, folder: Path, stage: dict, currents) -> tuple[dict, dict]:
    """Integrate independent complex current cuts using PM020's SI field reader."""
    import numpy as np
    from planarmag.experiments.terminal_checks import field, zpair

    reporter = app.ofieldsreporter
    hz = stage["parameters"]["values"]["frequency_hz"]
    args = ["Freq:=", f"{hz}Hz", "Phase:=", "0deg"]
    options = ["NAME:ExportOption", "IncludePtInOutput:=", True, "RefCSName:=", "Global",
               "PtInSI:=", True, "FieldInRefCS:=", True]
    cuts, terminals, turns, via_groups, branches = {}, {}, {}, {}, {}
    area_errors = []

    def mm(values):
        return [f"{x * 1000:.12g}mm" for x in values]

    for section in stage["field_sections"]:
        name, kind = section["name"], section["kind"]
        center = np.array(section["center_m"])
        span = np.array(section["span_m"])
        step = span / section["samples"]
        half = (span - step) / 2
        for angle in (0, 90):
            reporter.CalcStack("clear")
            reporter.EnterQty("B" if kind == "flux" else "J")
            reporter.EnterScalar(math.radians(angle))
            reporter.CalcOp("AtPhase")
            reporter.CalcOp(section["component"])
            reporter.ExportOnGrid(str(folder / f"{name}_{angle}.fld"), mm(center - half), mm(center + half),
                                  mm(np.where(step > 0, step, .001)), "PM020 : LastAdaptive", args, options,
                                  "Cartesian", ["0mm", "0mm", "0mm"], False)
        xyz, values = field(folder, name, math.prod(section["samples"]))
        _check(np.allclose(xyz.min(axis=0), center - half, atol=1e-11, rtol=1e-7)
               and np.allclose(xyz.max(axis=0), center + half, atol=1e-11, rtol=1e-7), name + " grid mismatch")
        rms = section["sign"] * values / math.sqrt(2)
        area = float(np.prod(step[step > 0]))
        if kind == "via":
            radius = np.linalg.norm(xyz[:, :2] - center[:2], axis=1)
            inner, outer = section["bore_m"] / 2, span[0] / 2
            rms = rms[(radius >= inner) & (radius <= outer)]
            nominal = math.pi * (outer**2 - inner**2)
            area_errors.append(abs(np.count_nonzero(rms) * area / nominal - 1))
        total = complex(rms.sum() * area)
        if kind == "flux":
            cuts[name] = {"flux_rms_wb": zpair(total), "max_bz_rms_t": float(abs(rms).max())}
            continue
        cuts[name] = {"current_rms_a": zpair(total), "max_normal_j_rms_a_mm2": float(abs(rms).max() * 1e-6)}
        if kind == "terminal":
            terminals[name] = total
        elif kind == "turn":
            turns.setdefault(section["layer"], []).append(total)
        else:
            group = section["group"]
            via_groups.setdefault(group, []).append(total)
            branches[group] = section["branch"]

    ip, isec = currents
    terminal_errors = []
    for net, reference in (("P", ip), ("S", isec)):
        a, b = terminals[net + "_IN"], terminals[net + "_OUT"]
        terminal_errors.extend((abs(a / reference - 1), abs(b / reference - 1), abs((a - b) / reference)))
    layer_current = {name: sum(group) / len(group) for name, group in turns.items()}
    layer_errors = [abs((layer_current["S1"] + layer_current["S2"]) / isec - 1)]
    for layer, group in turns.items():
        expected = ip if layer.startswith("P") else layer_current[layer]
        _check(abs(expected) > 0, "open branch " + layer)
        layer_errors.extend(abs(value / expected - 1) for value in group)
    sharing, via_errors = {}, []
    for name, values in via_groups.items():
        branch = layer_current[branches[name]]
        _check(abs(branch) > 0, "open via group " + name)
        via_errors.append(abs(sum(values) / branch - 1))
        average = sum(map(abs, values)) / len(values)
        _check(average > 0, "no current detected for " + name)
        sharing[name] = {"sum_rms_a": zpair(sum(values)), "max_to_mean": max(map(abs, values)) / average,
                         "current_rms_a": [zpair(v) for v in values]}
    return ({"sections": cuts, "via_groups": sharing},
            {"terminal_fraction": float(max(terminal_errors)), "layer_fraction": float(max(layer_errors)),
             "annulus_fraction": float(max(area_errors)), "via_sum_fraction": float(max(via_errors))})


def _extract(app, folder: Path, stage: dict) -> dict:
    """Check a single mesh against complex terminal power; leave mesh-pair review open."""
    import numpy as np
    from planarmag.experiments.reference6k import impedance
    from planarmag.experiments.terminal_checks import convergence, mesh_length_m, zpair
    from planarmag.experiments.winding_checks import network

    hz = stage["parameters"]["values"]["frequency_hz"]
    solution = "PM020 : LastAdaptive"
    app.odesign.ExportConvergence("PM020", "", str(folder / "mesh.conv"), True)
    app.export_matrix("Matrix1", folder / "Z.txt", setup="PM020", is_format_default=False,
                      width=26, precision=14, is_exponential=True)
    data = app.post.get_solution_data(expressions="SolidLoss", setup_sweep_name=solution,
                                     report_category="AC Magnetic")
    xs, ys = data.get_expression_data(expression="SolidLoss", formula="real", convert_to_SI=True)
    axis, losses = list(map(float, xs)), list(map(float, ys))
    _save(folder / "solid.json", {"axis": axis, "loss_w": losses})
    _check(axis == [hz] and len(losses) == 1 and 0 < losses[0] < math.inf,
           "expected one positive SolidLoss at the commanded frequency")
    copper = {}
    for net in ("P", "S"):
        reporter = app.ofieldsreporter
        reporter.CalcStack("clear")
        reporter.EnterQty("OhmicLoss")
        reporter.EnterVol(net)
        reporter.CalcOp("Integrate")
        reporter.CalculatorWrite(str(folder / (net + ".loss")), ["Solution:=", solution],
                                 ["Freq:=", f"{hz}Hz", "Phase:=", "0deg"])
        raw = (folder / (net + ".loss")).read_text(encoding="utf-8").strip().splitlines()
        copper[net] = float(raw[-1])
        _check(0 < copper[net] < math.inf, "invalid integrated loss in " + net)
    energy, elements, passes = convergence(folder / "mesh.conv")
    ports = [e for e in stage["excitations"] if e.get("port")]
    z = impedance(folder / "Z.txt", int(hz) if float(hz).is_integer() else hz, [e["port"] for e in ports])
    currents = np.array([e["rms_magnitude_a"] * np.exp(1j * np.deg2rad(e["phase_deg"])) for e in ports])
    metrics = network(z, hz, currents)
    # The PM020 reduction lm_2m_h was specific to its 2:1 test winding.
    metrics.pop("lm_2m_h", None)
    metrics["port_power_va"] = [zpair(v) for v in (z @ currents) * currents.conj()]
    adaptive = stage["mesh_adaptive"]["adaptive"]
    readback = _read(folder / "readback.json")
    _check(readback["solid_hash"] == stage["solid_hash"] and readback["solution_type"] == "AC Magnetic",
           "native solution or geometry mismatch")
    setup = readback["setup"]
    _check(setup["Frequency"] == f"{hz}Hz" and setup["MaximumPasses"] == adaptive["maximum_passes"]
           and setup["MinimumPasses"] == adaptive["minimum_passes"] and setup["PercentError"] == adaptive["percent_error"],
           "native setup mismatch")
    _same(mesh_length_m(folder / "Winding.aedt"), readback["mesh"]["max_length_m"], "saved copper mesh")
    _check(elements > 0 and adaptive["minimum_passes"] <= passes <= adaptive["maximum_passes"], "adaptive passes")
    _save(folder / "network.json", {"network": metrics, "volume_loss_w": copper})
    fields, checks = _read_sections(app, folder, stage, currents)
    checks.update(power_fraction=abs(metrics["matrix_power_w"] / losses[0] - 1),
                  volume_fraction=abs(sum(copper.values()) / losses[0] - 1),
                  reciprocity=metrics["reciprocity"], energy_pct=energy)
    limits = {**stage["limits"], "energy_pct": adaptive["percent_error"]}
    failed = [name for name, val in checks.items() if not math.isfinite(val) or val > limits[name]]
    return {"network": metrics, "fixture_included": True, "solid_loss_w": losses[0], "volume_loss_w": copper,
            "fields": fields, "checks": checks, "limits": limits, "failed": failed,
            "elements": elements, "passes": passes, "single_mesh_checks": not failed,
            "physical_validation": "FAILED" if failed else "UNVERIFIED", "pending": ["mesh comparison"]}


def _preflight(stage: dict, project: dict, output: Path) -> dict:
    live = md.preflight_maxwell_design(stage["stage"], project)
    reasons = live["blocking_reasons"]
    if live["stage_spec_sha256"] != stage["spec_hash"]:
        reasons.append("STAGE_CHANGED_AFTER_PLANNING")
    reasons.extend(stage["native_blockers"])
    # Native solve and the immutable evidence copy may be on separate drives.
    for label, directory in (("scratch", Path(tempfile.gettempdir())), ("output", output)):
        try:
            disk = md._probe_disk(directory)
            passed = disk["free_gib"] >= md.DISK_GATE_GIB
            disk.update(gate_gib=md.DISK_GATE_GIB, passed=passed)
            if not passed:
                reasons.append(label.upper() + "_DISK_BELOW_GATE")
        except OSError as exc:
            disk = {"path": str(directory), "passed": False, "error": str(exc)}
            reasons.append(label.upper() + "_DISK_PROBE_UNAVAILABLE")
        live["resource_checks"][label] = disk
    if reasons:
        live.update(ready=False, status="BLOCKED", blocking_reasons=list(dict.fromkeys(reasons)))
    return live


def _worker(folder: Path, expected: str) -> None:
    from planarmag.experiments.campaign import fingerprint, writer
    from planarmag.solvers.maxwell.conduction import native_project, solve_adaptive

    job = _read(folder / "job.json")
    _check(fingerprint(job) == expected, "worker input changed")
    plan, project = _plan(job["design"])
    _check(md.canonical_sha256(plan) == job["plan_hash"], "candidate or native plan changed")
    key, mesh = job["stage"], job["mesh"]
    stage = plan["stages"][key]
    _check(not stage["native_blockers"], str(stage["native_blockers"]))
    solids = _solids(plan["layout"], stage)
    _check(md.canonical_sha256(solids) == stage["solid_hash"], "3D solids changed")
    settings = stage["mesh_adaptive"]["adaptive"]
    spec = {"solver": plan["solver"], "budget": {"max_passes": settings["maximum_passes"],
            "min_free_gib": md.MEMORY_GATE_GIB[key]}, "limits": {"energy_pct": settings["percent_error"]}}
    case = {"mesh": mesh, "hz": stage["parameters"]["values"]["frequency_hz"]}
    # Every worker has its own folder. A shared OS lease closes the race
    # between the final process probe and creation of our isolated desktop.
    with writer(folder.parent / "studio_maxwell.lock"):
        live = _preflight(stage, project, Path(job["output"]))
        _save(folder / "worker_preflight.json", live)
        if not live["ready"]:
            raise BlockingIOError(str(live["blocking_reasons"]))
        with native_project(folder, spec, "Winding.aedt", "Candidate" + key, "EddyCurrent") as (app, free):
            info = _build(app, stage, solids, mesh)
            solve_adaptive(app, folder, spec, case, info, free)
            _check(app.validate_simple(log_file=folder / "validation.log"), "native validation")
            _save(folder / "extracted.json", _extract(app, folder, stage))


def _launch(out: Path, job: dict, budget_s: int) -> dict:
    from planarmag.experiments.campaign import fingerprint, finish_attempt

    folder = Path(tempfile.mkdtemp(prefix="pmv1mw_")).resolve()
    _check(str(folder).isascii(), "ASCII TEMP required for AEDT")
    final = out / "native"
    final.mkdir()
    _save(folder / "job.json", job)
    key = fingerprint(job)
    cmd = [sys.executable, "-B", "-X", "utf8", "-u", "-m", "planarmag.studio.maxwell_winding",
           "--worker", str(folder), "--expect", key]
    started = time.monotonic()
    with (folder / "run.log").open("wb") as log:
        worker = subprocess.Popen(cmd, cwd=folder, stdout=log, stderr=subprocess.STDOUT,
                                  env={**os.environ, "PYTHONPATH": str(ROOT / "src")})
        _save(final / "pending.json", {"pid": worker.pid, "stage": str(folder), "key": key, "command": cmd})
        try:
            code = worker.wait(timeout=budget_s)
        except subprocess.TimeoutExpired:
            return {"status": "BLOCKED", "blocking_reasons": ["WORKER_TIMEBOX"], "pending": str(final / "pending.json")}
    if list(folder.glob("*.lock")):
        return {"status": "BLOCKED", "blocking_reasons": ["NATIVE_LOCK_RETAINED"], "pending": str(final / "pending.json")}
    finish_attempt(folder, final, code, time.monotonic() - started, key, cmd)
    if code:
        error = _read(final / "exit.json") if (final / "exit.json").exists() else {}
        return {"status": error.get("status", "FAILED"), "blocking_reasons": [error.get("error", "check worker log")],
                "native_dir": str(final)}
    extracted = _read(final / "extracted.json")
    return {"status": "FAILED" if extracted["failed"] else "SOLVED", "native_dir": str(final),
            "physical_validation": extracted["physical_validation"], "blocking_reasons": extracted["failed"],
            "extracted": extracted}


def prepare_maxwell(design: dict | None, out_dir, *, execute=False, stage="B", mesh="coarse", project=None) -> dict:
    """Save both B/C recipes, then optionally run one explicitly selected mesh."""
    if stage not in ("B", "C") or mesh not in ("coarse", "fine") or type(execute) is not bool:
        raise ValueError("Expected stage B/C, mesh coarse/fine and a boolean execute")
    root = Path(out_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(dir=root, prefix=f"{stage}_{mesh}_"))
    started = time.monotonic()
    result = {
        "schema_version": SCHEMA, "hardware": "NOT_RELEASED", "stage": stage, "mesh": mesh,
        "created_utc": datetime.now(timezone.utc).isoformat(), "execute_requested": execute,
        "status": "BLOCKED", "prepared": False, "physical_validation": "UNVERIFIED",
        "blocking_reasons": [], "files": {"receipt": str(out / "receipt.json")},
    }

    def record(name, obj):
        file = out / (name + ".json")
        _save(file, obj)
        _check(md.canonical_sha256(_read(file)) == md.canonical_sha256(obj), name + " readback failed")
        result["files"][name] = str(file)

    try:
        if project is not None:
            from planarmag.studio.design_state import resolve_design

            _check(design is None, "choose a frozen design or a project")
            record("project", project)
            design = resolve_design(project)
        _check(isinstance(design, dict), "expected resolved design object")
        record("design", design)
        plan, project = _plan(design)
        plan_hash = md.canonical_sha256(plan)
        result.update(geometry_hash=plan["geometry_hash"], layout_hash=plan["layout_hash"], plan_hash=plan_hash,
                      project_hash=plan["project_sha256"])
        record("plan", plan)
        preflights = {}
        for key, spec in plan["stages"].items():
            preflight = _preflight(spec, project, out)
            if not spec["native_blockers"]:
                record("solids_" + key, _solids(plan["layout"], spec))
            preflights[key] = preflight
        record("preflight", preflights)
        live = preflights[stage]
        result["blocking_reasons"] = list(dict.fromkeys(live["blocking_reasons"]))
        result["resource_checks"] = live["resource_checks"]
        result["stages"] = {k: {"status": v["status"], "blocking_reasons": v["blocking_reasons"],
                                "gate_gib": md.MEMORY_GATE_GIB[k]} for k, v in preflights.items()}
        result["prepared"] = not plan["stages"][stage]["native_blockers"]
        if live["ready"]:
            result["status"] = "PLANNED"
        if execute and live["ready"]:
            pending = next(root.glob("*/native/pending.json"), None)
            if pending:
                result.update(status="BLOCKED", blocking_reasons=["PENDING_NATIVE_ATTEMPT"], pending=str(pending))
            else:
                budget = plan["stages"][stage]["mesh_adaptive"]["planning_budget"]
                job = {"design": design, "stage": stage, "mesh": mesh, "plan_hash": plan_hash, "output": str(out)}
                result.update(_launch(out, job, budget["recommended_timebox_s_per_case"]))
    except (KeyError, TypeError, ValueError, IndexError, OverflowError) as exc:
        result.update(status="BLOCKED" if not result["prepared"] else "FAILED",
                      blocking_reasons=[f"{type(exc).__name__}: {exc}"])
    except OSError as exc:
        result.update(status="FAILED", blocking_reasons=[f"{type(exc).__name__}: {exc}"])
    result["ok"] = result["status"] == "SOLVED" if execute else result["prepared"]
    result["elapsed_s"] = time.monotonic() - started
    result["sha256"] = {name: md._sha256_file(Path(path)) for name, path in result["files"].items() if name != "receipt"}
    _save(out / "receipt.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--design", type=Path, help="Frozen resolved Studio design JSON")
    source.add_argument("--project", type=Path, help="Studio project JSON")
    source.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--expect", help=argparse.SUPPRESS)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--stage", choices=["B", "C"], default="B")
    parser.add_argument("--mesh", choices=["coarse", "fine"], default="coarse")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if args.worker:
        try:
            _worker(args.worker, args.expect)
            outcome = {"status": "SOLVED", "code": 0}
        except Exception as exc:
            traceback.print_exc()
            outcome = {"status": "BLOCKED" if isinstance(exc, BlockingIOError) else "FAILED",
                       "code": 1, "error": f"{type(exc).__name__}: {exc}"}
        _save(args.worker / "exit.json", outcome)
        return outcome["code"]
    if not args.out:
        parser.error("provide --out")
    design = _read(args.design) if args.design else None
    project = _read(args.project) if args.project else None
    result = prepare_maxwell(design, args.out, project=project, execute=args.execute, stage=args.stage, mesh=args.mesh)
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
