#!/usr/bin/env python
"""Build the V0.1.8 independent AC-coupon and coupled-N=20 research datasets.

The builder is strictly read-only with respect to existing project evidence:
it reads the 13 compact FEMM 2-D AC research JSON artifacts (v014-v017), the
N=20 coupled full summary and the ``benchmark-001`` coupled loss summary, and
writes a separate V0.1.8 research snapshot:

* ``artifacts/data_factory/ac_coupled_research_v018/ac_foil_research_v018.jsonl``
* ``artifacts/data_factory/ac_coupled_research_v018/coupled_n20_layout_research_v018.jsonl``
* ``artifacts/data_factory/ac_coupled_research_v018/ac_coupled_research_v018.md``
* ``artifacts/data_factory/ac_coupled_research_v018/manifest.json``
* ``docs/research/ac_coupled_dataset_v018.md``

It never calls FEMM or any other solver, never accesses the network, never
reads or writes the main SQLite database, never modifies ``datasets/`` or the
old artifacts, and never trains a model.  All output rows are research-only:

* AC rows: ``evidence_tier=L2_AC_RESEARCH_COUPON`` and
  ``usage=SEPARATE_AC_SURROGATE_RESEARCH_ONLY``.
* Coupled N=20 rows: ``evidence_tier=L2_DC_COUPLED_RESEARCH`` and
  ``usage=SEPARATE_COUPLED_N20_DC_RESEARCH_ONLY``; DC 0 Hz only, no AC fields.

Hardware remains ``NOT_RELEASED``.  Missing source values are emitted as JSON
``null``; no solver result, convergence claim or accuracy claim is fabricated.
Physical cases overlapping across artifacts are retained with their source and
explicit overlap metadata; a separate physics key and numerical-setup key are
used so mesh / air-mesh / air-box / depth sensitivity runs are visible and are
never silently treated as independent training samples.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

# ---------------------------------------------------------------------------
# Constants and fixed source list
# ---------------------------------------------------------------------------
SCHEMA_VERSION = "ac_coupled_research_v018"
BUILDER_VERSION = "0.1.8"

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = (
    PROJECT_ROOT / "artifacts" / "data_factory" / "ac_coupled_research_v018"
)
DEFAULT_DOCS_PATH = PROJECT_ROOT / "docs" / "research" / "ac_coupled_dataset_v018.md"
MARKDOWN_BASENAME = "ac_coupled_research_v018.md"
AC_JSONL_BASENAME = "ac_foil_research_v018.jsonl"
COUPLED_JSONL_BASENAME = "coupled_n20_layout_research_v018.jsonl"
MANIFEST_BASENAME = "manifest.json"

AC_EVIDENCE_TIER = "L2_AC_RESEARCH_COUPON"
AC_USAGE = "SEPARATE_AC_SURROGATE_RESEARCH_ONLY"
AC_DATASET_BRANCH = "AC_RESEARCH_COUPON_ONLY"

COUPLED_EVIDENCE_TIER = "L2_DC_COUPLED_RESEARCH"
COUPLED_USAGE = "SEPARATE_COUPLED_N20_DC_RESEARCH_ONLY"
COUPLED_DATASET_BRANCH = "COUPLED_N20_DC_RESEARCH_ONLY"

HARDWARE_RELEASE_STATUS = "NOT_RELEASED"
LICENSE_NOTE = "internal-research-only"

# Order is part of the deterministic output order and canonical-representative
# tie-break; it follows the V0.1.8 task source list (v014 -> v017).
AC_ARTIFACTS: tuple[tuple[str, str], ...] = (
    ("foil_scan_v014", "artifacts/data_factory/femm_ac_probe/foil_scan_v014.json"),
    ("multilayer_scan_v015", "artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json"),
    ("two_foil_proximity_v015", "artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json"),
    ("mesh_convergence_v015", "artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json"),
    ("airbox_sensitivity_v015", "artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json"),
    ("multilayer_mesh_v016", "artifacts/data_factory/femm_ac_probe/multilayer_mesh_v016.json"),
    ("two_foil_convergence_v016", "artifacts/data_factory/femm_ac_probe/two_foil_convergence_v016.json"),
    ("foil_1mhz_v016", "artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json"),
    ("temperature_sweep_v016", "artifacts/data_factory/femm_ac_probe/temperature_sweep_v016.json"),
    ("multilayer_mesh_400k_v017", "artifacts/data_factory/femm_ac_probe/multilayer_mesh_400k_v017.json"),
    ("multilayer_gap_sweep_v017", "artifacts/data_factory/femm_ac_probe/multilayer_gap_sweep_v017.json"),
    ("foil_1mhz_mesh_v017", "artifacts/data_factory/femm_ac_probe/foil_1mhz_mesh_v017.json"),
    ("freq_sweep_100c_v017", "artifacts/data_factory/femm_ac_probe/freq_sweep_100c_v017.json"),
)
AC_ARTIFACT_ORDER = {artifact_id: index for index, (artifact_id, _) in enumerate(AC_ARTIFACTS)}

COUPLED_PRIMARY_ID = "n20_coupled_full_summary"
COUPLED_PRIMARY_REL = (
    "artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json"
)
COUPLED_BENCHMARK_ID = "n20_coupled_loss_summary"
COUPLED_BENCHMARK_REL = "artifacts/benchmark-001/n20_coupled_loss_summary.json"
COUPLED_CROSSCHECK_TOL_REL = 1.0e-9

TWO_FOIL_NO_TEMPERATURE_NOTE = (
    "temperature_c is not explicitly recorded in this two-foil artifact; "
    "the recorded rho_ohm_m is preserved and temperature_c is left null."
)
TWO_FOIL_NO_SOLVED_NOTE = (
    "case-level 'solved' flag is not present in two_foil_proximity_v015.json; "
    "solved is left null and the source artifact/per-foil checks are preserved."
)

# ---------------------------------------------------------------------------
# Canonical field sets (top-level keys are uniform across every row)
# ---------------------------------------------------------------------------
AC_FIELDS: tuple[str, ...] = (
    # identity / isolation / status
    "schema_version",
    "builder_version",
    "record_id",
    "dataset_branch",
    "evidence_tier",
    "usage",
    "license",
    "internal",
    "is_training_sample",
    "mixing_prohibited",
    "hardware_release_status",
    "status",
    "artifact_status",
    "solved",
    "checks_passed",
    # provenance
    "source_artifact",
    "source_artifact_sha256",
    "source_artifact_bytes",
    "source_artifact_schema",
    "source_study_id",
    "source_study_kind",
    "source_study_family",
    "source_artifact_timestamp_utc",
    "source_locator",
    "source_case_id",
    "source_run_id",
    "generated_at",
    # classification / grouping
    "family",
    "topology",
    "study_design",
    "study_role",
    "study_group",
    "mesh_variant_label",
    "sensitivity_axis",
    "is_numerical_sensitivity_variant",
    "is_nominal_case",
    "artifact_required",
    "artifact_primary",
    "artifact_representative",
    "is_overlap_anchor",
    # geometry / operating conditions
    "n_layers",
    "width_mm",
    "width_m",
    "thickness_mm",
    "thickness_m",
    "layer_gap_mm",
    "stack_height_mm",
    "layer_pitch_mm",
    "layer_centers_mm",
    "frequency_khz",
    "frequency_hz",
    "temperature_c",
    "rho_ohm_m",
    "rho_factor_vs_20c",
    "sigma_ms_per_m",
    "mu_r",
    "depth_m",
    "depth_mm",
    "current_peak_a",
    "current_peak_pattern_a",
    "current_convention",
    "mesh_copper_mm",
    "mesh_air_mm",
    "mesh_nodes",
    "mesh_elements",
    "mesh_tag",
    "air_box_width_mm",
    "air_box_height_mm",
    "air_box_half_x_mm",
    "air_box_half_y_mm",
    "skin_depth_m",
    "penetration_ratio_delta",
    "mesh_over_skin_depth",
    # electrical / loss results (normalized headline + provenance)
    "r_dc_ohm",
    "r_ac_ohm",
    "r_ac_over_r_dc",
    "f_r",
    "f_r_source_field",
    "x_ohm",
    "r_dc_basis",
    "r_ac_basis",
    "r_dc_source_field",
    "r_ac_source_field",
    "loss_w",
    "loss_kind",
    "loss_source_field",
    "p_total_terminal_w",
    "p_total_terminal_source_field",
    "q_total_terminal_var",
    "power_identity_rel",
    "r_dc_layer_ohm",
    "r_dc_total_series_equiv_ohm",
    "r_ac_total_series_equiv_ohm",
    "p_dc_total_w",
    "r_ac_mean_per_foil_ohm",
    "x_mean_per_foil_ohm",
    "r_dc_total_two_foils_ohm",
    "per_layer",
    "per_foil",
    "checks",
    "one_d_reference",
    # overlap / dedup
    "physical_case_key",
    "physics_signature",
    "solve_setup_key",
    "overlap_group_size",
    "overlap_record_ids",
    "overlap_source_artifacts",
    "exact_setup_repeat_count",
    "exact_setup_repeat_record_ids",
    "is_exact_setup_repeat",
    "overlap_kind",
    "canonical_record_id",
    "is_canonical_representative",
    # caveats
    "limitations",
    "extraction_notes",
)

COUPLED_FIELDS: tuple[str, ...] = (
    "schema_version",
    "builder_version",
    "record_id",
    "dataset_branch",
    "evidence_tier",
    "usage",
    "license",
    "internal",
    "is_training_sample",
    "mixing_prohibited",
    "layout_scan_only",
    "contains_ac_results",
    "hardware_release_status",
    "status",
    "artifact_status",
    "layout_status",
    "layout_verified",
    "checks_passed",
    "frequency_hz",
    "is_dc_0hz",
    "benchmark",
    "source_artifact",
    "source_artifact_sha256",
    "source_artifact_bytes",
    "source_artifact_schema",
    "source_artifact_timestamp_utc",
    "crosscheck_artifact",
    "crosscheck_artifact_sha256",
    "crosscheck_artifact_bytes",
    "crosscheck_artifact_status",
    "source_locator",
    "benchmark_crosscheck_passed",
    "benchmark_crosscheck_max_rel_diff",
    "source_artifacts",
    "generated_at",
    # layout parameters
    "coupon_id",
    "label",
    "fixed0v_rank",
    "fixed0v_role",
    "n_rows",
    "n_cols",
    "n_vias",
    "pattern",
    "n_rows_convention",
    "pitch_x_mm",
    "pitch_y_mm",
    "pad_width_mm",
    "finished_diameter_mm",
    "plating_um",
    "barrel_length_mm",
    "inlet_length_mm",
    "edge_margin_mm",
    "copper_thickness_um",
    "temp_c",
    "mesh_size_mm",
    "arc_max_deg",
    "precision",
    "min_angle_deg",
    "total_current_a",
    "rho_effective_ohm_m",
    "single_via_r_dc_ohm",
    "via_barrel_area_m2",
    "barrel_formula",
    "barrel_resistance",
    # coupled headline metrics
    "sharing_factor_s_coupled",
    "k_geom_sheet_coupled",
    "k_geom_total_coupled",
    "r_sheet_eff_ohm_coupled",
    "r_barrel_eff_ohm_coupled",
    "r_total_eff_ohm_coupled",
    "p_sheet_w_coupled_1a",
    "p_barrel_w_coupled_1a",
    "p_total_w_coupled_1a",
    "via_current_max_over_mean_coupled",
    "via_current_min_over_mean_coupled",
    "coupled_metrics",
    # fixed-0 V upper-bound reference
    "sharing_factor_s_fixed0v_upper_bound",
    "k_geom_sheet_fixed0v",
    "k_geom_total_fixed0v",
    "r_sheet_eff_ohm_fixed0v",
    "r_barrel_eff_ohm_fixed0v",
    "r_total_eff_ohm_fixed0v",
    "p_sheet_w_fixed0v_1a",
    "p_barrel_w_fixed0v_1a",
    "p_total_w_fixed0v_1a",
    "via_current_max_over_mean_fixed0v",
    "via_current_min_over_mean_fixed0v",
    "fixed0v_metrics",
    "fixed0v_reference",
    "fixed0v_upper_bound_checks",
    "fixed0v_upper_bound_checks_passed",
    "comparison_vs_fixed0v",
    "rel_change_s_coupled_vs_fixed0v",
    "rel_change_k_geom_total_coupled_vs_fixed0v",
    "rel_change_p_total_1a_coupled_vs_fixed0v",
    "rel_change_p_barrel_1a_coupled_vs_fixed0v",
    # 66.64 A teaching-assumption loss budget (20/60 degC)
    "i_rms_teaching_assumption_a",
    "barrel_loss_budget_w",
    "rho_ratio_60c_over_20c",
    "p_sheet_w_at_66p64a_20c",
    "p_barrel_w_at_66p64a_20c",
    "p_total_w_at_66p64a_20c",
    "barrel_budget_0p25w_pass_at_20c",
    "n_min_fixed_s_assumption_at_20c",
    "p_barrel_w_at_66p64a_60c_resistivity_scaled",
    "barrel_budget_0p25w_pass_at_60c",
    "n_min_fixed_s_assumption_at_60c",
    "loss_budget_66p64a_20c",
    # mesh / checks / dedup / caveats
    "mesh_nodes",
    "mesh_elements",
    "mesh",
    "checks",
    "physical_case_key",
    "overlap_group_size",
    "is_canonical_representative",
    "limitations",
    "benchmark_caveats",
    "extraction_notes",
)


def _field_specs() -> tuple[dict[str, dict[str, str | None]], dict[str, dict[str, str | None]]]:
    """Return ordered field metadata (name -> unit/description)."""

    def spec(description: str, unit: str | None = None) -> dict[str, str | None]:
        return {"description": description, "unit": unit}

    ac: dict[str, dict[str, str | None]] = {
        "schema_version": spec("Dataset schema tag."),
        "builder_version": spec("Builder version tag."),
        "record_id": spec("Stable row identifier (ac_v018::<artifact_id>::<case>[_<run>])."),
        "dataset_branch": spec("Isolation branch; always AC_RESEARCH_COUPON_ONLY."),
        "evidence_tier": spec("Always L2_AC_RESEARCH_COUPON."),
        "usage": spec("Always SEPARATE_AC_SURROGATE_RESEARCH_ONLY; not a training-set admission."),
        "license": spec("Internal research-only note."),
        "internal": spec("True: internal research artifact, never external/literature data."),
        "is_training_sample": spec("Always False; no training split is defined by this builder."),
        "mixing_prohibited": spec("True: must not be mixed with L2 DC datasets or coupled rows."),
        "hardware_release_status": spec("Always NOT_RELEASED."),
        "status": spec(
            "Normalized case status derived from per-case solved/check flags plus artifact status "
            "(VERIFIED_LIVE_AC_CASE / FAILED_LIVE_AC_CASE / UNVERIFIED_AC_CASE)."
        ),
        "artifact_status": spec("Exact source-artifact top-level status string."),
        "solved": spec("Source case/run solved flag; null if absent."),
        "checks_passed": spec("Source per-case gating checks passed; null if not derivable from source."),
        "source_artifact": spec("Repository-relative POSIX path of the read-only source JSON."),
        "source_artifact_sha256": spec("SHA-256 of the source JSON bytes."),
        "source_artifact_bytes": spec("Source JSON byte length.", "byte"),
        "source_artifact_schema": spec("Source artifact schema/schema_version string."),
        "source_study_id": spec("Source scan_id / study_id / probe_id / record_id."),
        "source_study_kind": spec("Source artifact kind string."),
        "source_study_family": spec("Short study identifier (artifact id)."),
        "source_artifact_timestamp_utc": spec("Source started/finished/timestamp_utc string copied from artifact."),
        "source_locator": spec("Exact JSON locator in the source artifact (e.g. cases[0].levels[1])."),
        "source_case_id": spec("Source case/run identifier at the parent/flat level."),
        "source_run_id": spec("Source nested run identifier (mesh level, box id); null when flat."),
        "generated_at": spec("UTC generation timestamp passed to the builder."),
        "family": spec("Physical family: single_foil / two_foil / multilayer."),
        "topology": spec("Topology label: single_foil_isolated / two_foil_opposite_current / block / interleaved."),
        "study_design": spec("Normalized study design label."),
        "study_role": spec("Normalized study role (primary, mesh level, air-mesh check, air-box, etc.)."),
        "study_group": spec("Source study grouping key (section id, topology, group or box id)."),
        "mesh_variant_label": spec("Source mesh/level/group label when present; null otherwise."),
        "sensitivity_axis": spec("none / copper_mesh / air_mesh / air_box / depth."),
        "is_numerical_sensitivity_variant": spec("True when sensitivity_axis != none."),
        "is_nominal_case": spec("True when sensitivity_axis == none."),
        "artifact_required": spec("Source required flag when present; null otherwise."),
        "artifact_primary": spec("Source primary flag when present; null otherwise."),
        "artifact_representative": spec("Source representative flag when present; null otherwise."),
        "is_overlap_anchor": spec("Source is_overlap_anchor flag (multilayer_gap_sweep_v017); null otherwise."),
        "n_layers": spec("Number of copper foils/layers (1 single foil, 2 two-foil, 4 multilayer).", "1"),
        "width_mm": spec("Foil cross-section width as recorded in mm.", "mm"),
        "width_m": spec("Foil cross-section width in m when explicitly present in source; else null.", "m"),
        "thickness_mm": spec("Foil thickness as recorded in mm.", "mm"),
        "thickness_m": spec("Foil thickness in m when explicitly present in source; else null.", "m"),
        "layer_gap_mm": spec("Inter-layer gap; null for single-foil cases.", "mm"),
        "stack_height_mm": spec("Multilayer stack height when recorded.", "mm"),
        "layer_pitch_mm": spec("Multilayer center-to-center pitch when recorded.", "mm"),
        "layer_centers_mm": spec("Layer center y-coordinates in mm when recorded.", "mm"),
        "frequency_khz": spec("Source frequency in kHz; null if absent.", "kHz"),
        "frequency_hz": spec("Source frequency in Hz (0 Hz only for the two-foil DC anchor).", "Hz"),
        "temperature_c": spec("Source isothermal temperature in degC; null when absent (two-foil v015/v016).", "degC"),
        "rho_ohm_m": spec("Copper resistivity used by the source solve.", "ohm*m"),
        "rho_factor_vs_20c": spec("Source rho(T)/rho(20C) factor when recorded.", "1"),
        "sigma_ms_per_m": spec("Source FEMM copper conductivity (MS/m = 1e6 S/m).", "MS/m"),
        "mu_r": spec("Source relative permeability when recorded.", "1"),
        "depth_m": spec("2-D planar extrusion depth in m.", "m"),
        "depth_mm": spec("2-D planar extrusion depth in mm when recorded.", "mm"),
        "current_peak_a": spec("Source peak current magnitude per conductor (single conductor for single foil).", "A"),
        "current_peak_pattern_a": spec("Signed peak-current pattern by layer/foil; single foil is [current_peak_a].", "A"),
        "current_convention": spec("Excitation/current convention copied or normalized (peak)."),
        "mesh_copper_mm": spec("Copper block maximum element size.", "mm"),
        "mesh_air_mm": spec("Air/background maximum element size.", "mm"),
        "mesh_nodes": spec("FEMM mesh node count.", "1"),
        "mesh_elements": spec("FEMM mesh element count.", "1"),
        "mesh_tag": spec("Source mesh tag when present; null otherwise."),
        "air_box_width_mm": spec("Air-box width (x) when explicitly recorded in source or metadata box table.", "mm"),
        "air_box_height_mm": spec("Air-box height (y) when explicitly recorded in source or metadata box table.", "mm"),
        "air_box_half_x_mm": spec("Air-box half-width when explicitly recorded.", "mm"),
        "air_box_half_y_mm": spec("Air-box half-height when explicitly recorded.", "mm"),
        "skin_depth_m": spec("Source skin depth at the case frequency.", "m"),
        "penetration_ratio_delta": spec("Source thickness / skin-depth ratio.", "1"),
        "mesh_over_skin_depth": spec("Source copper mesh / skin-depth ratio when recorded.", "1"),
        "r_dc_ohm": spec("Normalized DC resistance on the total basis stated by r_dc_source_field.", "ohm"),
        "r_ac_ohm": spec("Normalized AC resistance on the total basis stated by r_ac_source_field.", "ohm"),
        "r_ac_over_r_dc": spec("Normalized R_ac/R_dc ratio (F_R).", "1"),
        "f_r": spec("F_R alias copied from the source F_R / R_ac-over-R_dc field named in f_r_source_field.", "1"),
        "f_r_source_field": spec("Source JSON path of f_r."),
        "x_ohm": spec("Total equivalent reactance when recorded (multilayer v016/v017); null otherwise.", "ohm"),
        "r_dc_basis": spec("Source DC-resistance basis text when present (formula convention)."),
        "r_ac_basis": spec("Normalized R_ac basis: single_foil_re_z / two_foil_total_series_sum / multilayer_total_series_equiv_sum."),
        "r_dc_source_field": spec("Source JSON path of r_dc_ohm."),
        "r_ac_source_field": spec("Source JSON path of r_ac_ohm."),
        "loss_w": spec("Normalized resistive loss from the source field named in loss_source_field.", "W"),
        "loss_kind": spec("Normalized loss source kind (block_resistive_loss_w / total_block_resistive_loss_w / p_total_block_loss_w)."),
        "loss_source_field": spec("Source JSON path of loss_w."),
        "p_total_terminal_w": spec("Source terminal/circuit power (time-average, peak convention) when recorded.", "W"),
        "p_total_terminal_source_field": spec("Source JSON path of p_total_terminal_w."),
        "q_total_terminal_var": spec("Source total reactive power for multilayer cases when recorded.", "var"),
        "power_identity_rel": spec("Source power-identity relative residual when recorded.", "1"),
        "r_dc_layer_ohm": spec("Multilayer per-layer DC resistance when recorded.", "ohm"),
        "r_dc_total_series_equiv_ohm": spec("Multilayer total series-equivalent DC resistance when recorded.", "ohm"),
        "r_ac_total_series_equiv_ohm": spec("Multilayer total series-equivalent AC resistance when recorded.", "ohm"),
        "p_dc_total_w": spec("Multilayer total DC reference loss when recorded.", "W"),
        "r_ac_mean_per_foil_ohm": spec("Two-foil mean AC resistance per foil when recorded.", "ohm"),
        "x_mean_per_foil_ohm": spec("Two-foil mean reactance per foil when recorded.", "ohm"),
        "r_dc_total_two_foils_ohm": spec("Two-foil total two-foil series DC resistance when recorded.", "ohm"),
        "per_layer": spec("Multilayer per-layer detail list copied from source layers (actual source values)."),
        "per_foil": spec("Two-foil per-foil detail mapping copied/normalized from circuits/foils (actual source values)."),
        "checks": spec("Source per-case checks object(s); null only when source has none."),
        "one_d_reference": spec("Source 1-D comparison object when present; null otherwise."),
        "physical_case_key": spec("Stable key of the physics signature (excludes mesh, air box, depth)."),
        "physics_signature": spec("Canonical physics parameters used to form physical_case_key."),
        "solve_setup_key": spec("Stable key of physics signature + mesh + air box + depth."),
        "overlap_group_size": spec("Number of rows sharing physical_case_key.", "1"),
        "overlap_record_ids": spec("All record_ids sharing physical_case_key."),
        "overlap_source_artifacts": spec("Unique source artifacts in the physical-case overlap group."),
        "exact_setup_repeat_count": spec("Number of rows sharing solve_setup_key.", "1"),
        "exact_setup_repeat_record_ids": spec("All record_ids sharing solve_setup_key."),
        "is_exact_setup_repeat": spec("True when the same numerical setup repeats in >1 source row."),
        "overlap_kind": spec("unique_physics_case / exact_setup_repeat / same_physics_numerical_variant."),
        "canonical_record_id": spec("Deterministic representative record_id for the physical_case_key (counting/grouping only)."),
        "is_canonical_representative": spec("True for the canonical representative row of its physical_case_key."),
        "limitations": spec("Source-artifact limitation strings; hardware NOT_RELEASED."),
        "extraction_notes": spec("Extraction notes for missing source fields or normalization decisions."),
    }

    coupled: dict[str, dict[str, str | None]] = {
        "schema_version": spec("Dataset schema tag."),
        "builder_version": spec("Builder version tag."),
        "record_id": spec("Stable row identifier coupled_v018::<coupon_id>."),
        "dataset_branch": spec("Isolation branch; always COUPLED_N20_DC_RESEARCH_ONLY."),
        "evidence_tier": spec("Always L2_DC_COUPLED_RESEARCH."),
        "usage": spec("Always SEPARATE_COUPLED_N20_DC_RESEARCH_ONLY."),
        "license": spec("Internal research-only note."),
        "internal": spec("True: internal research artifact."),
        "is_training_sample": spec("Always False; LAYOUT_SCAN samples are engineering-study only."),
        "mixing_prohibited": spec("True: must not be mixed with AC rows or the fixed-0 V surrogate target."),
        "layout_scan_only": spec("True: N=20 LAYOUT_SCAN engineering sample, not for training/evaluation splits."),
        "contains_ac_results": spec("Always False; DC 0 Hz coupled-barrel model only."),
        "hardware_release_status": spec("Always NOT_RELEASED."),
        "status": spec(
            "Normalized layout status derived from raw layout status/verified/checks "
            "(VERIFIED_LIVE_DC_COUPLED_LAYOUT / FAILED_DC_COUPLED_LAYOUT / UNVERIFIED_DC_COUPLED_LAYOUT)."
        ),
        "artifact_status": spec("Primary summary top-level status."),
        "layout_status": spec("Raw layout status from the primary summary."),
        "layout_verified": spec("Raw layout verified flag."),
        "checks_passed": spec("True when all raw layout and extra summary checks are true and failed_checks is empty."),
        "frequency_hz": spec("Always 0.0 Hz (DC coupled-barrel model).", "Hz"),
        "is_dc_0hz": spec("True: DC 0 Hz only; no AC skin/proximity/eddy-current solve."),
        "benchmark": spec("Benchmark id copied from primary summary (BENCHMARK-001)."),
        "source_artifact": spec("Primary coupled full-summary relative path."),
        "source_artifact_sha256": spec("SHA-256 of primary summary bytes."),
        "source_artifact_bytes": spec("Primary summary byte length.", "byte"),
        "source_artifact_schema": spec("Primary summary schema string."),
        "source_artifact_timestamp_utc": spec("Primary summary timestamp_utc."),
        "crosscheck_artifact": spec("Benchmark-001 coupled loss summary relative path."),
        "crosscheck_artifact_sha256": spec("SHA-256 of benchmark-001 summary bytes."),
        "crosscheck_artifact_bytes": spec("Benchmark-001 summary byte length.", "byte"),
        "crosscheck_artifact_status": spec("Benchmark-001 summary status."),
        "source_locator": spec("Locator in primary summary layouts[i]."),
        "benchmark_crosscheck_passed": spec("True when all 12 layouts match both coupled sources within tolerance."),
        "benchmark_crosscheck_max_rel_diff": spec("Max relative difference across cross-checked paired values.", "1"),
        "source_artifacts": spec("Both read-only N=20 summary provenance records (primary + crosscheck)."),
        "generated_at": spec("UTC generation timestamp passed to the builder."),
        "coupon_id": spec("N=20 layout coupon id (e.g. layout20-r5c4-rect-p1.0)."),
        "label": spec("Source layout label (best_fixed0v / other / worst_fixed0v)."),
        "fixed0v_rank": spec("Raw fixed-0 V rank from primary layout.", "1"),
        "fixed0v_role": spec("Raw fixed-0 V role from primary layout."),
        "n_rows": spec("Via array rows (y direction).", "1"),
        "n_cols": spec("Via array columns (x direction).", "1"),
        "n_vias": spec("Total via count (20).", "1"),
        "pattern": spec("Via pattern: rect / staggered."),
        "n_rows_convention": spec("Source n_rows/n_cols axis convention."),
        "pitch_x_mm": spec("Via pitch in x.", "mm"),
        "pitch_y_mm": spec("Via pitch in y.", "mm"),
        "pad_width_mm": spec("Pad width.", "mm"),
        "finished_diameter_mm": spec("Finished via diameter.", "mm"),
        "plating_um": spec("Via barrel plating thickness.", "um"),
        "barrel_length_mm": spec("Via barrel length.", "mm"),
        "inlet_length_mm": spec("Current inlet length.", "mm"),
        "edge_margin_mm": spec("Edge margin.", "mm"),
        "copper_thickness_um": spec("Copper sheet thickness.", "um"),
        "temp_c": spec("Isothermal model temperature.", "degC"),
        "mesh_size_mm": spec("FEMM sheet mesh size.", "mm"),
        "arc_max_deg": spec("FEMM arc maximum angle.", "deg"),
        "precision": spec("FEMM solver precision.", "1"),
        "min_angle_deg": spec("FEMM minimum mesh angle.", "deg"),
        "total_current_a": spec("Prescribed 1 A sheet inlet current for extracted metrics.", "A"),
        "rho_effective_ohm_m": spec("Effective copper resistivity used for barrel resistance.", "ohm*m"),
        "single_via_r_dc_ohm": spec("Single via barrel DC resistance.", "ohm"),
        "via_barrel_area_m2": spec("Via barrel cross-section area.", "m2"),
        "barrel_formula": spec("Source barrel-resistance formula text."),
        "barrel_resistance": spec("Raw barrel-resistance object from primary layout."),
        "sharing_factor_s_coupled": spec("Coupled current sharing factor S.", "1"),
        "k_geom_sheet_coupled": spec("Coupled sheet geometry factor K_geom,sheet.", "1"),
        "k_geom_total_coupled": spec("Coupled total geometry factor K_geom,total.", "1"),
        "r_sheet_eff_ohm_coupled": spec("Coupled effective sheet resistance at 1 A.", "ohm"),
        "r_barrel_eff_ohm_coupled": spec("Coupled effective barrel resistance at 1 A.", "ohm"),
        "r_total_eff_ohm_coupled": spec("Coupled total effective resistance at 1 A.", "ohm"),
        "p_sheet_w_coupled_1a": spec("Coupled sheet loss at 1 A.", "W"),
        "p_barrel_w_coupled_1a": spec("Coupled barrel loss at 1 A.", "W"),
        "p_total_w_coupled_1a": spec("Coupled total loss at 1 A.", "W"),
        "via_current_max_over_mean_coupled": spec("Coupled via current max/mean.", "1"),
        "via_current_min_over_mean_coupled": spec("Coupled via current min/mean.", "1"),
        "coupled_metrics": spec("Raw coupled metrics object from primary summary (actual source values, per-via arrays included)."),
        "sharing_factor_s_fixed0v_upper_bound": spec("Fixed-0 V reference sharing factor S (conservative upper-bound model).", "1"),
        "k_geom_sheet_fixed0v": spec("Fixed-0 V reference sheet geometry factor.", "1"),
        "k_geom_total_fixed0v": spec("Fixed-0 V reference total geometry factor.", "1"),
        "r_sheet_eff_ohm_fixed0v": spec("Fixed-0 V reference effective sheet resistance at 1 A.", "ohm"),
        "r_barrel_eff_ohm_fixed0v": spec("Fixed-0 V reference effective barrel resistance at 1 A.", "ohm"),
        "r_total_eff_ohm_fixed0v": spec("Fixed-0 V reference total effective resistance at 1 A.", "ohm"),
        "p_sheet_w_fixed0v_1a": spec("Fixed-0 V reference sheet loss at 1 A.", "W"),
        "p_barrel_w_fixed0v_1a": spec("Fixed-0 V reference barrel loss at 1 A.", "W"),
        "p_total_w_fixed0v_1a": spec("Fixed-0 V reference total loss at 1 A.", "W"),
        "via_current_max_over_mean_fixed0v": spec("Fixed-0 V reference via current max/mean.", "1"),
        "via_current_min_over_mean_fixed0v": spec("Fixed-0 V reference via current min/mean.", "1"),
        "fixed0v_metrics": spec("Raw fixed-0 V reference metrics object from primary summary (actual source values, per-via arrays included)."),
        "fixed0v_reference": spec("Fixed-0 V reference provenance, mesh and checks (no absolute host paths copied)."),
        "fixed0v_upper_bound_checks": spec("Raw boolean checks relevant to the fixed-0 V conservative upper-bound relation."),
        "fixed0v_upper_bound_checks_passed": spec("True when all fixed0v_upper_bound_checks are true."),
        "comparison_vs_fixed0v": spec("Raw coupled-vs-fixed0v comparison object (delta/rel_change per metric)."),
        "rel_change_s_coupled_vs_fixed0v": spec("Relative change of sharing factor S, coupled vs fixed-0 V.", "1"),
        "rel_change_k_geom_total_coupled_vs_fixed0v": spec("Relative change of K_geom,total, coupled vs fixed-0 V.", "1"),
        "rel_change_p_total_1a_coupled_vs_fixed0v": spec("Relative change of total loss at 1 A, coupled vs fixed-0 V.", "1"),
        "rel_change_p_barrel_1a_coupled_vs_fixed0v": spec("Relative change of barrel loss at 1 A, coupled vs fixed-0 V.", "1"),
        "i_rms_teaching_assumption_a": spec("BENCHMARK-001 via-group RMS teaching assumption (not DC output current).", "A"),
        "barrel_loss_budget_w": spec("Barrel loss budget teaching assumption.", "W"),
        "rho_ratio_60c_over_20c": spec("Linear rho(60C)/rho(20C) scaling factor from benchmark summary.", "1"),
        "p_sheet_w_at_66p64a_20c": spec("Sheet loss at 66.64 A RMS and 20 degC.", "W"),
        "p_barrel_w_at_66p64a_20c": spec("Barrel loss at 66.64 A RMS and 20 degC.", "W"),
        "p_total_w_at_66p64a_20c": spec("Total loss at 66.64 A RMS and 20 degC.", "W"),
        "barrel_budget_0p25w_pass_at_20c": spec("Whether barrel loss at 20 degC is within 0.25 W budget."),
        "n_min_fixed_s_assumption_at_20c": spec("N_min teaching estimate assuming S fixed, 20 degC.", "1"),
        "p_barrel_w_at_66p64a_60c_resistivity_scaled": spec("Barrel loss at 66.64 A RMS, 60 degC resistivity scaling.", "W"),
        "barrel_budget_0p25w_pass_at_60c": spec("Whether barrel loss at 60 degC is within 0.25 W budget."),
        "n_min_fixed_s_assumption_at_60c": spec("N_min teaching estimate assuming S fixed, 60 degC.", "1"),
        "loss_budget_66p64a_20c": spec("Raw 66.64 A / 20 degC loss-budget object from primary layout."),
        "mesh_nodes": spec("FEMM mesh node count from coupled layout.", "1"),
        "mesh_elements": spec("FEMM mesh element count from coupled layout.", "1"),
        "mesh": spec("Raw mesh consistency object from primary layout."),
        "checks": spec("Raw layout checks object from primary layout."),
        "physical_case_key": spec("Unique physical layout key (one per coupon_id)."),
        "overlap_group_size": spec("Always 1 within this 12-layout dataset.", "1"),
        "is_canonical_representative": spec("Always True (each layout is unique)."),
        "limitations": spec("Coupled N=20 summary limitations; hardware NOT_RELEASED."),
        "benchmark_caveats": spec("Caveats copied from benchmark-001 coupled loss summary."),
        "extraction_notes": spec("Extraction notes."),
    }
    if set(ac) != set(AC_FIELDS):
        raise AssertionError(f"AC field spec mismatch: {set(AC_FIELDS) ^ set(ac)}")
    if set(coupled) != set(COUPLED_FIELDS):
        raise AssertionError(f"coupled field spec mismatch: {set(COUPLED_FIELDS) ^ set(coupled)}")
    return ac, coupled


# ---------------------------------------------------------------------------
# Errors / generic helpers
# ---------------------------------------------------------------------------
class DatasetBuildError(RuntimeError):
    """Raised when a required source artifact or dataset invariant is invalid."""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes(text.encode("utf-8"))


def _reject_constant(token: str) -> None:
    raise ValueError(f"non-finite JSON constant {token!r} is not allowed")


def _strict_json_loads(text: str) -> Any:
    return json.loads(text, parse_constant=_reject_constant)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def _pretty_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def _clean_number(value: Any) -> Any:
    """Normalize floating noise for signatures; keep JSON-native numbers."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise DatasetBuildError("non-finite number in physics signature")
        cleaned = float(f"{value:.10g}")
        return 0.0 if cleaned == 0 else cleaned
    return value


