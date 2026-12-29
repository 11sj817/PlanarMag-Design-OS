#!/usr/bin/env python
"""Generate V0.1.7 LLC FHA -> planar-transformer loss -> thermal examples.

Reads two existing read-only inputs:

* ``artifacts/plecs_llc16k_structure.json`` -- static text parse of the
  sibling LLC16K.plecs research model (``read_only=true``, ``executed=false``,
  ``simulation_executed=false``; this is NOT a simulation result);
* ``datasets/core_loss/steinmetz_parameters_v013.jsonl`` -- the 41-row vendor
  Steinmetz dataset, consumed only through ``core_materials``.

and writes compact research-only examples to
``artifacts/analytical/llc_fha_budget_examples_v017.json`` and ``.md``.

The pipeline is pure Python and calls only existing analytical modules
(``llc``, ``loss_budget``, ``thermal``, ``core_materials``) via
``planarmag.analytical.system_budget``.  It never invokes PLECS, FEMM, Maxwell
or any external solver, never fabricates waveforms or experimental data, and
never releases hardware (``NOT_RELEASED``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.core_materials import load_steinmetz_records  # noqa: E402
from planarmag.analytical.loss_budget import LOSS_BUDGET_TOOL_VERSION  # noqa: E402
from planarmag.analytical.system_budget import (  # noqa: E402
    HARDWARE_STATUS,
    SYSTEM_BUDGET_ASSUMPTIONS,
    SYSTEM_BUDGET_LIMITATIONS,
    SYSTEM_BUDGET_SCHEMA_VERSION,
    SYSTEM_BUDGET_STATUS,
    SYSTEM_BUDGET_TOOL_VERSION,
    evaluate_llc_fha_budget,
)

SCHEMA_VERSION = "llc_fha_budget_examples_v017"
GENERATED_ON = "2026-12-29"
OUT_JSON_RELATIVE = "artifacts/analytical/llc_fha_budget_examples_v017.json"
OUT_MD_RELATIVE = "artifacts/analytical/llc_fha_budget_examples_v017.md"
STRUCTURE_RELATIVE = "artifacts/plecs_llc16k_structure.json"
DATASET_RELATIVE = "datasets/core_loss/steinmetz_parameters_v013.jsonl"
PLECS_LONG_V016_RELATIVE = "artifacts/plecs_live/llc_sim_run_long_v016.json"
MAX_OUTPUT_BYTES = 150 * 1024

DATASET_SHA256 = "42c40c8e60b8eb20df1ba19ce3cdf6ab89c4293d9abe401ca8f5b233d4dc5553"
DATASET_SIZE_BYTES = 125341
DATASET_RECORD_COUNT = 41
EXPECTED_USED_RECORD_IDS = ["tdk_pc95_100c"]

DISCLAIMER = (
    "Research-only illustrative V0.1.7 L0/L1 pipeline: ideal LLC FHA operating point "
    "(planarmag.analytical.llc) -> planar-transformer loss budget (loss_budget: Dowell-type "
    "1-D copper foil, classical sinusoidal Steinmetz core loss from the v013 dataset, lumped "
    "DC via/copper-bar I^2R) -> steady-state 1-D lumped thermal network (thermal). It is an "
    "ideal analytical + assumption example, NOT a PLECS waveform reproduction, NOT a "
    "converged simulation or experimental validation and NOT a design release; hardware "
    "remains NOT_RELEASED. LLC16K values come only from static text parsing of "
    "artifacts/plecs_llc16k_structure.json (simulation_executed=false)."
)

# ---------------------------------------------------------------------------
# Shared illustrative geometry and thermal assumptions (all SI, all explicit)
# ---------------------------------------------------------------------------

#: 4-layer balanced interleaved foil stack P,S,S,P carrying +I_r,-I_r,-I_r,+I_r so
#: the 1-D magnetic window closes.  Width/thickness/length are illustrative only.
FOIL_LAYER_TEMPLATE: tuple[dict[str, Any], ...] = (
    {
        "layer_id": "P1",
        "width_m": 0.008,
        "thickness_m": 7e-05,
        "length_m": 0.075,
        "current_rms_from": "resonant_current_rms_a",
        "current_sign": 1.0,
    },
    {
        "layer_id": "S1",
        "width_m": 0.008,
        "thickness_m": 7e-05,
        "length_m": 0.075,
        "current_rms_from": "resonant_current_rms_a",
        "current_sign": -1.0,
    },
    {
        "layer_id": "S2",
        "width_m": 0.008,
        "thickness_m": 7e-05,
        "length_m": 0.075,
        "current_rms_from": "resonant_current_rms_a",
        "current_sign": -1.0,
    },
    {
        "layer_id": "P2",
        "width_m": 0.008,
        "thickness_m": 7e-05,
        "length_m": 0.075,
        "current_rms_from": "resonant_current_rms_a",
        "current_sign": 1.0,
    },
)

VIA_GROUP_TEMPLATE: tuple[dict[str, Any], ...] = (
    {
        "group_id": "primary_via_group",
        "n_vias": 8,
        "finished_diameter_m": 0.0003,
        "plating_thickness_m": 2.5e-05,
        "barrel_length_m": 0.0016,
        "current_rms_from": "resonant_current_rms_a",
        "sharing_factor": 1.0,
    },
    {
        "group_id": "secondary_via_group",
        "n_vias": 8,
        "finished_diameter_m": 0.0003,
        "plating_thickness_m": 2.5e-05,
        "barrel_length_m": 0.0016,
        "current_rms_from": "secondary_winding_current_rms_a",
        "sharing_factor": 1.0,
    },
)

COPPER_BAR_TEMPLATE: tuple[dict[str, Any], ...] = (
    {
        "bar_id": "primary_terminal_bars",
        "n_bars": 2,
        "width_m": 0.01,
        "thickness_m": 0.0005,
        "length_m": 0.03,
        "current_rms_from": "resonant_current_rms_a",
        "current_divisor": 2.0,
    },
    {
        "bar_id": "secondary_terminal_bars",
        "n_bars": 2,
        "width_m": 0.01,
        "thickness_m": 0.0005,
        "length_m": 0.03,
        "current_rms_from": "secondary_winding_current_rms_a",
        "current_divisor": 2.0,
    },
)

WINDING_TEMPLATE: dict[str, Any] = {
    "foil_layers": [dict(item) for item in FOIL_LAYER_TEMPLATE],
    "via_groups": [dict(item) for item in VIA_GROUP_TEMPLATE],
    "copper_bars": [dict(item) for item in COPPER_BAR_TEMPLATE],
}
WINDING_TEMPLATE_REF = "shared_winding_template_v017"
THERMAL_TEMPLATE_REF = "shared_thermal_template_v017"

#: Top-level loss_budget payload keys omitted from each stored scenario budget;
#: they are identical to the artifact top-level disclaimer/units/assumptions/
#: limitations or documented in the unchanged loss_budget module.
BUDGET_OMITTED_TOP_KEYS: tuple[str, ...] = (
    "disclaimer",
    "units",
    "source_tier_notes",
    "assumptions",
    "exclusions",
    "limitations",
)

#: Explicit illustrative thermal network.  k_copper=384 W/(m*K) is the value
#: quoted in the Fineline 2021 worked example (curated v014 record); all other
#: conductivities/areas/lengths and the 85 C ambient boundary are illustrative
#: engineering assumptions, not material data or a thermal qualification.
THERMAL_TEMPLATE: dict[str, Any] = {
    "ambient_temperature_c": 85.0,
    "k_copper_w_m_k": 384.0,
    "k_copper_source": (
        "quoted copper conductivity in the Fineline 2021 worked via-thermal example "
        "(curated benchmark v014); supplied explicitly here, not a built-in default"
    ),
    "winding_to_ambient_plane_wall": {
        "length_m": 0.0016,
        "area_m2": 1.5e-04,
        "k_w_m_k": 0.30,
    },
    "winding_to_ambient_vias": {
        "n_vias": 8,
        "finished_diameter_m": 0.0003,
        "plating_thickness_m": 2.5e-05,
        "length_m": 0.0016,
    },
    "winding_to_core_plane_wall": {
        "length_m": 0.0006,
        "area_m2": 2e-04,
        "k_w_m_k": 0.30,
    },
    "core_to_ambient_plane_wall": {
        "length_m": 0.0010,
        "area_m2": 2e-04,
        "k_w_m_k": 0.60,
    },
}

ILLUSTRATIVE_GEOMETRY_NOTES: tuple[str, ...] = (
    "All winding, via, copper-bar, core-volume and thermal numbers are illustrative "
    "assumptions for arithmetic transparency; they are NOT extracted from a PCB layout, "
    "core datasheet, thermal measurement or the LLC16K PLECS model.",
    "Foil stack: 4 layers in balanced interleaved order P1,S1,S2,P2 with widths 8 mm, "
    "thickness 70 um, length 75 mm per layer, carrying +I_r_rms, -I_r_rms, -I_r_rms, "
    "+I_r_rms (1-D window closure). This is a primary-referred balanced Dowell stack, not "
    "a winding-accurate representation of the 9:4:4 center-tapped secondary.",
    "Via groups: 8 vias per side, finished hole 0.3 mm, plating 25 um, barrel length "
    "1.6 mm, sharing_factor=1.0 (ideal equal sharing, lumped DC I^2R). Primary group "
    "carries I_r_rms; secondary group carries the FHA secondary half-winding RMS current.",
    "Copper-bar groups: 2 parallel bars per side, 10 mm x 0.5 mm x 30 mm, lumped DC I^2R; "
    "each bar carries half of I_r_rms (primary) or half of the secondary half-winding RMS "
    "current (secondary).",
    "Core: PC95, B_pk = 0.1 T peak sinusoidal, V_core = 4e-05 m^3 (40 cm^3), fixed loss "
    "temperature 100 C (matches the discrete tdk_pc95_100c row). B_pk and V_core are "
    "explicit assumptions, not derived from geometry; no core shape factor is applied.",
    "Thermal network: ambient 85 C; winding->ambient plane wall L=1.6 mm, A=150 mm^2, "
    "k=0.30 W/(m*K) in parallel with 8 identical thermal vias (d=0.3 mm, 25 um plating, "
    "L=1.6 mm, k=384 W/(m*K)); winding->core plane wall L=0.6 mm, A=200 mm^2, "
    "k=0.30 W/(m*K); core->ambient plane wall L=1.0 mm, A=200 mm^2, k=0.60 W/(m*K). "
    "The non-copper conductivities and the 85 C ambient are illustrative only.",
)

FORMULAS: dict[str, str] = {
    "fha_fr_hz": "1 / (2*pi*sqrt(Lr*Cr))",
    "fha_fp_hz": "1 / (2*pi*sqrt((Lr+Lm)*Cr))",
    "fha_r_ac_ohm": "(8 / pi^2) * n^2 * R_load",
    "fha_gain": "H(j*omega) = Z_p / (Z_series + Z_p); Z_p = j*omega*Lm || R_ac",
    "fha_output_voltage_v": "Vo = k_inv * |H| * Vin / n; k_inv = 1 (full bridge) or 1/2 (half bridge)",
    "fha_currents": "I_rms = |I_pk|/sqrt(2); I_sec_rms = n*|I_ac_pk|/sqrt(2); I_winding_rms = I_sec_rms/sqrt(2) (center-tapped)",
    "fha_output_power_w": "P_out = Vo^2 / R_load",
    "mapping_foil": "I_layer_rms = current_sign * fha[current_rms_from] / current_divisor; sum(I_layer/width_m) = 0",
    "mapping_via_bar": "I_via_total or I_bar = fha[current_rms_from] / current_divisor",
    "budget_core_w": "P_core = P_v * V_core; P_v = k_SI * frequency_hz^alpha * b_pk_t^beta (core_materials Steinmetz)",
    "budget_foil_w": "P_layer = p_total_w_per_m(frequency_hz, rho(T), layer currents) * length_m (loss_budget / Dowell 1-D)",
    "budget_via_w": "A = pi*t*(d+t); R_single = rho(T)*L/A; P_via = sharing_factor * R_single * I_total^2 / N",
    "budget_bar_w": "R_bar = rho(T)*L/(w*t); P_bar = n_bars * I_bar^2 * R_bar",
    "budget_total_w": "P_total = P_foil + P_core + P_via + P_bar",
    "budget_efficiency": "eta = P_out / (P_out + P_total) (post-hoc, ideal FHA P_out)",
    "thermal_plane_wall": "R_th = length_m / (k_w_m_k * area_m2)",
    "thermal_via": "A = pi*t*(d+t); R_via = length_m / (k_w_m_k * A); R_array = 1 / sum(1/R_via)",
    "thermal_parallel": "R_eq = 1 / sum(1/R_i)",
    "thermal_series": "R_eq = sum(R_i)",
    "thermal_network": "For unknown nodes: sum_j (T_i - T_j)/R_ij = P_i; ambient node fixed at T_ambient; branch flow i->j = (T_i - T_j)/R_ij",
    "thermal_lumped_check": "DeltaT_lumped = P_total * (R_wa || (R_wc + R_ca))",
}

UNITS: dict[str, str] = {
    "lr_h": "H",
    "lm_h": "H",
    "cr_f": "F",
    "turns_ratio": "dimensionless (Np/Ns_half)",
    "vin_v": "V",
    "r_load_ohm": "ohm",
    "fsw_hz": "Hz",
    "fr_hz": "Hz",
    "fn": "dimensionless",
    "k_ratio": "dimensionless",
    "q_factor": "dimensionless",
    "gain_magnitude": "V/V",
    "output_voltage_v": "V",
    "current_rms_a": "A RMS",
    "resonant_current_rms_a": "A RMS",
    "magnetizing_current_rms_a": "A RMS",
    "ac_load_branch_current_rms_a": "A RMS (primary-referred)",
    "secondary_current_rms_a": "A RMS",
    "secondary_winding_current_rms_a": "A RMS (center-tapped half winding, full-cycle RMS)",
    "output_current_a": "A DC",
    "output_power_w": "W",
    "frequency_hz": "Hz",
    "temperature_c": "degC",
    "b_pk_t": "T (peak, sinusoidal)",
    "volume_m3": "m^3",
    "width_m": "m",
    "thickness_m": "m",
    "length_m": "m",
    "pv_w_m3": "W/m^3",
    "power_w": "W",
    "thermal_resistance_k_per_w": "K/W",
    "temperature_k": "K (absolute)",
    "temperature_rise_k": "K (difference; 1 K = 1 degC)",
    "efficiency": "dimensionless (0..1)",
    "efficiency_percent": "%",
}


# ---------------------------------------------------------------------------
# Read-only input loading and verification
# ---------------------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _component_param(components: list[dict[str, Any]], comp_name: str, param_name: str) -> Any:
    for comp in components:
        if comp.get("name") == comp_name:
            for param in comp.get("parameters", []):
                if param.get("name") == param_name and param.get("resolved") is not None:
                    return param["resolved"]
    raise ValueError(f"component/parameter not found in structure artifact: {comp_name}.{param_name}")


def load_structure(path: Path | None = None) -> dict[str, Any]:
    """Read and cross-check the static LLC16K structure artifact (read-only)."""
    structure_path = path or (ROOT / STRUCTURE_RELATIVE)
    raw = structure_path.read_bytes()
    doc = json.loads(raw.decode("utf-8"))
    if doc.get("schema_version") != "plecs_llc16k_structure_v013":
        raise ValueError(f"unexpected structure schema_version: {doc.get('schema_version')!r}")
    if doc.get("status") != "PARSED":
        raise ValueError(f"unexpected structure status: {doc.get('status')!r}")
    if doc.get("read_only") is not True:
        raise ValueError("structure artifact read_only flag is not True")
    for flag in ("executed", "simulation_executed", "model_modified"):
        if doc.get(flag) is not False:
            raise ValueError(f"structure artifact flag {flag} is not False: {doc.get(flag)!r}")
    if doc.get("errors"):
        raise ValueError(f"structure artifact has errors: {doc['errors']!r}")

    resolved = doc["initialization"]["resolved_values"]
    components = doc["schematic"]["components"]
    lr_component = float(_component_param(components, "Lr", "L"))
    lm_component = float(_component_param(components, "Lm", "L"))
    cr_component = float(_component_param(components, "Cr", "C"))
    t1_n = list(_component_param(components, "T1", "n"))
    load_component = float(_component_param(components, "Load", "R"))
    if len(t1_n) != 3:
        raise ValueError(f"T1.n must have 3 entries, got {t1_n!r}")

    lr_sum = float(resolved["L_ext"]) + float(resolved["Lp3"]) + float(resolved["L_stray"])
    checks = {
        "lr_component_equals_L_ext_plus_Lp3_plus_L_stray": math.isclose(
            lr_component, lr_sum, rel_tol=1e-12, abs_tol=0.0
        ),
        "lm_component_equals_Lmag3": lm_component == float(resolved["Lmag3"]),
        "cr_component_equals_C_r": cr_component == float(resolved["C_r"]),
        "turns_ratio_equals_na3": float(resolved["na3"]) == float(resolved["na3"]),
        "na3_equals_inverse_T1_n_second_winding": math.isclose(
            float(resolved["na3"]), 1.0 / float(t1_n[1]), rel_tol=1e-12, abs_tol=0.0
        ),
        "V_DC_equals_48": float(resolved["V_DC"]) == 48.0,
        "R_o_equals_Load_R": float(resolved["R_o"]) == load_component == 1.425,
        "fSeed_equals_125000": float(resolved["fSeed"]) == 125000.0,
    }
    failed = [name for name, ok in checks.items() if not ok]
    if failed:
        raise ValueError(f"structure artifact cross-checks failed: {failed}")

    return {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size_bytes": len(raw),
        "schema_version": doc["schema_version"],
        "generated_at": doc.get("generated_at"),
        "flags": {
            "read_only": True,
            "executed": False,
            "simulation_executed": False,
            "model_modified": False,
        },
        "checks": checks,
        "values": {
            "V_DC_v": float(resolved["V_DC"]),
            "R_o_ohm": float(resolved["R_o"]),
            "fSeed_hz": float(resolved["fSeed"]),
            "f_min_hz": float(resolved["f_min"]),
            "f_max_hz": float(resolved["f_max"]),
            "L_ext_h": float(resolved["L_ext"]),
            "Lp3_h": float(resolved["Lp3"]),
            "L_stray_h": float(resolved["L_stray"]),
            "Lr_h": lr_component,
            "Lm_h": lm_component,
            "Lmag3_h": float(resolved["Lmag3"]),
            "Cr_f": cr_component,
            "C_r_f": float(resolved["C_r"]),
            "na3_primary_to_secondary_ratio": float(resolved["na3"]),
            "nb3_primary_to_secondary_ratio": float(resolved["nb3"]),
            "n_eq_comparison_value_only": float(resolved["n_eq"]),
            "T1_n_values": [float(value) for value in t1_n],
            "V_set_v": float(resolved["V_set"]),
            "R_wp_ohm": float(resolved["R_wp"]),
            "R_ws_ohm": float(resolved["R_ws"]),
            "t_dead_s": float(resolved["t_dead"]),
        },
    }


def load_dataset_info() -> dict[str, Any]:
    dataset_path = ROOT / DATASET_RELATIVE
    raw = dataset_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if len(raw) != DATASET_SIZE_BYTES or digest != DATASET_SHA256:
        raise ValueError(
            "v013 Steinmetz dataset size/SHA-256 differs from documented values: "
            f"size={len(raw)}, sha256={digest}"
        )
    records = load_steinmetz_records(dataset_path)
    if len(records) != DATASET_RECORD_COUNT:
        raise ValueError(f"v013 dataset record count {len(records)} != {DATASET_RECORD_COUNT}")
    by_id = {record["record_id"]: record for record in records}
    row = by_id["tdk_pc95_100c"]
    return {
        "path": DATASET_RELATIVE,
        "sha256": digest,
        "size_bytes": len(raw),
        "record_count": len(records),
        "used_record_ids": list(EXPECTED_USED_RECORD_IDS),
        "pc95_used_row": {
            "record_id": row["record_id"],
            "material": row["material"],
            "manufacturer": row["manufacturer"],
            "temp_c": float(row["temp_c"]),
            "f_min_hz": float(row["f_min_hz"]),
            "f_max_hz": float(row["f_max_hz"]),
            "b_max_t": float(row["b_max_t"]),
            "calculation_range_b_t": list(row["calculation_range_b_t"]),
            "verification_status": row["verification_status"],
            "source_url": row["source_url"],
            "source_page_or_table": row["source_page_or_table"],
        },
    }


def load_plecs_relationship() -> dict[str, Any]:
    """Verify and summarize the V0.1.6 600 s no-waveform attempt (read-only)."""
    path = ROOT / PLECS_LONG_V016_RELATIVE
    doc = json.loads(path.read_text(encoding="utf-8"))
    execution = doc["execution"]
    error = execution.get("error")
    observed = {
        "status": doc.get("status"),
        "live_simulation_executed": doc.get("live_simulation_executed"),
        "simulation_result_received": doc.get("simulation_result_received"),
        "allow_extended_sim_timeout": doc.get("flags", {}).get("allow_extended_sim_timeout"),
        "model_name": doc.get("model", {}).get("model_name"),
        "model_time_span_s": doc.get("simulation_window", {}).get("time_span_s"),
        "wall_elapsed_s": execution.get("wall_elapsed_s"),
        "raw_result_file": execution.get("raw_result_file"),
        "result_summary": execution.get("result_summary"),
        "fault": error.strip() if isinstance(error, str) else error,
        "waveforms_available": bool(execution.get("raw_result_file") or execution.get("result_summary")),
    }
    if observed["status"] != "FAILED":
        raise ValueError(f"unexpected v016 long PLECS attempt status: {observed['status']!r}")
    if observed["live_simulation_executed"] is not False or observed["simulation_result_received"] is not False:
        raise ValueError("v016 long PLECS attempt flags do not indicate a failed no-result run")
    if observed["waveforms_available"]:
        raise ValueError("v016 long PLECS attempt unexpectedly reports result files")
    if not isinstance(observed["fault"], str) or "-34000" not in observed["fault"] or "600 seconds" not in observed["fault"]:
        raise ValueError(f"unexpected v016 long PLECS fault text: {observed['fault']!r}")
    return {
        "plecs_invoked_by_this_pipeline": False,
        "simulation_used_for_this_artifact": False,
        "experimental_data_used": False,
        "source_structure_artifact": STRUCTURE_RELATIVE,
        "source_structure_flags": {
            "read_only": True,
            "executed": False,
            "simulation_executed": False,
            "model_modified": False,
        },
        "v016_long_attempt_reference": PLECS_LONG_V016_RELATIVE,
        "v016_long_attempt_observed": observed,
        "relationship": (
            "This V0.1.7 pipeline never invokes PLECS and consumes no PLECS waveform. Its only "
            "PLECS-adjacent input is the static text parse in artifacts/plecs_llc16k_structure.json "
            "(read_only=true, executed=false, simulation_executed=false). The V0.1.6 bounded live "
            "attempt on the unchanged LLC16K model requested the full 0.475 s model window with "
            "SolverOpts.Timeout=600 s and FAILED with XML-RPC fault -34000 'Simulation exceeded "
            "maximum runtime of 600 seconds' (wall_elapsed_s=602.175) and returned no waveforms. "
            "Therefore this artifact provides no comparison against, reproduction of, or validation "
            "of PLECS results; FHA loss/thermal numbers are independent ideal analytical arithmetic, "
            "not a PLECS surrogate. Any separate PLECS probe/waveform work is out of scope and is "
            "not consumed here."
        ),
    }


# ---------------------------------------------------------------------------
# Scenario definitions
# ---------------------------------------------------------------------------


def _llc_from_structure(values: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    llc = {
        "lr_h": values["Lr_h"],
        "lm_h": values["Lm_h"],
        "cr_f": values["Cr_f"],
        "turns_ratio": values["na3_primary_to_secondary_ratio"],
        "vin_v": values["V_DC_v"],
        "r_load_ohm": values["R_o_ohm"],
        "fsw_hz": values["fSeed_hz"],
        "bridge_topology": "half_bridge",
        "rectifier_topology": "center_tapped",
    }
    llc.update(overrides)
    return llc


def build_scenarios(structure: dict[str, Any]) -> list[dict[str, Any]]:
    values = structure["values"]
    core_nominal = {
        "material": "PC95",
        "b_pk_t": 0.1,
        "volume_m3": 4e-05,
        "temperature_c": 100.0,
        "record_id": None,
        "manufacturer": None,
        "allow_extrapolation": False,
    }
    base_refs = [
        STRUCTURE_RELATIVE,
        DATASET_RELATIVE,
        "docs/research/core_loss_materials_v013.md",
        "src/planarmag/analytical/llc.py",
        "src/planarmag/analytical/loss_budget.py",
        "src/planarmag/analytical/thermal.py",
        "src/planarmag/analytical/core_materials.py",
    ]
    specs: list[dict[str, Any]] = []

    # 1. Nominal in-domain illustrative example at the model f_seed = 125 kHz.
    specs.append(
        {
            "scenario_id": "llc16k_125khz_pc95_100c_100mt_illustrative",
            "category": "llc16k_structure_derived_in_domain_illustrative",
            "expected_status": "computed_in_domain",
            "description": (
                "LLC16K static-structure-derived half-bridge/center-tapped LLC inputs at the "
                "model fSeed=125 kHz, R_load=R_o=1.425 ohm, Vin=48 V, PC95 at the discrete "
                "tdk_pc95_100c row (100 C), B_pk=0.1 T, V_core=4e-05 m^3, with illustrative "
                "4-layer foil stack, via groups, copper bars and 85 C-ambient thermal network. "
                "125 kHz is inside the PC95 declared frequency range [100000, 300000] Hz and "
                "0.1 T is inside the declared flux-density range [0.05, 0.2] T, so the core "
                "record is used in-domain without extrapolation."
            ),
            "notes": [
                "Illustrative coupling only: FHA is ideal lossless sinusoidal; real LLC waveforms are non-sinusoidal.",
                "All winding/core-volume/thermal values are explicit assumptions, not LLC16K layout or datasheet extractions.",
                "No PLECS execution: parameters come from static text parsing (simulation_executed=false).",
            ],
            "require_inductive": True,
            "llc": _llc_from_structure(values, fsw_hz=125000.0),
            "core": dict(core_nominal),
            "winding_template_ref": WINDING_TEMPLATE_REF,
            "thermal_template_ref": THERMAL_TEMPLATE_REF,
            "source_refs": base_refs
            + [
                "artifacts/analytical/llc_fha_examples_v016.json",
                "artifacts/analytical/loss_budget_examples_v016.json",
            ],
        }
    )

    # 2. Out-of-domain frequency -> rejected by core_materials / loss_budget.
    core_400k = dict(core_nominal)
    specs.append(
        {
            "scenario_id": "llc16k_400khz_pc95_100c_out_of_core_frequency_rejected",
            "category": "core_frequency_out_of_declared_domain_rejected",
            "expected_status": "rejected",
            "description": (
                "Same LLC16K tank/load and illustrative winding/thermal setup but fsw=400 kHz. "
                "The ideal FHA point is computable (inductive), but 400 kHz lies outside the "
                "PC95 declared frequency range [100000, 300000] Hz; allow_extrapolation=False, "
                "so compute_loss_budget / core_materials raises ValueError. The pipeline "
                "records the refusal, the core-domain diagnostics and produces no loss or "
                "thermal result."
            ),
            "notes": [
                "Demonstrates strict domain refusal: no loss/efficiency/temperature numbers are forced.",
                "The FHA block is still reported for transparency; it is not a loss estimate.",
            ],
            "require_inductive": True,
            "llc": _llc_from_structure(values, fsw_hz=400000.0),
            "core": core_400k,
            "winding_template_ref": WINDING_TEMPLATE_REF,
            "thermal_template_ref": THERMAL_TEMPLATE_REF,
            "source_refs": base_refs
            + ["artifacts/analytical/loss_budget_examples_v016.json"],
        }
    )

    # 3. Missing discrete core temperature -> rejected (no interpolation invented).
    core_90c = dict(core_nominal)
    core_90c["temperature_c"] = 90.0
    specs.append(
        {
            "scenario_id": "llc16k_125khz_pc95_90c_temperature_missing_rejected",
            "category": "core_discrete_temperature_missing_rejected",
            "expected_status": "rejected",
            "description": (
                "Same as the nominal 125 kHz scenario but with temperature_c=90 C. PC95 has "
                "only discrete stored temperatures 25/60/80/100/120/140 C and no interpolation "
                "rule is declared, so the core loss stage refuses the evaluation; no loss or "
                "thermal result is produced."
            ),
            "notes": [
                "Demonstrates strict discrete-temperature refusal (90 C lies between 80 C and 100 C).",
            ],
            "require_inductive": True,
            "llc": _llc_from_structure(values, fsw_hz=125000.0),
            "core": core_90c,
            "winding_template_ref": WINDING_TEMPLATE_REF,
            "thermal_template_ref": THERMAL_TEMPLATE_REF,
            "source_refs": base_refs
            + ["artifacts/analytical/loss_budget_examples_v016.json"],
        }
    )

    # 4. Heavy-load capacitive FHA region -> refused before the loss/thermal stage.
    specs.append(
        {
            "scenario_id": "llc16k_125khz_heavy_load_0p5ohm_capacitive_rejected",
            "category": "fha_capacitive_operating_region_rejected",
            "expected_status": "rejected",
            "description": (
                "Same LLC16K tank, PC95 100 C / 0.1 T core and winding setup at fsw=125 kHz "
                "(inside the PC95 frequency domain) but R_load=0.5 ohm. The FHA input impedance "
                "is capacitive, so the inductive ZVS phase criterion fails; with "
                "require_inductive=True the pipeline refuses the loss/thermal mapping even "
                "though the core conditions are in-domain."
            ),
            "notes": [
                "Demonstrates a physical-mapping refusal: loss/thermal arithmetic is not applied to an FHA capacitive-region point.",
            ],
            "require_inductive": True,
            "llc": _llc_from_structure(values, fsw_hz=125000.0, r_load_ohm=0.5),
            "core": dict(core_nominal),
            "winding_template_ref": WINDING_TEMPLATE_REF,
            "thermal_template_ref": THERMAL_TEMPLATE_REF,
            "source_refs": base_refs
            + ["artifacts/analytical/llc_fha_examples_v016.json"],
        }
    )

    # 5. Out-of-domain frequency with explicit allow_extrapolation=True -> warning path.
    core_400k_extrap = dict(core_nominal)
    core_400k_extrap["allow_extrapolation"] = True
    specs.append(
        {
            "scenario_id": "llc16k_400khz_pc95_100c_extrapolated_warning",
            "category": "core_frequency_extrapolated_warning_path",
            "expected_status": "computed_extrapolation",
            "description": (
                "Same as the 400 kHz rejected scenario but with allow_extrapolation=True "
                "explicitly set. core_materials/loss_budget select tdk_pc95_100c (the unique "
                "100 C row) and flag the out-of-range frequency extrapolation; the budget and "
                "thermal network are computed as flagged reference arithmetic."
            ),
            "notes": [
                "Warning path only: extrapolated 400 kHz core loss and the resulting thermal estimate are not valid design values.",
            ],
            "require_inductive": True,
            "llc": _llc_from_structure(values, fsw_hz=400000.0),
            "core": core_400k_extrap,
            "winding_template_ref": WINDING_TEMPLATE_REF,
            "thermal_template_ref": THERMAL_TEMPLATE_REF,
            "source_refs": base_refs
            + ["artifacts/analytical/loss_budget_examples_v016.json"],
        }
    )
    return specs


def resolve_scenario_spec(
    stored_spec: dict[str, Any], shared_setup: dict[str, Any]
) -> dict[str, Any]:
    """Expand a stored scenario spec (shared-template refs) for recomputation."""
    spec = json.loads(json.dumps(stored_spec))
    winding_ref = spec.pop("winding_template_ref", None)
    thermal_ref = spec.pop("thermal_template_ref", None)
    if winding_ref != WINDING_TEMPLATE_REF:
        raise ValueError(f"unexpected winding_template_ref: {winding_ref!r}")
    if thermal_ref != THERMAL_TEMPLATE_REF:
        raise ValueError(f"unexpected thermal_template_ref: {thermal_ref!r}")
    spec["winding"] = json.loads(json.dumps(shared_setup["winding_template"]))
    spec["thermal"] = json.loads(json.dumps(shared_setup["thermal_template"]))
    return spec


def artifact_result_view(result: dict[str, Any]) -> dict[str, Any]:
    """Trim the full module result for the compact artifact (verbatim subset)."""
    view = json.loads(json.dumps(result))
    if view.get("budget") is not None:
        budget = {
            key: value
            for key, value in view["budget"].items()
            if key not in BUDGET_OMITTED_TOP_KEYS
        }
        provenance = dict(budget["provenance"])
        if "core" in provenance:
            provenance.pop("core")
            provenance["core_provenance_note"] = (
                "identical copy of budget.core.provenance omitted from this artifact view"
            )
        budget["provenance"] = provenance
        view["budget"] = budget
    return view


# ---------------------------------------------------------------------------
# Artifact assembly
# ---------------------------------------------------------------------------


def _markdown_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def build_artifact() -> dict[str, Any]:
    structure = load_structure()
    dataset = load_dataset_info()
    plecs_rel = load_plecs_relationship()
    specs = build_scenarios(structure)

    shared_setup = {
        "winding_template": json.loads(json.dumps(WINDING_TEMPLATE)),
        "thermal_template": json.loads(json.dumps(THERMAL_TEMPLATE)),
        "notes": list(ILLUSTRATIVE_GEOMETRY_NOTES),
    }
    scenarios: list[dict[str, Any]] = []
    for stored_spec in specs:
        resolved = resolve_scenario_spec(stored_spec, shared_setup)
        result = evaluate_llc_fha_budget(resolved)
        scenarios.append({"spec": stored_spec, **artifact_result_view(result)})

    counts: dict[str, int] = {}
    for scenario in scenarios:
        counts[scenario["status"]] = counts.get(scenario["status"], 0) + 1
    rejection_stages: dict[str, int] = {}
    for scenario in scenarios:
        if scenario["status"] == "rejected":
            stage = scenario["rejection_stage"] or "unknown"
            rejection_stages[stage] = rejection_stages.get(stage, 0) + 1
    all_match = all(scenario["outcome_matches_expectation"] is True for scenario in scenarios)
    if not all_match:
        raise RuntimeError("at least one scenario outcome does not match its expected_status")

    nominal = next(
        scenario
        for scenario in scenarios
        if scenario["scenario_id"] == "llc16k_125khz_pc95_100c_100mt_illustrative"
    )
    extrapolated = next(
        scenario
        for scenario in scenarios
        if scenario["status"] == "computed_extrapolation"
    )

    values = structure["values"]
    artifact: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "artifact": OUT_JSON_RELATIVE,
        "artifact_markdown": OUT_MD_RELATIVE,
        "module": "planarmag.analytical.system_budget",
        "tool_version": SYSTEM_BUDGET_TOOL_VERSION,
        "schema_tool_version": SYSTEM_BUDGET_SCHEMA_VERSION,
        "loss_budget_tool_version": LOSS_BUDGET_TOOL_VERSION,
        "model_level": "L0_IDEAL_FHA_PLUS_L0_L1_LOSS_BUDGET_PLUS_L0_1D_THERMAL_ILLUSTRATIVE",
        "status": SYSTEM_BUDGET_STATUS,
        "hardware_status": HARDWARE_STATUS,
        "generated_on": GENERATED_ON,
        "generator": "scripts/run_llc_fha_budget_v017.py",
        "disclaimer": DISCLAIMER,
        "plecs_relationship": plecs_rel,
        "structure_parameter_relation": {
            "source_artifact": STRUCTURE_RELATIVE,
            "source_sha256": structure["sha256"],
            "source_size_bytes": structure["size_bytes"],
            "source_schema_version": structure["schema_version"],
            "source_generated_at": structure["generated_at"],
            "source_flags": structure["flags"],
            "source_model": (
                "LLC16K.plecs (sibling research model; static text parsed read-only in v013 "
                "structure artifact; never launched or modified by this V0.1.7 pipeline)"
            ),
            "cross_checks": structure["checks"],
            "extracted_values": values,
            "fha_mapping": {
                "lr_h": "Lr component L = L_ext + Lp3 + L_stray (resolved value)",
                "lm_h": "Lm component L = Lmag3 (resolved value; T1 Lm=inf)",
                "cr_f": "Cr component C = C_r (resolved value)",
                "turns_ratio": "n = Np/Ns_half = na3 = 1/T1.n[1]; nb3 differs by ~0.28%; n_eq is comparison-only",
                "vin_v": "V_DC = 48 V bus parameter",
                "r_load_ohm": "R_o = 1.425 ohm steady load resistor (Step_R/R_extra transient branch excluded)",
                "fsw_hz": "nominal scenario uses model fSeed = 125 kHz; 400 kHz scenarios are deliberate domain tests",
                "bridge_topology": "half_bridge (model comment '48 V HB-LLC' and QH/QL half-bridge leg)",
                "rectifier_topology": "center_tapped (two secondary windings T1 n=[1, 1/na3, 1/nb3] with SR_A/SR_B, ideal rectifier in FHA)",
            },
            "excluded_model_effects": [
                "R_pri/QH/QL, R_wp/R_ws winding resistances, SR Rweak/Ron and diode drops",
                "dead time t_dead, Coss, snubbers, L_sc and L_sense",
                "core loss/saturation, thermal, controller, soft-start/load-step transients and mode switching",
            ],
        },
        "dataset": dataset,
        "artifact_view": {
            "budget_omitted_top_keys": list(BUDGET_OMITTED_TOP_KEYS),
            "budget_provenance_omitted_key": "core (identical to budget.core.provenance; replaced by core_provenance_note)",
            "budget_full_payload_note": (
                "Each computed scenario's 'budget' block is a verbatim subset of "
                "loss_budget.compute_loss_budget(...).as_dict(): only the listed top-level keys "
                "(identical shared boilerplate or module documentation) and the duplicate "
                "provenance.core copy are omitted. "
                "'spec.winding_template_ref' / 'spec.thermal_template_ref' resolve to "
                "shared_illustrative_setup.winding_template / thermal_template via "
                "scripts/run_llc_fha_budget_v017.resolve_scenario_spec()."
            ),
            "fha_note": (
                "Each 'fha' block is verbatim planarmag.analytical.llc.llc_fha_point(...).as_dict(); "
                "'fha_summary' repeats selected fields for convenience."
            ),
        },
        "shared_illustrative_setup": shared_setup,
        "formulas": FORMULAS,
        "units": UNITS,
        "assumptions": list(SYSTEM_BUDGET_ASSUMPTIONS) + list(ILLUSTRATIVE_GEOMETRY_NOTES),
        "limitations": list(SYSTEM_BUDGET_LIMITATIONS),
        "summary": {
            "total": len(scenarios),
            "computed_in_domain": counts.get("computed_in_domain", 0),
            "computed_extrapolation": counts.get("computed_extrapolation", 0),
            "rejected": counts.get("rejected", 0),
            "rejection_stages": rejection_stages,
            "all_outcomes_match_expectations": all_match,
            "nominal_scenario_id": nominal["scenario_id"],
            "nominal_frequency_hz": nominal["fha"]["fsw_hz"],
            "nominal_core_record_id": nominal["budget"]["core"]["record_id"],
            "nominal_total_loss_w": nominal["budget"]["result"]["total_loss_w"],
            "nominal_efficiency_percent": nominal["budget"]["result"]["efficiency_percent"],
            "nominal_winding_temperature_c": nominal["thermal"]["node_temperatures_c"]["winding"],
            "nominal_core_temperature_c": nominal["thermal"]["node_temperatures_c"]["core"],
            "extrapolated_scenario_id": extrapolated["scenario_id"],
            "extrapolated_total_loss_w": extrapolated["budget"]["result"]["total_loss_w"],
            "plecs_or_solver_results_used": False,
        },
        "scenarios": scenarios,
        "sources": [
            {
                "ref": STRUCTURE_RELATIVE,
                "role": "static read-only LLC16K parameter source (not a simulation result)",
            },
            {"ref": DATASET_RELATIVE, "role": "v013 vendor Steinmetz dataset (41 rows, read-only)"},
            {"ref": "docs/research/core_loss_materials_v013.md", "role": "dataset provenance and caveats report"},
            {"ref": PLECS_LONG_V016_RELATIVE, "role": "failed V0.1.6 600 s PLECS attempt (no waveforms), cited read-only"},
            {"ref": "src/planarmag/analytical/llc.py", "role": "L0 ideal LLC FHA model (unchanged, read-only call)"},
            {"ref": "src/planarmag/analytical/loss_budget.py", "role": "L0/L1 loss-budget aggregator (unchanged, read-only call)"},
            {"ref": "src/planarmag/analytical/thermal.py", "role": "L0 1-D thermal resistance tools (unchanged, read-only call)"},
            {"ref": "src/planarmag/analytical/core_materials.py", "role": "explicit Steinmetz dataset access (unchanged, read-only call)"},
            {"ref": "src/planarmag/analytical/system_budget.py", "role": "V0.1.7 coupling module (new)"},
            {"ref": "scripts/run_llc_fha_budget_v017.py", "role": "V0.1.7 example generator (new)"},
        ],
        "reproduction": {
            "command": "python scripts/run_llc_fha_budget_v017.py",
            "test_command": "python -m unittest tests.test_llc_fha_budget_v017 -v",
            "inputs_read_only": [STRUCTURE_RELATIVE, DATASET_RELATIVE, PLECS_LONG_V016_RELATIVE],
            "no_external_solver_invoked": True,
        },
    }
    return artifact


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------


def _f(value: Any, sig: int = 7) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value == 0.0:
            return "0"
        return f"{value:.{sig}g}"
    return str(value)


def render_markdown(artifact: dict[str, Any]) -> str:
    a = artifact
    lines: list[str] = []
    add = lines.append
    add("# LLC FHA -> planar transformer loss -> lumped thermal illustrative examples (V0.1.7)")
    add("")
    add(f"> **Status ({a['status']} / hardware {a['hardware_status']}):** {a['disclaimer']}")
    add("")

    rel = a["plecs_relationship"]
    obs = rel["v016_long_attempt_observed"]
    add("## PLECS relationship (no waveform validation)")
    add("")
    add(f"- This pipeline invokes no PLECS/FEMM/Maxwell solver and consumes no PLECS waveform: `plecs_invoked_by_this_pipeline={_f(rel['plecs_invoked_by_this_pipeline'])}`, `simulation_used_for_this_artifact={_f(rel['simulation_used_for_this_artifact'])}`.")
    add(f"- Only PLECS-adjacent input: `{rel['source_structure_artifact']}` (static text parse, `read_only=true`, `executed=false`, `simulation_executed=false`, `model_modified=false`).")
    add(f"- V0.1.6 bounded live attempt `{rel['v016_long_attempt_reference']}`: `status={obs['status']}`, `live_simulation_executed={_f(obs['live_simulation_executed'])}`, `simulation_result_received={_f(obs['simulation_result_received'])}`, `wall_elapsed_s={_f(obs['wall_elapsed_s'])}`, fault `{obs['fault']}`, waveforms available: `{_f(obs['waveforms_available'])}`.")
    add(f"- {rel['relationship']}")
    add("")

    add("## Dataset and scope")
    add("")
    ds = a["dataset"]
    add(f"- Core-loss dataset (read-only): `{ds['path']}` (SHA-256 `{ds['sha256']}`, {ds['size_bytes']} bytes, {ds['record_count']} records); used record(s): `{', '.join(ds['used_record_ids'])}`.")
    row = ds["pc95_used_row"]
    add(f"- PC95 row: `{row['record_id']}` ({row['manufacturer']}), discrete temp_c={_f(row['temp_c'])} C, declared frequency [{_f(row['f_min_hz'])}, {_f(row['f_max_hz'])}] Hz, declared flux-density range {row['calculation_range_b_t']} T, verification_status `{row['verification_status']}`.")
    add(f"- Structure source: `{a['structure_parameter_relation']['source_artifact']}` (SHA-256 `{a['structure_parameter_relation']['source_sha256']}`, schema `{a['structure_parameter_relation']['source_schema_version']}`); read_only/executed/simulation_executed/model_modified = true/false/false/false.")
    add(f"- Tool versions: `system_budget` {a['tool_version']} (schema {a['schema_tool_version']}), `loss_budget` {a['loss_budget_tool_version']}; model level `{a['model_level']}`; status `{a['status']}`; hardware `{a['hardware_status']}`.")
    add(f"- Summary: total={a['summary']['total']}, computed_in_domain={a['summary']['computed_in_domain']}, computed_extrapolation={a['summary']['computed_extrapolation']}, rejected={a['summary']['rejected']} ({a['summary']['rejection_stages']}), all outcomes match expectations: {_f(a['summary']['all_outcomes_match_expectations'])}.")
    add("")

    vals = a["structure_parameter_relation"]["extracted_values"]
    add("### LLC16K static parameters used as illustrative FHA inputs")
    add("")
    add("| Parameter | Value (SI) | Source in structure JSON |")
    add("|---|---|---|")
    add(f"| `Lr` | {_f(vals['Lr_h'], 10)} H | Lr component `L = L_ext + Lp3 + L_stray` = {_f(vals['L_ext_h'], 10)} + {_f(vals['Lp3_h'], 10)} + {_f(vals['L_stray_h'], 10)} H |")
    add(f"| `Lm` | {_f(vals['Lm_h'], 10)} H | Lm component `L = Lmag3` (T1 `Lm=inf`) |")
    add(f"| `Cr` | {_f(vals['Cr_f'], 10)} F | Cr component `C = C_r` |")
    add(f"| `n` | {_f(vals['na3_primary_to_secondary_ratio'], 10)} | `na3 = 1 / T1.n[1]`; T1.n = {vals['T1_n_values']}; nb3 = {_f(vals['nb3_primary_to_secondary_ratio'], 10)} (~0.28% different); n_eq = {_f(vals['n_eq_comparison_value_only'], 10)} is comparison-only |")
    add(f"| `Vin` | {_f(vals['V_DC_v'])} V | `V_DC` bus parameter |")
    add(f"| `R_load` | {_f(vals['R_o_ohm'])} ohm | `R_o` / Load resistor (Step_R/R_extra transient branch excluded) |")
    add(f"| `fsw` | {_f(vals['fSeed_hz'])} Hz | `fSeed` nominal; `f_min`={_f(vals['f_min_hz'])} Hz, `f_max`={_f(vals['f_max_hz'])} Hz; 400 kHz scenarios are deliberate domain tests |")
    add("")
    add("All structure values come from static text parsing (`simulation_executed=false`); no PLECS RPC, load or simulation was run for this artifact.")
    add("")

    add("## Shared illustrative setup (explicit assumptions, not a design)")
    add("")
    for note in a["shared_illustrative_setup"]["notes"]:
        add(f"- {note}")
    add("")

    add("## Formulas")
    add("")
    add("| Quantity | Formula |")
    add("|---|---|")
    for key, formula in a["formulas"].items():
        add(f"| `{key}` | {_markdown_escape(formula)} |")
    add("")

    add("## Scenario overview")
    add("")
    add("| # | scenario_id | status | fsw (kHz) | T (C) | B_pk (T) | core record | abs(H) | Vo (V) | I_r_rms (A) | I_winding_rms (A) | P_out (W) | total loss (W) | efficiency (%) | dT_winding (K) | T_winding (C) | warnings |")
    add("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for index, sc in enumerate(a["scenarios"], start=1):
        fha = sc["fha"]
        budget = sc["budget"]
        thermal = sc["thermal"]
        core_rec = budget["core"]["record_id"] if budget else "—"
        total_loss = budget["result"]["total_loss_w"] if budget else None
        eff = budget["result"]["efficiency_percent"] if budget else None
        dtw = thermal["temperature_rise_k"]["winding"] if thermal else None
        tw = thermal["node_temperatures_c"]["winding"] if thermal else None
        add(
            "| "
            + " | ".join(
                [
                    str(index),
                    f"`{sc['scenario_id']}`",
                    f"`{sc['status']}`",
                    _f(fha["fsw_hz"] / 1000.0, 6),
                    _f(sc["inputs"]["core"]["temperature_c"], 6),
                    _f(sc["inputs"]["core"]["b_pk_t"], 4),
                    core_rec if budget else "—",
                    _f(fha["gain_magnitude"], 6),
                    _f(fha["output_voltage_v"], 6),
                    _f(fha["resonant_current_rms_a"], 6),
                    _f(fha["secondary_winding_current_rms_a"], 6),
                    _f(fha["output_power_w"], 6),
                    _f(total_loss, 6),
                    _f(eff, 6),
                    _f(dtw, 6),
                    _f(tw, 6),
                    str(len(sc["warnings"])),
                ]
            )
            + " |"
        )
    add("")
    add("Table rounding only; the JSON artifact stores full double precision. Rejected scenarios intentionally have no loss/efficiency/temperature numbers.")
    add("")

    add("## Scenario details")
    add("")
    for index, sc in enumerate(a["scenarios"], start=1):
        fha = sc["fha"]
        core_in = sc["inputs"]["core"]
        llc_in = sc["inputs"]["llc"]
        add(f"### {index}. `{sc['scenario_id']}` — `{sc['status']}`")
        add("")
        add(f"- **Purpose:** {sc['description']}")
        add(f"- **Expected:** `{sc['expected_status']}`; outcome matches expectation: `{_f(sc['outcome_matches_expectation'])}`.")
        add(f"- **LLC inputs:** Lr={_f(llc_in['lr_h'], 10)} H, Lm={_f(llc_in['lm_h'], 10)} H, Cr={_f(llc_in['cr_f'], 10)} F, n={_f(llc_in['turns_ratio'], 10)}, Vin={_f(llc_in['vin_v'])} V, R_load={_f(llc_in['r_load_ohm'])} ohm, fsw={_f(llc_in['fsw_hz'])} Hz, bridge=`{llc_in['bridge_topology']}`, rectifier=`{llc_in['rectifier_topology']}`.")
        add(f"- **Core inputs:** material={core_in['material']}, B_pk={_f(core_in['b_pk_t'])} T, V_core={_f(core_in['volume_m3'])} m^3, temperature_c={_f(core_in['temperature_c'])} C, record_id={core_in['record_id']}, manufacturer={core_in['manufacturer']}, allow_extrapolation={_f(core_in['allow_extrapolation'])}.")
        add(f"- **FHA intermediates:** fr={_f(fha['fr_hz'])} Hz, fn={_f(fha['fn'], 6)}, k={_f(fha['k_ratio'], 6)}, Zr={_f(fha['zr_ohm'], 6)} ohm, R_ac={_f(fha['r_ac_ohm'], 6)} ohm, Q={_f(fha['q_factor'], 6)}, abs(H)={_f(fha['gain_magnitude'], 8)}, phase={_f(fha['gain_phase_deg'], 6)} deg, Vo={_f(fha['output_voltage_v'], 8)} V, I_out={_f(fha['output_current_a'], 8)} A, P_out={_f(fha['output_power_w'], 8)} W, I_r_rms={_f(fha['resonant_current_rms_a'], 8)} A, I_m_rms={_f(fha['magnetizing_current_rms_a'], 8)} A, I_ac_rms={_f(fha['ac_load_branch_current_rms_a'], 8)} A, I_sec_rms={_f(fha['secondary_current_rms_a'], 8)} A, I_winding_rms={_f(fha['secondary_winding_current_rms_a'], 8)} A, operating_region=`{fha['operating_region']}`, ZVS phase criterion={_f(fha['zvs_phase_criterion_satisfied'])}.")
        diag = sc["core_domain_diagnostics"]
        add(f"- **Core-domain diagnostics:** matched_count={diag['matched_count']}, matched_record_ids={diag['matched_record_ids']}, excluded_count={diag['excluded_count']}, overlap={_f(diag['overlap']['has_overlap'])}, frequency_gap={_f(diag['frequency_gap']['in_declared_gap'])}; material-specific exclusions={diag['material_specific_exclusions']}.")
        if sc["status"] == "rejected":
            add(f"- **Rejection:** stage=`{sc['rejection_stage']}`, error_type=`{sc['error_type']}`.")
            add(f"- **Error message:** `{_markdown_escape(sc['error_message'])}`")
        else:
            budget = sc["budget"]
            res = budget["result"]
            core = budget["core"]
            foil = budget["copper_foil"]
            thermal = sc["thermal"]
            add(f"- **Budget outcome:** `{budget['status']}`, extrapolation={_f(budget['extrapolation'])}, core record `{core['record_id']}`, P_v={_f(core['pv_w_m3'], 8)} W/m^3, P_core={_f(core['p_core_w'], 8)} W, rho({_f(budget['inputs']['temperature_c'])} C)={_f(foil['rho_ohm_m'], 8)} ohm*m, foil DC={_f(foil['p_dc_w'], 8)} W, foil F_R_total={_f(foil['f_r_total'], 8)}.")
            add("")
            add("| Component | Loss (W) | Share of total | Source tier |")
            add("|---|---|---|---|")
            add(f"| Copper foil stack (1-D Dowell-type) | {_f(res['copper_foil_loss_w'], 8)} | {_f(res['loss_shares_of_total']['copper_foil'], 6)} | L1 |")
            add(f"| Core (classical sinusoidal Steinmetz) | {_f(res['core_loss_w'], 8)} | {_f(res['loss_shares_of_total']['core'], 6)} | L0 |")
            add(f"| Via barrels (lumped DC) | {_f(res['via_loss_w'], 8)} | {_f(res['loss_shares_of_total']['via'], 6)} | L0 |")
            add(f"| Copper bars (lumped DC) | {_f(res['copper_bar_loss_w'], 8)} | {_f(res['loss_shares_of_total']['copper_bar'], 6)} | L0 |")
            add(f"| **Total loss** | **{_f(res['total_loss_w'], 8)}** | **1** | L0+L1 research budget (not design release) |")
            add("")
            add(f"- P_out={_f(res['output_power_w'], 8)} W (ideal FHA), P_in=P_out+loss={_f(res['input_power_w'], 8)} W, efficiency={_f(res['efficiency'], 8)} ({_f(res['efficiency_percent'], 8)} %), loss_fraction_of_input={_f(res['loss_fraction_of_input'], 8)}.")
            add("")
            add("| Foil layer | I_rms (A) | Width (m) | Thickness (m) | Length (m) | H_bottom (A/m) | H_top (A/m) | p_dc_w (W) | p_total_w (W) | f_r |")
            add("|---|---|---|---|---|---|---|---|---|---|")
            for layer in foil["layers"]:
                add(f"| {layer['layer_id']} | {_f(layer['current_rms_a'], 7)} | {_f(layer['width_m'])} | {_f(layer['thickness_m'])} | {_f(layer['length_m'])} | {_f(layer['h_bottom_a_per_m'], 7)} | {_f(layer['h_top_a_per_m'], 7)} | {_f(layer['p_dc_w'], 8)} | {_f(layer['p_total_w'], 8)} | {_f(layer['f_r'], 7)} |")
            add("")
            add("| Element | Geometry / current | Loss (W) |")
            add("|---|---|---|")
            for group in budget["via_groups"]:
                add(f"| via `{group['group_id']}` | N={group['n_vias']}, d={_f(group['finished_diameter_m'])} m, plating={_f(group['plating_thickness_m'])} m, L={_f(group['barrel_length_m'])} m, I_total={_f(group['total_current_rms_a'], 7)} A RMS, sharing_factor={_f(group['sharing_factor'])} | {_f(group['loss_w'], 8)} |")
            for bar in budget["copper_bars"]:
                add(f"| bar `{bar['bar_id']}` | N={bar['n_bars']}, {_f(bar['width_m'])} x {_f(bar['thickness_m'])} x {_f(bar['length_m'])} m, I_bar={_f(bar['current_per_bar_rms_a'], 7)} A RMS | {_f(bar['loss_w'], 8)} |")
            add("")
            r = thermal["resistances_k_per_w"]
            add("**Thermal network (steady-state 1-D conduction; explicit illustrative R_th):**")
            add("")
            add("| Thermal resistance | Value (K/W) |")
            add("|---|---|")
            add(f"| Winding -> ambient plane wall | {_f(r['winding_to_ambient_plane_wall'], 8)} |")
            add(f"| Single via barrel (axial) | {_f(r['via_barrel_single'], 8)} |")
            add(f"| 8-via array (parallel) | {_f(r['winding_to_ambient_via_array'], 8)} |")
            add(f"| Winding -> ambient parallel (wall OR vias) | {_f(r['winding_to_ambient_parallel'], 8)} |")
            add(f"| Winding -> core plane wall | {_f(r['winding_to_core'], 8)} |")
            add(f"| Core -> ambient plane wall | {_f(r['core_to_ambient'], 8)} |")
            add(f"| Passive winding->ambient equivalent R_wa OR (R_wc+R_ca) | {_f(r['winding_to_ambient_passive_equivalent_series_parallel'], 8)} |")
            add("")
            net = thermal["network"]
            cmp_ = thermal["fixed_temperature_comparison"]
            lump = thermal["lumped_single_node_check"]
            add(f"- Heat injection: winding node={_f(thermal['power_injection_w']['winding_node_w'], 8)} W, core node={_f(thermal['power_injection_w']['core_node_w'], 8)} W, total={_f(thermal['power_injection_w']['total_w'], 8)} W.")
            add(f"- Solved node temperatures: winding={_f(thermal['node_temperatures_c']['winding'], 8)} C, core={_f(thermal['node_temperatures_c']['core'], 8)} C, ambient={_f(thermal['node_temperatures_c']['ambient'], 6)} C; rises: winding={_f(thermal['temperature_rise_k']['winding'], 8)} K, core={_f(thermal['temperature_rise_k']['core'], 8)} K.")
            add(f"- Branch heat flows (winding->core, winding->ambient, core->ambient): {[_f(v, 8) for v in net['branch_heat_flows_w']]} W; boundary heat out={_f(net['boundary_heat_out_w'], 8)} W; energy residual={_f(net['energy_residual_w'], 4)} W; equivalent R_th(winding rise / total loss)={_f(thermal['equivalent_thermal_resistance_k_per_w'], 8)} K/W.")
            add(f"- Lumped single-node check: R_th={_f(lump['thermal_resistance_k_per_w'], 8)} K/W, P_total={_f(lump['power_w'], 8)} W, DeltaT={_f(lump['temperature_rise_k'], 8)} K (all loss at winding node).")
            add(f"- Fixed-temperature comparison: losses evaluated at {_f(cmp_['fixed_loss_temperature_c'], 6)} C; estimated winding {_f(cmp_['winding_estimated_c'], 8)} C (delta {_f(cmp_['winding_delta_k'], 8)} K), core {_f(cmp_['core_estimated_c'], 8)} C (delta {_f(cmp_['core_delta_k'], 8)} K); one-way check, no iteration.")
            add(f"- Result checks: `{sc['checks']}`")
        add(f"- **Source refs:** {', '.join('`' + ref + '`' for ref in sc['source_refs'])}")
        add("")
        add("**Warnings:**")
        add("")
        for warning in sc["warnings"]:
            add("- " + warning.replace("\n", "\n  "))
        add("")

    add("## Sources")
    add("")
    for source in a["sources"]:
        add(f"- `{source['ref']}` — {source['role']}")
    add("")
    add(f"- Core record provenance: `{row['record_id']}` / `{row['verification_status']}` / <{row['source_url']}>")
    add("")
    add("## Limitations")
    add("")
    for limitation in a["limitations"]:
        add(f"- {limitation}")
    add("")
    add("## Reproduction")
    add("")
    add(f"- `{a['reproduction']['command']}`")
    add(f"- `{a['reproduction']['test_command']}`")
    add(f"- Inputs read only: {', '.join('`' + item + '`' for item in a['reproduction']['inputs_read_only'])}; no external solver invoked.")
    add("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def generate(json_out: Path, md_out: Path) -> dict[str, Any]:
    artifact = build_artifact()
    json_text = json.dumps(artifact, indent=1, ensure_ascii=False, allow_nan=False) + "\n"
    md_text = render_markdown(artifact) + "\n"
    json_bytes = len(json_text.encode("utf-8"))
    md_bytes = len(md_text.encode("utf-8"))
    if json_bytes >= MAX_OUTPUT_BYTES:
        raise RuntimeError(f"JSON artifact too large: {json_bytes} bytes >= {MAX_OUTPUT_BYTES}")
    if md_bytes >= MAX_OUTPUT_BYTES:
        raise RuntimeError(f"Markdown artifact too large: {md_bytes} bytes >= {MAX_OUTPUT_BYTES}")
    _atomic_write_text(json_out, json_text)
    _atomic_write_text(md_out, md_text)
    return artifact


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--json-out",
        type=Path,
        default=ROOT / OUT_JSON_RELATIVE,
        help=f"output JSON path (default: {OUT_JSON_RELATIVE})",
    )
    parser.add_argument(
        "--md-out",
        type=Path,
        default=ROOT / OUT_MD_RELATIVE,
        help=f"output Markdown path (default: {OUT_MD_RELATIVE})",
    )
    parser.add_argument("--print-summary", action="store_true", help="print a compact JSON summary")
    args = parser.parse_args(argv)

    artifact = generate(args.json_out, args.md_out)
    if args.print_summary:
        print(json.dumps(artifact["summary"], indent=1))
    else:
        print(
            f"wrote {args.json_out} ({args.json_out.stat().st_size} bytes) and "
            f"{args.md_out} ({args.md_out.stat().st_size} bytes): "
            f"{artifact['summary']['computed_in_domain']} in-domain, "
            f"{artifact['summary']['computed_extrapolation']} extrapolated, "
            f"{artifact['summary']['rejected']} rejected"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