def _num(value: Any) -> int | float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise DatasetBuildError("non-finite numeric value in source artifact")
        return value
    return None


def _pick(mapping: Any, *keys: str, default: Any = None) -> Any:
    current = mapping
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return default
        current = current[key]
    return current


def _timestamp(doc: dict[str, Any]) -> str | None:
    containers: list[Any] = [doc.get("timestamps_utc")]
    metadata = doc.get("metadata")
    if isinstance(metadata, dict):
        containers.append(metadata.get("timestamps_utc"))
    for ts in containers:
        if isinstance(ts, dict):
            for key in ("started", "finished"):
                if isinstance(ts.get(key), str) and ts[key]:
                    return ts[key]
    for key in ("timestamp_utc", "generated_at", "recorded_at"):
        if isinstance(doc.get(key), str) and doc[key]:
            return doc[key]
    return None


def _limitations(doc: dict[str, Any]) -> list[str]:
    result: list[str] = []
    for container in (doc.get("summary"), doc):
        if isinstance(container, dict) and isinstance(container.get("limitations"), list):
            for item in container["limitations"]:
                if isinstance(item, str) and item and item not in result:
                    result.append(item)
    return result


def _source_artifact_timestamp(doc: dict[str, Any]) -> str | None:
    return _timestamp(doc)


@dataclass(frozen=True)
class LoadedArtifact:
    artifact_id: str
    rel_path: str
    sha256: str
    bytes: int
    doc: dict[str, Any]


def load_artifact(source_root: Path | str, artifact_id: str, rel_path: str) -> LoadedArtifact:
    """Read and strictly parse one source JSON without modifying it."""
    root = Path(source_root)
    path = root / rel_path
    try:
        raw = path.read_bytes()
    except FileNotFoundError as exc:
        raise DatasetBuildError(
            f"missing source artifact {artifact_id!r} at relative path {rel_path!r}"
        ) from exc
    except OSError as exc:
        raise DatasetBuildError(
            f"unreadable source artifact {artifact_id!r} at relative path {rel_path!r} "
            f"({exc.__class__.__name__})"
        ) from exc
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DatasetBuildError(
            f"source artifact {artifact_id!r} at {rel_path!r} is not valid UTF-8"
        ) from exc
    try:
        doc = _strict_json_loads(text)
    except json.JSONDecodeError as exc:
        raise DatasetBuildError(
            f"malformed JSON in source artifact {artifact_id!r} at {rel_path!r}: "
            f"{exc.msg} (line {exc.lineno}, column {exc.colno})"
        ) from exc
    except ValueError as exc:
        raise DatasetBuildError(
            f"invalid JSON value in source artifact {artifact_id!r} at {rel_path!r}: {exc}"
        ) from exc
    if not isinstance(doc, dict):
        raise DatasetBuildError(
            f"source artifact {artifact_id!r} at {rel_path!r} must have a JSON object top level"
        )
    canonical = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return LoadedArtifact(
        artifact_id=artifact_id,
        rel_path=rel_path,
        sha256=_sha256_bytes(canonical),
        bytes=len(canonical),
        doc=doc,
    )


def _require_nonempty_list(doc: dict[str, Any], key: str, artifact_id: str) -> list[Any]:
    value = doc.get(key)
    if not isinstance(value, list) or not value:
        raise DatasetBuildError(
            f"source artifact {artifact_id!r} is missing a non-empty {key!r} list"
        )
    return value


def _require_dict(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DatasetBuildError(f"expected JSON object at {where}")
    return value


def _source_schema(doc: dict[str, Any]) -> str | None:
    value = doc.get("schema_version", doc.get("schema"))
    return str(value) if value is not None else None


def _source_study_id(doc: dict[str, Any]) -> str | None:
    for key in ("scan_id", "study_id", "probe_id", "record_id"):
        if isinstance(doc.get(key), str) and doc[key]:
            return doc[key]
    return None


def _checks_passed(checks: Any) -> bool | None:
    """Return explicit passed flag, else conjunction of boolean check leaves."""
    if isinstance(checks, dict) and isinstance(checks.get("passed"), bool):
        return bool(checks["passed"])
    booleans: list[bool] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "passed" and isinstance(item, bool):
                    booleans.append(item)
                elif isinstance(item, bool):
                    booleans.append(item)
                elif isinstance(item, (dict, list)):
                    walk(item)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, bool):
                    booleans.append(item)
                elif isinstance(item, (dict, list)):
                    walk(item)

    walk(checks)
    return all(booleans) if booleans else None


def _ac_case_status(artifact_status: Any, solved: Any, checks_passed: Any) -> str:
    if solved is False or checks_passed is False:
        return "FAILED_LIVE_AC_CASE"
    if (
        isinstance(artifact_status, str)
        and artifact_status.startswith("VERIFIED_LIVE_AC")
        and checks_passed is True
    ):
        return "VERIFIED_LIVE_AC_CASE"
    return "UNVERIFIED_AC_CASE"


def _is_missing(value: Any) -> bool:
    return value is None


def _layer_details(layers: Any) -> list[dict[str, Any]] | None:
    if not isinstance(layers, list):
        return None
    out: list[dict[str, Any]] = []
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        out.append(
            {
                "layer_index": layer.get("layer_index"),
                "circuit_name": layer.get("circuit_name"),
                "y_center_mm": layer.get("y_center_mm"),
                "current_set_peak_a": layer.get("current_set_peak_a"),
                "r_ac_ohm": layer.get("r_ac_from_loss_ohm"),
                "r_dc_ohm": layer.get("r_dc_layer_ohm"),
                "f_r": layer.get("f_r_from_loss"),
                "x_ohm": layer.get("x_terminal_ohm"),
                "loss_w": layer.get("block_resistive_loss_w"),
                "terminal_real_power_w": layer.get("terminal_real_power_w"),
                "terminal_reactive_power_var": layer.get("terminal_reactive_power_var"),
            }
        )
    return out


def _base_ac_record(
    art: LoadedArtifact,
    *,
    generated_at: str,
    family: str,
    topology: str,
    study_design: str,
    study_role: str,
    source_locator: str,
    source_case_id: Any,
    source_run_id: Any = None,
    study_group: Any = None,
    mesh_variant_label: Any = None,
    sensitivity_axis: str = "none",
) -> dict[str, Any]:
    rec: dict[str, Any] = {field: None for field in AC_FIELDS}
    doc = art.doc
    rec.update(
        {
            "schema_version": SCHEMA_VERSION,
            "builder_version": BUILDER_VERSION,
            "dataset_branch": AC_DATASET_BRANCH,
            "evidence_tier": AC_EVIDENCE_TIER,
            "usage": AC_USAGE,
            "license": LICENSE_NOTE,
            "internal": True,
            "is_training_sample": False,
            "mixing_prohibited": True,
            "hardware_release_status": HARDWARE_RELEASE_STATUS,
            "artifact_status": doc.get("status"),
            "source_artifact": art.rel_path,
            "source_artifact_sha256": art.sha256,
            "source_artifact_bytes": art.bytes,
            "source_artifact_schema": _source_schema(doc),
            "source_study_id": _source_study_id(doc),
            "source_study_kind": doc.get("kind"),
            "source_study_family": art.artifact_id,
            "source_artifact_timestamp_utc": _source_artifact_timestamp(doc),
            "source_locator": source_locator,
            "source_case_id": source_case_id,
            "source_run_id": source_run_id,
            "generated_at": generated_at,
            "family": family,
            "topology": topology,
            "study_design": study_design,
            "study_role": study_role,
            "study_group": study_group,
            "mesh_variant_label": mesh_variant_label,
            "sensitivity_axis": sensitivity_axis,
            "is_numerical_sensitivity_variant": sensitivity_axis != "none",
            "is_nominal_case": sensitivity_axis == "none",
            "limitations": _limitations(doc),
            "extraction_notes": [],
        }
    )
    if source_case_id is not None:
        record_id = f"ac_v018::{art.artifact_id}::{source_case_id}"
        if source_run_id is not None:
            record_id += f"::{source_run_id}"
    else:
        record_id = f"ac_v018::{art.artifact_id}::{source_locator}"
    rec["record_id"] = record_id
    return rec


def _set_solved_checks(rec: dict[str, Any], solved: Any, checks: Any) -> None:
    rec["solved"] = solved if isinstance(solved, bool) else None
    rec["checks_passed"] = _checks_passed(checks)
    rec["checks"] = checks
    rec["status"] = _ac_case_status(
        rec.get("artifact_status"), rec.get("solved"), rec.get("checks_passed")
    )


def _set_mesh(
    rec: dict[str, Any],
    *,
    mesh_copper_mm: Any = None,
    mesh_air_mm: Any = None,
    mesh: Any = None,
    mesh_tag: Any = None,
) -> None:
    rec["mesh_copper_mm"] = _num(mesh_copper_mm)
    rec["mesh_air_mm"] = _num(mesh_air_mm)
    if isinstance(mesh, dict):
        rec["mesh_nodes"] = _num(mesh.get("nodes"))
        rec["mesh_elements"] = _num(mesh.get("elements"))
    if mesh_tag is not None:
        rec["mesh_tag"] = mesh_tag if isinstance(mesh_tag, str) else str(mesh_tag)


def _set_air_box(
    rec: dict[str, Any],
    *,
    full_width_mm: Any = None,
    full_height_mm: Any = None,
    half_x_mm: Any = None,
    half_y_mm: Any = None,
) -> None:
    rec["air_box_width_mm"] = _num(full_width_mm)
    rec["air_box_height_mm"] = _num(full_height_mm)
    rec["air_box_half_x_mm"] = _num(half_x_mm)
    rec["air_box_half_y_mm"] = _num(half_y_mm)


# ---------------------------------------------------------------------------
# AC artifact adapters (read-only parsing; explicit source paths)
# ---------------------------------------------------------------------------
def _extract_foil_scan_v014(art: LoadedArtifact, generated_at: str) -> list[dict[str, Any]]:
    doc = art.doc
    model = _require_dict(_pick(doc, "metadata", "model"), f"{art.artifact_id}:metadata.model")
    settings = _require_dict(model.get("settings"), f"{art.artifact_id}:model.settings")
    geom = _require_dict(model.get("geometry"), f"{art.artifact_id}:model.geometry")
    mat = _require_dict(model.get("material"), f"{art.artifact_id}:model.material")
    mesh_model = _require_dict(model.get("mesh"), f"{art.artifact_id}:model.mesh")
    cases = _require_nonempty_list(doc, "cases", art.artifact_id)
    out: list[dict[str, Any]] = []
    for i, case in enumerate(cases):
        case = _require_dict(case, f"{art.artifact_id}:cases[{i}]")
        rec = _base_ac_record(
            art,
            generated_at=generated_at,
            family="single_foil",
            topology="single_foil_isolated",
            study_design="single_foil_grid_scan",
            study_role="foil_grid_case",
            study_group="representative" if case.get("representative") else "grid",
            source_locator=f"cases[{i}]",
            source_case_id=case.get("case_id"),
        )
        rec["artifact_representative"] = (
            case.get("representative") if isinstance(case.get("representative"), bool) else None
        )
        rec["n_layers"] = 1
        rec["width_mm"] = _num(case.get("width_mm"))
        rec["width_m"] = _num(case.get("width_m"))
        rec["thickness_mm"] = _num(case.get("thickness_mm"))
        rec["thickness_m"] = _num(case.get("thickness_m"))
        rec["frequency_khz"] = _num(case.get("frequency_khz"))
        rec["frequency_hz"] = _num(case.get("frequency_hz"))
        rec["temperature_c"] = _num(settings.get("temperature_c", mat.get("temperature_c")))
        rec["rho_ohm_m"] = _num(mat.get("rho_ohm_m"))
        rec["sigma_ms_per_m"] = _num(mat.get("sigma_ms_per_m"))
        rec["mu_r"] = _num(mat.get("mu_r"))
        rec["depth_m"] = _num(settings.get("depth_m", geom.get("depth_m")))
        rec["depth_mm"] = _num(settings.get("depth_mm", geom.get("depth_mm")))
        rec["current_peak_a"] = _num(settings.get("current_peak_a"))
        if rec["current_peak_a"] is not None:
            rec["current_peak_pattern_a"] = [rec["current_peak_a"]]
        rec["current_convention"] = "peak"
        _set_mesh(
            rec,
            mesh_copper_mm=case.get("mesh_copper_mm"),
            mesh_air_mm=mesh_model.get("air_mesh_mm"),
            mesh=case.get("mesh"),
        )
        _set_air_box(
            rec,
            half_x_mm=geom.get("air_box_half_x_mm"),
            half_y_mm=geom.get("air_box_half_y_mm"),
        )
        rec["skin_depth_m"] = _num(case.get("skin_depth_m"))
        rec["penetration_ratio_delta"] = _num(case.get("penetration_ratio_delta"))
        checks = case.get("checks")
        r_dc = _num(case.get("r_dc_ohm"))
        r_ac = _num(case.get("r_ac_ohm"))
        ratio = _num(case.get("r_ac_over_r_dc"))
        rec["r_dc_ohm"] = r_dc
        rec["r_ac_ohm"] = r_ac
        rec["r_ac_over_r_dc"] = ratio
        rec["f_r"] = ratio
        rec["f_r_source_field"] = f"cases[{i}].r_ac_over_r_dc"
        rec["x_ohm"] = _num(case.get("x_ohm"))
        rec["r_dc_basis"] = case.get("r_dc_basis")
        rec["r_ac_basis"] = "single_foil_re_z"
        rec["r_dc_source_field"] = f"cases[{i}].r_dc_ohm"
        rec["r_ac_source_field"] = f"cases[{i}].r_ac_ohm"
        rec["loss_w"] = _num(_pick(checks, "block_resistive_loss_w"))
        rec["loss_kind"] = "block_resistive_loss_w"
        rec["loss_source_field"] = f"cases[{i}].checks.block_resistive_loss_w"
        rec["p_total_terminal_w"] = _num(_pick(checks, "expected_power_from_circuit_w"))
        rec["p_total_terminal_source_field"] = f"cases[{i}].checks.expected_power_from_circuit_w"
        rec["power_identity_rel"] = _num(_pick(checks, "power_identity_rel"))
        rec["one_d_reference"] = case.get("one_d")
        _set_solved_checks(rec, case.get("solved"), checks)
        out.append(rec)
    return out


def _multilayer_result_fields(rec: dict[str, Any], case: dict[str, Any], where: str) -> None:
    totals = _require_dict(case.get("totals"), f"{where}:totals")
    checks = case.get("checks")
    r_dc_total = _num(totals.get("r_dc_total_series_equiv_ohm"))
    r_ac_total = _num(totals.get("r_ac_total_series_equiv_ohm"))
    f_r = _num(totals.get("f_r_total"))
    rec["r_dc_ohm"] = r_dc_total
    rec["r_ac_ohm"] = r_ac_total
    rec["r_ac_over_r_dc"] = f_r
    rec["f_r"] = f_r
    rec["f_r_source_field"] = f"{where}.totals.f_r_total"
    rec["x_ohm"] = _num(_pick(totals, "z_equivalent_total_ohm", "im"))
    rec["r_ac_basis"] = "multilayer_total_series_equiv_sum"
    rec["r_dc_source_field"] = f"{where}.totals.r_dc_total_series_equiv_ohm"
    rec["r_ac_source_field"] = f"{where}.totals.r_ac_total_series_equiv_ohm"
    rec["loss_w"] = _num(totals.get("p_total_block_loss_w"))
    rec["loss_kind"] = "p_total_block_loss_w"
    rec["loss_source_field"] = f"{where}.totals.p_total_block_loss_w"
    rec["p_total_terminal_w"] = _num(totals.get("p_total_terminal_w"))
    rec["p_total_terminal_source_field"] = f"{where}.totals.p_total_terminal_w"
    rec["q_total_terminal_var"] = _num(totals.get("q_total_terminal_var"))
    rec["power_identity_rel"] = _num(_pick(checks, "power_identity_total_rel"))
    rec["r_dc_layer_ohm"] = _num(totals.get("r_dc_layer_ohm"))
    rec["r_dc_total_series_equiv_ohm"] = r_dc_total
    rec["r_ac_total_series_equiv_ohm"] = r_ac_total
    rec["p_dc_total_w"] = _num(totals.get("p_dc_w"))
    rec["per_layer"] = _layer_details(case.get("layers"))
    rec["one_d_reference"] = case.get("dowell_1d")
    _set_solved_checks(rec, case.get("solved"), checks)


def _extract_multilayer_scan_v015(art: LoadedArtifact, generated_at: str) -> list[dict[str, Any]]:
    doc = art.doc
    model = _require_dict(_pick(doc, "metadata", "model"), f"{art.artifact_id}:metadata.model")
    settings = _require_dict(model.get("settings"), f"{art.artifact_id}:model.settings")
    geom = _require_dict(model.get("geometry"), f"{art.artifact_id}:model.geometry")
    mat = _require_dict(_pick(model, "material", "copper"), f"{art.artifact_id}:model.material.copper")
    cases = _require_nonempty_list(doc, "cases", art.artifact_id)
    out: list[dict[str, Any]] = []
    for i, case in enumerate(cases):
        case = _require_dict(case, f"{art.artifact_id}:cases[{i}]")
        role = case.get("role")
        topology = str(case.get("topology"))
        if topology not in ("block", "interleaved"):
            raise DatasetBuildError(f"{art.artifact_id}:cases[{i}] has unexpected topology {topology!r}")
        sensitivity = "copper_mesh" if role == "mesh_check" else "none"
        rec = _base_ac_record(
            art,
            generated_at=generated_at,
            family="multilayer",
            topology=topology,
            study_design="multilayer_topology_scan",
            study_role=str(role) if role is not None else "unspecified",
            study_group=topology,
            mesh_variant_label=case.get("mesh_tag"),
            sensitivity_axis=sensitivity,
            source_locator=f"cases[{i}]",
            source_case_id=case.get("case_id"),
        )
        rec["artifact_required"] = case.get("required") if isinstance(case.get("required"), bool) else None
        rec["n_layers"] = _num(settings.get("n_layers"))
        rec["width_mm"] = _num(settings.get("width_mm"))
        rec["thickness_mm"] = _num(case.get("thickness_mm"))
        rec["layer_gap_mm"] = _num(settings.get("layer_gap_mm"))
        rec["stack_height_mm"] = _num(settings.get("stack_height_mm"))
        rec["layer_pitch_mm"] = _num(settings.get("layer_pitch_mm"))
        rec["layer_centers_mm"] = case.get("layer_centers_mm")
        rec["frequency_khz"] = _num(case.get("frequency_khz"))
        rec["frequency_hz"] = _num(case.get("frequency_hz"))
        rec["temperature_c"] = _num(mat.get("temperature_c"))
        rec["rho_ohm_m"] = _num(mat.get("rho_ohm_m"))
        rec["sigma_ms_per_m"] = _num(mat.get("sigma_ms_per_m"))
        rec["mu_r"] = _num(mat.get("mu_r"))
        rec["depth_m"] = _num(case.get("depth_m", settings.get("depth_m")))
        rec["depth_mm"] = _num(settings.get("depth_mm"))
        rec["current_peak_a"] = _num(settings.get("current_per_layer_peak_a"))
        rec["current_peak_pattern_a"] = case.get("current_distribution_set_peak_a")
        rec["current_convention"] = "peak_per_layer"
        _set_mesh(
            rec,
            mesh_copper_mm=case.get("mesh_copper_mm"),
            mesh_air_mm=case.get("mesh_air_mm"),
            mesh=case.get("mesh"),
            mesh_tag=case.get("mesh_tag"),
        )
        _set_air_box(
            rec,
            full_width_mm=_pick(geom.get("air_box_size_mm"), default=None)[0]
            if isinstance(geom.get("air_box_size_mm"), list) and len(geom["air_box_size_mm"]) == 2
            else None,
            full_height_mm=geom.get("air_box_size_mm")[1]
            if isinstance(geom.get("air_box_size_mm"), list) and len(geom["air_box_size_mm"]) == 2
            else None,
            half_x_mm=geom.get("air_box_half_x_mm"),
            half_y_mm=geom.get("air_box_half_y_mm"),
        )
        rec["skin_depth_m"] = _num(case.get("skin_depth_m"))
        rec["penetration_ratio_delta"] = _num(case.get("penetration_ratio_delta"))
        _multilayer_result_fields(rec, case, f"cases[{i}]")
        out.append(rec)
    return out


def _extract_two_foil_proximity_v015(art: LoadedArtifact, generated_at: str) -> list[dict[str, Any]]:
    doc = art.doc
    model = _require_dict(doc.get("model"), f"{art.artifact_id}:model")
    spec = _require_dict(model.get("spec"), f"{art.artifact_id}:model.spec")
    derived = _require_dict(model.get("derived"), f"{art.artifact_id}:model.derived")
    geometry = _require_dict(model.get("geometry_mm"), f"{art.artifact_id}:model.geometry_mm")
    excitation = _require_dict(model.get("excitation"), f"{art.artifact_id}:model.excitation")
    cases = _require_nonempty_list(doc, "cases", art.artifact_id)
    pattern: list[Any] = []
    if isinstance(excitation.get("circuits"), list):
        for circuit in excitation["circuits"]:
            if isinstance(circuit, dict):
                pattern.append(_num(circuit.get("prescribed_current_peak_a")))
    role_map = {
        "dc_0hz_fine": ("dc_anchor", "none"),
        "ac_100khz_fine": ("ac_fine", "none"),
        "ac_400khz_fine": ("ac_fine", "none"),
        "ac_400khz_coarse": ("copper_mesh_level", "copper_mesh"),
        "ac_400khz_depth1m_fine": ("depth_check", "depth"),
        "ac_400khz_widebox_fine": ("wide_box_check", "air_box"),
    }
    out: list[dict[str, Any]] = []
    for i, case in enumerate(cases):
        case = _require_dict(case, f"{art.artifact_id}:cases[{i}]")
        case_id = str(case.get("case_id"))
        study_role, sensitivity = role_map.get(case_id, (case_id, "none"))
        rec = _base_ac_record(
            art,
            generated_at=generated_at,
            family="two_foil",
            topology="two_foil_opposite_current",
            study_design="two_foil_proximity_validation",
            study_role=study_role,
            study_group="two_foil_proximity",
            sensitivity_axis=sensitivity,
            source_locator=f"cases[{i}]",
            source_case_id=case.get("case_id"),
        )
        rec["n_layers"] = 2
        rec["width_mm"] = _num(geometry.get("foil_width_x_mm"))
        rec["width_m"] = _num(spec.get("width_m"))
        rec["thickness_mm"] = _num(geometry.get("foil_thickness_y_mm"))
        rec["thickness_m"] = _num(spec.get("thickness_m"))
        rec["layer_gap_mm"] = _num(geometry.get("gap_y_mm"))
        rec["frequency_hz"] = _num(case.get("frequency_hz"))
        if rec["frequency_hz"] is not None:
            rec["frequency_khz"] = rec["frequency_hz"] / 1000.0
        # temperature_c is not recorded in this artifact -> stays null.
        rec["rho_ohm_m"] = _num(case.get("rho_ohm_m"))
        rec["sigma_ms_per_m"] = _num(case.get("conductivity_ms_per_m"))
        rec["mu_r"] = _num(spec.get("mu_r"))
        rec["depth_m"] = _num(case.get("depth_m"))
        rec["depth_mm"] = _num(case.get("depth_mm"))
        rec["current_peak_a"] = _num(spec.get("current_peak_a"))
        rec["current_peak_pattern_a"] = pattern or None
        rec["current_convention"] = "peak_per_foil_opposite_current"
        _set_mesh(
            rec,
            mesh_copper_mm=case.get("mesh_copper_mm"),
            mesh_air_mm=case.get("mesh_air_mm"),
            mesh=case.get("mesh"),
        )
        air_box = case.get("air_box_mm")
        _set_air_box(
            rec,
            full_width_mm=air_box[0] if isinstance(air_box, list) and len(air_box) == 2 else None,
            full_height_mm=air_box[1] if isinstance(air_box, list) and len(air_box) == 2 else None,
            half_x_mm=case.get("box_half_x_mm"),
            half_y_mm=case.get("box_half_y_mm"),
        )
        totals = _require_dict(case.get("totals"), f"{art.artifact_id}:cases[{i}].totals")
        circuits = _require_dict(case.get("circuits"), f"{art.artifact_id}:cases[{i}].circuits")
        rec["r_dc_ohm"] = _num(totals.get("r_dc_analytic_total_two_foils_ohm"))
        rec["r_ac_ohm"] = _num(totals.get("r_ac_total_derived_series_ohm"))
        ratio = _num(totals.get("r_ac_over_r_dc_total"))
        rec["r_ac_over_r_dc"] = ratio
        rec["f_r"] = ratio
        rec["f_r_source_field"] = f"cases[{i}].totals.r_ac_over_r_dc_total"
        rec["r_dc_basis"] = derived.get("r_dc_formula")
        rec["r_ac_basis"] = "two_foil_total_series_sum"
        rec["r_dc_source_field"] = f"cases[{i}].totals.r_dc_analytic_total_two_foils_ohm"
        rec["r_ac_source_field"] = f"cases[{i}].totals.r_ac_total_derived_series_ohm"
        rec["loss_w"] = _num(totals.get("resistive_block_loss_total_w"))
        rec["loss_kind"] = "total_block_resistive_loss_w"
        rec["loss_source_field"] = f"cases[{i}].totals.resistive_block_loss_total_w"
        rec["p_total_terminal_w"] = _num(totals.get("expected_power_from_circuits_total_w"))
        rec["p_total_terminal_source_field"] = f"cases[{i}].totals.expected_power_from_circuits_total_w"
        rec["power_identity_rel"] = _num(totals.get("power_identity_total_rel"))
        rec["r_ac_mean_per_foil_ohm"] = _num(totals.get("r_ac_mean_per_foil_ohm"))
        rec["x_mean_per_foil_ohm"] = _num(totals.get("x_mean_per_foil_ohm"))
        rec["r_dc_total_two_foils_ohm"] = _num(totals.get("r_dc_analytic_total_two_foils_ohm"))
        per_foil: dict[str, Any] = {}
        for foil_key in ("foil_1", "foil_2"):
            foil = circuits.get(foil_key)
            if not isinstance(foil, dict):
                continue
            impedance = foil.get("impedance") if isinstance(foil.get("impedance"), dict) else {}
            losses = foil.get("losses") if isinstance(foil.get("losses"), dict) else {}
            per_foil[foil_key] = {
                "current_peak_a": _num(foil.get("prescribed_current_peak_a")),
                "r_ac_ohm": _num(impedance.get("re_ohm")),
                "x_ohm": _num(impedance.get("im_ohm")),
                "r_dc_ohm": _num(foil.get("r_dc_analytic_ohm")),
                "r_ac_over_r_dc": _num(foil.get("r_ac_over_r_dc")),
                "loss_w": _num(losses.get("resistive_loss_block_integral_w")),
                "p_expected_w": _num(losses.get("expected_power_from_circuit_w")),
            }
        rec["per_foil"] = per_foil or None
        checks_obj: dict[str, Any] = {}
        for foil_key in ("foil_1", "foil_2"):
            foil = circuits.get(foil_key)
            if isinstance(foil, dict) and isinstance(foil.get("checks"), dict):
                checks_obj[foil_key] = foil["checks"]
        checks_obj["totals_power_identity_rel"] = _num(totals.get("power_identity_total_rel"))
        # case-level solved is absent; temperature is absent -> documented notes.
        rec["extraction_notes"] = [TWO_FOIL_NO_SOLVED_NOTE, TWO_FOIL_NO_TEMPERATURE_NOTE]
        _set_solved_checks(rec, case.get("solved"), checks_obj)
        out.append(rec)
    return out


def _extract_mesh_convergence_v015(art: LoadedArtifact, generated_at: str) -> list[dict[str, Any]]:
    doc = art.doc
    model = _require_dict(_pick(doc, "metadata", "model"), f"{art.artifact_id}:metadata.model")
    settings = _require_dict(model.get("settings"), f"{art.artifact_id}:model.settings")
    geom = _require_dict(model.get("geometry"), f"{art.artifact_id}:model.geometry")
    mat = _require_dict(model.get("material"), f"{art.artifact_id}:model.material")
    cases = _require_nonempty_list(doc, "cases", art.artifact_id)
    out: list[dict[str, Any]] = []
    for i, case in enumerate(cases):
        case = _require_dict(case, f"{art.artifact_id}:cases[{i}]")
        levels = _require_nonempty_list(case, "levels", f"{art.artifact_id}:cases[{i}]")
        for j, level in enumerate(levels):
            level = _require_dict(level, f"{art.artifact_id}:cases[{i}].levels[{j}]")
            rec = _base_ac_record(
                art,
                generated_at=generated_at,
                family="single_foil",
                topology="single_foil_isolated",
                study_design="copper_mesh_convergence",
                study_role="copper_mesh_level",
                study_group=case.get("case_id"),
                sensitivity_axis="copper_mesh",
                source_locator=f"cases[{i}].levels[{j}]",
                source_case_id=case.get("case_id"),
                source_run_id=level.get("run_id"),
            )
            rec["artifact_representative"] = (
                case.get("representative") if isinstance(case.get("representative"), bool) else None
            )
            rec["n_layers"] = 1
            rec["width_mm"] = _num(case.get("width_mm"))
            rec["width_m"] = _num(case.get("width_m"))
            rec["thickness_mm"] = _num(case.get("thickness_mm"))
            rec["thickness_m"] = _num(case.get("thickness_m"))
            rec["frequency_khz"] = _num(case.get("frequency_khz"))
            rec["frequency_hz"] = _num(case.get("frequency_hz"))
            rec["temperature_c"] = _num(mat.get("temperature_c"))
            rec["rho_ohm_m"] = _num(mat.get("rho_ohm_m"))
            rec["sigma_ms_per_m"] = _num(mat.get("sigma_ms_per_m"))
            rec["mu_r"] = _num(mat.get("mu_r"))
            rec["depth_m"] = _num(settings.get("depth_m"))
            rec["depth_mm"] = _num(settings.get("depth_mm"))
            rec["current_peak_a"] = _num(settings.get("current_peak_a"))
            if rec["current_peak_a"] is not None:
                rec["current_peak_pattern_a"] = [rec["current_peak_a"]]
            rec["current_convention"] = "peak"
            _set_mesh(
                rec,
                mesh_copper_mm=level.get("mesh_copper_mm"),
                mesh_air_mm=level.get("mesh_air_mm"),
                mesh=level.get("mesh"),
            )
            _set_air_box(
                rec,
                half_x_mm=geom.get("air_box_half_x_mm"),
                half_y_mm=geom.get("air_box_half_y_mm"),
            )
            rec["skin_depth_m"] = _num(case.get("skin_depth_m"))
            rec["penetration_ratio_delta"] = _num(case.get("penetration_ratio_delta"))
            checks = level.get("checks")
            rec["r_dc_ohm"] = _num(level.get("r_dc_ohm", case.get("r_dc_ohm")))
            rec["r_ac_ohm"] = _num(level.get("r_ac_ohm"))
            ratio = _num(level.get("r_ac_over_r_dc"))
            rec["r_ac_over_r_dc"] = ratio
            rec["f_r"] = ratio
            rec["f_r_source_field"] = f"cases[{i}].levels[{j}].r_ac_over_r_dc"
            rec["x_ohm"] = _num(level.get("x_ohm"))
            rec["r_dc_basis"] = case.get("r_dc_basis")
            rec["r_ac_basis"] = "single_foil_re_z"
            rec["r_dc_source_field"] = f"cases[{i}].levels[{j}].r_dc_ohm"
            rec["r_ac_source_field"] = f"cases[{i}].levels[{j}].r_ac_ohm"
            rec["loss_w"] = _num(_pick(checks, "block_resistive_loss_w"))
            rec["loss_kind"] = "block_resistive_loss_w"
            rec["loss_source_field"] = f"cases[{i}].levels[{j}].checks.block_resistive_loss_w"
            rec["p_total_terminal_w"] = _num(_pick(checks, "expected_power_from_circuit_w"))
            rec["p_total_terminal_source_field"] = (
                f"cases[{i}].levels[{j}].checks.expected_power_from_circuit_w"
            )
            rec["power_identity_rel"] = _num(_pick(checks, "power_identity_rel"))
            rec["one_d_reference"] = level.get("one_d", case.get("one_d_reference"))
            _set_solved_checks(rec, level.get("solved"), checks)
            out.append(rec)
    return out


def _extract_airbox_sensitivity_v015(art: LoadedArtifact, generated_at: str) -> list[dict[str, Any]]:
    doc = art.doc
    model = _require_dict(_pick(doc, "metadata", "model"), f"{art.artifact_id}:metadata.model")
    settings = _require_dict(model.get("settings"), f"{art.artifact_id}:model.settings")
    mat = _require_dict(model.get("material"), f"{art.artifact_id}:model.material")
    boxes: dict[str, dict[str, Any]] = {}
    if isinstance(settings.get("boxes"), list):
        for box in settings["boxes"]:
            if isinstance(box, dict) and isinstance(box.get("box_id"), str):
                boxes[box["box_id"]] = box
    cases = _require_nonempty_list(doc, "cases", art.artifact_id)
    out: list[dict[str, Any]] = []
    for i, case in enumerate(cases):
        case = _require_dict(case, f"{art.artifact_id}:cases[{i}]")
        runs = _require_dict(case.get("runs"), f"{art.artifact_id}:cases[{i}].runs")
        for box_id, run in runs.items():
            run = _require_dict(run, f"{art.artifact_id}:cases[{i}].runs.{box_id}")
            box_role = run.get("box_role")
            is_standard = box_role == "standard"
            box = boxes.get(str(run.get("box_id", box_id)), {})
            rec = _base_ac_record(
                art,
                generated_at=generated_at,
                family="single_foil",
                topology="single_foil_isolated",
                study_design="airbox_sensitivity",
                study_role="airbox_standard" if is_standard else "airbox_sensitivity",
                study_group=str(run.get("box_id", box_id)),
                mesh_variant_label=str(box_role) if box_role is not None else None,
                sensitivity_axis="none" if is_standard else "air_box",
                source_locator=f"cases[{i}].runs.{box_id}",
                source_case_id=case.get("case_id"),
                source_run_id=box_id,
            )
            rec["n_layers"] = 1
            rec["width_mm"] = _num(case.get("width_mm"))
            rec["width_m"] = _num(case.get("width_m"))
            rec["thickness_mm"] = _num(case.get("thickness_mm"))
            rec["thickness_m"] = _num(case.get("thickness_m"))
            rec["frequency_khz"] = _num(case.get("frequency_khz"))
            rec["frequency_hz"] = _num(case.get("frequency_hz"))
            rec["temperature_c"] = _num(mat.get("temperature_c"))
            rec["rho_ohm_m"] = _num(mat.get("rho_ohm_m"))
            rec["sigma_ms_per_m"] = _num(mat.get("sigma_ms_per_m"))
            rec["mu_r"] = _num(mat.get("mu_r"))
            rec["depth_m"] = _num(settings.get("depth_m"))
            rec["depth_mm"] = _num(settings.get("depth_mm"))
            rec["current_peak_a"] = _num(settings.get("current_peak_a"))
            if rec["current_peak_a"] is not None:
                rec["current_peak_pattern_a"] = [rec["current_peak_a"]]
            rec["current_convention"] = "peak"
            _set_mesh(
                rec,
                mesh_copper_mm=run.get("mesh_copper_mm"),
                mesh_air_mm=run.get("mesh_air_mm"),
                mesh=run.get("mesh"),
            )
            _set_air_box(
                rec,
                full_width_mm=run.get("box_width_mm"),
                full_height_mm=run.get("box_height_mm"),
                half_x_mm=box.get("half_x_mm"),
                half_y_mm=box.get("half_y_mm"),
            )
            rec["skin_depth_m"] = _num(run.get("skin_depth_m"))
            rec["penetration_ratio_delta"] = _num(run.get("penetration_ratio_delta"))
            checks = run.get("checks")
            rec["r_dc_ohm"] = _num(run.get("r_dc_ohm"))
            rec["r_ac_ohm"] = _num(run.get("r_ac_ohm"))
            ratio = _num(run.get("r_ac_over_r_dc"))
            rec["r_ac_over_r_dc"] = ratio
            rec["f_r"] = ratio
            rec["f_r_source_field"] = f"cases[{i}].runs.{box_id}.r_ac_over_r_dc"
            rec["x_ohm"] = _num(run.get("x_ohm"))
            rec["r_dc_basis"] = run.get("r_dc_basis")
            rec["r_ac_basis"] = "single_foil_re_z"
            rec["r_dc_source_field"] = f"cases[{i}].runs.{box_id}.r_dc_ohm"
            rec["r_ac_source_field"] = f"cases[{i}].runs.{box_id}.r_ac_ohm"
            rec["loss_w"] = _num(_pick(checks, "block_resistive_loss_w"))
            rec["loss_kind"] = "block_resistive_loss_w"
            rec["loss_source_field"] = (
                f"cases[{i}].runs.{box_id}.checks.block_resistive_loss_w"
            )
            rec["p_total_terminal_w"] = _num(_pick(checks, "expected_power_from_circuit_w"))
            rec["p_total_terminal_source_field"] = (
                f"cases[{i}].runs.{box_id}.checks.expected_power_from_circuit_w"
            )
            rec["power_identity_rel"] = _num(_pick(checks, "power_identity_rel"))
            rec["one_d_reference"] = run.get("one_d")
            _set_solved_checks(rec, run.get("solved"), checks)
            out.append(rec)
    return out


def _extract_two_foil_convergence_v016(art: LoadedArtifact, generated_at: str) -> list[dict[str, Any]]:
    doc = art.doc
    model = _require_dict(doc.get("model"), f"{art.artifact_id}:model")
    spec = _require_dict(model.get("spec"), f"{art.artifact_id}:model.spec")
    geometry = _require_dict(model.get("geometry_mm"), f"{art.artifact_id}:model.geometry_mm")
    excitation = _require_dict(model.get("excitation"), f"{art.artifact_id}:model.excitation")
    materials = _require_dict(model.get("materials"), f"{art.artifact_id}:model.materials")
    copper = _require_dict(materials.get("copper"), f"{art.artifact_id}:model.materials.copper")
    pattern: list[Any] = []
    if isinstance(excitation.get("circuits"), list):
        for circuit in excitation["circuits"]:
            if isinstance(circuit, dict):
                pattern.append(_num(circuit.get("prescribed_current_peak_a")))
    role_axis = {
        "copper_level": "copper_mesh",
        "air_mesh_check": "air_mesh",
        "wide_box_check": "air_box",
    }
    one_d_refs = doc.get("one_d_references") if isinstance(doc.get("one_d_references"), dict) else {}
    runs = _require_nonempty_list(doc, "runs", art.artifact_id)
    out: list[dict[str, Any]] = []
    for i, run in enumerate(runs):
        run = _require_dict(run, f"{art.artifact_id}:runs[{i}]")
        role = str(run.get("role"))
        sensitivity = role_axis.get(role, "none")
        freq = _num(run.get("frequency_hz"))
        rec = _base_ac_record(
            art,
            generated_at=generated_at,
            family="two_foil",
            topology="two_foil_opposite_current",
            study_design="two_foil_convergence",
            study_role=role,
            study_group=run.get("group"),
            mesh_variant_label=run.get("group") if isinstance(run.get("group"), str) else None,
            sensitivity_axis=sensitivity,
            source_locator=f"runs[{i}]",
            source_case_id=run.get("run_id"),
        )
        rec["artifact_required"] = run.get("required") if isinstance(run.get("required"), bool) else None
        rec["n_layers"] = 2
        rec["width_mm"] = _num(geometry.get("foil_width_x_mm"))
        rec["width_m"] = _num(spec.get("width_m"))
        rec["thickness_mm"] = _num(geometry.get("foil_thickness_y_mm"))
        rec["thickness_m"] = _num(spec.get("thickness_m"))
        rec["layer_gap_mm"] = _num(geometry.get("gap_y_mm"))
        rec["frequency_hz"] = freq
        rec["frequency_khz"] = _num(run.get("frequency_khz"))
        rec["rho_ohm_m"] = _num(run.get("rho_ohm_m"))
        rec["sigma_ms_per_m"] = _num(copper.get("Cduct_ms_per_m"))
        rec["mu_r"] = _num(spec.get("mu_r"))
        rec["depth_m"] = _num(run.get("depth_m"))
        rec["current_peak_a"] = _num(spec.get("current_peak_a"))
        rec["current_peak_pattern_a"] = pattern or None
        rec["current_convention"] = "peak_per_foil_opposite_current"
        _set_mesh(
            rec,
            mesh_copper_mm=run.get("mesh_copper_mm"),
            mesh_air_mm=run.get("mesh_air_mm"),
            mesh=run.get("mesh"),
        )
        air_box = run.get("air_box_mm")
        _set_air_box(
            rec,
            full_width_mm=air_box[0] if isinstance(air_box, list) and len(air_box) == 2 else None,
            full_height_mm=air_box[1] if isinstance(air_box, list) and len(air_box) == 2 else None,
        )
        totals = _require_dict(run.get("totals"), f"{art.artifact_id}:runs[{i}].totals")
        foils = _require_dict(run.get("foils"), f"{art.artifact_id}:runs[{i}].foils")
        rec["r_dc_ohm"] = _num(totals.get("r_dc_total_two_foils_ohm"))
        rec["r_ac_ohm"] = _num(totals.get("r_ac_total_series_ohm"))
        ratio = _num(totals.get("r_ac_over_r_dc_total"))
        rec["r_ac_over_r_dc"] = ratio
        rec["f_r"] = ratio
        rec["f_r_source_field"] = f"runs[{i}].totals.r_ac_over_r_dc_total"
        rec["r_dc_basis"] = "rho_ohm_m * depth_m / (width_m * thickness_m) per foil (analytic 0 Hz)"
        rec["r_ac_basis"] = "two_foil_total_series_sum"
        rec["r_dc_source_field"] = f"runs[{i}].totals.r_dc_total_two_foils_ohm"
        rec["r_ac_source_field"] = f"runs[{i}].totals.r_ac_total_series_ohm"
        rec["loss_w"] = _num(totals.get("p_block_total_w"))
        rec["loss_kind"] = "total_block_resistive_loss_w"
        rec["loss_source_field"] = f"runs[{i}].totals.p_block_total_w"
        rec["p_total_terminal_w"] = _num(totals.get("p_circuit_total_w"))
        rec["p_total_terminal_source_field"] = f"runs[{i}].totals.p_circuit_total_w"
        rec["power_identity_rel"] = _num(totals.get("power_identity_total_rel"))
        rec["r_ac_mean_per_foil_ohm"] = _num(totals.get("r_ac_mean_per_foil_ohm"))
        rec["x_mean_per_foil_ohm"] = _num(totals.get("x_mean_per_foil_ohm"))
        rec["r_dc_total_two_foils_ohm"] = _num(totals.get("r_dc_total_two_foils_ohm"))
        per_foil: dict[str, Any] = {}
        for foil_key in ("foil_1", "foil_2"):
            foil = foils.get(foil_key)
            if not isinstance(foil, dict):
                continue
            per_foil[foil_key] = {
                "current_peak_a": _num(foil.get("prescribed_current_peak_a")),
                "r_ac_ohm": _num(foil.get("r_ac_ohm")),
                "x_ohm": _num(foil.get("x_ohm")),
                "r_dc_ohm": _num(foil.get("r_dc_ohm")),
                "r_ac_over_r_dc": _num(foil.get("r_ac_over_r_dc")),
                "loss_w": _num(foil.get("p_block_w")),
                "p_expected_w": _num(foil.get("p_expected_w")),
            }
        rec["per_foil"] = per_foil or None
        if freq is not None:
            ref_key = f"{int(round(freq / 1000.0))}_khz"
            ref = one_d_refs.get(ref_key)
            rec["one_d_reference"] = ref if isinstance(ref, dict) else None
        rec["extraction_notes"] = [TWO_FOIL_NO_TEMPERATURE_NOTE]
        _set_solved_checks(rec, run.get("solved"), run.get("checks"))
        out.append(rec)
    return out


def _extract_foil_1mhz_v016(art: LoadedArtifact, generated_at: str) -> list[dict[str, Any]]:
    doc = art.doc
    model = _require_dict(_pick(doc, "metadata", "model"), f"{art.artifact_id}:metadata.model")
    settings = _require_dict(model.get("settings"), f"{art.artifact_id}:model.settings")
    geom = _require_dict(model.get("geometry_mm"), f"{art.artifact_id}:model.geometry_mm")
    mat = _require_dict(model.get("material"), f"{art.artifact_id}:model.material")
    exc = _require_dict(model.get("excitation"), f"{art.artifact_id}:model.excitation")
    cases = _require_nonempty_list(doc, "cases", art.artifact_id)
    full_box = settings.get("air_box_full_mm")
    out: list[dict[str, Any]] = []
    for i, case in enumerate(cases):
        case = _require_dict(case, f"{art.artifact_id}:cases[{i}]")
        level = case.get("level")
        is_fine = level == "fine"
        rec = _base_ac_record(
            art,
            generated_at=generated_at,
            family="single_foil",
            topology="single_foil_isolated",
            study_design="single_foil_1mhz_probe",
            study_role="primary" if is_fine else "mesh_noise_check",
            study_group=case.get("section_id"),
            mesh_variant_label=level if isinstance(level, str) else None,
            sensitivity_axis="none" if is_fine else "copper_mesh",
            source_locator=f"cases[{i}]",
            source_case_id=case.get("run_id"),
        )
        rec["artifact_required"] = case.get("required") if isinstance(case.get("required"), bool) else None
        rec["n_layers"] = 1
        rec["width_mm"] = _num(case.get("width_mm"))
        rec["width_m"] = _num(case.get("width_m"))
        rec["thickness_mm"] = _num(case.get("thickness_mm"))
        rec["thickness_m"] = _num(case.get("thickness_m"))
        rec["frequency_khz"] = _num(case.get("frequency_khz"))
        rec["frequency_hz"] = _num(case.get("frequency_hz"))
        rec["temperature_c"] = _num(mat.get("temperature_c"))
        rec["rho_ohm_m"] = _num(mat.get("rho_ohm_m"))
        rec["sigma_ms_per_m"] = _num(mat.get("sigma_ms_per_m"))
        rec["mu_r"] = _num(mat.get("mu_r"))
        rec["depth_m"] = _num(settings.get("depth_m"))
        rec["depth_mm"] = _num(settings.get("depth_mm"))
        rec["current_peak_a"] = _num(exc.get("current_peak_a"))
        if rec["current_peak_a"] is not None:
            rec["current_peak_pattern_a"] = [rec["current_peak_a"]]
        rec["current_convention"] = "peak"
        _set_mesh(
            rec,
            mesh_copper_mm=case.get("mesh_copper_mm"),
            mesh_air_mm=case.get("mesh_air_mm"),
            mesh=case.get("mesh"),
        )
        _set_air_box(
            rec,
            full_width_mm=full_box[0] if isinstance(full_box, list) and len(full_box) == 2 else None,
            full_height_mm=full_box[1] if isinstance(full_box, list) and len(full_box) == 2 else None,
            half_x_mm=geom.get("air_box_half_x_mm", settings.get("box_half_x_mm")),
            half_y_mm=geom.get("air_box_half_y_mm", settings.get("box_half_y_mm")),
        )
        rec["skin_depth_m"] = _num(case.get("skin_depth_m"))
        rec["penetration_ratio_delta"] = _num(case.get("penetration_ratio_delta"))
        rec["mesh_over_skin_depth"] = _num(case.get("mesh_over_skin_depth"))
        checks = case.get("checks")
        rec["r_dc_ohm"] = _num(case.get("r_dc_ohm"))
        rec["r_ac_ohm"] = _num(case.get("r_ac_ohm"))
        ratio = _num(case.get("r_ac_over_r_dc"))
        rec["r_ac_over_r_dc"] = ratio
        rec["f_r"] = ratio
        rec["f_r_source_field"] = f"cases[{i}].r_ac_over_r_dc"
        rec["x_ohm"] = _num(case.get("x_ohm"))
        rec["r_dc_basis"] = case.get("r_dc_basis")
        rec["r_ac_basis"] = "single_foil_re_z"
        rec["r_dc_source_field"] = f"cases[{i}].r_dc_ohm"
        rec["r_ac_source_field"] = f"cases[{i}].r_ac_ohm"
        losses = case.get("losses") if isinstance(case.get("losses"), dict) else {}
        rec["loss_w"] = _num(losses.get("resistive_loss_block_integral_w"))
        rec["loss_kind"] = "block_resistive_loss_w"
        rec["loss_source_field"] = f"cases[{i}].losses.resistive_loss_block_integral_w"
        rec["p_total_terminal_w"] = _num(
            losses.get("expected_power_from_circuit_w", _pick(checks, "expected_power_from_circuit_w"))
        )
        rec["p_total_terminal_source_field"] = f"cases[{i}].losses.expected_power_from_circuit_w"
        rec["power_identity_rel"] = _num(_pick(checks, "power_identity_rel"))
        rec["one_d_reference"] = case.get("one_d")
        _set_solved_checks(rec, case.get("solved"), checks)
        out.append(rec)
    return out


def _extract_foil_1mhz_mesh_v017(art: LoadedArtifact, generated_at: str) -> list[dict[str, Any]]:
    doc = art.doc
    model = _require_dict(_pick(doc, "metadata", "model"), f"{art.artifact_id}:metadata.model")
    settings = _require_dict(model.get("settings"), f"{art.artifact_id}:model.settings")
    geom = _require_dict(model.get("geometry_mm"), f"{art.artifact_id}:model.geometry_mm")
    mat = _require_dict(model.get("material"), f"{art.artifact_id}:model.material")
    exc = _require_dict(model.get("excitation"), f"{art.artifact_id}:model.excitation")
    cases = _require_nonempty_list(doc, "cases", art.artifact_id)
    full_box = settings.get("air_box_full_mm")
    out: list[dict[str, Any]] = []
    for i, case in enumerate(cases):
        case = _require_dict(case, f"{art.artifact_id}:cases[{i}]")
        series = case.get("series")
        if series == "copper":
            role, sensitivity = "copper_mesh_level", "copper_mesh"
        elif series == "air_sensitivity":
            role, sensitivity = "air_mesh_check", "air_mesh"
        else:
            role, sensitivity = str(series), "none"
        rec = _base_ac_record(
            art,
            generated_at=generated_at,
            family="single_foil",
            topology="single_foil_isolated",
            study_design="single_foil_1mhz_mesh_convergence",
            study_role=role,
            study_group=case.get("section_id"),
            mesh_variant_label=case.get("level_label")
            if isinstance(case.get("level_label"), str)
            else None,
            sensitivity_axis=sensitivity,
            source_locator=f"cases[{i}]",
            source_case_id=case.get("run_id"),
        )
        rec["artifact_required"] = case.get("required") if isinstance(case.get("required"), bool) else None
        rec["n_layers"] = 1
        rec["width_mm"] = _num(case.get("width_mm"))
        rec["width_m"] = _num(case.get("width_m"))
        rec["thickness_mm"] = _num(case.get("thickness_mm"))
        rec["thickness_m"] = _num(case.get("thickness_m"))
        rec["frequency_khz"] = _num(case.get("frequency_khz"))
        rec["frequency_hz"] = _num(case.get("frequency_hz"))
        rec["temperature_c"] = _num(mat.get("temperature_c"))
        rec["rho_ohm_m"] = _num(mat.get("rho_ohm_m"))
        rec["sigma_ms_per_m"] = _num(mat.get("sigma_ms_per_m"))
        rec["mu_r"] = _num(mat.get("mu_r"))
        rec["depth_m"] = _num(settings.get("depth_m"))
        rec["depth_mm"] = _num(settings.get("depth_mm"))
        rec["current_peak_a"] = _num(exc.get("current_peak_a"))
        if rec["current_peak_a"] is not None:
            rec["current_peak_pattern_a"] = [rec["current_peak_a"]]
        rec["current_convention"] = "peak"
        _set_mesh(
            rec,
            mesh_copper_mm=case.get("mesh_copper_mm"),
            mesh_air_mm=case.get("mesh_air_mm"),
            mesh=case.get("mesh"),
        )
        _set_air_box(
            rec,
            full_width_mm=full_box[0] if isinstance(full_box, list) and len(full_box) == 2 else None,
            full_height_mm=full_box[1] if isinstance(full_box, list) and len(full_box) == 2 else None,
            half_x_mm=geom.get("air_box_half_x_mm", settings.get("box_half_x_mm")),
            half_y_mm=geom.get("air_box_half_y_mm", settings.get("box_half_y_mm")),
        )
        rec["skin_depth_m"] = _num(case.get("skin_depth_m"))
        rec["penetration_ratio_delta"] = _num(case.get("penetration_ratio_delta"))
        rec["mesh_over_skin_depth"] = _num(case.get("mesh_over_skin_depth"))
        checks = case.get("checks")
        rec["r_dc_ohm"] = _num(case.get("r_dc_ohm"))
        rec["r_ac_ohm"] = _num(case.get("r_ac_ohm"))
        ratio = _num(case.get("r_ac_over_r_dc"))
        rec["r_ac_over_r_dc"] = ratio
        rec["f_r"] = ratio
        rec["f_r_source_field"] = f"cases[{i}].r_ac_over_r_dc"
        rec["x_ohm"] = _num(case.get("x_ohm"))
        rec["r_dc_basis"] = case.get("r_dc_basis")
        rec["r_ac_basis"] = "single_foil_re_z"
        rec["r_dc_source_field"] = f"cases[{i}].r_dc_ohm"
        rec["r_ac_source_field"] = f"cases[{i}].r_ac_ohm"
        losses = case.get("losses") if isinstance(case.get("losses"), dict) else {}
        rec["loss_w"] = _num(losses.get("resistive_loss_block_integral_w"))
        rec["loss_kind"] = "block_resistive_loss_w"
        rec["loss_source_field"] = f"cases[{i}].losses.resistive_loss_block_integral_w"
        rec["p_total_terminal_w"] = _num(
            losses.get("expected_power_from_circuit_w", _pick(checks, "expected_power_from_circuit_w"))
        )
        rec["p_total_terminal_source_field"] = f"cases[{i}].losses.expected_power_from_circuit_w"
        rec["power_identity_rel"] = _num(_pick(checks, "power_identity_rel"))
        rec["one_d_reference"] = case.get("one_d")
        _set_solved_checks(rec, case.get("solved"), checks)
        out.append(rec)
    return out


def _extract_single_foil_sweep(
    art: LoadedArtifact,
    generated_at: str,
    *,
    design: str,
    model_path: tuple[str, ...],
) -> list[dict[str, Any]]:
    """Extract temperature_sweep_v016 / freq_sweep_100c_v017 cases."""
    doc = art.doc
    model = _require_dict(_pick(doc, *model_path), f"{art.artifact_id}:model")
    settings = _require_dict(model.get("settings"), f"{art.artifact_id}:settings")
    mtm = _require_dict(
        model.get("material_temperature_model"), f"{art.artifact_id}:material_temperature_model"
    )
    exc = _require_dict(model.get("excitation"), f"{art.artifact_id}:excitation")
    cases = _require_nonempty_list(doc, "cases", art.artifact_id)
    out: list[dict[str, Any]] = []
    for i, case in enumerate(cases):
        case = _require_dict(case, f"{art.artifact_id}:cases[{i}]")
        primary = case.get("primary")
        is_primary = primary is True
        rec = _base_ac_record(
            art,
            generated_at=generated_at,
            family="single_foil",
            topology="single_foil_isolated",
            study_design=design,
            study_role="primary" if is_primary else "mesh_noise_check",
            study_group=case.get("group"),
            mesh_variant_label=case.get("group") if isinstance(case.get("group"), str) else None,
            sensitivity_axis="none" if is_primary else "copper_mesh",
            source_locator=f"cases[{i}]",
            source_case_id=case.get("case_id"),
        )
        rec["artifact_primary"] = primary if isinstance(primary, bool) else None
        rec["n_layers"] = 1
        rec["width_mm"] = _num(case.get("width_mm"))
        rec["width_m"] = _num(case.get("width_m"))
        rec["thickness_mm"] = _num(case.get("thickness_mm"))
        rec["thickness_m"] = _num(case.get("thickness_m"))
        rec["frequency_khz"] = _num(case.get("frequency_khz"))
        rec["frequency_hz"] = _num(case.get("frequency_hz"))
        rec["temperature_c"] = _num(case.get("temperature_c"))
        rec["rho_ohm_m"] = _num(case.get("rho_ohm_m"))
        rec["rho_factor_vs_20c"] = _num(case.get("rho_factor_vs_20c"))
        rec["sigma_ms_per_m"] = _num(case.get("sigma_ms_per_m"))
        rec["mu_r"] = _num(mtm.get("mu_r"))
        rec["depth_m"] = _num(settings.get("depth_m"))
        rec["depth_mm"] = _num(case.get("depth_mm", settings.get("depth_mm")))
        rec["current_peak_a"] = _num(exc.get("current_peak_a"))
        if rec["current_peak_a"] is not None:
            rec["current_peak_pattern_a"] = [rec["current_peak_a"]]
        rec["current_convention"] = "peak"
        _set_mesh(
            rec,
            mesh_copper_mm=case.get("mesh_copper_mm"),
            mesh_air_mm=case.get("mesh_air_mm"),
            mesh=case.get("mesh"),
        )
        _set_air_box(
            rec,
            full_width_mm=settings.get("box_width_mm"),
            full_height_mm=settings.get("box_height_mm"),
            half_x_mm=settings.get("box_half_x_mm"),
            half_y_mm=settings.get("box_half_y_mm"),
        )
        rec["skin_depth_m"] = _num(case.get("skin_depth_m"))
        rec["penetration_ratio_delta"] = _num(case.get("penetration_ratio_delta"))
        checks = case.get("checks")
        rec["r_dc_ohm"] = _num(case.get("r_dc_ohm"))
        rec["r_ac_ohm"] = _num(case.get("r_ac_ohm"))
        ratio = _num(case.get("r_ac_over_r_dc"))
        rec["r_ac_over_r_dc"] = ratio
        rec["f_r"] = ratio
        rec["f_r_source_field"] = f"cases[{i}].r_ac_over_r_dc"
        rec["x_ohm"] = _num(case.get("x_ohm"))
        rec["r_dc_basis"] = case.get("r_dc_basis")
        rec["r_ac_basis"] = "single_foil_re_z"
        rec["r_dc_source_field"] = f"cases[{i}].r_dc_ohm"
        rec["r_ac_source_field"] = f"cases[{i}].r_ac_ohm"
        rec["loss_w"] = _num(_pick(checks, "block_resistive_loss_w"))
        rec["loss_kind"] = "block_resistive_loss_w"
        rec["loss_source_field"] = f"cases[{i}].checks.block_resistive_loss_w"
        rec["p_total_terminal_w"] = _num(_pick(checks, "expected_power_from_circuit_w"))
        rec["p_total_terminal_source_field"] = f"cases[{i}].checks.expected_power_from_circuit_w"
        rec["power_identity_rel"] = _num(_pick(checks, "power_identity_rel"))
        rec["one_d_reference"] = case.get("one_d")
        _set_solved_checks(rec, case.get("solved"), checks)
        out.append(rec)
    return out


def _extract_multilayer_mesh(
    art: LoadedArtifact,
    generated_at: str,
    *,
    design: str,
) -> list[dict[str, Any]]:
    """Extract multilayer_mesh_v016 / multilayer_mesh_400k_v017 cases."""
    doc = art.doc
    model = _require_dict(_pick(doc, "metadata", "model"), f"{art.artifact_id}:metadata.model")
    settings = _require_dict(model.get("settings"), f"{art.artifact_id}:model.settings")
    base = _require_dict(settings.get("base_v015_settings"), f"{art.artifact_id}:base_v015_settings")
    geom = _require_dict(model.get("geometry"), f"{art.artifact_id}:model.geometry")
    mat = _require_dict(_pick(model, "material", "copper"), f"{art.artifact_id}:model.material.copper")
    cases = _require_nonempty_list(doc, "cases", art.artifact_id)
    out: list[dict[str, Any]] = []
    for i, case in enumerate(cases):
        case = _require_dict(case, f"{art.artifact_id}:cases[{i}]")
        role = str(case.get("role"))
        if role == "copper_mesh_level":
            sensitivity = "copper_mesh"
        elif role == "air_mesh_check":
            sensitivity = "air_mesh"
        else:
            sensitivity = "none"
        topology = str(case.get("topology"))
        if topology not in ("block", "interleaved"):
            raise DatasetBuildError(f"{art.artifact_id}:cases[{i}] has unexpected topology {topology!r}")
        variant_label = case.get("copper_level_label", case.get("mesh_tag"))
        rec = _base_ac_record(
            art,
            generated_at=generated_at,
            family="multilayer",
            topology=topology,
            study_design=design,
            study_role=role,
            study_group=topology,
            mesh_variant_label=variant_label if isinstance(variant_label, str) else None,
            sensitivity_axis=sensitivity,
            source_locator=f"cases[{i}]",
            source_case_id=case.get("case_id"),
        )
        rec["artifact_required"] = case.get("required") if isinstance(case.get("required"), bool) else None
        rec["n_layers"] = _num(geom.get("n_layers"))
        rec["width_mm"] = _num(geom.get("foil_width_x_mm", base.get("width_mm")))
        rec["thickness_mm"] = _num(case.get("thickness_mm"))
        rec["layer_gap_mm"] = _num(geom.get("layer_gap_y_mm", base.get("layer_gap_mm")))
        rec["stack_height_mm"] = _num(geom.get("stack_height_mm"))
        rec["layer_pitch_mm"] = _num(base.get("layer_pitch_mm"))
        rec["layer_centers_mm"] = case.get("layer_centers_mm")
        rec["frequency_khz"] = _num(case.get("frequency_khz"))
        rec["frequency_hz"] = _num(case.get("frequency_hz"))
        rec["temperature_c"] = _num(mat.get("temperature_c"))
        rec["rho_ohm_m"] = _num(mat.get("rho_ohm_m"))
        rec["sigma_ms_per_m"] = _num(mat.get("sigma_ms_per_m"))
        rec["mu_r"] = _num(mat.get("mu_r"))
        rec["depth_m"] = _num(case.get("depth_m", base.get("depth_m")))
        rec["depth_mm"] = _num(base.get("depth_mm"))
        rec["current_peak_a"] = _num(base.get("current_per_layer_peak_a"))
        rec["current_peak_pattern_a"] = case.get("current_distribution_set_peak_a")
        rec["current_convention"] = "peak_per_layer"
        _set_mesh(
            rec,
            mesh_copper_mm=case.get("mesh_copper_mm"),
            mesh_air_mm=case.get("mesh_air_mm"),
            mesh=case.get("mesh"),
            mesh_tag=case.get("mesh_tag"),
        )
        size = geom.get("air_box_size_mm")
        _set_air_box(
            rec,
            full_width_mm=size[0] if isinstance(size, list) and len(size) == 2 else None,
            full_height_mm=size[1] if isinstance(size, list) and len(size) == 2 else None,
            half_x_mm=geom.get("air_box_half_x_mm"),
            half_y_mm=geom.get("air_box_half_y_mm"),
        )
        rec["skin_depth_m"] = _num(case.get("skin_depth_m"))
        rec["penetration_ratio_delta"] = _num(case.get("penetration_ratio_delta"))
        _multilayer_result_fields(rec, case, f"cases[{i}]")
        out.append(rec)
    return out


def _extract_multilayer_gap_sweep_v017(
    art: LoadedArtifact, generated_at: str
) -> list[dict[str, Any]]:
    doc = art.doc
    model = _require_dict(_pick(doc, "metadata", "model"), f"{art.artifact_id}:metadata.model")
    settings = _require_dict(model.get("settings"), f"{art.artifact_id}:model.settings")
    base = _require_dict(settings.get("base_v015_settings"), f"{art.artifact_id}:base_v015_settings")
    geom = _require_dict(model.get("geometry"), f"{art.artifact_id}:model.geometry")
    mat = _require_dict(_pick(model, "material", "copper"), f"{art.artifact_id}:model.material.copper")
    cases = _require_nonempty_list(doc, "cases", art.artifact_id)
    out: list[dict[str, Any]] = []
    for i, case in enumerate(cases):
        case = _require_dict(case, f"{art.artifact_id}:cases[{i}]")
        topology = str(case.get("topology"))
        if topology not in ("block", "interleaved"):
            raise DatasetBuildError(f"{art.artifact_id}:cases[{i}] has unexpected topology {topology!r}")
        rec = _base_ac_record(
            art,
            generated_at=generated_at,
            family="multilayer",
            topology=topology,
            study_design="interlayer_gap_sweep",
            study_role=str(case.get("role")),
            study_group=topology,
            mesh_variant_label=case.get("mesh_tag") if isinstance(case.get("mesh_tag"), str) else None,
            sensitivity_axis="none",
            source_locator=f"cases[{i}]",
            source_case_id=case.get("case_id"),
        )
        rec["artifact_required"] = case.get("required") if isinstance(case.get("required"), bool) else None
        rec["is_overlap_anchor"] = (
            case.get("is_overlap_anchor") if isinstance(case.get("is_overlap_anchor"), bool) else None
        )
        rec["n_layers"] = _num(geom.get("n_layers"))
        rec["width_mm"] = _num(geom.get("foil_width_x_mm", base.get("width_mm")))
        rec["thickness_mm"] = _num(case.get("thickness_mm"))
        rec["layer_gap_mm"] = _num(case.get("layer_gap_mm", geom.get("layer_gap_y_mm")))
        rec["stack_height_mm"] = _num(case.get("stack_height_mm", geom.get("stack_height_mm")))
        rec["layer_pitch_mm"] = _num(case.get("layer_pitch_mm"))
        rec["layer_centers_mm"] = case.get("layer_centers_mm")
        rec["frequency_khz"] = _num(case.get("frequency_khz"))
        rec["frequency_hz"] = _num(case.get("frequency_hz"))
        rec["temperature_c"] = _num(mat.get("temperature_c"))
        rec["rho_ohm_m"] = _num(mat.get("rho_ohm_m"))
        rec["sigma_ms_per_m"] = _num(mat.get("sigma_ms_per_m"))
        rec["mu_r"] = _num(mat.get("mu_r"))
        rec["depth_m"] = _num(case.get("depth_m", base.get("depth_m")))
        rec["depth_mm"] = _num(base.get("depth_mm"))
        rec["current_peak_a"] = _num(base.get("current_per_layer_peak_a"))
        rec["current_peak_pattern_a"] = case.get("current_distribution_set_peak_a")
        rec["current_convention"] = "peak_per_layer"
        _set_mesh(
            rec,
            mesh_copper_mm=case.get("mesh_copper_mm"),
            mesh_air_mm=case.get("mesh_air_mm"),
            mesh=case.get("mesh"),
            mesh_tag=case.get("mesh_tag"),
        )
        size = geom.get("air_box_size_mm")
        _set_air_box(
            rec,
            full_width_mm=size[0] if isinstance(size, list) and len(size) == 2 else None,
            full_height_mm=size[1] if isinstance(size, list) and len(size) == 2 else None,
            half_x_mm=geom.get("air_box_half_x_mm"),
            half_y_mm=geom.get("air_box_half_y_mm"),
        )
        rec["skin_depth_m"] = _num(case.get("skin_depth_m"))
        rec["penetration_ratio_delta"] = _num(case.get("penetration_ratio_delta"))
        _multilayer_result_fields(rec, case, f"cases[{i}]")
        out.append(rec)
    return out


_AC_EXTRACTORS = {
    "foil_scan_v014": _extract_foil_scan_v014,
    "multilayer_scan_v015": _extract_multilayer_scan_v015,
    "two_foil_proximity_v015": _extract_two_foil_proximity_v015,
    "mesh_convergence_v015": _extract_mesh_convergence_v015,
    "airbox_sensitivity_v015": _extract_airbox_sensitivity_v015,
    "multilayer_mesh_v016": lambda art, ts: _extract_multilayer_mesh(
        art, ts, design="copper_and_air_mesh_sensitivity_100khz"
    ),
    "two_foil_convergence_v016": _extract_two_foil_convergence_v016,
    "foil_1mhz_v016": _extract_foil_1mhz_v016,
    "temperature_sweep_v016": lambda art, ts: _extract_single_foil_sweep(
        art, ts, design="temperature_frequency_sweep", model_path=("metadata", "model")
    ),
    "multilayer_mesh_400k_v017": lambda art, ts: _extract_multilayer_mesh(
        art, ts, design="copper_and_air_mesh_sensitivity_400khz"
    ),
    "multilayer_gap_sweep_v017": _extract_multilayer_gap_sweep_v017,
    "foil_1mhz_mesh_v017": _extract_foil_1mhz_mesh_v017,
    "freq_sweep_100c_v017": lambda art, ts: _extract_single_foil_sweep(
        art, ts, design="frequency_sweep_100c", model_path=("metadata", "model")
    ),
}


# ---------------------------------------------------------------------------
# Physics grouping / overlap metadata
# ---------------------------------------------------------------------------
def _physics_signature(rec: dict[str, Any]) -> dict[str, Any]:
    return {
        "family": rec.get("family"),
        "topology": rec.get("topology"),
        "n_layers": _clean_number(rec.get("n_layers")),
        "width_mm": _clean_number(rec.get("width_mm")),
        "thickness_mm": _clean_number(rec.get("thickness_mm")),
        "layer_gap_mm": _clean_number(rec.get("layer_gap_mm")),
        "frequency_hz": _clean_number(rec.get("frequency_hz")),
        "temperature_c": _clean_number(rec.get("temperature_c")),
        "rho_ohm_m": _clean_number(rec.get("rho_ohm_m")),
        "current_peak_pattern_a": (
            [_clean_number(v) for v in rec["current_peak_pattern_a"]]
            if isinstance(rec.get("current_peak_pattern_a"), list)
            else rec.get("current_peak_pattern_a")
        ),
    }


def _setup_signature(rec: dict[str, Any], physics: dict[str, Any]) -> dict[str, Any]:
    # Prefer recorded full air-box dimensions; otherwise derive full dimensions
    # locally from recorded half dimensions for grouping only (not written back
    # to the record).
    box_w = rec.get("air_box_width_mm")
    box_h = rec.get("air_box_height_mm")
    if box_w is None and rec.get("air_box_half_x_mm") is not None:
        box_w = 2.0 * float(rec["air_box_half_x_mm"])
    if box_h is None and rec.get("air_box_half_y_mm") is not None:
        box_h = 2.0 * float(rec["air_box_half_y_mm"])
    return {
        "physics": physics,
        "mesh_copper_mm": _clean_number(rec.get("mesh_copper_mm")),
        "mesh_air_mm": _clean_number(rec.get("mesh_air_mm")),
        "air_box_width_mm": _clean_number(box_w),
        "air_box_height_mm": _clean_number(box_h),
        "depth_m": _clean_number(rec.get("depth_m")),
    }


def attach_overlap_metadata(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Populate physics/setup keys, overlap groups and canonical flags in place.

    Returns a list of overlap groups (only physical cases with >1 record),
    sorted by descending record count and then physical_case_key.
    """
    for rec in records:
        physics = _physics_signature(rec)
        setup = _setup_signature(rec, physics)
        rec["physics_signature"] = physics
        rec["physical_case_key"] = "acphys_" + _sha256_text(_canonical_json(physics))[:16]
        rec["solve_setup_key"] = "acsetup_" + _sha256_text(_canonical_json(setup))[:16]

    by_physics: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_setup: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        by_physics[str(rec["physical_case_key"])].append(rec)
        by_setup[str(rec["solve_setup_key"])].append(rec)

    index_by_id = {str(rec["record_id"]): i for i, rec in enumerate(records)}
    if len(index_by_id) != len(records):
        raise DatasetBuildError("duplicate record_id generated for AC dataset")

    canonical_by_physics: dict[str, str] = {}
    for key, group in by_physics.items():
        # Canonical representative: prefer a nominal (non-sensitivity) row,
        # then the artifact order fixed above, then source order.
        best = min(
            group,
            key=lambda r: (
                0 if r.get("sensitivity_axis") == "none" else 1,
                AC_ARTIFACT_ORDER.get(str(r.get("source_study_family")), 999),
                index_by_id[str(r["record_id"])],
            ),
        )
        canonical_by_physics[key] = str(best["record_id"])

    for rec in records:
        pkey = str(rec["physical_case_key"])
        skey = str(rec["solve_setup_key"])
        pgroup = by_physics[pkey]
        sgroup = by_setup[skey]
        rec["overlap_group_size"] = len(pgroup)
        rec["overlap_record_ids"] = [str(r["record_id"]) for r in pgroup]
        seen_artifacts: list[str] = []
        for member in pgroup:
            source = str(member.get("source_artifact"))
            if source not in seen_artifacts:
                seen_artifacts.append(source)
        rec["overlap_source_artifacts"] = seen_artifacts
        rec["exact_setup_repeat_count"] = len(sgroup)
        rec["exact_setup_repeat_record_ids"] = [str(r["record_id"]) for r in sgroup]
        rec["is_exact_setup_repeat"] = len(sgroup) > 1
        rec["canonical_record_id"] = canonical_by_physics[pkey]
        rec["is_canonical_representative"] = rec["record_id"] == canonical_by_physics[pkey]
        if len(sgroup) > 1:
            rec["overlap_kind"] = "exact_setup_repeat"
        elif len(pgroup) > 1:
            rec["overlap_kind"] = "same_physics_numerical_variant"
        else:
            rec["overlap_kind"] = "unique_physics_case"

    groups: list[dict[str, Any]] = []
    for pkey, pgroup in by_physics.items():
        if len(pgroup) <= 1:
            continue
        setup_keys = sorted({str(r["solve_setup_key"]) for r in pgroup})
        groups.append(
            {
                "physical_case_key": pkey,
                "physics_signature": pgroup[0]["physics_signature"],
                "record_count": len(pgroup),
                "canonical_record_id": canonical_by_physics[pkey],
                "unique_solve_setup_count": len(setup_keys),
                "exact_setup_repeat_record_ids": [
                    str(r["record_id"])
                    for r in pgroup
                    if len(by_setup[str(r["solve_setup_key"])]) > 1
                ],
                "sensitivity_axes": sorted({str(r["sensitivity_axis"]) for r in pgroup}),
                "source_artifacts": list(pgroup[0]["overlap_source_artifacts"]),
                "records": [
                    {
                        "record_id": r["record_id"],
                        "source_artifact": r["source_artifact"],
                        "source_case_id": r["source_case_id"],
                        "source_run_id": r["source_run_id"],
                        "study_role": r["study_role"],
                        "sensitivity_axis": r["sensitivity_axis"],
                        "is_nominal_case": r["is_nominal_case"],
                        "mesh_copper_mm": r["mesh_copper_mm"],
                        "mesh_air_mm": r["mesh_air_mm"],
                        "air_box_width_mm": r["air_box_width_mm"],
                        "air_box_height_mm": r["air_box_height_mm"],
                        "depth_m": r["depth_m"],
                        "solve_setup_key": r["solve_setup_key"],
                        "is_exact_setup_repeat": r["is_exact_setup_repeat"],
                    }
                    for r in pgroup
                ],
            }
        )
    groups.sort(key=lambda g: (-int(g["record_count"]), str(g["physical_case_key"])))
    return groups


# ---------------------------------------------------------------------------
# Coupled N=20 extraction + crosscheck against benchmark-001 summary
# ---------------------------------------------------------------------------
def _rel_diff(a: Any, b: Any) -> float:
    if isinstance(a, bool) or isinstance(b, bool) or not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        raise DatasetBuildError("non-numeric value in coupled crosscheck")
    fa, fb = float(a), float(b)
    if not (math.isfinite(fa) and math.isfinite(fb)):
        raise DatasetBuildError("non-finite value in coupled crosscheck")
    if fa == fb:
        return 0.0
    denom = max(abs(fa), abs(fb))
    return abs(fa - fb) / denom if denom else 0.0


def _coupled_source_entry(art: LoadedArtifact, role: str, records: int) -> dict[str, Any]:
    return {
        "artifact_id": art.artifact_id,
        "path": art.rel_path,
        "sha256": art.sha256,
        "bytes": art.bytes,
        "status": art.doc.get("status"),
        "schema": _source_schema(art.doc),
        "timestamp_utc": _source_artifact_timestamp(art.doc),
        "role": role,
        "records_contributed": records,
        "limitations_count": len(_limitations(art.doc)),
    }


def extract_coupled_records(
    source_root: Path | str, generated_at: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    primary = load_artifact(source_root, COUPLED_PRIMARY_ID, COUPLED_PRIMARY_REL)
    bench = load_artifact(source_root, COUPLED_BENCHMARK_ID, COUPLED_BENCHMARK_REL)
    pdoc = primary.doc
    bdoc = bench.doc
    layouts = _require_nonempty_list(pdoc, "layouts", COUPLED_PRIMARY_ID)
    bench_layouts = _require_nonempty_list(bdoc, "layouts", COUPLED_BENCHMARK_ID)
    if len(layouts) != 12:
        raise DatasetBuildError(
            f"coupled primary summary must contain 12 layouts, found {len(layouts)}"
        )
    if len(bench_layouts) != 12:
        raise DatasetBuildError(
            f"coupled benchmark summary must contain 12 layouts, found {len(bench_layouts)}"
        )
    bench_by_id: dict[str, dict[str, Any]] = {}
    for i, item in enumerate(bench_layouts):
        item = _require_dict(item, f"{COUPLED_BENCHMARK_ID}:layouts[{i}]")
        coupon_id = item.get("coupon_id")
        if not isinstance(coupon_id, str) or not coupon_id:
            raise DatasetBuildError(f"{COUPLED_BENCHMARK_ID}:layouts[{i}] lacks coupon_id")
        if coupon_id in bench_by_id:
            raise DatasetBuildError(f"{COUPLED_BENCHMARK_ID} has duplicate coupon_id {coupon_id!r}")
        bench_by_id[coupon_id] = item

    primary_limitations = _limitations(pdoc)
    benchmark_caveats = [c for c in bdoc.get("caveats", []) if isinstance(c, str)] if isinstance(bdoc.get("caveats"), list) else []
    if not primary_limitations:
        raise DatasetBuildError("coupled primary summary has no limitations list")
    if not benchmark_caveats:
        raise DatasetBuildError("coupled benchmark summary has no caveats list")

    rho_ratio_60_20 = _num(bdoc.get("rho_ratio_60c_over_20c"))
    current_rms = _num(bdoc.get("current_rms_a"))
    budget_w = _num(bdoc.get("barrel_loss_budget_w"))
    max_rel_diff = 0.0
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    src_entries = [
        _coupled_source_entry(primary, "coupled_primary_source", 12),
        _coupled_source_entry(bench, "coupled_crosscheck_source", 0),
    ]

    for i, layout in enumerate(layouts):
        where = f"layouts[{i}]"
        layout = _require_dict(layout, f"{COUPLED_PRIMARY_ID}:{where}")
        coupon_id = layout.get("coupon_id")
        if not isinstance(coupon_id, str) or not coupon_id:
            raise DatasetBuildError(f"{COUPLED_PRIMARY_ID}:{where} lacks coupon_id")
        if coupon_id in seen:
            raise DatasetBuildError(f"{COUPLED_PRIMARY_ID} has duplicate coupon_id {coupon_id!r}")
        seen.add(coupon_id)
        bench_layout = bench_by_id.get(coupon_id)
        if bench_layout is None:
            raise DatasetBuildError(
                f"benchmark crosscheck is missing layout {coupon_id!r} from primary summary"
            )
        design = _require_dict(layout.get("design"), f"{COUPLED_PRIMARY_ID}:{where}.design")
        coupled = _require_dict(layout.get("coupled"), f"{COUPLED_PRIMARY_ID}:{where}.coupled")
        fixed = _require_dict(
            layout.get("fixed_zero_volt_reference"),
            f"{COUPLED_PRIMARY_ID}:{where}.fixed_zero_volt_reference",
        )
        fixed_metrics = _require_dict(
            fixed.get("metrics"), f"{COUPLED_PRIMARY_ID}:{where}.fixed_zero_volt_reference.metrics"
        )
        barrel = _require_dict(layout.get("barrel_resistance"), f"{COUPLED_PRIMARY_ID}:{where}.barrel_resistance")
        comparison = _require_dict(layout.get("comparison"), f"{COUPLED_PRIMARY_ID}:{where}.comparison")
        budget = _require_dict(
            layout.get("loss_budget_66p64a_20c"), f"{COUPLED_PRIMARY_ID}:{where}.loss_budget_66p64a_20c"
        )
        checks = _require_dict(layout.get("checks"), f"{COUPLED_PRIMARY_ID}:{where}.checks")
        mesh = _require_dict(layout.get("mesh"), f"{COUPLED_PRIMARY_ID}:{where}.mesh")
        if design.get("n_vias") != 20:
            raise DatasetBuildError(
                f"{COUPLED_PRIMARY_ID}:{where} is not an N=20 layout (n_vias={design.get('n_vias')!r})"
            )
        if design.get("coupon_id") != coupon_id:
            raise DatasetBuildError(
                f"{COUPLED_PRIMARY_ID}:{where} coupon_id mismatch between layout and design"
            )
        # --- strict crosscheck against benchmark-001 summary ---
        # Only fields present in BOTH summaries are cross-checked here.  The
        # 60 degC benchmark fields are present only in benchmark-001 and are
        # copied from that file explicitly into separate output fields.
        # benchmark-001 fields carry "at_20c" losses scaled to the 66.64 A RMS
        # teaching assumption, while primary coupled/fixed metrics are at 1 A.
        # Compare like with like: primary loss_budget at 66.64 A vs benchmark
        # scaled losses, and scaled primary fixed-0 V 1 A metrics vs benchmark
        # old_fixed0v_reference (using the benchmark's explicit current_rms_a).
        current_scale = (
            float(current_rms) ** 2
            if isinstance(current_rms, (int, float)) and not isinstance(current_rms, bool)
            else None
        )
        pairs: list[tuple[str, Any, Any]] = [
            ("coupled.sharing_factor", coupled.get("sharing_factor"), bench_layout.get("sharing_factor_S")),
            (
                "coupled.geometry_factor_total",
                coupled.get("geometry_factor_total"),
                bench_layout.get("geometry_factor_total"),
            ),
            (
                "coupled.p_sheet_w_1a_times_i2",
                coupled.get("p_sheet_w") * current_scale if current_scale is not None else None,
                bench_layout.get("p_sheet_w_at_20c"),
            ),
            (
                "coupled.p_barrel_w_1a_times_i2",
                coupled.get("p_barrel_w") * current_scale if current_scale is not None else None,
                bench_layout.get("p_barrel_w_at_20c"),
            ),
            (
                "coupled.p_total_w_1a_times_i2",
                coupled.get("p_total_w") * current_scale if current_scale is not None else None,
                bench_layout.get("p_total_w_at_20c"),
            ),
            (
                "fixed0v.sharing_factor",
                fixed_metrics.get("sharing_factor"),
                _pick(bench_layout, "old_fixed0v_reference", "sharing_factor_S"),
            ),
            (
                "fixed0v.geometry_factor_total",
                fixed_metrics.get("geometry_factor_total"),
                _pick(bench_layout, "old_fixed0v_reference", "geometry_factor_total"),
            ),
            (
                "fixed0v.p_barrel_w_1a_times_i2",
                fixed_metrics.get("p_barrel_w") * current_scale
                if current_scale is not None and isinstance(fixed_metrics.get("p_barrel_w"), (int, float))
                else None,
                _pick(bench_layout, "old_fixed0v_reference", "p_barrel_w_at_20c"),
            ),
            (
                "fixed0v.p_total_w_1a_times_i2",
                fixed_metrics.get("p_total_w") * current_scale
                if current_scale is not None and isinstance(fixed_metrics.get("p_total_w"), (int, float))
                else None,
                _pick(bench_layout, "old_fixed0v_reference", "p_total_w_at_20c"),
            ),
            (
                "loss_budget.p_sheet_w_at_20c",
                budget.get("p_sheet_w_at_20c"),
                bench_layout.get("p_sheet_w_at_20c"),
            ),
            (
                "loss_budget.p_barrel_w_at_20c",
                budget.get("p_barrel_w_at_20c"),
                bench_layout.get("p_barrel_w_at_20c"),
            ),
            (
                "loss_budget.p_total_w_at_20c",
                budget.get("p_total_w_at_20c"),
                bench_layout.get("p_total_w_at_20c"),
            ),
            (
                "loss_budget.barrel_budget_0p25w_pass",
                budget.get("barrel_budget_0p25w_pass"),
                bench_layout.get("barrel_budget_0p25w_pass_at_20c"),
            ),
            (
                "loss_budget.n_min_fixed_S_assumption_at_20c",
                budget.get("n_min_fixed_S_assumption"),
                bench_layout.get("n_min_fixed_S_assumption_at_20c"),
            ),
        ]
        bench_design = bench_layout.get("design") if isinstance(bench_layout.get("design"), dict) else {}
        for key in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm", "pad_width_mm", "n_vias"):
            if key in ("pattern",):
                if design.get(key) != bench_design.get(key):
                    raise DatasetBuildError(
                        f"benchmark crosscheck mismatch for {coupon_id}: design.{key} "
                        f"{design.get(key)!r} != {bench_design.get(key)!r}"
                    )
                continue
            pairs.append((f"design.{key}", design.get(key), bench_design.get(key)))
        for field, a, b in pairs:
            if isinstance(a, bool) or isinstance(b, bool):
                if a is None or b is None or bool(a) != bool(b):
                    raise DatasetBuildError(
                        f"benchmark crosscheck mismatch for {coupon_id}: {field} ({a!r} vs {b!r})"
                    )
                continue
            if a is None or b is None:
                raise DatasetBuildError(
                    f"benchmark crosscheck missing value for {coupon_id}: {field} ({a!r} vs {b!r})"
                )
            diff = _rel_diff(a, b)
            max_rel_diff = max(max_rel_diff, diff)
            if diff > COUPLED_CROSSCHECK_TOL_REL:
                raise DatasetBuildError(
                    f"benchmark crosscheck mismatch for {coupon_id}: {field} "
                    f"relative difference {diff:.3e} exceeds {COUPLED_CROSSCHECK_TOL_REL:.1e}"
                )

        # --- normalized row ---
        rec: dict[str, Any] = {field: None for field in COUPLED_FIELDS}
        layout_checks = checks.get("layout_checks") if isinstance(checks.get("layout_checks"), dict) else {}
        extra_checks = checks.get("extra_summary_checks") if isinstance(checks.get("extra_summary_checks"), dict) else {}
        failed_checks = checks.get("failed_checks")
        layout_checks_passed = (
            checks.get("all_layout_checks_ok") is True
            and isinstance(failed_checks, list)
            and len(failed_checks) == 0
            and bool(layout_checks)
            and all(v is True for v in layout_checks.values())
            and bool(extra_checks)
            and all(v is True for v in extra_checks.values())
        )
        layout_status = layout.get("status")
        layout_verified = layout.get("verified") if isinstance(layout.get("verified"), bool) else None
        if layout_status == "VERIFIED" and layout_verified is True and layout_checks_passed:
            status = "VERIFIED_LIVE_DC_COUPLED_LAYOUT"
        elif layout_status == "FAILED" or layout_verified is False or not layout_checks_passed:
            status = "FAILED_DC_COUPLED_LAYOUT"
        else:
            status = "UNVERIFIED_DC_COUPLED_LAYOUT"

        upper_bound_checks = {
            "physics_total_resistance_bound_ok": layout_checks.get("physics_total_resistance_bound_ok"),
            "physics_coupling_reduces_sharing_ok": layout_checks.get("physics_coupling_reduces_sharing_ok"),
            "physics_sheet_loss_increases_ok": layout_checks.get("physics_sheet_loss_increases_ok"),
            "fixed_from_G_matches_reference_ok": layout_checks.get("fixed_from_G_matches_reference_ok"),
            "reference_metric_wrapper_matches_ok": layout_checks.get("reference_metric_wrapper_matches_ok"),
        }
        upper_bound_passed = all(v is True for v in upper_bound_checks.values())
        ref_path = fixed.get("reference_json_path")
        fixed0v_reference = {
            "reference_json_path": ref_path if isinstance(ref_path, str) else None,
            "reference_json_sha256_current": fixed.get("reference_json_sha256_current"),
            "reference_femm_input_sha256": fixed.get("reference_femm_input_sha256"),
            "reference_femm_solution_sha256": fixed.get("reference_femm_solution_sha256"),
            "femm_file_hashes_ok": fixed.get("femm_file_hashes_ok"),
            "metrics_consistent_with_reference_json": fixed.get("metrics_consistent_with_reference_json"),
            "metrics_max_rel_diff_vs_reference_json": _num(fixed.get("metrics_max_rel_diff_vs_reference_json")),
            "mesh": fixed.get("mesh") if isinstance(fixed.get("mesh"), dict) else None,
            "status": "CONSERVATIVE_UPPER_BOUND_REFERENCE" if upper_bound_passed else "REFERENCE_CHECKS_INCOMPLETE",
        }
        comp = lambda metric, key: _pick(comparison, metric, key)
        rec.update(
            {
                "schema_version": SCHEMA_VERSION,
                "builder_version": BUILDER_VERSION,
                "record_id": f"coupled_v018::{coupon_id}",
                "dataset_branch": COUPLED_DATASET_BRANCH,
                "evidence_tier": COUPLED_EVIDENCE_TIER,
                "usage": COUPLED_USAGE,
                "license": LICENSE_NOTE,
                "internal": True,
                "is_training_sample": False,
                "mixing_prohibited": True,
                "layout_scan_only": True,
                "contains_ac_results": False,
                "hardware_release_status": HARDWARE_RELEASE_STATUS,
                "status": status,
                "artifact_status": pdoc.get("status"),
                "layout_status": layout_status if isinstance(layout_status, str) else None,
                "layout_verified": layout_verified,
                "checks_passed": layout_checks_passed,
                "frequency_hz": 0.0,
                "is_dc_0hz": True,
                "benchmark": layout.get("benchmark", pdoc.get("benchmark")),
                "source_artifact": primary.rel_path,
                "source_artifact_sha256": primary.sha256,
                "source_artifact_bytes": primary.bytes,
                "source_artifact_schema": _source_schema(pdoc),
                "source_artifact_timestamp_utc": _source_artifact_timestamp(pdoc),
                "crosscheck_artifact": bench.rel_path,
                "crosscheck_artifact_sha256": bench.sha256,
                "crosscheck_artifact_bytes": bench.bytes,
                "crosscheck_artifact_status": bdoc.get("status"),
                "source_locator": f"layouts[{i}]",
                "benchmark_crosscheck_passed": True,
                "benchmark_crosscheck_max_rel_diff": 0.0,  # filled after loop with global max
                "source_artifacts": src_entries,
                "generated_at": generated_at,
                "coupon_id": coupon_id,
                "label": layout.get("label"),
                "fixed0v_rank": _num(layout.get("fixed0v_rank")),
                "fixed0v_role": layout.get("fixed0v_role"),
                "n_rows": _num(design.get("n_rows")),
                "n_cols": _num(design.get("n_cols")),
                "n_vias": _num(design.get("n_vias")),
                "pattern": design.get("pattern"),
                "n_rows_convention": design.get("n_rows_convention"),
                "pitch_x_mm": _num(design.get("pitch_x_mm")),
                "pitch_y_mm": _num(design.get("pitch_y_mm")),
                "pad_width_mm": _num(design.get("pad_width_mm")),
                "finished_diameter_mm": _num(design.get("finished_diameter_mm")),
                "plating_um": _num(design.get("plating_um")),
                "barrel_length_mm": _num(design.get("barrel_length_mm")),
                "inlet_length_mm": _num(design.get("inlet_length_mm")),
                "edge_margin_mm": _num(design.get("edge_margin_mm")),
                "copper_thickness_um": _num(design.get("copper_thickness_um")),
                "temp_c": _num(design.get("temp_c")),
                "mesh_size_mm": _num(design.get("mesh_size_mm")),
                "arc_max_deg": _num(design.get("arc_max_deg")),
                "precision": _num(design.get("precision")),
                "min_angle_deg": _num(design.get("min_angle_deg")),
                "total_current_a": _num(design.get("total_current_a")),
                "rho_effective_ohm_m": _num(barrel.get("rho_effective_ohm_m")),
                "single_via_r_dc_ohm": _num(barrel.get("single_via_r_dc_ohm")),
                "via_barrel_area_m2": _num(barrel.get("via_barrel_area_m2")),
                "barrel_formula": barrel.get("formula"),
                "barrel_resistance": barrel,
                "sharing_factor_s_coupled": _num(coupled.get("sharing_factor")),
                "k_geom_sheet_coupled": _num(coupled.get("geometry_factor_sheet")),
                "k_geom_total_coupled": _num(coupled.get("geometry_factor_total")),
                "r_sheet_eff_ohm_coupled": _num(coupled.get("r_sheet_eff_ohm")),
                "r_barrel_eff_ohm_coupled": _num(coupled.get("r_barrel_eff_ohm")),
                "r_total_eff_ohm_coupled": _num(coupled.get("r_total_eff_ohm")),
                "p_sheet_w_coupled_1a": _num(coupled.get("p_sheet_w")),
                "p_barrel_w_coupled_1a": _num(coupled.get("p_barrel_w")),
                "p_total_w_coupled_1a": _num(coupled.get("p_total_w")),
                "via_current_max_over_mean_coupled": _num(coupled.get("via_current_max_over_mean")),
                "via_current_min_over_mean_coupled": _num(coupled.get("via_current_min_over_mean")),
                "coupled_metrics": coupled,
                "sharing_factor_s_fixed0v_upper_bound": _num(fixed_metrics.get("sharing_factor")),
                "k_geom_sheet_fixed0v": _num(fixed_metrics.get("geometry_factor_sheet")),
                "k_geom_total_fixed0v": _num(fixed_metrics.get("geometry_factor_total")),
                "r_sheet_eff_ohm_fixed0v": _num(fixed_metrics.get("r_sheet_eff_ohm")),
                "r_barrel_eff_ohm_fixed0v": _num(fixed_metrics.get("r_barrel_eff_ohm")),
                "r_total_eff_ohm_fixed0v": _num(fixed_metrics.get("r_total_eff_ohm")),
                "p_sheet_w_fixed0v_1a": _num(fixed_metrics.get("p_sheet_w")),
                "p_barrel_w_fixed0v_1a": _num(fixed_metrics.get("p_barrel_w")),
                "p_total_w_fixed0v_1a": _num(fixed_metrics.get("p_total_w")),
                "via_current_max_over_mean_fixed0v": _num(fixed_metrics.get("via_current_max_over_mean")),
                "via_current_min_over_mean_fixed0v": _num(fixed_metrics.get("via_current_min_over_mean")),
                "fixed0v_metrics": fixed_metrics,
                "fixed0v_reference": fixed0v_reference,
                "fixed0v_upper_bound_checks": upper_bound_checks,
                "fixed0v_upper_bound_checks_passed": upper_bound_passed,
                "comparison_vs_fixed0v": comparison,
                "rel_change_s_coupled_vs_fixed0v": _num(comp("sharing_factor", "rel_change")),
                "rel_change_k_geom_total_coupled_vs_fixed0v": _num(
                    comp("geometry_factor_total", "rel_change")
                ),
                "rel_change_p_total_1a_coupled_vs_fixed0v": _num(comp("p_total_w", "rel_change")),
                "rel_change_p_barrel_1a_coupled_vs_fixed0v": _num(comp("p_barrel_w", "rel_change")),
                "i_rms_teaching_assumption_a": current_rms,
                "barrel_loss_budget_w": budget_w,
                "rho_ratio_60c_over_20c": rho_ratio_60_20,
                "p_sheet_w_at_66p64a_20c": _num(budget.get("p_sheet_w_at_20c")),
                "p_barrel_w_at_66p64a_20c": _num(budget.get("p_barrel_w_at_20c")),
                "p_total_w_at_66p64a_20c": _num(budget.get("p_total_w_at_20c")),
                "barrel_budget_0p25w_pass_at_20c": budget.get("barrel_budget_0p25w_pass")
                if isinstance(budget.get("barrel_budget_0p25w_pass"), bool)
                else None,
                "n_min_fixed_s_assumption_at_20c": _num(budget.get("n_min_fixed_S_assumption")),
                "p_barrel_w_at_66p64a_60c_resistivity_scaled": _num(
                    bench_layout.get("p_barrel_w_at_60c_resistivity_scaled")
                ),
                "barrel_budget_0p25w_pass_at_60c": bench_layout.get("barrel_budget_0p25w_pass_at_60c")
                if isinstance(bench_layout.get("barrel_budget_0p25w_pass_at_60c"), bool)
                else None,
                "n_min_fixed_s_assumption_at_60c": _num(
                    bench_layout.get("n_min_fixed_S_assumption_at_60c")
                ),
                "loss_budget_66p64a_20c": budget,
                "mesh_nodes": _num(mesh.get("nodes")),
                "mesh_elements": _num(mesh.get("elements")),
                "mesh": mesh,
                "checks": checks,
                "physical_case_key": f"coupled_dc0hz_{coupon_id}",
                "overlap_group_size": 1,
                "is_canonical_representative": True,
                "limitations": list(primary_limitations),
                "benchmark_caveats": list(benchmark_caveats),
                "extraction_notes": [],
            }
        )
        out.append(rec)

    missing_from_benchmark = set(bench_by_id) - seen
    if missing_from_benchmark:
        raise DatasetBuildError(
            "benchmark summary contains layouts not present in primary summary: "
            + ", ".join(sorted(missing_from_benchmark))
        )
    for rec in out:
        rec["benchmark_crosscheck_max_rel_diff"] = max_rel_diff

    crosscheck = {
        "primary_artifact": COUPLED_PRIMARY_REL,
        "primary_sha256": primary.sha256,
        "benchmark_artifact": COUPLED_BENCHMARK_REL,
        "benchmark_sha256": bench.sha256,
        "layouts_primary": len(layouts),
        "layouts_benchmark": len(bench_layouts),
        "layouts_matched": len(out),
        "tolerance_rel": COUPLED_CROSSCHECK_TOL_REL,
        "max_rel_diff": max_rel_diff,
        "all_matched": True,
        "checked_fields": [
            "coupled sharing factor / K_geom_total / P_sheet / P_barrel / P_total",
            "fixed-0 V sharing factor / K_geom_total / P_barrel / P_total",
            "66.64 A loss budget P_sheet / P_barrel / P_total at 20C, 0.25 W pass flag, N_min at 20C",
            "layout design parameters n_rows, n_cols, pattern, pitch, pad_width, n_vias",
        ],
        "benchmark_only_fields": [
            "60C barrel loss with rho_ratio_60c_over_20c, 60C 0.25 W pass flag and 60C N_min are "
            "present only in benchmark-001 summary and are copied from that source with field names explicit"
        ],
    }
    return out, {
        "crosscheck": crosscheck,
        "source_entries": src_entries,
        "primary": primary,
        "benchmark": bench,
    }


def extract_ac_records(
    source_root: Path | str, generated_at: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract AC rows, overlap groups and source metadata."""
    loaded: list[LoadedArtifact] = []
    records: list[dict[str, Any]] = []
    source_entries: list[dict[str, Any]] = []
    for artifact_id, rel_path in AC_ARTIFACTS:
        art = load_artifact(source_root, artifact_id, rel_path)
        loaded.append(art)
        extractor = _AC_EXTRACTORS[artifact_id]
        rows = extractor(art, generated_at)
        if not rows:
            raise DatasetBuildError(f"source artifact {artifact_id!r} produced zero AC records")
        records.extend(rows)
        source_entries.append(
            {
                "artifact_id": artifact_id,
                "path": rel_path,
                "sha256": art.sha256,
                "bytes": art.bytes,
                "status": art.doc.get("status"),
                "schema": _source_schema(art.doc),
                "timestamp_utc": _source_artifact_timestamp(art.doc),
                "role": "ac_case_source",
                "records_contributed": len(rows),
                "limitations_count": len(_limitations(art.doc)),
                "study_id": _source_study_id(art.doc),
            }
        )
    overlap_groups = attach_overlap_metadata(records)
    # invariant: uniform AC field set
    for rec in records:
        if set(rec.keys()) != set(AC_FIELDS):
            raise DatasetBuildError("AC record field set mismatch against AC_FIELDS")
    return records, overlap_groups, source_entries


# ---------------------------------------------------------------------------
# Coverage / summary / manifest / markdown
# ---------------------------------------------------------------------------
def _coverage(records: Sequence[dict[str, Any]], fields: Sequence[str]) -> dict[str, Any]:
    total = len(records)
    out: dict[str, Any] = {}
    for field in fields:
        non_null = sum(1 for rec in records if rec.get(field) is not None)
        out[field] = {
            "non_null": non_null,
            "null": total - non_null,
            "coverage_fraction": round(non_null / total, 6) if total else None,
            "coverage_percent": round(100.0 * non_null / total, 2) if total else None,
        }
    return out


def _key_coverage_by_family(
    records: Sequence[dict[str, Any]], fields: Sequence[str]
) -> dict[str, Any]:
    families = sorted({str(r.get("family")) for r in records})
    out: dict[str, Any] = {}
    for family in families:
        subset = [r for r in records if str(r.get("family")) == family]
        entry: dict[str, Any] = {"n_records": len(subset), "fields": {}}
        for field in fields:
            non_null = sum(1 for r in subset if r.get(field) is not None)
            entry["fields"][field] = {
                "non_null": non_null,
                "coverage_percent": round(100.0 * non_null / len(subset), 2),
            }
        out[family] = entry
    return out


def _counts(records: Sequence[dict[str, Any]], field: str) -> dict[str, int]:
    counter: Counter[str] = Counter()
    for rec in records:
        value = rec.get(field)
        if value is None:
            key = "null"
        elif isinstance(value, str):
            key = value
        else:
            key = json.dumps(value, ensure_ascii=False, sort_keys=True)
        counter[key] += 1
    return dict(sorted(counter.items()))


def _build_summary(
    ac_records: Sequence[dict[str, Any]],
    coupled_records: Sequence[dict[str, Any]],
    overlap_groups: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    physics_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    setup_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in ac_records:
        physics_groups[str(rec["physical_case_key"])].append(rec)
        setup_groups[str(rec["solve_setup_key"])].append(rec)

    unique_physics = len(physics_groups)
    unique_setups = len(setup_groups)
    canonical_count = sum(1 for rec in ac_records if rec["is_canonical_representative"])
    exact_repeat_records = sum(1 for rec in ac_records if rec["is_exact_setup_repeat"])
    exact_repeat_groups = sum(1 for grp in setup_groups.values() if len(grp) > 1)
    nominals = [r for r in ac_records if r["is_nominal_case"]]
    sensitivity = [r for r in ac_records if r["is_numerical_sensitivity_variant"]]
    ac_unique_cases_with_nominal = sum(
        1 for grp in physics_groups.values() if any(r["is_nominal_case"] for r in grp)
    )
    ac = {
        "total_records": len(ac_records),
        "source_artifacts": len(AC_ARTIFACTS),
        "source_status_counts": _counts(ac_records, "artifact_status"),
        "case_status_counts": _counts(ac_records, "status"),
        "family_counts": _counts(ac_records, "family"),
        "topology_counts": _counts(ac_records, "topology"),
        "study_design_counts": _counts(ac_records, "study_design"),
        "study_role_counts": _counts(ac_records, "study_role"),
        "sensitivity_axis_counts": _counts(ac_records, "sensitivity_axis"),
        "frequency_hz_counts": _counts(ac_records, "frequency_hz"),
        "temperature_c_counts": _counts(ac_records, "temperature_c"),
        "n_layers_counts": _counts(ac_records, "n_layers"),
        "solved_counts": _counts(ac_records, "solved"),
        "checks_passed_counts": _counts(ac_records, "checks_passed"),
        "nominal_record_count": len(nominals),
        "numerical_sensitivity_record_count": len(sensitivity),
        "unique_physics_case_count": unique_physics,
        "unique_physics_case_with_nominal_record_count": ac_unique_cases_with_nominal,
        "unique_solve_setup_count": unique_setups,
        "exact_setup_repeat_group_count": exact_repeat_groups,
        "exact_setup_repeat_record_count": exact_repeat_records,
        "canonical_representative_count": canonical_count,
        "non_canonical_record_count": len(ac_records) - canonical_count,
        "overlap_groups_with_multiple_records": len(overlap_groups),
        "unique_single_record_physics_cases": unique_physics - len(overlap_groups),
        "two_foil_dc_anchor_records": sum(
            1
            for r in ac_records
            if r.get("family") == "two_foil" and r.get("frequency_hz") == 0.0
        ),
        "missing_temperature_records": sum(1 for r in ac_records if r.get("temperature_c") is None),
        "missing_solved_records": sum(1 for r in ac_records if r.get("solved") is None),
        "records_with_extraction_notes": sum(1 for r in ac_records if r.get("extraction_notes")),
    }

    fixed_upper_count = sum(
        1 for r in coupled_records if r.get("fixed0v_upper_bound_checks_passed") is True
    )
    coupled = {
        "total_records": len(coupled_records),
        "source_artifacts": 2,
        "source_artifacts_primary_and_crosscheck": [COUPLED_PRIMARY_REL, COUPLED_BENCHMARK_REL],
        "source_status_counts": _counts(coupled_records, "artifact_status"),
        "case_status_counts": _counts(coupled_records, "status"),
        "layout_status_counts": _counts(coupled_records, "layout_status"),
        "checks_passed_counts": _counts(coupled_records, "checks_passed"),
        "frequency_hz_counts": _counts(coupled_records, "frequency_hz"),
        "pattern_counts": _counts(coupled_records, "pattern"),
        "n_rows_counts": _counts(coupled_records, "n_rows"),
        "n_cols_counts": _counts(coupled_records, "n_cols"),
        "n_vias_counts": _counts(coupled_records, "n_vias"),
        "contains_ac_results_true_count": sum(
            1 for r in coupled_records if r.get("contains_ac_results") is not False
        ),
        "is_dc_0hz_all_true": all(r.get("is_dc_0hz") is True for r in coupled_records),
        "fixed0v_upper_bound_checks_passed_count": fixed_upper_count,
        "all_fixed0v_upper_bound_checks_passed": fixed_upper_count == len(coupled_records),
        "layout_scan_only_true_count": sum(
            1 for r in coupled_records if r.get("layout_scan_only") is True
        ),
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "builder_version": BUILDER_VERSION,
        "total_records": {
            "ac_foil_research": len(ac_records),
            "coupled_n20_layout_research": len(coupled_records),
            "combined_files": len(ac_records) + len(coupled_records),
        },
        "ac": ac,
        "coupled": coupled,
        "non_mixing_invariants": {
            "ac_records_with_evidence_tier_L2_AC_RESEARCH_COUPON": sum(
                1 for r in ac_records if r.get("evidence_tier") == AC_EVIDENCE_TIER
            ),
            "ac_records_with_usage_SEPARATE_AC_SURROGATE_RESEARCH_ONLY": sum(
                1 for r in ac_records if r.get("usage") == AC_USAGE
            ),
            "coupled_records_with_evidence_tier_L2_DC_COUPLED_RESEARCH": sum(
                1 for r in coupled_records if r.get("evidence_tier") == COUPLED_EVIDENCE_TIER
            ),
            "coupled_records_with_usage_SEPARATE_COUPLED_N20_DC_RESEARCH_ONLY": sum(
                1 for r in coupled_records if r.get("usage") == COUPLED_USAGE
            ),
            "any_training_sample_true": sum(
                1
                for r in list(ac_records) + list(coupled_records)
                if r.get("is_training_sample") is not False
            ),
            "any_mixing_prohibited_not_true": sum(
                1
                for r in list(ac_records) + list(coupled_records)
                if r.get("mixing_prohibited") is not True
            ),
            "any_hardware_release_status_not_NOT_RELEASED": sum(
                1
                for r in list(ac_records) + list(coupled_records)
                if r.get("hardware_release_status") != HARDWARE_RELEASE_STATUS
            ),
        },
    }


_ABS_PATH_RULES = (
    ("windows_drive_path", re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/](?![\\/])")),
    ("unc_path", re.compile(r"(?<![\\A-Za-z0-9])\\\\[A-Za-z0-9._$-]+\\[A-Za-z0-9._$-]+")),
    ("posix_user_path", re.compile(r"(?<![A-Za-z0-9_./-])/(?:home|Users|root)/[A-Za-z0-9._-]+")),
    ("file_uri", re.compile(r"(?i)\bfile:/{2,3}")),
)


def find_absolute_host_paths(text: str) -> list[str]:
    """Return rule names of absolute host-path patterns found in text (never echoes text)."""
    hits: list[str] = []
    for name, pattern in _ABS_PATH_RULES:
        if pattern.search(text):
            hits.append(name)
    return hits


def _assert_no_absolute_paths(text: str, label: str) -> None:
    hits = find_absolute_host_paths(text)
    if hits:
        raise DatasetBuildError(
            f"absolute host-path pattern(s) detected in generated {label}: {', '.join(hits)}"
        )


GLOBAL_LIMITATIONS: list[str] = [
    "两个文件均为 research-only 快照；硬件状态 NOT_RELEASED，任何结果都不是可制造、绝缘合格、热合格或可安全上电的依据。",
    "AC 行只来自孤立 2-D 平面 FEMM 时谐研究样本（单箔、两片反向电流箔、四层叠层）；不是生产 AC 适配器，不是完整变压器/绕组模型，不含磁芯/过孔/3-D/端部效应，且不定义训练划分。",
    "耦合 N=20 行仅为 0 Hz DC 片阻+集总桶阻耦合结果（2-D 平面、等温）；不含 AC 集肤/邻近/涡流结果，属于 LAYOUT_SCAN 工程研究样本，不能进入训练/评估数据。",
    "AC 与耦合 N=20 记录分存于两个 JSONL，evidence_tier/usage 不同；两者不得互相混合，也不得与 L2 DC 固定 0 V 代理目标或 v003 训练/评估数据混合。",
    "66.64 A RMS via-group 只是 BENCHMARK-001 教学假设，不是 DC 输出电流、也不是厂商参数；固定 S 的 N_min 仅为数量级教学估计，不是设计规则。",
    "AC 文件中的网格、空气网格、空气盒和深度子档是同一物理 case 的数值敏感性变体；已用 sensitivity_axis/physical_case_key/overlap 元数据显式标记，不得计为独立训练样本。",
    "源字段缺失一律写 JSON null，不插值、不编造。特别地，two-foil v015/v016 artifacts 未显式记录 temperature_c，且 two_foil_proximity_v015 未逐 case 记录 solved 标志。",
    "原始求解器文件已由原研究删除；本构建器只读 compact JSON artifacts，不创建求解器原始文件、不调用求解器/联网/训练模型，也不修改旧 artifacts、datasets/、数据库或声明输出之外的文档。",
    "AC 文件中唯一的 two-foil DC 0 Hz anchor 行来自 AC artifact 的 0 Hz 孤立两箔锚点，不是 N=20 耦合模型，也不是 DC 代理训练行。",
]


def _build_manifest(
    *,
    generated_at: str,
    ac_records: Sequence[dict[str, Any]],
    coupled_records: Sequence[dict[str, Any]],
    overlap_groups: Sequence[dict[str, Any]],
    ac_sources: Sequence[dict[str, Any]],
    coupled_meta: dict[str, Any],
    script_sha256: str,
) -> dict[str, Any]:
    ac_specs, coupled_specs = _field_specs()
    summary = _build_summary(ac_records, coupled_records, overlap_groups)
    sources = list(ac_sources) + list(coupled_meta["source_entries"])
    key_fields_ac = [
        "width_mm",
        "thickness_mm",
        "n_layers",
        "layer_gap_mm",
        "frequency_hz",
        "temperature_c",
        "rho_ohm_m",
        "depth_m",
        "mesh_copper_mm",
        "mesh_air_mm",
        "mesh_nodes",
        "mesh_elements",
        "air_box_width_mm",
        "air_box_height_mm",
        "skin_depth_m",
        "r_dc_ohm",
        "r_ac_ohm",
        "r_ac_over_r_dc",
        "f_r",
        "x_ohm",
        "loss_w",
        "p_total_terminal_w",
        "power_identity_rel",
    ]
    key_fields_coupled = [
        "pitch_x_mm",
        "pitch_y_mm",
        "pad_width_mm",
        "sharing_factor_s_coupled",
        "k_geom_total_coupled",
        "p_sheet_w_coupled_1a",
        "p_barrel_w_coupled_1a",
        "p_total_w_coupled_1a",
        "sharing_factor_s_fixed0v_upper_bound",
        "k_geom_total_fixed0v",
        "p_sheet_w_fixed0v_1a",
        "p_barrel_w_fixed0v_1a",
        "p_total_w_fixed0v_1a",
        "rel_change_p_total_1a_coupled_vs_fixed0v",
        "p_barrel_w_at_66p64a_20c",
        "p_barrel_w_at_66p64a_60c_resistivity_scaled",
        "mesh_nodes",
        "mesh_elements",
    ]
    manifest: dict[str, Any] = {
        "manifest_schema": SCHEMA_VERSION,
        "builder": {
            "name": "build_ac_coupled_dataset_v018.py",
            "version": BUILDER_VERSION,
            "path": "scripts/build_ac_coupled_dataset_v018.py",
            "sha256": script_sha256,
            "source_access": "read-only compact JSON artifacts; no solver, no network, no model training, no DB access",
            "joblib_or_model_training": False,
            "solver_calls": 0,
            "network_calls": 0,
            "database_access": "none",
            "temporary_directory_used": False,
        },
        "generated_at": generated_at,
        "status": "RESEARCH_ONLY_EXTRACTION_COMPLETE",
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "summary": summary,
        "sources": sources,
        "coupled_crosscheck": coupled_meta["crosscheck"],
        "fields": {
            "ac_foil_research_v018": [{"name": f, **ac_specs[f]} for f in AC_FIELDS],
            "coupled_n20_layout_research_v018": [
                {"name": f, **coupled_specs[f]} for f in COUPLED_FIELDS
            ],
        },
        "field_coverage": {
            "ac_foil_research_v018": _coverage(ac_records, AC_FIELDS),
            "coupled_n20_layout_research_v018": _coverage(coupled_records, COUPLED_FIELDS),
        },
        "headline_field_coverage_by_family": _key_coverage_by_family(ac_records, key_fields_ac),
        "headline_field_coverage_coupled": {
            field: {
                "non_null": sum(1 for r in coupled_records if r.get(field) is not None),
                "coverage_percent": round(
                    100.0
                    * sum(1 for r in coupled_records if r.get(field) is not None)
                    / len(coupled_records),
                    2,
                ),
            }
            for field in key_fields_coupled
        },
        "grouping_and_dedup_rules": {
            "physical_case_key": (
                "规范物理签名的 SHA-256 前缀：family、topology、n_layers、width_mm、thickness_mm、"
                "layer_gap_mm、frequency_hz、temperature_c、rho_ohm_m 与带符号的 current_peak_pattern_a；"
                "刻意不包含网格、空气网格、空气盒和深度。"
            ),
            "solve_setup_key": (
                "物理签名 + mesh_copper_mm + mesh_air_mm + air_box_width_mm + air_box_height_mm + depth_m "
                "的 SHA-256 前缀；仅当全尺寸缺失时，在该分组键内部由显式半尺寸计算全尺寸（不回写记录）。"
            ),
            "exact_setup_repeat": "多条记录共享同一 solve_setup_key 即完全重复；所有来源均保留并在 overlap 字段列出。",
            "canonical_representative": (
                "仅用于计数/分组：每个 physical_case_key 内优先非敏感性（nominal）记录，其次按固定 artifact 顺序"
                "（v014 -> v017），最后按源内顺序选取 canonical_record_id。"
            ),
            "sensitivity_flagging": (
                "每个网格/空气网格/空气盒标准-扩展/深度敏感性行均满足 sensitivity_axis != none、"
                "is_numerical_sensitivity_variant=true、is_nominal_case=false、is_training_sample=false；"
                "没有任何行是独立训练样本。"
            ),
            "overlap_handling": (
                "不删除重叠行：每行保留自己的 source_artifact/SHA-256/JSON locator，且同一重叠组的所有行都带完整的 "
                "overlap_record_ids 与 canonical_record_id。"
            ),
        },
        "overlap_groups": list(overlap_groups),
        "non_mixing_declaration": {
            "statement": (
                "AC 研究 coupon 文件与耦合 N=20 DC 文件是两条独立研究分支：不拼接为训练集、不互相混合、"
                "不与 L2 DC 固定 0 V 代理目标或 v003 训练/评估数据混合，两个文件都不定义训练/测试划分。"
            ),
            "ac_file": {
                "path": AC_JSONL_BASENAME,
                "evidence_tier": AC_EVIDENCE_TIER,
                "usage": AC_USAGE,
                "contains_coupled_n20_rows": False,
                "contains_training_split": False,
            },
            "coupled_file": {
                "path": COUPLED_JSONL_BASENAME,
                "evidence_tier": COUPLED_EVIDENCE_TIER,
                "usage": COUPLED_USAGE,
                "contains_ac_results": False,
                "contains_ac_rows": False,
                "contains_r_ac_fields": False,
                "contains_training_split": False,
            },
            "forbidden_uses": [
                "把 AC 与耦合 JSONL 拼接为同一训练/评估数据集",
                "把 AC 行混入 L2 DC v003 代理目标数据",
                "把耦合 K_geom/S 行混入固定 0 V L2 DC 代理目标",
                "把网格/空气/边界/深度敏感性行当作独立训练样本",
                "未经真实仿真与评审，将任一文件用于 AC 损耗、热、耦合桶阻或制造放行决策",
            ],
        },
        "limitations": GLOBAL_LIMITATIONS,
        "artifact_limitations": {
            "field": "limitations",
            "ac_source_limitations_copied_to_each_row": True,
            "coupled_primary_limitations_copied_to_each_row": True,
            "coupled_benchmark_caveats_field": "benchmark_caveats",
            "counts_by_source": {
                s["path"]: s.get("limitations_count") for s in sources if s.get("role") != "coupled_primary_source"
            },
        },
        "cleanup": {
            "builder_temporary_files_created": [],
            "builder_temporary_directories_created": [],
            "builder_temporary_files_retained": [],
            "builder_used_external_temp_dir": False,
            "cleanup_required": False,
            "cleanup_status": "NO_TEMP_FILES_CREATED_NOTHING_TO_CLEAN",
            "source_raw_solver_files_touched": False,
            "write_method": "all outputs built in memory, then written atomically via same-directory .tmp + os.replace with tmp cleanup on failure",
            "note": "This builder creates only the four declared outputs; it does not create or delete solver raw files.",
        },
        "reproducibility": {
            "deterministic_given_generated_at": True,
            "reproduce_command": (
                "python scripts/build_ac_coupled_dataset_v018.py "
                f"--generated-at {generated_at}"
            ),
            "verify_command": (
                "python scripts/build_ac_coupled_dataset_v018.py --check "
                f"--generated-at {generated_at}"
            ),
            "hash_algorithm": "sha256",
            "jsonl_serialization": "one compact UTF-8 JSON object per line, key order fixed by AC_FIELDS/COUPLED_FIELDS; trailing newline",
            "row_order": {
                AC_JSONL_BASENAME: "fixed source artifact order v014 -> v017, then source case/level/run/box order",
                COUPLED_JSONL_BASENAME: "primary layouts[] source order (12 N=20 layouts)",
            },
            "missing_value_policy": "JSON null; no imputation; extraction_notes records systematic missing fields",
            "absolute_host_path_policy": "relative repository paths only; generated JSON/JSONL/MD scanned for drive/UNC/file-URI/POSIX-user path patterns",
        },
        "output_files": [],
        "documentation": {},
    }
    return manifest


def _fmt(value: Any, digits: int = 4) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dict):
        return ", ".join(f"{k}={_fmt(v, digits)}" for k, v in value.items())
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value == 0:
            return "0"
        if abs(value) >= 1e5 or abs(value) < 1e-3:
            return f"{value:.{digits}e}"
        return f"{value:.{digits}f}".rstrip("0").rstrip(".")
    if isinstance(value, list):
        return "[" + ", ".join(_fmt(v, digits) for v in value) + "]"
    return str(value)


def _short_sha(value: str | None) -> str:
    return value[:12] if isinstance(value, str) else "null"


def render_markdown(manifest: dict[str, Any]) -> str:
    summary = manifest["summary"]
    ac = summary["ac"]
    coupled = summary["coupled"]
    total = summary["total_records"]
    lines: list[str] = []
    add = lines.append

    add("# V0.1.8 独立 AC 研究 coupon 与耦合 N=20 研究数据集")
    add("")
    add(f"- 生成时间（UTC）：`{manifest['generated_at']}`；构建器：`{manifest['builder']['path']}`（v{manifest['builder']['version']}，SHA-256 `{manifest['builder']['sha256']}`）")
    add(f"- 状态：**{manifest['status']}**（仅提取/一致性校验）；硬件状态：**{HARDWARE_RELEASE_STATUS}**")
    add("- 性质：**RESEARCH_ONLY** 独立研究数据集；**非生产 AC 适配器**、**非训练集**、**不与 L2 DC 数据集/固定 0 V 代理目标/主 DB/v003 混合**。")
    add("- 本次运行未调用求解器、未联网、未训练模型、未读取或修改主数据库、未修改旧 artifacts 或 `datasets/`。")
    add("")
    add("## 1. 结论与规模")
    add("")
    add("| 分支 | 文件 | 记录数 | 来源 artifacts | 说明 |")
    add("|---|---|---:|---:|---|")
    add(
        f"| AC 研究 coupon | `{AC_JSONL_BASENAME}` | **{ac['total_records']}** | {ac['source_artifacts']} | "
        f"`{AC_EVIDENCE_TIER}` / `{AC_USAGE}`；可用物理 case **{ac['unique_physics_case_count']}** 个；"
        f"唯一数值设置 **{ac['unique_solve_setup_count']}** 个 |"
    )
    add(
        f"| 耦合 N=20 布局 DC 0 Hz | `{COUPLED_JSONL_BASENAME}` | **{coupled['total_records']}** | "
        f"{coupled['source_artifacts']} | `{COUPLED_EVIDENCE_TIER}` / `{COUPLED_USAGE}`；12 布局唯一；"
        f"`contains_ac_results=false` |"
    )
    add(f"| 合计（分文件保存，不拼接） | 两个独立 JSONL | **{total['combined_files']}** | 15 个只读 JSON | 不形成联合训练集 |")
    add("")
    add(
        f"- AC 行中 nominal（非数值敏感性子档）**{ac['nominal_record_count']}** 条，数值敏感性/网格/空气/边界/深度子档 "
        f"**{ac['numerical_sensitivity_record_count']}** 条；全部 `is_training_sample=false`。"
    )
    add(
        f"- 重叠：**{ac['overlap_groups_with_multiple_records']}** 个物理 case 组含多条记录，"
        f"**{ac['exact_setup_repeat_group_count']}** 个数值设置组完全重复（涉及 **{ac['exact_setup_repeat_record_count']}** 条记录）；"
        f"单记录物理 case **{ac['unique_single_record_physics_cases']}** 个。"
    )
    add(
        f"- AC 含 two-foil 0 Hz anchor **{ac['two_foil_dc_anchor_records']}** 条（仍在 AC 分支、标记 frequency_hz=0），"
        f"不属于耦合 N=20 文件。"
    )
    add(
        f"- 耦合 N=20 的固定 0 V 上界关系检查：**{coupled['fixed0v_upper_bound_checks_passed_count']}/{coupled['total_records']}** 布局通过（"
        f"`fixed0v_upper_bound_checks_passed=true`）；所有布局 `frequency_hz=0.0`、`is_dc_0hz=true`、`layout_scan_only=true`。"
    )
    add("")
    add("## 2. 来源与哈希（只读 compact JSON）")
    add("")
    add("| 角色 | 来源 artifact（相对路径） | 记录 | 状态 | 限制数 | 大小 (B) | SHA-256 |")
    add("|---|---|---:|---|---:|---:|---|")
    for src in manifest["sources"]:
        add(
            f"| {src['role']} | `{src['path']}` | {src['records_contributed']} | `{src.get('status')}` | "
            f"{src.get('limitations_count')} | {src['bytes']} | `{src['sha256']}` |"
        )
    add("")
    add("耦合交叉核对（`benchmark-001/n20_coupled_loss_summary.json` 对主汇总）：")
    cc = manifest["coupled_crosscheck"]
    add(
        f"- 12/12 布局匹配：`all_matched={_fmt(cc['all_matched'])}`，匹配字段包括 coupled S/K_geom_total/P_sheet/P_barrel/P_total、"
        f"fixed-0 V 参考 S/K_geom_total/P_barrel/P_total、66.64 A 预算 20 °C 数据及设计参数；"
        f"最大相对差 `{cc['max_rel_diff']:.3e}`（容差 `{cc['tolerance_rel']:.1e}`）。"
        "60 °C 桶损/通过标志/N_min 仅记录在 benchmark-001 汇总中，按原字段显式复制，不宣称与主汇总交叉核对。"
    )
    add("")
    add("## 3. AC 分组、字段与重叠")
    add("")
    add("| 维度 | 计数 |")
    add("|---|---|")
    add(f"| family | `{_fmt(ac['family_counts'])}` |")
    add(f"| topology | `{_fmt(ac['topology_counts'])}` |")
    add(f"| sensitivity_axis | `{_fmt(ac['sensitivity_axis_counts'])}` |")
    add(f"| frequency_hz | `{_fmt(ac['frequency_hz_counts'])}` |")
    add(f"| temperature_c | `{_fmt(ac['temperature_c_counts'])}` |")
    add(f"| study_role | `{_fmt(ac['study_role_counts'])}` |")
    add("")
    add("按来源 artifact 的 AC 记录分布：")
    add("")
    add("| 来源 artifact | 记录数 | 状态 | SHA-256（前 12 位） |")
    add("|---|---:|---|---|")
    ac_source_rows = [s for s in manifest["sources"] if s["role"] == "ac_case_source"]
    for src in ac_source_rows:
        add(f"| `{src['artifact_id']}` | {src['records_contributed']} | `{src.get('status')}` | `{_short_sha(src['sha256'])}` |")
    add("")
    cov = manifest["field_coverage"]["ac_foil_research_v018"]
    add(f"关键 AC 字段非空覆盖（全部 {ac['total_records']} 条；完整逐字段覆盖见 `manifest.json`）：")
    add("")
    add("| 字段 | 单位 | 非空/总数 | 覆盖率 |")
    add("|---|---|---:|---:|")
    for field in [
        "width_mm",
        "thickness_mm",
        "n_layers",
        "layer_gap_mm",
        "frequency_hz",
        "temperature_c",
        "rho_ohm_m",
        "mesh_copper_mm",
        "mesh_air_mm",
        "mesh_nodes",
        "mesh_elements",
        "air_box_width_mm",
        "air_box_height_mm",
        "r_dc_ohm",
        "r_ac_ohm",
        "r_ac_over_r_dc",
        "f_r",
        "x_ohm",
        "loss_w",
        "r_ac_mean_per_foil_ohm",
        "r_ac_total_series_equiv_ohm",
        "checks",
        "one_d_reference",
        "limitations",
    ]:
        c = cov[field]
        add(f"| `{field}` | {manifest['_ac_specs'][field]['unit'] or ''} | {c['non_null']}/{ac['total_records']} | {c['coverage_percent']}% |")
    add("")
    add(f"覆盖说明：`temperature_c` 缺失 {ac['missing_temperature_records']} 条（`two_foil_proximity_v015` 6 条与 `two_foil_convergence_v016` 9 条均未显式记录温度，保持 null，rho 原样保存）；"
        f"`solved` 缺失 {ac['missing_solved_records']} 条（`two_foil_proximity_v015` 未逐 case 记录 solved，保持 null）；"
        "其余缺失按字段语义为 null（如单层无 gap、非多层无 per_layer、非两层无 per_foil、两层无多层总计字段、非温度扫描无 rho_factor_vs_20c）。")
    add("")
    add("### 3.1 分组/去重/可复现规则")
    add("")
    rules = manifest["grouping_and_dedup_rules"]
    add(f"- **物理 case 键 `physical_case_key`**：{rules['physical_case_key']}")
    add(f"- **数值设置键 `solve_setup_key`**：{rules['solve_setup_key']}")
    add(f"- **完全重复**：{rules['exact_setup_repeat']}")
    add(f"- **规范代表 `canonical_record_id`**：{rules['canonical_representative']}")
    add(f"- **敏感性标记**：{rules['sensitivity_flagging']}")
    add(f"- **重叠保留**：{rules['overlap_handling']}")
    add("")
    add("### 3.2 多记录物理 case 重叠组")
    add("")
    add("| physical_case_key | 记录数 | 唯一数值设置 | 规范代表 | 敏感性轴 | 来源 artifacts |")
    add("|---|---:|---:|---|---|---|")
    for group in manifest["overlap_groups"]:
        srcs = ", ".join(f"`{Path(p).stem}`" for p in group["source_artifacts"])
        axes = ", ".join(group["sensitivity_axes"])
        add(
            f"| `{group['physical_case_key']}` | {group['record_count']} | {group['unique_solve_setup_count']} | "
            f"`{group['canonical_record_id']}` | {axes} | {srcs} |"
        )
    add("")
    add("## 4. 耦合 N=20 布局（DC 0 Hz，12 条）")
    add("")
    add("| coupon_id | 布局 (rows×cols, pattern, pitch) | S 耦合 | S 固定 0 V | K_total 耦合 | K_total 固定 0 V | P_total@1A 耦合 (W) | P_total@1A 固定 0 V (W) | I_via max/mean 耦合 | 桶损@66.64A 20°C (W) | N_min 20°C / 60°C |")
    add("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for rec in manifest["_coupled_records"]:
        layout = f"{rec['n_rows']}×{rec['n_cols']} {rec['pattern']} {_fmt(rec['pitch_x_mm'], 1)}×{_fmt(rec['pitch_y_mm'], 1)} mm"
        add(
            f"| `{rec['coupon_id']}` | {layout} | {_fmt(rec['sharing_factor_s_coupled'], 4)} | "
            f"{_fmt(rec['sharing_factor_s_fixed0v_upper_bound'], 4)} | {_fmt(rec['k_geom_total_coupled'], 4)} | "
            f"{_fmt(rec['k_geom_total_fixed0v'], 4)} | {_fmt(rec['p_total_w_coupled_1a'], 4)} | "
            f"{_fmt(rec['p_total_w_fixed0v_1a'], 4)} | {_fmt(rec['via_current_max_over_mean_coupled'], 4)} | "
            f"{_fmt(rec['p_barrel_w_at_66p64a_20c'], 4)} | "
            f"{rec['n_min_fixed_s_assumption_at_20c']} / {rec['n_min_fixed_s_assumption_at_60c']} |"
        )
    add("")
    add(
        "- 耦合 `K_geom_total`/S 与固定 0 V 参考不是同一目标：固定 0 V 参考是总电阻/总损耗的保守上界，"
        "所有 12 布局的 `physics_total_resistance_bound_ok`、`physics_coupling_reduces_sharing_ok`、"
        "`physics_sheet_loss_increases_ok` 均为 true；耦合模型只表示 DC 0 Hz 片阻+集总桶阻，不含 AC。"
    )
    add(
        "- 66.64 A RMS 仅是 via-group 教学假设，不是 DC 输出电流/厂商参数；`barrel_budget_0p25w_pass` 在 20/60 °C 均为 false（0/12 通过）；"
        "`N_min` 假设 S 随 N 不变，仅为数量级教学估计，不是设计规则。"
    )
    add("")
    add("关键耦合字段非空覆盖：")
    add("")
    add("| 字段 | 非空/12 | 覆盖率 |")
    add("|---|---:|---:|")
    ccov = manifest["field_coverage"]["coupled_n20_layout_research_v018"]
    for field in [
        "n_rows", "n_cols", "n_vias", "pattern", "pitch_x_mm", "pitch_y_mm", "pad_width_mm",
        "sharing_factor_s_coupled", "k_geom_total_coupled", "p_sheet_w_coupled_1a",
        "p_barrel_w_coupled_1a", "p_total_w_coupled_1a", "sharing_factor_s_fixed0v_upper_bound",
        "k_geom_total_fixed0v", "p_sheet_w_fixed0v_1a", "p_barrel_w_fixed0v_1a", "p_total_w_fixed0v_1a",
        "comparison_vs_fixed0v", "loss_budget_66p64a_20c", "mesh_nodes", "mesh_elements",
        "frequency_hz", "contains_ac_results", "limitations",
    ]:
        c = ccov[field]
        add(f"| `{field}` | {c['non_null']}/12 | {c['coverage_percent']}% |")
    add("")
    add("## 5. 不混合声明（Non-mixing declaration）")
    add("")
    add(manifest["non_mixing_declaration"]["statement"])
    add("")
    for item in manifest["non_mixing_declaration"]["forbidden_uses"]:
        add(f"- 禁止：{item}。")
    add("")
    add("## 6. 限制与清理")
    add("")
    for item in manifest["limitations"]:
        add(f"- {item}")
    add("")
    add(
        f"- 清理：`{manifest['cleanup']['cleanup_status']}`；构建器临时文件/目录：0；未使用外部临时目录；"
        "不创建/删除求解器原始文件；仅写出 2 个 JSONL、本 Markdown（artifact 副本 + docs/research）、`manifest.json`。"
    )
    add(
        f"- 可复现：给定 `generated_at` 时输出确定；复核命令 `{manifest['reproducibility']['verify_command']}`。"
        "完整逐字段覆盖、字段单位/说明、全部重叠组、来源哈希与不混合声明见 `manifest.json`。"
    )
    add("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Build / write / check
# ---------------------------------------------------------------------------
def _script_sha256() -> str:
    return _sha256_bytes(Path(__file__).resolve().read_bytes())


def _jsonl_text(records: Sequence[dict[str, Any]], label: str) -> str:
    lines = []
    for rec in records:
        line = json.dumps(rec, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        lines.append(line)
    text = "\n".join(lines) + "\n"
    _assert_no_absolute_paths(text, label)
    return text


def build_outputs(
    source_root: Path | str = PROJECT_ROOT, generated_at: str | None = None
) -> dict[str, Any]:
    """Build all output payloads in memory without writing anything."""
    ts = generated_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    ac_records, overlap_groups, ac_sources = extract_ac_records(source_root, ts)
    coupled_records, coupled_meta = extract_coupled_records(source_root, ts)

    # uniform coupled fields
    for rec in coupled_records:
        if set(rec.keys()) != set(COUPLED_FIELDS):
            raise DatasetBuildError("coupled record field set mismatch against COUPLED_FIELDS")

    ac_jsonl = _jsonl_text(ac_records, AC_JSONL_BASENAME)
    coupled_jsonl = _jsonl_text(coupled_records, COUPLED_JSONL_BASENAME)

    manifest = _build_manifest(
        generated_at=ts,
        ac_records=ac_records,
        coupled_records=coupled_records,
        overlap_groups=overlap_groups,
        ac_sources=ac_sources,
        coupled_meta=coupled_meta,
        script_sha256=_script_sha256(),
    )

    # markdown rendered from manifest + coupled records (temporary private keys
    # injected only into the render copy, never serialized).
    ac_specs, _ = _field_specs()
    render_ctx = dict(manifest)
    render_ctx["_ac_specs"] = ac_specs
    render_ctx["_coupled_records"] = coupled_records
    markdown = render_markdown(render_ctx)
    _assert_no_absolute_paths(markdown, MARKDOWN_BASENAME)
    md_sha = _sha256_text(markdown)

    manifest["output_files"] = [
        {
            "path": AC_JSONL_BASENAME,
            "sha256": _sha256_text(ac_jsonl),
            "bytes": len(ac_jsonl.encode("utf-8")),
            "records": len(ac_records),
        },
        {
            "path": COUPLED_JSONL_BASENAME,
            "sha256": _sha256_text(coupled_jsonl),
            "bytes": len(coupled_jsonl.encode("utf-8")),
            "records": len(coupled_records),
        },
        {
            "path": MARKDOWN_BASENAME,
            "sha256": md_sha,
            "bytes": len(markdown.encode("utf-8")),
            "records": None,
        },
    ]
    manifest["documentation"] = {
        "docs_path": "docs/research/ac_coupled_dataset_v018.md",
        "artifact_copy_path": f"artifacts/data_factory/ac_coupled_research_v018/{MARKDOWN_BASENAME}",
        "sha256": md_sha,
        "bytes": len(markdown.encode("utf-8")),
    }
    manifest_json = _pretty_json(manifest)
    _assert_no_absolute_paths(manifest_json, MANIFEST_BASENAME)

    return {
        "generated_at": ts,
        "ac_records": ac_records,
        "coupled_records": coupled_records,
        "overlap_groups": overlap_groups,
        "manifest": manifest,
        "texts": {
            "ac_jsonl": ac_jsonl,
            "coupled_jsonl": coupled_jsonl,
            "markdown": markdown,
            "manifest_json": manifest_json,
        },
    }


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def write_outputs(
    result: dict[str, Any],
    output_dir: Path | str = DEFAULT_OUTPUT_DIR,
    docs_path: Path | str = DEFAULT_DOCS_PATH,
) -> dict[str, Path]:
    """Write all outputs atomically; manifest is written last."""
    out_dir = Path(output_dir)
    doc_path = Path(docs_path)
    texts = result["texts"]
    written = {
        "ac_jsonl": out_dir / AC_JSONL_BASENAME,
        "coupled_jsonl": out_dir / COUPLED_JSONL_BASENAME,
        "artifact_markdown": out_dir / MARKDOWN_BASENAME,
        "docs_markdown": doc_path,
        "manifest": out_dir / MANIFEST_BASENAME,
    }
    _atomic_write_text(written["ac_jsonl"], texts["ac_jsonl"])
    _atomic_write_text(written["coupled_jsonl"], texts["coupled_jsonl"])
    _atomic_write_text(written["artifact_markdown"], texts["markdown"])
    _atomic_write_text(written["docs_markdown"], texts["markdown"])
    # manifest last so a complete manifest implies complete payload files
    _atomic_write_text(written["manifest"], texts["manifest_json"])
    return written


def _expected_files(
    result: dict[str, Any], output_dir: Path | str, docs_path: Path | str
) -> dict[Path, str]:
    out_dir = Path(output_dir)
    doc_path = Path(docs_path)
    texts = result["texts"]
    return {
        out_dir / AC_JSONL_BASENAME: texts["ac_jsonl"],
        out_dir / COUPLED_JSONL_BASENAME: texts["coupled_jsonl"],
        out_dir / MARKDOWN_BASENAME: texts["markdown"],
        doc_path: texts["markdown"],
        out_dir / MANIFEST_BASENAME: texts["manifest_json"],
    }


def check_outputs(
    result: dict[str, Any],
    output_dir: Path | str = DEFAULT_OUTPUT_DIR,
    docs_path: Path | str = DEFAULT_DOCS_PATH,
) -> list[str]:
    """Return a list of mismatch descriptions; empty means byte-identical."""
    problems: list[str] = []
    for path, expected in _expected_files(result, output_dir, docs_path).items():
        try:
            actual = path.read_text(encoding="utf-8")
        except OSError:
            problems.append(f"missing output: {path.name}")
            continue
        if actual != expected:
            problems.append(f"content differs: {path.name}")
    return problems


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Build the V0.1.8 research-only AC-coupon and coupled-N=20 JSONL datasets "
            "from read-only compact artifacts (no solver/network/training/DB access)."
        )
    )
    parser.add_argument(
        "--source-root",
        default=str(PROJECT_ROOT),
        help="Read-only project root containing artifacts/ (default: repository root).",
    )
    parser.add_argument(
        "--output-dir",
        default=str(DEFAULT_OUTPUT_DIR),
        help="Output directory (default: artifacts/data_factory/ac_coupled_research_v018).",
    )
    parser.add_argument(
        "--docs-path",
        default=str(DEFAULT_DOCS_PATH),
        help="Research documentation path (default: docs/research/ac_coupled_dataset_v018.md).",
    )
    parser.add_argument(
        "--generated-at",
        default=None,
        help="Explicit ISO-8601 UTC generation timestamp for reproducible output.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Build in memory and compare against existing outputs; write nothing.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    docs_path = Path(args.docs_path)
    output_dir = Path(args.output_dir)
    generated_at = args.generated_at
    if args.check and generated_at is None:
        manifest_path = output_dir / MANIFEST_BASENAME
        try:
            existing = _strict_json_loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and isinstance(existing.get("generated_at"), str):
                generated_at = existing["generated_at"]
        except (OSError, ValueError, json.JSONDecodeError):
            generated_at = None
    try:
        result = build_outputs(args.source_root, generated_at)
        if args.check:
            problems = check_outputs(result, output_dir, docs_path)
            if problems:
                print("CHECK FAILED: " + "; ".join(problems), file=sys.stderr)
                return 1
            print(
                "CHECK OK: outputs match committed bytes for generated_at="
                f"{result['generated_at']}"
            )
            return 0
        written = write_outputs(result, output_dir, docs_path)
        manifest = result["manifest"]
        print(
            "BUILT research-only datasets: "
            f"AC={len(result['ac_records'])} records, "
            f"coupled_N20={len(result['coupled_records'])} records, "
            f"generated_at={result['generated_at']}"
        )
        for key in ("ac_jsonl", "coupled_jsonl", "artifact_markdown", "docs_markdown", "manifest"):
            path = written[key]
            print(f"  {path.as_posix()} ({path.stat().st_size} bytes)")
        print(
            "  manifest sha256="
            + _sha256_text(result["texts"]["manifest_json"])
            + " | ac unique physics cases="
            + str(manifest["summary"]["ac"]["unique_physics_case_count"])
            + " | overlap groups="
            + str(manifest["summary"]["ac"]["overlap_groups_with_multiple_records"])
        )
        return 0
    except DatasetBuildError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"ERROR: output write failed ({exc.__class__.__name__}: {exc})", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
