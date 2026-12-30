"""PM-DOS Studio V1 Maxwell 完整变压器三维建模规格 / 干跑 / 证据导入层（离线）。

Public API
----------
``maxwell_stage_specs(project, *, root=None) -> dict``
    为任务书 A–F 六个阶段生成结构化、求解器无关的参数化规格：
    A 双过孔+焊盘+反焊盘+铜箔；B 四层 SPPS 完整绕组；C 带磁芯+气隙平面变压器；
    D 八层四柱；E 十六层四柱；F 磁集成变压器+谐振电感。每阶段含
    ``stage, name, geometry, materials, regions, boundaries, excitations,
    ports, terminals, mesh_adaptive, solver_by_quantity, parameters,
    extraction_targets, preflight, status`` 等字段；所有未运行阶段
    ``executed=False``，状态只取 ``PLANNED / DESIGN_ONLY / BLOCKED``（或
    输入非法时顶层 ``INVALID_INPUT``）。本函数不启动、不调用任何求解器。

``build_stage_plans(project, *, root=None) -> dict``
    ``maxwell_stage_specs`` 的别名。

``import_existing_maxwell_results(*, root=None) -> dict``
    只读导入仓库内已有真实 Maxwell 证据：PM020 四层 SPPS coarse/fine、
    PM020 terminal 双过孔 DC/AC（附独立功率闭合 UNVERIFIED 边界）、
    V0.1.6 2via benchmark、V0.1.7 低频锚点、V0.1.8 DC BLOKED 记录与
    独立终端平衡审计、6 kW/16.5 kW 存档参考。文件缺失/不可解析时标记
    ``missing``/``UNREADABLE``，绝不编造数值；不调用求解器。

``build_pyaedt_case_spec(stage, project, out_dir, *, root=None, write_script=True) -> dict``
    生成可审阅的求解器无关参数化 JSON 规格（几何尺寸/材料/边界/激励/
    网格/求解设置/输出字段/哈希）与可选 PyAEDT *干跑预览* 脚本文件（仅写
    ``out_dir``，绝不导入 ansys/pyaedt、绝不执行、绝不调用 ``analyze``）。
    输入不足时返回 ``status="BLOCKED"``、``reason="MISSING_INPUTS"`` 与
    缺失清单，不写文件。

``preflight_maxwell_design(stage, project, *, root=None) -> dict``
    只读输入/资源/已有进程/文件完整性检查。内存门槛按阶段使用
    ``MEMORY_GATE_GIB``（不低于 5.0 GiB 下限）、磁盘 20 GiB 下限；检测到
    运行中的 ``ansysedt.exe / MAXWELLCOMENGINE.exe / 3dedy`` 时判 BLOCKED
    但绝不结束或干预任何进程；不启动求解器。

Boundaries
----------
* 全部输出 ``hardware="NOT_RELEASED"``，研究/评审用途，不可制造、上电或
  作为热/绝缘/安规签核。
* PM-V1-R2 在生成 B/C 时通过项目内部几何模块读取候选走线。探测通过
  psutil/ctypes/sysconf 只读完成；原生求解器入口独立于规格和预检。
* 不伪造未运行结果：阶段规格与 case spec 都只是干跑计划；已有真实求解
  数值只从仓库内既有 artifact 只读引用，并保留其原始状态与边界。
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import math
import os
import re
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

__all__ = [
    "maxwell_stage_specs",
    "build_stage_plans",
    "import_existing_maxwell_results",
    "build_pyaedt_case_spec",
    "preflight_maxwell_design",
    "STAGE_IDS",
    "STAGE_NAMES",
    "QUANTITY_KEYS",
    "SOLVER_BY_QUANTITY",
    "MEMORY_GATE_GIB",
    "MEMORY_GATE_FLOOR_GIB",
    "DISK_GATE_GIB",
    "MONITORED_PROCESS_NAMES",
    "HARDWARE_STATUS",
]

HARDWARE_STATUS = "NOT_RELEASED"
STAGE_IDS = ("A", "B", "C", "D", "E", "F")

STAGE_NAMES = {
    "A": "双过孔 + 焊盘 + 反焊盘 + 铜箔（2via 端接试片）",
    "B": "四层完整绕组",
    "C": "带磁芯 + 气隙平面变压器",
    "D": "八层四柱平面矩阵变压器",
    "E": "十六层四柱平面矩阵变压器",
    "F": "磁集成变压器 + 谐振电感",
}

STAGE_NAMES_EN = {
    "A": "2-via copper coupon with capture pads and floating antipad reference plane",
    "B": "4-layer complete winding",
    "C": "Gapped-core planar transformer (single-post teaching envelope)",
    "D": "8-layer four-post planar matrix transformer",
    "E": "16-layer four-post planar matrix transformer",
    "F": "Magnetically integrated transformer + resonant inductor",
}

# Memory gate (GiB) per stage. A/B/C reuse the V0.1.8 dry-run plan memory_gate_gb_max
# values (which already build on the 5.0 GiB floor); D/E/F are planning placeholders
# that may only be raised once a real 3D geometry/mesh exists -- never lowered.
MEMORY_GATE_GIB = {
    "A": 6.713,
    "B": 8.69,
    "C": 14.163,
    "D": 16.0,
    "E": 24.0,
    "F": 24.0,
}
MEMORY_GATE_FLOOR_GIB = 5.0
DISK_GATE_GIB = 20.0
MONITORED_PROCESS_NAMES = ("ansysedt.exe", "MAXWELLCOMENGINE.exe", "3dedy.exe", "3dedy")

MAXWELL_PASSES = 12
MAXWELL_MIN_PASSES = 1
MAXWELL_PERCENT_ERROR = 1.0
MAXWELL_CORES = 2
REGION_PADDING = "120% absolute offset (existing terminal.py/spps.py convention)"

# Solver-neutral baseline files (relative to repository root).
REL_BASELINE_WINDING = "projects/EXPERIMENT-020/winding.json"
REL_V018_PLAN = "artifacts/maxwell_winding_core_plan_v018.json"
REL_PM020_DIR = "artifacts/experiments/PM020-20261229-01a2c024"
REL_PM020_WINDING_REPORT = REL_PM020_DIR + "/report/winding.json"
REL_PM020_SUMMARY = REL_PM020_DIR + "/report/summary.json"
REL_PM020_TERMINALS_CSV = REL_PM020_DIR + "/report/terminals.csv"
REL_V014_SUMMARY = "artifacts/maxwell_via3d/via3d_live_summary.json"
REL_V016_COMPLETE = "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json"
REL_V017_LOWFREQ = "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json"
REL_V018_DC = "artifacts/maxwell_via3d_dc_v018/via3d_dc_summary.json"
REL_V018_TERMINAL_BALANCE = "artifacts/validation/maxwell_terminal_balance_v018.json"
REL_MATRIX6K_RECALC = REL_PM020_DIR + "/matrix6k/recalculation.json"
REL_MATRIX6K_SR = REL_PM020_DIR + "/matrix6k/SR_615k.json"
REL_MATRIX6K_16K5 = REL_PM020_DIR + "/matrix6k/group16k5_interface.json"
REL_MATRIX6K_DIFF = REL_PM020_DIR + "/matrix6k/difference.csv"

# Stage A baseline: V0.1.8 dry-run plan Stage A geometry draft + V0.1.4/V0.1.6/V0.1.7
# 2-via coupon baseline. Values are SI; _mm presentation fields are derived.
STAGE_A_BASELINE = {
    "strip_length_m": 0.012,
    "strip_width_m": 0.003,
    "strip_thickness_m": 35e-6,
    "barrel_length_m": 0.0016,
    "via_finished_diameter_m": 0.00030,
    "via_plating_m": 25e-6,
    "via_outer_diameter_m": 0.00035,
    "via_pitch_m": 0.001,
    "via_centers_m": [[0.0055, 0.0], [0.0065, 0.0]],
    "pad_diameter_m": 0.0008,
    "pad_thickness_m": 35e-6,
    "antipad_diameter_m": 0.0007,
    "antipad_plane_x_min_m": 0.001,
    "antipad_plane_x_max_m": 0.011,
    "antipad_plane_y_min_m": -0.00275,
    "antipad_plane_y_max_m": 0.00275,
    "antipad_plane_z_min_m": 0.0007825,
    "antipad_plane_z_max_m": 0.0008175,
    "copper_sigma_s_m": 58_000_000.0,
    "material_temperature_c": 20.0,
    "excitation_current_peak_a": 1.0,
    "dc_current_a": 1.0,
    "primary_frequency_hz": 100000.0,
    "optional_frequency_hz": 400000.0,
}

STAGE_A_GEOMETRY_SOURCE = (
    "V0.1.8 dry-run plan Stage A draft (artifacts/maxwell_winding_core_plan_v018.json) "
    "+ V0.1.4/V0.1.6/V0.1.7 2via copper coupon baseline (12x3x0.035 mm strips, 1.6 mm barrel, "
    "0.30 mm finished via, 25 um plating, 1.0 mm pitch, outer-face 0.8 mm pads, floating "
    "0.7 mm antipad reference plane)"
)

# Baseline SPPS port excitation from projects/EXPERIMENT-020/winding.json (RMS phasors).
SPPS_BASELINE_PORTS = {
    "I_P": {"re_a": 1.0, "im_a": -0.25, "rms_magnitude_a": math.hypot(1.0, -0.25), "phase_deg": math.degrees(math.atan2(-0.25, 1.0))},
    "I_S": {"re_a": -2.0, "im_a": 0.0, "rms_magnitude_a": 2.0, "phase_deg": 180.0},
}

# Generic physical-quantity -> solver mapping (policy export; per-stage readiness
# is built separately inside solver_by_quantity).
SOLVER_BY_QUANTITY = {
    "dc_resistance_conduction_loss": {
        "solver": "Maxwell 3D DC Conduction",
        "solution_type": "DC Conduction",
        "aedt_setup_template": "DCConduction",
        "used_for": ["R_dc", "DC conduction loss", "DC current sharing / terminal DC voltage drop"],
        "not_for": ["skin/proximity AC loss", "inductance matrix", "core loss", "thermal hotspot"],
        "assumptions": [
            "steady DC current, constant sigma(T) from project/material card",
            "uses DCConduction template; Frequency/sweep are EddyCurrent-only keys",
            "PM020 terminal hz=0 groups are real solved DC Conduction (2via coupon, bare/landed, axial/transverse); V0.1.8 standalone simplified-2via DC attempt was BLOCKED by memory gate (4.177 < 5 GB)",
        ],
    },
    "inductance_matrix_coupling": {
        "solver": "Maxwell 3D EddyCurrent (low-frequency AC Magnetic) or Magnetostatic",
        "solution_type": "EddyCurrent",
        "alternative_solution_type": "Magnetostatic",
        "used_for": ["Lm", "leakage inductance Lsc/Lr", "self/mutual inductance matrix", "coupling coefficient k"],
        "assumptions": [
            "existing SPPS solved 100 kHz EddyCurrent with linear lossless core (mu_r=1300) and MatrixACMagnetic",
            "V0.1.7 quasi-DC 100 Hz/1 kHz EddyCurrent anchor is low-frequency limit, NOT DC Conduction and NOT certified R_dc",
            "Magnetostatic is an explicit-interface alternative for pure L matrix when eddy currents are negligible; not exercised in repo",
            "declared core mu_r must state linear/low-current validity; saturation or DC bias requires Magnetic Transient",
        ],
    },
    "ac_winding_loss_skin_proximity": {
        "solver": "Maxwell 3D EddyCurrent (AC Magnetic)",
        "solution_type": "EddyCurrent",
        "used_for": ["R_ac", "AC copper loss", "skin effect", "proximity effect", "SolidLoss per body/layer"],
        "assumptions": [
            "time-harmonic sinusoidal steady state at the project operating frequency",
            "eddy effects enabled, displacement current disabled (existing 2via/SPPS convention)",
            "peak-phasor convention R_ac = 2*SolidLoss/I_peak^2 unless RMS explicitly documented",
        ],
    },
    "core_loss": {
        "solver": (
            "Maxwell 3D EddyCurrent with validated material CoreLoss model, or explicit "
            "Steinmetz/material-curve post-processing; Magnetic Transient only for nonlinear/"
            "DC-bias/non-sinusoidal operation"
        ),
        "solution_type": "EddyCurrent (conditional) / Magnetic Transient (conditional)",
        "used_for": ["core loss", "Steinmetz volumetric loss integration", "core loss density"],
        "same_solver_as_copper_loss": False,
        "requires": [
            "validated core material card (mu_i, B_sat(T), electrical conductivity, loss model/provenance)",
            "Steinmetz coefficients with frequency/flux/temperature validity range or AC loss curves",
            "waveform assumption: sinusoidal for EddyCurrent; time-domain excitation for Magnetic Transient",
        ],
        "assumptions": [
            "cannot be extracted from copper SolidLoss with the copper EddyCurrent setup alone",
            "no validated material card exists in repo; V0.1.8 CoreLoss API was never exercised with a core",
            "repo Steinmetz extracts are reference data, not automatically validated design cards",
        ],
    },
    "local_hotspot_thermal": {
        "solver": "NOT Maxwell: separate thermal module (Icepak / Mechanical / external thermal network)",
        "solution_type": "Thermal (non-Maxwell)",
        "maxwell_solver": False,
        "used_for": ["local hotspot", "temperature rise", "winding/core thermal qualification"],
        "inputs_from_maxwell": [
            "per-body time-average SolidLoss density (W/m^3)",
            "core loss density (only when core_loss model is available)",
        ],
        "assumptions": [
            "Maxwell electromagnetics does not produce temperature fields or thermal qualification",
            "thermal boundary conditions (ambient, h, emissivity, stack conductivity) are not defined in stock projects",
        ],
    },
}
QUANTITY_KEYS = tuple(SOLVER_BY_QUANTITY.keys())

# Default four-post / magnetic-integration checklists (machine-readable keys).
FOUR_POST_MISSING_BASE = [
    "four_post_core.geometry (outer_x/outer_y, 4 post centres, post cross-sections, return yokes, gap per post)",
    "four_post_core.material_card (mu_i, B_sat(T), conductivity, Steinmetz/CoreLoss coefficients with validity range, provenance)",
    "winding.layer_map (per-layer -> post assignment, turns, polarity, series/parallel connection)",
    "winding.full_3d_geometry (spiral turns, end-windings, via positions/roles, terminations/SR pads/return straps)",
    "excitations (per-port RMS phasors, frequency, load/short/open conditions, phase reference)",
]
STAGE_F_MISSING_BASE = [
    "resonant_inductor.target_Lr_H (not specified in stock projects)",
    "resonant_inductor.geometry (integrated winding/core leg/air gap/coupling path)",
    "magnetic_integration.coupling_spec (shared flux path, leakage target, shielding between transformer and resonant inductor)",
    "core material card/curves (Steinmetz or CoreLoss validity, mu_i, B_sat(T), conductivity)",
    "terminations (terminal faces, SR pads, return straps, via roles)",
    "thermal boundary conditions (separate thermal module, NOT Maxwell)",
]
V018_REQUIRED_FILES = (
    REL_BASELINE_WINDING,
    REL_V018_PLAN,
    REL_PM020_WINDING_REPORT,
    REL_PM020_SUMMARY,
    REL_V016_COMPLETE,
    REL_V017_LOWFREQ,
    REL_V018_DC,
    REL_V018_TERMINAL_BALANCE,
)

VOLTAGE_KEYS = ("input_voltage_v", "output_voltage_v")
POSITIVE_TOP_KEYS = ("frequency_hz", "switching_frequency_hz", "output_power_w")
FINITE_TOP_KEYS = ("ambient_c", "max_temp_c", "efficiency_target")


# ---------------------------------------------------------------------------
# Small numeric / JSON / path helpers
# ---------------------------------------------------------------------------


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _repo_root(root: str | Path | None = None) -> Path:
    if root is not None:
        return Path(root)
    return Path(__file__).resolve().parents[3]


def canonical_json(value: Any) -> str:
    """Deterministic canonical JSON (sorted keys, compact separators, no NaN)."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".part")
    temp.write_text(text, encoding="utf-8", newline="\n")
    temp.replace(path)


def _jsonable(value: Any) -> Any:
    """Recursively convert mappings/tuples into plain JSON-safe containers."""
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite float in output")
        return value
    raise TypeError(f"unsupported output type: {type(value).__name__}")


def _normalize_stage(stage: Any) -> tuple[str | None, list[str]]:
    if not isinstance(stage, str):
        return None, ["stage: must be a string in A..F"]
    token = stage.strip().upper()
    if token.startswith("STAGE "):
        token = token[6:].strip()
    if token not in STAGE_IDS:
        return None, [f"stage: unsupported stage {stage!r}; expected one of {list(STAGE_IDS)}"]
    return token, []


def _load_json_file(path: Path) -> tuple[bool, Any, str | None, str | None]:
    """Read-only JSON load returning (exists, data, sha256, error)."""
    if not path.is_file():
        return False, None, None, None
    try:
        raw = path.read_bytes()
        sha = _sha256_bytes(raw)
        data = json.loads(raw.decode("utf-8-sig"))
        return True, data, sha, None
    except Exception as exc:  # pragma: no cover - defensive
        return True, None, None, f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _check_number(mapping: Mapping[str, Any], key: str, path: str, errors: list[str], *, positive: bool = False, nonnegative: bool = False, gt: float | None = None) -> None:
    if key not in mapping or mapping[key] is None:
        return
    value = mapping[key]
    if not _is_number(value):
        errors.append(f"{path}.{key}: must be a finite number")
        return
    number = float(value)
    if positive and number <= 0.0:
        errors.append(f"{path}.{key}: must be > 0")
    if nonnegative and number < 0.0:
        errors.append(f"{path}.{key}: must be >= 0")
    if gt is not None and number <= gt:
        errors.append(f"{path}.{key}: must be > {gt}")


def _validate_finite_recursive(value: Any, path: str, errors: list[str], depth: int = 0) -> None:
    if depth > 8:
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if isinstance(item, (int, float)) and not isinstance(item, bool):
                if not math.isfinite(float(item)):
                    errors.append(f"{path}.{key}: must be finite")
            elif isinstance(item, (Mapping, list, tuple)):
                _validate_finite_recursive(item, f"{path}.{key}", errors, depth + 1)
    elif isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            if isinstance(item, (int, float)) and not isinstance(item, bool):
                if not math.isfinite(float(item)):
                    errors.append(f"{path}[{idx}]: must be finite")
            elif isinstance(item, (Mapping, list, tuple)):
                _validate_finite_recursive(item, f"{path}[{idx}]", errors, depth + 1)


def _sequence_from_layers_value(raw: Any) -> tuple[int | None, str | None, str | None]:
    """Interpret layer_count / layers field -> (count, sequence, error)."""
    if raw is None:
        return None, None, None
    if _is_int(raw):
        if raw <= 0:
            return None, None, "winding.layer_count: must be a positive integer"
        return raw, None, None
    if isinstance(raw, str):
        if re.fullmatch(r"[PSps]+", raw):
            return len(raw), raw.upper(), None
        return None, None, "winding.layers: string form must contain only P/S characters"
    if isinstance(raw, (list, tuple)):
        if raw and all(isinstance(tok, str) and tok.upper() in ("P", "S") for tok in raw):
            return len(raw), "".join(str(t).upper() for t in raw), None
        if raw and all(isinstance(item, Mapping) for item in raw):
            return len(raw), None, None
        if not raw:
            return None, None, "winding.layers: empty layer list"
        return None, None, "winding.layers: list must contain P/S tokens or layer objects"
    return None, None, "winding.layer_count/layers: must be a positive integer, P/S sequence or layer list"


def _sequence_from_value(value: Any, path: str, errors: list[str]) -> tuple[int | None, str | None]:
    if value is None:
        return None, None
    if isinstance(value, str):
        if re.fullmatch(r"[PSps]+", value):
            return len(value), value.upper()
        errors.append(f"{path}: must contain only P/S characters")
        return None, None
    if isinstance(value, (list, tuple)) and value and all(isinstance(tok, str) and tok.upper() in ("P", "S") for tok in value):
        seq = "".join(str(t).upper() for t in value)
        return len(seq), seq
    errors.append(f"{path}: must be a P/S string or list of P/S tokens")
    return None, None


def _validate_project(project: Any) -> list[str]:
    """Collect INVALID_INPUT errors. Missing (None/absent) fields are left to stage checks."""
    errors: list[str] = []
    if not isinstance(project, Mapping):
        return ["project: must be a mapping/dict"]
    for key in POSITIVE_TOP_KEYS:
        _check_number(project, key, "project", errors, positive=True)
    for key in VOLTAGE_KEYS:
        _check_number(project, key, "project", errors, positive=True)
    for key in FINITE_TOP_KEYS:
        _check_number(project, key, "project", errors)
    if "efficiency_target" in project and project["efficiency_target"] is not None and _is_number(project["efficiency_target"]) and float(project["efficiency_target"]) > 1.0:
        errors.append("project.efficiency_target: must be <= 1")

    winding = project.get("winding")
    if winding is not None:
        if not isinstance(winding, Mapping):
            errors.append("project.winding: must be a mapping")
        else:
            for key in (
                "foil_thickness_m", "foil_width_m", "mean_turn_length_m", "sigma_s_m",
                "dielectric_m", "dielectric_thickness_m", "dielectric_er", "foil_m", "outer_x_m", "outer_y_m",
                "bore_x_m", "bore_y_m", "via_bore_m", "via_plating_m", "slot_m",
                "lead_extension_m", "clearance_m", "return_leg_m", "yoke_m",
                "window_height_m", "primary_current_rms_a", "secondary_current_rms_a",
                "frequency_hz",
            ):
                _check_number(winding, key, "project.winding", errors, positive=True)
            _check_number(winding, "copper_temperature_c", "project.winding", errors, gt=-234.0)
            if "dielectric_er" in winding and winding["dielectric_er"] is not None and _is_number(winding["dielectric_er"]) and float(winding["dielectric_er"]) < 1.0:
                errors.append("project.winding.dielectric_er: must be >= 1")
            for key in ("parallel_primary", "parallel_secondary"):
                if key in winding and winding[key] is not None and not (_is_int(winding[key]) and winding[key] >= 1):
                    errors.append(f"project.winding.{key}: must be a positive integer")
            raw_count = winding.get("layer_count") if "layer_count" in winding else winding.get("layers")
            count, seq_from_count, err = _sequence_from_layers_value(raw_count)
            if err:
                errors.append(err.replace("winding.", "project.winding."))
            if "layer_sequence" in winding or "sequence" in winding:
                seq_value = winding.get("layer_sequence") if "layer_sequence" in winding else winding.get("sequence")
                seq_count, seq = _sequence_from_value(seq_value, "project.winding.layer_sequence", errors)
                if count is not None and seq_count is not None and count != seq_count:
                    errors.append(f"project.winding.layer_sequence: length {seq_count} != layer_count {count}")
                if seq_from_count is not None and seq is not None and seq_from_count != seq:
                    errors.append("project.winding.layer_sequence: inconsistent with winding.layers sequence")
            layer_currents = winding.get("layer_currents_a")
            if layer_currents is not None:
                if not isinstance(layer_currents, Mapping):
                    errors.append("project.winding.layer_currents_a: must be a mapping layer->current (A)")
                else:
                    for name, value in layer_currents.items():
                        if not isinstance(name, str) or not name:
                            errors.append("project.winding.layer_currents_a: keys must be non-empty layer names")
                        elif not _is_number(value):
                            errors.append(f"project.winding.layer_currents_a.{name}: must be a finite number")
            current_direction = winding.get("current_direction")
            if current_direction is not None:
                if not isinstance(current_direction, Mapping):
                    errors.append("project.winding.current_direction: must be a mapping layer->sign")
                else:
                    for name, value in current_direction.items():
                        if not _is_number(value) or float(value) not in (-1.0, 1.0):
                            errors.append(f"project.winding.current_direction.{name}: must be +1 or -1")
            geometry = winding.get("geometry")
            if geometry is not None:
                if not isinstance(geometry, Mapping):
                    errors.append("project.winding.geometry: must be a mapping")
                else:
                    for key in (
                        "outer_x_m", "outer_y_m", "bore_x_m", "bore_y_m", "foil_m",
                        "dielectric_m", "dielectric_er", "via_bore_m", "via_plating_m",
                        "slot_m", "lead_extension_m", "clearance_m", "return_leg_m",
                        "yoke_m", "window_height_m",
                    ):
                        _check_number(geometry, key, "project.winding.geometry", errors, positive=True)

    core = project.get("core")
    if core is not None:
        if not isinstance(core, Mapping):
            errors.append("project.core: must be a mapping")
        else:
            for key in ("ae_m2", "le_m", "ve_m3", "aw_m2", "bmax_t"):
                _check_number(core, key, "project.core", errors, positive=True)
            _check_number(core, "gap_m", "project.core", errors, nonnegative=True)
            _check_number(core, "mu_r", "project.core", errors, gt=1.0)
            for key in ("temperature_c", "temp_c"):
                _check_number(core, key, "project.core", errors)
            for key in ("material", "material_name"):
                if key in core and core[key] is not None and (not isinstance(core[key], str) or not core[key].strip()):
                    errors.append(f"project.core.{key}: must be a non-empty string")
            steinmetz = core.get("steinmetz")
            if steinmetz is not None:
                if not isinstance(steinmetz, Mapping):
                    errors.append("project.core.steinmetz: must be a mapping")
                else:
                    for key in ("k", "alpha", "beta", "f_min_hz", "f_max_hz"):
                        _check_number(steinmetz, key, "project.core.steinmetz", errors, positive=True)
                    if all(_is_number(steinmetz.get(k)) for k in ("f_min_hz", "f_max_hz")) and float(steinmetz["f_max_hz"]) <= float(steinmetz["f_min_hz"]):
                        errors.append("project.core.steinmetz.f_max_hz: must be > f_min_hz")

    vias = project.get("vias")
    if vias is not None:
        if not isinstance(vias, Mapping):
            errors.append("project.vias: must be a mapping")
        else:
            for key in ("finished_diameter_m", "plating_m", "length_m", "sigma_s_m"):
                _check_number(vias, key, "project.vias", errors, positive=True)
            _check_number(vias, "pitch_m", "project.vias", errors, positive=True)
            for key in ("count", "primary_count"):
                if vias.get(key) is not None and not (_is_int(vias[key]) and vias[key] >= 1):
                    errors.append(f"project.vias.{key}: must be a positive integer")

    maxwell_design = project.get("maxwell_design")
    if maxwell_design is not None:
        if not isinstance(maxwell_design, Mapping):
            errors.append("project.maxwell_design: must be a mapping")
        else:
            _validate_finite_recursive(maxwell_design, "project.maxwell_design", errors)
            inputs = maxwell_design.get("inputs")
            if inputs is not None:
                if not isinstance(inputs, Mapping):
                    errors.append("project.maxwell_design.inputs: must be a mapping")
                else:
                    stage_a = inputs.get("A")
                    if stage_a is not None:
                        if not isinstance(stage_a, Mapping):
                            errors.append("project.maxwell_design.inputs.A: must be a mapping")
                        else:
                            allowed_numeric = {
                                "strip_length_m", "strip_width_m", "strip_thickness_m",
                                "barrel_length_m", "via_finished_diameter_m", "via_plating_m",
                                "via_outer_diameter_m", "via_pitch_m", "pad_diameter_m",
                                "pad_thickness_m", "antipad_diameter_m", "copper_sigma_s_m",
                                "excitation_current_peak_a", "dc_current_a",
                                "primary_frequency_hz", "optional_frequency_hz",
                            }
                            for key in allowed_numeric:
                                _check_number(stage_a, key, "project.maxwell_design.inputs.A", errors, positive=True)

    return errors


# ---------------------------------------------------------------------------
# Read-only resource / process probes (never launch or kill anything)
# ---------------------------------------------------------------------------


def _probe_memory() -> dict[str, Any]:
    result: dict[str, Any] = {"available_gib": None, "total_gib": None, "source": None, "error": None}
    if os.name == "nt":
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_uint32),
                    ("dwMemoryLoad", ctypes.c_uint32),
                    ("ullTotalPhys", ctypes.c_uint64),
                    ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64),
                    ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64),
                    ("ullAvailVirtual", ctypes.c_uint64),
                    ("ullAvailExtendedVirtual", ctypes.c_uint64),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                result.update(
                    available_gib=stat.ullAvailPhys / float(2**30),
                    total_gib=stat.ullTotalPhys / float(2**30),
                    source="GlobalMemoryStatusEx",
                )
                return result
            result["error"] = "GlobalMemoryStatusEx returned 0"
        except Exception as exc:  # pragma: no cover - platform dependent
            result["error"] = f"{type(exc).__name__}: {exc}"
        return result
    try:
        pages = os.sysconf("SC_AVPHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        total_pages = os.sysconf("SC_PHYS_PAGES")
        result.update(
            available_gib=pages * page_size / float(2**30),
            total_gib=total_pages * page_size / float(2**30),
            source="sysconf",
        )
    except Exception as exc:  # pragma: no cover - platform dependent
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def _probe_disk(path: str | Path) -> dict[str, Any]:
    target = Path(path)
    while not target.exists() and target != target.parent:
        target = target.parent
    usage = shutil.disk_usage(str(target))
    return {
        "path": str(target),
        "free_gib": usage.free / float(2**30),
        "total_gib": usage.total / float(2**30),
    }


def _probe_processes(process_names: Sequence[str] = MONITORED_PROCESS_NAMES) -> dict[str, Any]:
    """Read-only process presence probe; never spawns subprocess or signals processes."""
    names = [str(name) for name in process_names]
    lowered = {name.lower() for name in names}
    result: dict[str, Any] = {
        "probe_available": False,
        "source": None,
        "checked_names": names,
        "running": [],
        "error": None,
    }
    try:
        import psutil  # type: ignore

        found: list[dict[str, Any]] = []
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                info = proc.info
                name = info.get("name") or ""
                if name.lower() in lowered:
                    found.append({"name": name, "pid": int(info.get("pid") or 0)})
            except Exception:
                continue
        found.sort(key=lambda item: (item["name"].lower(), item["pid"]))
        result.update(probe_available=True, source="psutil", running=found)
        return result
    except Exception:
        pass
    if os.name == "nt":
        try:
            from ctypes import wintypes

            class PROCESSENTRY32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260),
                ]

            kernel32 = ctypes.windll.kernel32
            kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
            kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            kernel32.Process32FirstW.restype = wintypes.BOOL
            kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            kernel32.Process32NextW.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            snap = kernel32.CreateToolhelp32Snapshot(2, 0)
            invalid = ctypes.c_void_p(-1).value
            if not snap or snap == invalid:
                raise OSError("CreateToolhelp32Snapshot failed")
            found = []
            try:
                entry = PROCESSENTRY32W()
                entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
                while ok:
                    name = str(entry.szExeFile)
                    if name.lower() in lowered:
                        found.append({"name": name, "pid": int(entry.th32ProcessID)})
                    ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
            finally:
                kernel32.CloseHandle(snap)
            found.sort(key=lambda item: (item["name"].lower(), item["pid"]))
            result.update(probe_available=True, source="ctypes_toolhelp32", running=found)
            return result
        except Exception as exc:  # pragma: no cover - platform dependent
            result["error"] = f"{type(exc).__name__}: {exc}"
    elif Path("/proc").is_dir():
        try:
            found = []
            for entry in Path("/proc").iterdir():
                if not entry.name.isdigit():
                    continue
                comm = entry / "comm"
                try:
                    name = comm.read_text(encoding="utf-8", errors="ignore").strip()
                except OSError:
                    continue
                if name.lower() in lowered:
                    found.append({"name": name, "pid": int(entry.name)})
            found.sort(key=lambda item: (item["name"].lower(), item["pid"]))
            result.update(probe_available=True, source="procfs", running=found)
            return result
        except Exception as exc:  # pragma: no cover - platform dependent
            result["error"] = f"{type(exc).__name__}: {exc}"
    return result


# ---------------------------------------------------------------------------
# Project profile & input resolution
# ---------------------------------------------------------------------------


def _project_id(project: Mapping[str, Any]) -> str:
    for key in ("id", "project_id", "name"):
        value = project.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "<unnamed-project>"


def _resolve_profile(project: Mapping[str, Any]) -> dict[str, Any]:
    winding = project.get("winding") if isinstance(project.get("winding"), Mapping) else {}
    raw_count = winding.get("layer_count") if "layer_count" in winding else winding.get("layers")
    count, seq_from_count, _ = _sequence_from_layers_value(raw_count)
    seq = None
    if "layer_sequence" in winding and winding.get("layer_sequence") is not None:
        _, seq = _sequence_from_value(winding.get("layer_sequence"), "winding.layer_sequence", [])
    elif "sequence" in winding and winding.get("sequence") is not None:
        _, seq = _sequence_from_value(winding.get("sequence"), "winding.sequence", [])
    if seq is None:
        seq = seq_from_count
    if count is None and seq is not None:
        count = len(seq)
    warnings: list[str] = []
    if count == 4 and seq is None:
        seq = "SPPS"
        warnings.append("layer_sequence: 4-layer winding without explicit sequence -> assumed SPPS")

    md = project.get("maxwell_design") if isinstance(project.get("maxwell_design"), Mapping) else {}
    ident_parts = [
        str(project.get(k) or "") for k in ("id", "project_id", "name", "description", "study_status", "reference", "scenario")
    ]
    ident_parts.append(str(md.get("scenario") or ""))
    ident_parts.append(str(md.get("reference") or ""))
    ident = " ".join(ident_parts).lower()
    is_6kw = bool(re.search(r"6\s*kw|6000\s*w|matrix6k|six_kw", ident)) or str(md.get("scenario") or "").lower() in ("6kw", "6kw_8layer", "matrix6k")
    is_16k5 = bool(re.search(r"16\.5\s*kw|16k5|16\.5kw|16500|group16k5", ident)) or str(md.get("scenario") or "").lower() in ("16k5", "16.5kw", "group16k5")
    candidate_flag = bool(md.get("candidate") is True) or str(project.get("study_status") or "").upper() in ("CANDIDATE", "CANDIDATE_ONLY")

    is_spss_4layer = count == 4 and seq == "SPPS"
    if count == 6:
        ext_class = "6L_EXTENSION"
    elif count == 8:
        ext_class = "8L_6KW_REFERENCE_EXTENSION" if is_6kw else "8L_EXTENSION"
    elif count == 16:
        ext_class = "16L_SPPSx4_CANDIDATE_16K5" if (is_16k5 or candidate_flag) else "16L_EXTENSION"
    elif is_spss_4layer:
        ext_class = "4L_SPPS"
    else:
        ext_class = "UNSPECIFIED"
    profile = {
        "project_id": _project_id(project),
        "name": str(project.get("name") or ""),
        "topology": project.get("topology"),
        "study_status": project.get("study_status"),
        "winding_layer_count": count,
        "layer_sequence": seq,
        "is_spss_4layer": is_spss_4layer,
        "is_6layer_extension": count == 6,
        "is_8layer_extension": count == 8,
        "is_16layer_extension": count == 16,
        "is_6kw_reference": is_6kw,
        "is_16k5_candidate": bool(is_16k5 or (count == 16 and candidate_flag)),
        "candidate_only": bool(is_16k5 or candidate_flag),
        "extension_class": ext_class,
        "warnings": warnings,
    }
    return profile


def _load_baseline_winding(root: Path) -> dict[str, Any]:
    exists, data, sha, error = _load_json_file(root / REL_BASELINE_WINDING)
    return {
        "relpath": REL_BASELINE_WINDING,
        "exists": bool(exists and isinstance(data, Mapping)),
        "sha256": sha,
        "data": data if isinstance(data, Mapping) else None,
        "error": error,
    }


def _load_v018_stage_a(root: Path) -> dict[str, Any]:
    exists, data, sha, error = _load_json_file(root / REL_V018_PLAN)
    stage_a = None
    if isinstance(data, Mapping):
        try:
            draft = data["geometry_port_specs"]["stage_a"]["geometry_parameter_draft"]
            if isinstance(draft, Mapping):
                stage_a = draft
        except Exception:
            stage_a = None
    return {"relpath": REL_V018_PLAN, "exists": exists, "sha256": sha, "data": data if isinstance(data, Mapping) else None, "stage_a_draft": stage_a, "error": error}


def _resolve_excitation(project: Mapping[str, Any], *, mode: str, baseline: Mapping[str, Any] | None, stack_layer_names: Sequence[str]) -> dict[str, Any]:
    """Resolve frequency / port currents for a stage.

    mode = "project_required" -> project excitation fields are mandatory.
    mode = "spps_baseline_reference" -> use EXPERIMENT-020 SPPS port phasors and 100 kHz.
    """
    if mode == "spps_baseline_reference":
        base = baseline.get("data") if isinstance(baseline, Mapping) and isinstance(baseline.get("data"), Mapping) else None
        if not base:
            return {
                "mode": mode, "complete": False, "frequency_hz": None, "ports": {},
                "layer_currents_signed_rms_a": {}, "phasors": {"I_P": SPPS_BASELINE_PORTS["I_P"], "I_S": SPPS_BASELINE_PORTS["I_S"]},
                "missing": ["baseline:projects/EXPERIMENT-020/winding.json"],
                "warnings": [], "sources": {},
                "notes": "canonical 4L SPPS reference requires projects/EXPERIMENT-020/winding.json",
            }
        hz = float(base["frequency_hz"])
        ip = complex(float(base["primary_load_rms_a"]), -float(base["magnetizing_rms_a"]))
        isec = complex(-2.0 * float(base["primary_load_rms_a"]), 0.0)
        ports = {
            "I_P": {"re_a": ip.real, "im_a": ip.imag, "rms_magnitude_a": abs(ip), "phase_deg": math.degrees(math.atan2(ip.imag, ip.real)), "source": REL_BASELINE_WINDING},
            "I_S": {"re_a": isec.real, "im_a": isec.imag, "rms_magnitude_a": abs(isec), "phase_deg": math.degrees(math.atan2(isec.imag, isec.real)), "source": REL_BASELINE_WINDING},
        }
        layer_currents: dict[str, float] = {}
        for name in stack_layer_names:
            side = name[0].upper()
            if side == "P":
                layer_currents[name] = abs(ip)
            else:
                layer_currents[name] = abs(isec) / 2.0  # two parallel S layers (existing SPPS topology)
        return {
            "mode": mode, "complete": True, "frequency_hz": hz, "ports": ports,
            "phasors": {"I_P": SPPS_BASELINE_PORTS["I_P"], "I_S": SPPS_BASELINE_PORTS["I_S"]},
            "layer_currents_signed_rms_a": layer_currents,
            "missing": [], "warnings": [],
            "sources": {"frequency_hz": REL_BASELINE_WINDING, "port_currents": REL_BASELINE_WINDING},
            "notes": "Steady-state RMS phasors from existing SPPS model: I_P = 1.0 - j0.25 A rms, I_S = -2.0 A rms at 100 kHz; P layers carry I_P, two parallel S layers split I_S/2.",
            "amp_turn": {"primary_turns": 2, "secondary_turns": 1, "primary_current_rms_a": abs(ip), "secondary_current_rms_a": abs(isec), "primary_amp_turns": 2 * abs(ip), "secondary_amp_turns": 1 * abs(isec)},
        }

    w = project.get("winding") if isinstance(project.get("winding"), Mapping) else {}
    missing: list[str] = []
    warnings: list[str] = []
    sources: dict[str, str] = {}
    hz = None
    candidates = []
    for key, value in (("project.frequency_hz", project.get("frequency_hz")), ("project.switching_frequency_hz", project.get("switching_frequency_hz")), ("project.winding.frequency_hz", w.get("frequency_hz"))):
        if value is not None and _is_number(value) and float(value) > 0:
            candidates.append((key, float(value)))
    if candidates:
        hz = candidates[0][1]
        sources["frequency_hz"] = candidates[0][0]
        if len({round(v, 6) for _, v in candidates}) > 1:
            warnings.append("project frequency fields disagree: " + ", ".join(f"{k}={v}" for k, v in candidates) + f"; using {candidates[0][0]}")
    else:
        missing.append("excitation.frequency_hz")

    primary = float(w["primary_current_rms_a"]) if _is_number(w.get("primary_current_rms_a")) and float(w["primary_current_rms_a"]) > 0 else None
    secondary = float(w["secondary_current_rms_a"]) if _is_number(w.get("secondary_current_rms_a")) and float(w["secondary_current_rms_a"]) > 0 else None
    if primary is not None:
        sources["primary_current_rms_a"] = "project.winding.primary_current_rms_a"
    if secondary is not None:
        sources["secondary_current_rms_a"] = "project.winding.secondary_current_rms_a"
    layer_map = w.get("layer_currents_a") if isinstance(w.get("layer_currents_a"), Mapping) else {}
    direction_map = w.get("current_direction") if isinstance(w.get("current_direction"), Mapping) else {}
    p_layers = [n for n in stack_layer_names if n.upper().startswith("P")]
    s_layers = [n for n in stack_layer_names if n.upper().startswith("S")]
    if primary is None and any(name in layer_map for name in p_layers):
        primary_vals = [abs(float(layer_map[name])) * int(w.get("parallel_primary", 1) or 1) for name in p_layers if name in layer_map and _is_number(layer_map[name])]
        if primary_vals:
            primary = max(primary_vals)
            sources["primary_current_rms_a"] = "derived from project.winding.layer_currents_a (P layers x parallel_primary)"
    if secondary is None and any(name in layer_map for name in s_layers):
        n_par_s = int(w.get("parallel_secondary", len(s_layers)) or len(s_layers))
        secondary_vals = [abs(float(layer_map[name])) * n_par_s for name in s_layers if name in layer_map and _is_number(layer_map[name])]
        if secondary_vals:
            secondary = max(secondary_vals)
            sources["secondary_current_rms_a"] = "derived from project.winding.layer_currents_a (S layers x parallel_secondary)"
    if primary is None:
        missing.append("excitation.primary_current_rms_a")
    if secondary is None:
        missing.append("excitation.secondary_current_rms_a")

    ports: dict[str, Any] = {}
    if primary is not None and secondary is not None:
        ports = {
            "I_P": {"rms_a": primary, "phase_deg": 0.0, "source": sources.get("primary_current_rms_a"), "convention": "RMS magnitude; phase 0 deg reference (planning assumption)"},
            "I_S": {"rms_a": secondary, "phase_deg": 180.0, "source": sources.get("secondary_current_rms_a"), "convention": "RMS magnitude; anti-phase 180 deg opposing MMF (planning assumption; magnetizing current not specified)"},
        }
    layer_signed: dict[str, float] = {}
    if primary is not None and secondary is not None:
        n_par_p = int(w.get("parallel_primary", 1) or 1)
        n_par_s = int(w.get("parallel_secondary", len(s_layers)) or len(s_layers))
        for name in stack_layer_names:
            side = name[0].upper()
            sign = float(direction_map.get(name, 1.0 if side == "P" else -1.0))
            if name in layer_map and _is_number(layer_map[name]):
                mag = abs(float(layer_map[name]))
                src = f"project.winding.layer_currents_a.{name}"
            elif side == "P":
                mag = primary / max(n_par_p, 1)
                src = "derived: primary_current_rms_a / parallel_primary"
            else:
                mag = secondary / max(n_par_s, 1)
                src = "derived: secondary_current_rms_a / parallel_secondary"
            layer_signed[name] = sign * mag
            sources[f"layer_current.{name}"] = src

    if project.get("design_schema") == "PM-V1-R2":
        for side, names in (("P", p_layers), ("S", s_layers)):
            if not names or any(name not in layer_map or name not in direction_map for name in names):
                missing.append(f"excitation.{side} needs explicit RMS and direction on each layer")
                continue
            signs = {direction_map[name] for name in names}
            if len(signs) != 1:
                missing.append(f"excitation.{side} requires consistent polarity on connected layers")
            elif ports:
                port = ports[f"I_{side}"]
                port["phase_deg"] = 0.0 if signs == {1} else 180.0
                port["convention"] = "RMS magnitude; reference sign from winding.current_direction"
    primary_turns = w.get("primary_turns_total", w.get("primary_turns"))
    secondary_turns = w.get("secondary_turns_total", w.get("secondary_turns"))
    amp_turn = None
    if primary is not None and secondary is not None and _is_number(primary_turns) and _is_number(secondary_turns) and primary_turns > 0 and secondary_turns > 0:
        pt = float(primary_turns) * primary
        st = float(secondary_turns) * secondary
        denom = max(pt, st, 1e-30)
        frac = abs(pt - st) / denom
        amp_turn = {
            "primary_turns": float(primary_turns), "secondary_turns": float(secondary_turns),
            "primary_amp_turns": pt, "secondary_amp_turns": st,
            "relative_imbalance": frac, "balanced_within_2pct": frac <= 0.02,
            "note": "Np*Ip vs Ns*Is from declared RMS magnitudes; magnetizing current component not decomposed",
        }
        if frac > 0.02:
            warnings.append(f"ampere-turn mismatch: Np*Ip={pt:.4g} A-turns vs Ns*Is={st:.4g} A-turns ({frac*100:.2f}% relative); declared RMS currents are not exactly MMF-balanced (magnetizing current not specified)")

    return {
        "mode": mode,
        "complete": not missing,
        "frequency_hz": hz,
        "ports": ports,
        "phasors": None,
        "layer_currents_signed_rms_a": layer_signed,
        "amp_turn": amp_turn,
        "missing": missing,
        "warnings": warnings,
        "sources": sources,
        "revision_fields": {k: project.get(k) for k in ("frequency_hz", "switching_frequency_hz", "output_power_w", "output_voltage_v", "input_voltage_v") if project.get(k) is not None},
    }


def _resolve_winding_geometry(project: Mapping[str, Any], baseline: Mapping[str, Any], profile: Mapping[str, Any]) -> dict[str, Any]:
    w = project.get("winding") if isinstance(project.get("winding"), Mapping) else {}
    vias = project.get("vias") or {}
    resolved = project.get("design_schema") == "PM-V1-R2"
    wg = w.get("geometry") if isinstance(w.get("geometry"), Mapping) else {}
    base = baseline.get("data") if isinstance(baseline, Mapping) and isinstance(baseline.get("data"), Mapping) else None
    missing: list[str] = []
    warnings: list[str] = []
    sources: dict[str, str] = {}

    def dielectric_thickness() -> float | None:
        keys = ("dielectric_thickness_m", "layer_spacing_m", "interlayer_dielectric_m", "insulation_to_next_m")
        for name in ("pcb_geometry", "geometry"):
            group = project.get(name)
            if isinstance(group, Mapping):
                for key in keys:
                    if group.get(key) is not None:
                        val = group[key]
                        if not _is_number(val) or val <= 0:
                            missing.append(f"{name}.{key} must be a positive length")
                            return None
                        sources["dielectric_m"] = f"project.{name}.{key}"
                        return float(val)
        # The archived EXPERIMENT-020 reference has a different stack from Studio.
        if project and not any(src.get(k) is not None for k in (*keys, "dielectric_m") for src in (w, wg)):
            sources["dielectric_m"] = "pcb_geometry._DEFAULT_DIELECTRIC (Studio assumption)"
            return 0.20e-3
        return pick("dielectric_m", (*keys, "dielectric_m"))

    def pick(canonical: str, keys: Sequence[str], *, positive: bool = True, nonnegative: bool = False, allow_zero: bool = False) -> float | None:
        via_key = {"via_bore_m": "finished_diameter_m", "via_plating_m": "plating_m"}.get(canonical)
        if via_key and vias.get(via_key) is not None:
            sources[canonical] = f"project.vias.{via_key}"
            return float(vias[via_key])
        if resolved and (via_key or (canonical == "foil_m" and w.get("foil_thickness_m") is None)):
            missing.append(f"vias.{via_key}" if via_key else "winding.foil_thickness_m")
            return None
        for key in keys:
            for container, label in ((w, "project.winding"), (wg, "project.winding.geometry")):
                if key in container and container[key] is not None and _is_number(container[key]):
                    number = float(container[key])
                    if (positive and number > 0) or (nonnegative and number >= 0) or allow_zero:
                        sources[canonical] = f"{label}.{key}"
                        return number
        if base is not None and canonical in base and _is_number(base.get(canonical)):
            number = float(base[canonical])
            if (positive and number > 0) or (nonnegative and number >= 0) or allow_zero:
                sources[canonical] = f"baseline:{REL_BASELINE_WINDING}.{canonical}"
                return number
        missing.append(f"winding.{canonical}")
        return None

    dims = {
        "outer_x_m": pick("outer_x_m", ("outer_x_m",)),
        "outer_y_m": pick("outer_y_m", ("outer_y_m",)),
        "bore_x_m": pick("bore_x_m", ("bore_x_m",)),
        "bore_y_m": pick("bore_y_m", ("bore_y_m",)),
        "foil_m": pick("foil_m", ("foil_thickness_m", "foil_m")),
        "dielectric_m": dielectric_thickness(),
        "dielectric_er": pick("dielectric_er", ("dielectric_er",)),
        "via_bore_m": pick("via_bore_m", ("via_bore_m",)),
        "via_plating_m": pick("via_plating_m", ("via_plating_m",)),
        "slot_m": pick("slot_m", ("slot_m",)),
        "lead_extension_m": pick("lead_extension_m", ("lead_extension_m",)),
        "clearance_m": pick("clearance_m", ("clearance_m",)),
        "return_leg_m": pick("return_leg_m", ("return_leg_m",)),
        "yoke_m": pick("yoke_m", ("yoke_m",)),
        "window_height_m": pick("window_height_m", ("window_height_m",)),
    }
    if missing:
        return {"complete": False, "missing": missing, "warnings": warnings, "sources": sources, "dimensions": dims, "layer_stack": [], "geometry_basis": "INCOMPLETE"}

    n = profile.get("winding_layer_count") or 4
    seq = profile.get("layer_sequence") or "SPPS"
    if len(seq) != n:
        seq = (seq * ((n // len(seq)) + 1))[:n] if seq else "SPPS"[:n]
    foil = dims["foil_m"]
    diel = dims["dielectric_m"]
    pitch = foil + diel
    stack = []
    for idx, token in enumerate(seq):
        name = f"{token}{seq[: idx + 1].count(token)}"
        z_center = ((n - 1) / 2.0 - idx) * pitch
        stack.append({
            "order": idx + 1,
            "name": name,
            "side": token,
            "z_center_m": z_center,
            "z_min_m": z_center - foil / 2.0,
            "z_max_m": z_center + foil / 2.0,
        })
    stack_height = n * foil + (n - 1) * diel
    dims["stack_height_m"] = stack_height
    dims["layer_pitch_m"] = pitch
    dims["turn_stack_layer_count"] = n
    dims["layer_sequence"] = seq
    for name, key in (("primary_vias_per_transition", "primary_count"), ("secondary_vias_total", "count"), ("via_pitch_m", "pitch_m")):
        if vias.get(key) is not None:
            dims[name] = vias[key]
            sources[name] = f"project.vias.{key}"
        elif resolved:
            missing.append(f"vias.{key}")
    if resolved and (vias.get("length_m") is None or not math.isclose(vias["length_m"], stack_height, abs_tol=1e-12)):
        missing.append("vias.length_m must match the generated stack height")
    if not resolved and vias.get("length_m") and not math.isclose(vias["length_m"], stack_height, abs_tol=1e-12):
        warnings.append("Legacy vias.length_m differs from PCB thickness; full PTH span follows the copper/dielectric stack.")

    # Geometry consistency warnings (explicit, never silently ignored).
    via_outer = dims["via_bore_m"] + 2.0 * dims["via_plating_m"]
    dims["via_outer_diameter_m"] = via_outer
    limit = min(dims["lead_extension_m"] / 2.0, dims["outer_x_m"] / 4.0, (dims["outer_y_m"] - dims["bore_y_m"]) / 2.0)
    if not resolved and via_outer >= limit:
        warnings.append(f"via outer diameter {via_outer*1e3:.3f} mm >= min lead/outer limit {limit*1e3:.3f} mm (SPPS geometry constraint)")
    offset = 0.15 * dims["bore_x_m"]
    if not resolved and (dims["slot_m"] + via_outer >= 2.0 * offset or offset + dims["slot_m"] / 2.0 >= dims["outer_x_m"] / 8.0):
        warnings.append("via/slot would intersect in SPPS layout constraint (explicit geometry review required)")
    window = dims["window_height_m"] * (1.0 if resolved else 2.0)
    if stack_height >= window:
        warnings.append(f"winding stack {stack_height*1e3:.3f} mm >= window {window*1e3:.3f} mm; core window must be enlarged")
    if dims["bore_x_m"] >= dims["outer_x_m"] or dims["bore_y_m"] >= dims["outer_y_m"]:
        warnings.append("winding bore >= outer footprint; geometry inconsistent")
    if n != 4:
        warnings.append(f"4-layer SPPS baseline dimensions parameterized to {n}-layer extension ({seq}); not a validated stackup")

    baseline_used = sorted(key for key, src in sources.items() if src.startswith("baseline:"))
    project_used = sorted(key for key, src in sources.items() if src.startswith("project."))
    geometry_basis = "PROJECT_OVERRIDE_PLUS_SPPS_BASELINE" if baseline_used and project_used else ("PROJECT_EXPLICIT" if not baseline_used else "SPPS_BASELINE")
    return {
        "complete": not missing,
        "missing": missing,
        "warnings": warnings,
        "sources": sources,
        "dimensions": dims,
        "layer_stack": stack,
        "geometry_basis": geometry_basis,
        "baseline_used_keys": baseline_used,
        "project_used_keys": project_used,
    }


def _resolve_core(project: Mapping[str, Any], winding_geom: Mapping[str, Any]) -> dict[str, Any]:
    core = project.get("core") if isinstance(project.get("core"), Mapping) else {}
    missing: list[str] = []
    warnings: list[str] = []
    material = core.get("material") or core.get("material_name")
    if not isinstance(material, str) or not material.strip():
        material = None
        missing.append("core.material")
    mu_r = float(core["mu_r"]) if _is_number(core.get("mu_r")) and float(core["mu_r"]) > 1.0 else None
    if mu_r is None:
        missing.append("core.mu_r")
    gap = float(core["gap_m"]) if _is_number(core.get("gap_m")) and float(core["gap_m"]) >= 0.0 else None
    if gap is None:
        missing.append("core.gap_m")
    ae = float(core["ae_m2"]) if _is_number(core.get("ae_m2")) and float(core["ae_m2"]) > 0 else None
    aw = float(core["aw_m2"]) if _is_number(core.get("aw_m2")) and float(core["aw_m2"]) > 0 else None
    le = float(core["le_m"]) if _is_number(core.get("le_m")) and float(core["le_m"]) > 0 else None
    ve = float(core["ve_m3"]) if _is_number(core.get("ve_m3")) and float(core["ve_m3"]) > 0 else None
    md = project.get("maxwell_design") if isinstance(project.get("maxwell_design"), Mapping) else {}
    inputs = md.get("inputs") if isinstance(md.get("inputs"), Mapping) else {}
    c_override = inputs.get("C") if isinstance(inputs.get("C"), Mapping) else {}
    core_override = c_override.get("core_geometry") if isinstance(c_override.get("core_geometry"), Mapping) else None
    if core_override is None:
        if ae is None:
            missing.append("core.ae_m2")
        if aw is None:
            missing.append("core.aw_m2")
    if not winding_geom.get("complete"):
        missing.extend(winding_geom.get("missing", []))

    # 3D core envelope (spps.py single gapped post with two yokes and two shared return legs).
    envelope = None
    if winding_geom.get("complete"):
        d = winding_geom["dimensions"]
        if core_override is not None:
            required = ("outer_x_m", "outer_y_m", "center_leg_x_m", "center_leg_y_m", "return_leg_x_m", "return_leg_y_m", "yoke_m", "window_height_m")
            ok = all(_is_number(core_override.get(k)) and float(core_override[k]) > 0 for k in required) and _is_number(core_override.get("gap_m")) and float(core_override["gap_m"]) >= 0
            if ok:
                gap_eff = float(core_override["gap_m"])
                envelope = {
                    "shape": "EXPLICIT_PROJECT_CORE_GEOMETRY_OVERRIDE",
                    "outer_x_m": float(core_override["outer_x_m"]),
                    "outer_y_m": float(core_override["outer_y_m"]),
                    "center_leg_x_m": float(core_override["center_leg_x_m"]),
                    "center_leg_y_m": float(core_override["center_leg_y_m"]),
                    "return_leg_x_m": float(core_override["return_leg_x_m"]),
                    "return_leg_y_m": float(core_override["return_leg_y_m"]),
                    "yoke_m": float(core_override["yoke_m"]),
                    "window_height_m": float(core_override["window_height_m"]),
                    "gap_m": gap_eff,
                    "source": "project.maxwell_design.inputs.C.core_geometry",
                }
            else:
                warnings.append("project.maxwell_design.inputs.C.core_geometry incomplete/invalid; falling back to SPPS baseline envelope")
        if envelope is None:
            shoulder = 2.0 * (d["return_leg_m"] + d["clearance_m"])
            gap_eff = gap if gap is not None else 0.0
            envelope = {
                "shape": "SPPS_SINGLE_GAPPED_POST_TEACHING_ENVELOPE (spps.py layout: 2 yokes + 2 shared return legs + 1 centre post)",
                "outer_x_m": d["outer_x_m"] + shoulder,
                "outer_y_m": d["outer_y_m"] + shoulder,
                "center_leg_x_m": d["bore_x_m"] - 2.0 * d["clearance_m"],
                "center_leg_y_m": d["bore_y_m"] - 2.0 * d["clearance_m"],
                "return_leg_x_m": d["return_leg_m"],
                "return_leg_y_m": d["outer_y_m"] + shoulder,
                "yoke_m": d["yoke_m"],
                "window_height_m": d["window_height_m"],
                "gap_m": gap_eff,
                "source": "derived from winding geometry (SPPS baseline physical layout)",
            }
        if envelope["center_leg_x_m"] <= 0 or envelope["center_leg_y_m"] <= 0:
            warnings.append("derived centre post cross-section <= 0; bore/clearance inconsistent")
        gap_eff = envelope["gap_m"]
        # PM020's native builder uses the full window. Historical Studio v1
        # preview-only projects used a half-window input with the same name.
        resolved = project.get("design_schema") == "PM-V1-R2"
        h = envelope["window_height_m"] / (2 if resolved else 1)
        d_yoke = envelope["yoke_m"]
        envelope.update({
            "window_height_convention": "full" if resolved else "legacy_half",
            "window_half_height_m": h,
            "yoke_z_ranges_m": [[h, h + d_yoke], [-(h + d_yoke), -h]],
            "centre_post_z_ranges_m": [[gap_eff / 2.0, h], [-h, -gap_eff / 2.0]],
            "gap_z_range_m": [-gap_eff / 2.0, gap_eff / 2.0],
            "return_leg_z_range_m": [-h, h],
            "total_height_m": 2.0 * (h + d_yoke),
            "centre_post_area_m2": envelope["center_leg_x_m"] * envelope["center_leg_y_m"],
            "outer_leg_band_m": envelope["return_leg_x_m"],
            "gap_material": "vacuum",
            "winding_stack_height_m": winding_geom["dimensions"]["stack_height_m"],
        })
        if gap_eff >= 2 * h:
            warnings.append("core gap >= window_height: invalid centre post")
        if ae is not None and envelope.get("centre_post_area_m2"):
            area = envelope["centre_post_area_m2"]
            rel = abs(area - ae) / max(area, ae)
            envelope["declared_project_ae_m2"] = ae
            envelope["ae_cross_check"] = {
                "geometry_center_post_area_m2": area,
                "project_declared_ae_m2": ae,
                "relative_difference": rel,
                "consistent": rel <= 0.10,
                "note": "project core.ae_m2/le_m/ve_m3/aw_m2 are scalar design data; 3D FE geometry uses explicit core_geometry override or the SPPS teaching envelope",
            }
            if rel > 0.10:
                warnings.append(
                    f"core scalar mismatch: project core.ae_m2={ae*1e6:.3f} mm^2 vs 3D envelope centre-post area={area*1e6:.3f} mm^2 ({rel*100:.1f}% difference); provide explicit 3D core drawing / maxwell_design.inputs.C.core_geometry before any live build"
                )

    steinmetz = core.get("steinmetz") if isinstance(core.get("steinmetz"), Mapping) else None
    card_validated = core.get("material_card_validated") is True
    if steinmetz is not None and all(_is_number(steinmetz.get(k)) for k in ("k", "alpha", "beta", "f_min_hz", "f_max_hz")):
        loss_model = {
            "model": "steinmetz",
            "coefficients": {
                "k": float(steinmetz["k"]), "alpha": float(steinmetz["alpha"]), "beta": float(steinmetz["beta"]),
                "f_min_hz": float(steinmetz["f_min_hz"]), "f_max_hz": float(steinmetz["f_max_hz"]),
                "k_unit": steinmetz.get("k_unit", "unspecified"),
                "source": steinmetz.get("source"),
            },
            "status": "PROJECT_CURVE_VALIDATED" if card_validated else "PROJECT_CURVE_PENDING_REVIEW",
        }
        core_loss_readiness = "PLANNED_WITH_PROJECT_CURVE_PENDING_REVIEW" if not card_validated else "PLANNED"
        if not card_validated:
            warnings.append("project core.steinmetz curve supplied but not marked material_card_validated=true; requires provenance/validity review before any core-loss run")
    else:
        loss_model = {
            "model": None,
            "coefficients": None,
            "status": "REQUIRES_VALIDATED_MATERIAL_CARD",
            "required_fields": [
                "material name + vendor/datasheet revision",
                "mu_i or full B-H curve, B_sat(T)",
                "electrical conductivity / lamination homogenization for eddy-core-loss",
                "Steinmetz or CoreLoss coefficients with frequency/flux/temperature validity",
                "provenance + source hash + engineer sign-off",
            ],
        }
        core_loss_readiness = "BLOCKED_REQUIRES_MATERIAL_CARD"

    return {
        "complete": not missing,
        "missing": missing,
        "warnings": warnings,
        "material": material,
        "mu_r": mu_r,
        "gap_m": gap,
        "temperature_c": core.get("temperature_c") if _is_number(core.get("temperature_c")) else (core.get("temp_c") if _is_number(core.get("temp_c")) else None),
        "data_status": core.get("data_status") or "UNSPECIFIED",
        "source": core.get("source"),
        "declared": {"ae_m2": ae, "aw_m2": aw, "le_m": le, "ve_m3": ve, "bmax_t": float(core["bmax_t"]) if _is_number(core.get("bmax_t")) else None},
        "envelope": envelope,
        "loss_model": loss_model,
        "core_loss_readiness": core_loss_readiness,
        "material_card_validated": bool(card_validated),
    }


# ---------------------------------------------------------------------------
# Solver-by-quantity builder & shared snippets
# ---------------------------------------------------------------------------


def _solver_by_quantity(stage: str, ctx: Mapping[str, Any]) -> dict[str, Any]:
    status = ctx["status"]
    has_core = stage in ("C", "D", "E", "F")
    design_only = status == "DESIGN_ONLY"
    blocked = status == "BLOCKED"
    freq = ctx.get("frequency_hz")
    core_ready = ctx.get("core_loss_readiness", "BLOCKED_REQUIRES_MATERIAL_CARD")
    notes_common = "PLANNED ONLY: no Maxwell/AEDT session launched, no solve executed."

    def readiness(default: str) -> str:
        if blocked:
            return "BLOCKED_INPUTS"
        if design_only:
            return "DESIGN_ONLY"
        return default

    dc = {
        "needed": True,
        "quantity": "dc_resistance_conduction_loss",
        "solver": "Maxwell 3D DC Conduction",
        "solver_family": "Maxwell 3D",
        "solution_type": "DC Conduction",
        "aedt_setup_template": "DCConduction",
        "readiness": readiness("PLANNED"),
        "executed": False,
        "priority": "primary_for_Rdc",
        "assumptions": list(SOLVER_BY_QUANTITY["dc_resistance_conduction_loss"]["assumptions"]),
        "outputs": ["R_dc (ohm)", "P_ohmic (W)", "terminal DC voltage drop (V)"],
        "notes": "DC resistance / conduction loss MUST use DC Conduction; not interchangeable with EddyCurrent SolidLoss. " + notes_common,
    }
    inductance = {
        "needed": stage != "A",
        "quantity": "inductance_matrix_coupling",
        "solver": "Maxwell 3D EddyCurrent (low-frequency AC Magnetic) or Magnetostatic",
        "solver_family": "Maxwell 3D",
        "solution_type": "EddyCurrent",
        "alternative_solution_type": "Magnetostatic",
        "planned_frequency_policy": "low-frequency quasi-DC EddyCurrent (e.g. 100 Hz-1 kHz) under linear lossless core, or explicit Magnetostatic for pure L matrix; operating-frequency matrix with eddy currents only if stated in assumptions",
        "planned_frequency_hz": (100.0 if stage in ("B", "C") else None) if stage != "A" else None,
        "readiness": "NOT_REQUIRED_FOR_STAGE_A" if stage == "A" else readiness("PLANNED"),
        "executed": False,
        "priority": "not_required" if stage == "A" else "primary_for_Lm_Lsc_k",
        "assumptions": list(SOLVER_BY_QUANTITY["inductance_matrix_coupling"]["assumptions"]),
        "outputs": ["L matrix (H)", "Lm / 2M (H)", "Lsc / leakage (H)", "k coupling", "port V/I phasors"],
        "notes": (
            "Stage A is a termination coupon, not a transformer winding: inductance matrix is not a stage-A target. "
            if stage == "A" else
            "Existing executed SPPS used EddyCurrent 100 kHz linear lossless core + MatrixACMagnetic; V0.1.7 low-frequency anchor used 100 Hz/1 kHz EddyCurrent (quasi-DC, not DC Conduction). Magnetostatic is an explicit-interface alternative only. " + notes_common
        ),
    }
    ac = {
        "needed": True,
        "quantity": "ac_winding_loss_skin_proximity",
        "solver": "Maxwell 3D EddyCurrent (AC Magnetic)",
        "solver_family": "Maxwell 3D",
        "solution_type": "EddyCurrent",
        "frequency_hz": freq,
        "readiness": readiness("PLANNED"),
        "executed": False,
        "priority": "primary_for_Rac_Pcu",
        "assumptions": list(SOLVER_BY_QUANTITY["ac_winding_loss_skin_proximity"]["assumptions"]),
        "outputs": ["R_ac / SolidLoss (W)", "per-body or per-layer SolidLoss (W)", "J field / current sharing"],
        "notes": "Frequency-domain EddyCurrent for skin/proximity AC copper loss. " + notes_common,
    }
    if not has_core:
        core = {
            "needed": False,
            "quantity": "core_loss",
            "solver": "NOT_APPLICABLE_NO_MAGNETIC_CORE (if a core is added: validated material CoreLoss/Steinmetz curve or AC-loss post-processing required; never copper SolidLoss)",
            "solver_family": "Maxwell 3D",
            "solution_type": None,
            "readiness": "NOT_REQUIRED",
            "executed": False,
            "priority": "not_required",
            "same_solver_as_copper_loss": False,
            "requires": list(SOLVER_BY_QUANTITY["core_loss"]["requires"]),
            "assumptions": ["Stage A/B model has no magnetic core; core loss is not a target."],
            "outputs": [],
            "notes": "No core in stage A/B. If a core is added, core loss requires a validated material curve/CoreLoss model or Steinmetz post-processing, NOT the copper SolidLoss result.",
        }
    else:
        core_rd = "DESIGN_ONLY_MISSING_MATERIAL_CARD" if design_only else ("BLOCKED_INPUTS" if blocked else core_ready)
        core = {
            "needed": True,
            "quantity": "core_loss",
            "solver": SOLVER_BY_QUANTITY["core_loss"]["solver"],
            "solver_family": "Maxwell 3D",
            "solution_type": SOLVER_BY_QUANTITY["core_loss"]["solution_type"],
            "readiness": core_rd,
            "executed": False,
            "priority": "required_but_blocked_until_material_card",
            "same_solver_as_copper_loss": False,
            "requires": list(SOLVER_BY_QUANTITY["core_loss"]["requires"]),
            "assumptions": list(SOLVER_BY_QUANTITY["core_loss"]["assumptions"]),
            "outputs": ["CoreLoss total (W)", "core loss density (W/m^3)", "core B field (T)"],
            "notes": "Core loss cannot be claimed from the copper EddyCurrent solve. Needs validated material loss model/curves (Steinmetz/CoreLoss) or AC loss post-processing; Magnetic Transient only when nonlinear/DC-bias/non-sinusoidal. Current stock projects provide NO validated material card.",
        }
    thermal = {
        "needed": True,
        "quantity": "local_hotspot_thermal",
        "solver": SOLVER_BY_QUANTITY["local_hotspot_thermal"]["solver"],
        "solver_family": "Thermal (non-Maxwell)",
        "solution_type": "Thermal (non-Maxwell)",
        "maxwell_solver": False,
        "readiness": "OUT_OF_SCOPE_SEPARATE_THERMAL_MODULE",
        "executed": False,
        "priority": "separate_module_required",
        "assumptions": list(SOLVER_BY_QUANTITY["local_hotspot_thermal"]["assumptions"]),
        "inputs_from_maxwell": list(SOLVER_BY_QUANTITY["local_hotspot_thermal"]["inputs_from_maxwell"]),
        "outputs": ["temperature rise / hotspot temperature (K) — belongs to thermal module"],
        "notes": "Local hotspot and temperature rise are NOT Maxwell electromagnetic solves; use a separate thermal module fed by per-body loss density maps.",
    }
    return {
        "dc_resistance_conduction_loss": dc,
        "inductance_matrix_coupling": inductance,
        "ac_winding_loss_skin_proximity": ac,
        "core_loss": core,
        "local_hotspot_thermal": thermal,
    }


def _static_preflight(stage: str, *, input_status: str, status: str, checks: list[dict[str, Any]], missing: list[str], blocking: list[str]) -> dict[str, Any]:
    return {
        "stage": stage,
        "input_status": input_status,
        "static_status": status,
        "checks": checks,
        "missing_inputs": list(missing),
        "blocking": list(blocking),
        "memory_gate_gib": MEMORY_GATE_GIB[stage],
        "memory_gate_floor_gib": MEMORY_GATE_FLOOR_GIB,
        "disk_gate_gib": DISK_GATE_GIB,
        "monitored_process_names": list(MONITORED_PROCESS_NAMES),
        "live_checks_required": ["preflight_maxwell_design"],
        "live_resources_checked": False,
        "solver_launched": False,
        "executed": False,
        "note": "Static input preflight only. Live memory/disk/AEDT-process/file checks are performed by preflight_maxwell_design(); this module never launches a solver.",
    }


def _extraction_targets(stage: str, ctx: Mapping[str, Any]) -> list[dict[str, Any]]:
    targets: list[dict[str, Any]] = []
    freq = ctx.get("frequency_hz")
    has_core = stage in ("C", "D", "E", "F")

    def add(quantity: str, unit: str, method: str, solver: str, *, readiness: str = "PLANNED_NOT_EXTRACTED", notes: str = "") -> None:
        targets.append({
            "quantity": quantity, "unit": unit, "method": method, "solver": solver,
            "status": readiness, "extracted": False, "executed": False, "notes": notes,
        })

    if stage == "A":
        add("R_dc (equivalent coupon resistance)", "ohm", "P_ohmic / I_dc^2 from DC Conduction", "Maxwell 3D DC Conduction", notes="requires the planned Stage A_DC1 DC Conduction case; existing PM020 terminal hz=0 groups provide real 2via coupon R_dc (bare/landed), V0.1.8 standalone simplified-2via DC attempt is BLOCKED")
        add("R_ac (equivalent coupon resistance)", "ohm", "R_ac = 2*SolidLoss/I_peak^2 (peak phasor)", "Maxwell 3D EddyCurrent")
        add("SolidLoss total and per-body split (top copper incl pads/barrels vs floating antipad plane)", "W", "raw .sd SolidLoss + per-object field calculator integration", "Maxwell 3D EddyCurrent", notes="per-object split API unverified")
        add("terminal currents / voltages / complex power + KCL + power balance", "A, V, W, var", "terminal faces / matrix exports; canonical terminal_evidence block", "Maxwell 3D EddyCurrent / DC Conduction", notes="V0.1.8 audit: existing summaries lack terminal evidence (INSUFFICIENT_TERMINAL_EVIDENCE)")
        add("current density J / B field grids", "A/m^2, T", "fields calculator grid export at 0/90 deg", "Maxwell 3D EddyCurrent")
        add("adaptive convergence + mesh statistics", "%, count", "Energy Error %, Delta Energy %, mesh element counts", "Maxwell 3D EddyCurrent / DC Conduction")
        add("local hotspot / temperature rise", "K", "NOT Maxwell — separate thermal module fed by loss density", "NOT Maxwell: separate thermal module", readiness="OUT_OF_SCOPE_SEPARATE_THERMAL_MODULE")
        return targets

    add("R_dc per port / DC conduction loss (optional lower-priority anchor)", "ohm, W", "DC Conduction R_dc = P/I^2", "Maxwell 3D DC Conduction", readiness="PLANNED_NOT_EXTRACTED", notes="optional anchor; not required for AC loss trend")
    add("port voltages / currents / complex power (2 ports: I_P, I_S)", "V, A, W, var", "MatrixACMagnetic / terminal exports", "Maxwell 3D EddyCurrent")
    add("L matrix / self & mutual / M / 2M / Lm", "H", "Im(Z)/omega from Matrix1 at low frequency or operating frequency under stated core assumption", "Maxwell 3D EddyCurrent (low frequency) or Magnetostatic")
    add("Lsc leakage inductance / k coupling", "H, -", "short-circuit reduction from Z-matrix / k = M/sqrt(L11*L22)", "Maxwell 3D EddyCurrent (low frequency) or Magnetostatic")
    add("AC copper loss / SolidLoss total + per-layer split (P/S)", "W", "raw .sd SolidLoss + per-body integration", "Maxwell 3D EddyCurrent", notes=f"operating frequency {freq} Hz" if freq else "")
    add("J / B field distribution in winding", "A/m^2, T", "fields calculator grid export", "Maxwell 3D EddyCurrent")
    add("KCL / ampere-turn / terminal power balance", "A, A-turns, W", "solved terminal currents & voltages; canonical terminal_evidence", "Maxwell 3D EddyCurrent", notes="not yet verified in existing 2via evidence; must be exported explicitly")
    add("adaptive convergence + mesh statistics", "%, count", "Energy Error %, Delta Energy %, mesh elements", "Maxwell 3D EddyCurrent")
    if has_core:
        core_ready = ctx.get("core_loss_readiness", "BLOCKED_REQUIRES_MATERIAL_CARD")
        if ctx.get("design_only"):
            core_ready = "DESIGN_ONLY_MISSING_MATERIAL_CARD"
        add("core loss total + loss density", "W, W/m^3", "validated CoreLoss model or Steinmetz/post-processing with material curve", "Maxwell 3D EddyCurrent (conditional) / Magnetic Transient (conditional)", readiness=core_ready, notes="requires validated material card; cannot come from copper SolidLoss")
        add("core B field / gap flux density / saturation margin", "T, -", "B field grids in centre post/return legs/gap", "Maxwell 3D EddyCurrent (linear) / Magnetic Transient (nonlinear)")
    add("local hotspot / temperature rise", "K", "NOT Maxwell — separate thermal module fed by per-body loss density", "NOT Maxwell: separate thermal module", readiness="OUT_OF_SCOPE_SEPARATE_THERMAL_MODULE")
    if stage in ("D", "E", "F"):
        add("per-post flux coupling / current sharing (4 posts, 8/16 layers)", "-", "post flux integrals + per-layer terminal currents", "Maxwell 3D EddyCurrent (low frequency) or Magnetostatic")
    if stage == "F":
        add("integrated resonant inductor Lr / coupling to transformer", "H, -", "matrix extraction of integrated winding ports", "Maxwell 3D EddyCurrent (low frequency) or Magnetostatic", readiness="DESIGN_ONLY_MISSING_INPUTS")
    return targets


# ---------------------------------------------------------------------------
# Stage spec builders
# ---------------------------------------------------------------------------


def _stage_common(stage: str, *, status: str, input_status: str, missing: list[str], blocked: list[str], warnings: list[str], assumptions: list[str], limitations: list[str], geometry: Any, materials: Any, regions: Any, boundaries: Any, excitations: Any, ports: Any, terminals: Any, mesh_adaptive: Any, ctx: dict[str, Any], parameters: Any, extraction_targets: list[dict[str, Any]], checks: list[dict[str, Any]], provenance: Any) -> dict[str, Any]:
    solver_by_quantity = _solver_by_quantity(stage, ctx)
    preflight = _static_preflight(stage, input_status=input_status, status=status, checks=checks, missing=missing, blocking=blocked)
    spec = {
        "stage": stage,
        "name": STAGE_NAMES[stage],
        "name_en": STAGE_NAMES_EN[stage],
        "status": status,
        "executed": False,
        "solver_invoked": False,
        "input_status": input_status,
        "design_only": status == "DESIGN_ONLY",
        "missing_inputs": list(missing),
        "blocked_reasons": list(blocked),
        "geometry": geometry,
        "materials": materials,
        "regions": regions,
        "boundaries": boundaries,
        "excitations": excitations,
        "ports": ports,
        "terminals": terminals,
        "mesh_adaptive": mesh_adaptive,
        "solver_by_quantity": solver_by_quantity,
        "parameters": parameters,
        "extraction_targets": extraction_targets,
        "preflight": preflight,
        "assumptions": list(assumptions),
        "limitations": list(limitations),
        "warnings": list(warnings),
        "provenance": provenance,
        "hardware": HARDWARE_STATUS,
    }
    return spec


def _mesh_adaptive(stage: str, total_layers: int | None = None) -> dict[str, Any]:
    memory = MEMORY_GATE_GIB[stage]
    adaptive = {
        "maximum_passes": MAXWELL_PASSES,
        "minimum_passes": MAXWELL_MIN_PASSES,
        "percent_error": MAXWELL_PERCENT_ERROR,
        "energy_error_pct_max": 1.0,
        "delta_energy_pct_max": 1.0,
        "cores": MAXWELL_CORES,
        "normal_completion_required": True,
    }
    if stage == "A":
        mesh = {
            "coarse": {"max_length_m": 0.0002, "max_elements": 150000},
            "fine": {"max_length_m": 0.00015, "max_elements": 300000},
            "refinement_rule": "fine mesh must increase elements and reduce max_length vs coarse",
        }
        plan = {"cases": ["A1_EC_coarse_100k", "A2_EC_fine_100k", "A3_EC_coarse_400k_optional", "A_DC1_coarse_1A"], "recommended_timebox_s_per_case": 1500, "stage_campaign_budget_s": 1500}
    elif stage == "B":
        mesh = {
            "coarse": {"max_length_m": 0.0002, "max_elements": 350000},
            "fine": {"max_length_m": 0.00015, "max_elements": 600000},
            "refinement_rule": "two-level convergence required at 100 kHz for block and interleaved if compared; project SPPS baseline had its own mesh 1.1/0.75 mm",
        }
        plan = {"cases": ["B1_EC_coarse_<freq>", "B2_EC_fine_<freq>", "B_LF_EC_100Hz_optional", "B_DC_optional"], "recommended_timebox_s_per_case": 2100, "stage_campaign_budget_s": 3900}
    elif stage == "C":
        mesh = {
            "coarse": {"max_length_m": 0.0002, "max_elements": 600000},
            "fine": {"max_length_m": 0.00015, "max_elements": 1000000},
            "refinement_rule": "two-level mesh convergence required; planning fine memory gate 14.163 GiB",
        }
        plan = {"cases": ["C1_EC_coarse_<freq>", "C2_EC_fine_<freq>_optional", "C_LF_EC_100Hz_optional", "C_CORE_LOSS_conditional"], "recommended_timebox_s_per_case": 3900, "stage_campaign_budget_s": 4200}
    else:
        mesh = {
            "coarse": None,
            "fine": None,
            "placeholder": True,
            "note": f"{stage} mesh sizes undefined until full 3D geometry exists; gate {memory} GiB is a planning placeholder that may only be raised",
        }
        plan = {"cases": [], "recommended_timebox_s_per_case": None, "stage_campaign_budget_s": None, "note": "PLACEHOLDER — no runnable case until missing inputs are supplied"}
    return {
        "mesh": mesh,
        "adaptive": adaptive,
        "planning_budget": {
            "memory_gate_gib": memory,
            "memory_gate_floor_gib": MEMORY_GATE_FLOOR_GIB,
            "disk_gate_gib": DISK_GATE_GIB,
            **plan,
            "estimate_kind": "PLANNING_ESTIMATE_NOT_MEASURED",
            "executed": False,
        },
        "total_layers": total_layers,
    }


def _checks_stage(missing: list[str], pass_details: Mapping[str, str], warnings: list[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for name, detail in pass_details.items():
        checks.append({"name": name, "status": "PASS", "detail": detail})
    for item in missing:
        checks.append({"name": "input." + item.split(" ")[0], "status": "FAIL", "detail": f"missing input: {item}"})
    for warning in warnings:
        checks.append({"name": "warning", "status": "WARN", "detail": warning})
    return checks


# ------------------------------- Stage A -----------------------------------


def _build_stage_a(project: Mapping[str, Any], root: Path, baseline_winding: Mapping[str, Any], v018: Mapping[str, Any]) -> dict[str, Any]:
    md = project.get("maxwell_design") if isinstance(project.get("maxwell_design"), Mapping) else {}
    inputs = md.get("inputs") if isinstance(md.get("inputs"), Mapping) else {}
    override = inputs.get("A") if isinstance(inputs.get("A"), Mapping) else {}
    baseline = dict(STAGE_A_BASELINE)
    for key, value in override.items():
        if key in baseline and key not in ("via_centers_m",):
            if _is_number(value):
                baseline[key] = float(value)
    # copper sigma: project winding.sigma_s_m overrides baseline if valid
    w = project.get("winding") if isinstance(project.get("winding"), Mapping) else {}
    if "copper_sigma_s_m" not in override and _is_number(w.get("sigma_s_m")) and float(w["sigma_s_m"]) > 0:
        baseline["copper_sigma_s_m"] = float(w["sigma_s_m"])
        sigma_source = "project.winding.sigma_s_m"
    elif "copper_sigma_s_m" in override:
        sigma_source = "project.maxwell_design.inputs.A.copper_sigma_s_m"
    else:
        sigma_source = "STAGE_A_BASELINE (PM020 Cu58-20 convention, 58 MS/m at 20 C)"
    warnings: list[str] = []
    assumptions = [
        "A01: Stage A 是 V0.1.6/V0.1.7 双过孔试片的扩展：保留 12×3×0.035 mm 上下铜带、1.6 mm 孔壁高度、Ø0.30 mm 成品孔 + 25 µm 孔铜、1.0 mm 孔距，新增外表面 Ø0.8 mm 焊盘与 z=0.7825..0.8175 mm 的浮置反焊盘铜平面（Ø0.7 mm 避让孔）。",
        "A02: 几何基线取 V0.1.8 dry-run plan Stage A 草案；本模块不重算/不修改该计划，仅作为干跑参数来源。",
        "A03: 激励为 1 A 峰值相量（EddyCurrent，R_ac=2P/I_peak²）与 1 A 直流（DC Conduction，R_dc=P/I²）；铜电导率与温度来自项目或基线 58 MS/m、20°C。",
        "A04: 浮置反焊盘平面无端子，仅感应涡流；焊盘与铜带/孔壁的布尔合并及分体 SolidLoss 归属属未验证 API。",
        "A05: 现有真实证据：PM020 terminal 16 组（bare/landed × axial/transverse × 0/100/100k/400k Hz，hz=0 为真实 DC Conduction，其余为 EddyCurrent；landed 含焊盘+浮置反焊盘层）+ V0.1.6 2via benchmark + V0.1.7 低频锚点；规范端子功率闭合仍 UNVERIFIED（V0.1.8 审计 INSUFFICIENT_TERMINAL_EVIDENCE），V0.1.8 另一项简化 2via DC Conduction 尝试因内存门槛 BLOCKED。",
    ]
    limitations = [
        "仅为端接试片教学模型，不是变压器绕组/整机；无磁芯、无介质损耗、无热模型。",
        "未执行任何 Stage A 求解；executed=False；不得据干跑规格声称 R_dc/R_ac 已求解。",
        "焊盘/反焊盘电流拥挤、孔口拐角热点需真实场解与独立热模块确认。",
    ]
    base = baseline
    centers = [list(map(float, pair)) for pair in base["via_centers_m"]]
    dimensions = {
        "strip_length_m": base["strip_length_m"],
        "strip_width_m": base["strip_width_m"],
        "strip_thickness_m": base["strip_thickness_m"],
        "barrel_length_m": base["barrel_length_m"],
        "via_finished_diameter_m": base["via_finished_diameter_m"],
        "via_plating_m": base["via_plating_m"],
        "via_outer_diameter_m": base["via_outer_diameter_m"],
        "via_pitch_m": base["via_pitch_m"],
        "via_centers_m": centers,
        "pad_diameter_m": base["pad_diameter_m"],
        "pad_thickness_m": base["pad_thickness_m"],
        "pad_annular_ring_width_m": (base["pad_diameter_m"] - base["via_outer_diameter_m"]) / 2.0,
        "antipad_diameter_m": base["antipad_diameter_m"],
        "antipad_radial_clearance_m": (base["antipad_diameter_m"] - base["via_outer_diameter_m"]) / 2.0,
        "antipad_plane": {
            "x_range_m": [base["antipad_plane_x_min_m"], base["antipad_plane_x_max_m"]],
            "y_range_m": [base["antipad_plane_y_min_m"], base["antipad_plane_y_max_m"]],
            "z_range_m": [base["antipad_plane_z_min_m"], base["antipad_plane_z_max_m"]],
            "thickness_m": base["antipad_plane_z_max_m"] - base["antipad_plane_z_min_m"],
            "floating_conductor": True,
            "terminated": False,
            "hole_centers_m": centers,
            "note": "floating antipad reference plane from V0.1.8 Stage A draft (landed-style); carries induced eddy currents only",
        },
        "stackup_z_ranges_m": {
            "bottom_copper": [0.0, base["strip_thickness_m"]],
            "top_copper": [base["barrel_length_m"] - base["strip_thickness_m"], base["barrel_length_m"]],
            "via_barrel": [0.0, base["barrel_length_m"]],
            "dielectric_gap": [base["strip_thickness_m"], base["barrel_length_m"] - base["strip_thickness_m"]],
            "antipad_plane": [base["antipad_plane_z_min_m"], base["antipad_plane_z_max_m"]],
            "pads": {"bottom": [0.0, base["pad_thickness_m"]], "top": [base["barrel_length_m"] - base["pad_thickness_m"], base["barrel_length_m"]]},
        },
        "presentation_mm": {
            "strip_length_mm": base["strip_length_m"] * 1e3,
            "strip_width_mm": base["strip_width_m"] * 1e3,
            "strip_thickness_mm": base["strip_thickness_m"] * 1e3,
            "barrel_length_mm": base["barrel_length_m"] * 1e3,
            "via_finished_diameter_mm": base["via_finished_diameter_m"] * 1e3,
            "via_plating_mm": base["via_plating_m"] * 1e3,
            "via_outer_diameter_mm": base["via_outer_diameter_m"] * 1e3,
            "via_pitch_mm": base["via_pitch_m"] * 1e3,
            "via_centers_xy_mm": [[x * 1e3, y * 1e3] for x, y in centers],
            "pad_diameter_mm": base["pad_diameter_m"] * 1e3,
            "antipad_diameter_mm": base["antipad_diameter_m"] * 1e3,
            "antipad_plane_x_range_mm": [base["antipad_plane_x_min_m"] * 1e3, base["antipad_plane_x_max_m"] * 1e3],
            "antipad_plane_y_range_mm": [base["antipad_plane_y_min_m"] * 1e3, base["antipad_plane_y_max_m"] * 1e3],
            "antipad_plane_z_range_mm": [base["antipad_plane_z_min_m"] * 1e3, base["antipad_plane_z_max_m"] * 1e3],
        },
    }
    geometry = {
        "model_scope": "2VIA_COPPER_COUPON_WITH_CAPTURE_PADS_AND_FLOATING_ANTIPAD_PLANE_NOT_A_TRANSFORMER",
        "mode": "EXPLICIT_COUPON_BASELINE",
        "units": "SI fields carry _m suffix; modeler presentation is mm via model_units='mm'",
        "source_baseline": STAGE_A_GEOMETRY_SOURCE,
        "dimensions": dimensions,
        "objects_plan": [
            {"name": "Top", "type": "box", "material": "copper", "z_range_m": [base["barrel_length_m"] - base["strip_thickness_m"], base["barrel_length_m"]], "note": "top strip + capture pads merged with via walls"},
            {"name": "Return", "type": "box", "material": "copper", "z_range_m": [0.0, base["strip_thickness_m"]], "note": "bottom strip + capture pads"},
            {"name": "Wall0 / Wall1", "type": "hollow cylinder (Boolean wall)", "material": "copper", "radius_outer_m": base["via_outer_diameter_m"] / 2.0, "drill_diameter_m": base["via_finished_diameter_m"], "z_range_m": [0.0, base["barrel_length_m"]]},
            {"name": "Pad0_* / Pad1_*", "type": "cylinder", "material": "copper", "diameter_m": base["pad_diameter_m"], "thickness_m": base["pad_thickness_m"], "placement": "outer faces z=0 and z=barrel_length"},
            {"name": "Floating (antipad plane)", "type": "box with 2 circular holes", "material": "copper", "z_range_m": [base["antipad_plane_z_min_m"], base["antipad_plane_z_max_m"]], "hole_diameter_m": base["antipad_diameter_m"], "terminal": None},
            {"name": "Region", "type": "air box", "material": "vacuum", "padding": REGION_PADDING, "note": "x-min terminal faces lie on Region boundary for terminal isolation"},
        ],
        "construction_steps": [
            "create copper strips Top/Return and cylindrical wall/pad objects; subtract drill cylinders to form plated barrels",
            "create Floating antipad plane, subtract 2 clearance holes; never assign a terminal to it",
            "unite Top/Return copper bodies per existing terminal.py convention; boolean union of separate pad faces is an UNVERIFIED API item",
            "create vacuum Region with terminal x-min boundary isolation; enable eddy effects on copper solids, displacement current OFF",
        ],
    }
    materials = {
        "copper": {
            "name": "copper_via3d",
            "sigma_s_m": base["copper_sigma_s_m"],
            "mu_r": 1.0,
            "temperature_c": base["material_temperature_c"],
            "source": sigma_source,
        },
        "vacuum": {"name": "vacuum", "sigma_s_m": 0.0, "mu_r": 1.0, "epsilon_r": 1.0},
        "core": None,
        "dielectric_substrate": None,
        "notes": "Only copper + vacuum/air; no magnetic core, no lossy dielectric, no solder mask, no temperature-dependent conductivity.",
    }
    regions = {
        "air_region": {"name": "Region", "material": "vacuum", "padding": REGION_PADDING, "x_min_on_terminal_face": True, "purpose": "open-boundary electromagnetic domain"},
        "conducting_bodies": ["Top (top strip + pads + via walls, terminal)", "Return (bottom strip + pads, return terminal)"],
        "floating_conductors": ["Floating (antipad reference plane, induced eddy currents only, no terminal)"],
        "non_conducting": ["vacuum gap between strips", "dielectric spacing around floating plane (vacuum in Stage A draft)"],
    }
    boundaries = [
        {"name": "region_open_boundary", "type": "natural/open", "detail": "vacuum Region padding 120% absolute offset; no symmetry planes for coupon"},
        {"name": "eddy_effects", "type": "conduction/eddy", "detail": "enable_eddy_effects on Top/Return (and Floating) = True; enable_displacement_current = False"},
        {"name": "terminal_xmin_faces", "type": "terminal current faces", "detail": "top strip x=0 face (I_in) and bottom strip x=0 face (I_out/Sink_out) lie on Region x-min boundary"},
        {"name": "floating_antipad", "type": "floating conductor", "detail": "no current/potential terminal; induced eddy currents only"},
        {"name": "matrix_assignment", "type": "matrix", "detail": "MatrixACMagnetic Matrix1 with SourceACMagnetic('I_in') for EddyCurrent cases"},
        {"name": "sink_reference", "type": "DC reference", "detail": "DC Conduction: Sink_out on bottom x-min face (0 V electric potential reference)"},
    ]
    f_primary = float(base["primary_frequency_hz"])
    f_optional = float(base["optional_frequency_hz"])
    i_peak = float(base["excitation_current_peak_a"])
    i_dc = float(base["dc_current_a"])
    excitations = [
        {
            "case": "A1_EC_coarse_100k",
            "solver": "EddyCurrent",
            "solution_type": "EddyCurrent",
            "frequency_hz": f_primary,
            "port": "I_in",
            "terminal": "Top strip x-min face",
            "type": "current (peak phasor)",
            "amplitude_peak_a": i_peak,
            "phase_deg": 0.0,
            "return_port": "I_out",
            "return_terminal": "bottom strip x-min face (assign_current, swap_direction=True)",
            "matrix": "Matrix1 with SourceACMagnetic(I_in)",
            "convention": "peak phasor: R_ac = 2*SolidLoss/I_peak^2",
            "executed": False,
            "status": "PLANNED_NOT_EXECUTED",
        },
        {
            "case": "A3_EC_coarse_400k_optional",
            "solver": "EddyCurrent",
            "solution_type": "EddyCurrent",
            "frequency_hz": f_optional,
            "port": "I_in",
            "terminal": "Top strip x-min face",
            "type": "current (peak phasor)",
            "amplitude_peak_a": i_peak,
            "phase_deg": 0.0,
            "return_port": "I_out",
            "return_terminal": "bottom strip x-min face (assign_current, swap_direction=True)",
            "matrix": "Matrix1 with SourceACMagnetic(I_in)",
            "convention": "peak phasor: R_ac = 2*SolidLoss/I_peak^2",
            "required": False,
            "executed": False,
            "status": "PLANNED_NOT_EXECUTED",
        },
        {
            "case": "A_DC1_coarse_1A",
            "solver": "DC Conduction",
            "solution_type": "DC Conduction",
            "frequency_hz": None,
            "port": "I_in",
            "terminal": "Top strip x-min face",
            "type": "dc current",
            "amplitude_a": i_dc,
            "return_port": "Sink_out",
            "return_terminal": "bottom strip x-min face (assign_sink, 0 V reference)",
            "convention": "R_dc = P_ohmic / I_dc^2; V_terminal = P_ohmic / I_dc",
            "executed": False,
            "status": "PLANNED_NOT_EXECUTED",
        },
    ]
    ports = [
        {"name": "I_in", "kind": "current terminal", "location": "Top strip x-min face", "solver_use": ["EddyCurrent", "DC Conduction"]},
        {"name": "I_out", "kind": "return current terminal", "location": "bottom strip x-min face", "solver_use": ["EddyCurrent"]},
        {"name": "Sink_out", "kind": "DC sink / 0 V reference", "location": "bottom strip x-min face", "solver_use": ["DC Conduction"]},
    ]
    terminals = [
        {"name": "I_in", "object": "Top", "face": "x=0, z in [barrel_length-thickness, barrel_length], full width", "face_id_status": "PLANNED_NOT_EXTRACTED"},
        {"name": "I_out", "object": "Return", "face": "x=0, z in [0, thickness], full width", "face_id_status": "PLANNED_NOT_EXTRACTED"},
        {"name": "Sink_out", "object": "Return", "face": "x=0, z in [0, thickness], full width (DC only)", "face_id_status": "PLANNED_NOT_EXTRACTED"},
    ]
    mesh_adaptive = _mesh_adaptive("A")
    values = {k: base[k] for k in STAGE_A_BASELINE if k != "via_centers_m"}
    values["via_centers_m"] = centers
    parameters = {
        "units": "SI",
        "values": values,
        "provenance": {key: ("project.maxwell_design.inputs.A" if key in override else "STAGE_A_BASELINE (V0.1.8 plan Stage A draft + V0.1.6 baseline)") for key in values},
        "excitation_current_peak_a": i_peak,
        "dc_current_a": i_dc,
        "frequency_hz": f_primary,
        "optional_frequency_hz": f_optional,
    }
    ctx = {"status": "PLANNED", "frequency_hz": f_primary, "core_loss_readiness": "NOT_REQUIRED", "design_only": False}
    checks = _checks_stage([], {
        "stage_a_baseline_geometry_available": "12x3x0.035 mm strip / 1.6 mm barrel / 0.30 mm via / 25 um plating / 2 vias axial 1.0 mm pitch",
        "pads_and_antipad_defined": "0.8 mm pads on outer faces; floating antipad plane with 0.7 mm clearance holes",
        "dc_solver_mapping": "DC Conduction mapped to R_dc/dc loss",
        "ac_solver_mapping": "EddyCurrent mapped to R_ac/skin-proximity loss",
        "thermal_mapping": "thermal hotspot mapped to separate non-Maxwell thermal module",
    }, warnings)
    provenance = {
        "stage_a_baseline": STAGE_A_GEOMETRY_SOURCE,
        "v018_plan": {"relpath": REL_V018_PLAN, "exists": bool(v018.get("exists")), "sha256": v018.get("sha256")},
        "baseline_winding": {"relpath": REL_BASELINE_WINDING, "exists": bool(baseline_winding.get("exists")), "sha256": baseline_winding.get("sha256")},
        "override_fields": sorted(override.keys()),
        "project_sigma_used": sigma_source,
    }
    return _stage_common(
        "A", status="PLANNED", input_status="COMPLETE", missing=[], blocked=[], warnings=warnings,
        assumptions=assumptions, limitations=limitations, geometry=geometry, materials=materials,
        regions=regions, boundaries=boundaries, excitations=excitations, ports=ports, terminals=terminals,
        mesh_adaptive=mesh_adaptive, ctx=ctx, parameters=parameters,
        extraction_targets=_extraction_targets("A", ctx), checks=checks, provenance=provenance,
    )


# ------------------------------ Stage B / C --------------------------------


def _winding_materials(project: Mapping[str, Any], profile: Mapping[str, Any], geom: Mapping[str, Any], warnings: list[str]) -> dict[str, Any]:
    w = project.get("winding") if isinstance(project.get("winding"), Mapping) else {}
    sigma = float(w["sigma_s_m"]) if _is_number(w.get("sigma_s_m")) and float(w["sigma_s_m"]) > 0 else None
    sigma_source = "project.winding.sigma_s_m"
    if sigma is None:
        sigma = 58_000_000.0
        sigma_source = "default Cu58-20 assumption 58 MS/m (project.winding.sigma_s_m absent)"
        warnings.append("winding.sigma_s_m missing: default 58 MS/m (Cu58-20 convention, 20 C) used as explicit assumption")
    er = geom["dimensions"].get("dielectric_er") if geom.get("complete") else None
    temperature = w.get("copper_temperature_c")
    reference = sigma
    if temperature is not None:
        sigma /= 1.0 + 0.00393 * (temperature - 20.0)
    return {
        "copper": {
            "name": "spps_copper",
            "sigma_s_m": sigma,
            "mu_r": 1.0,
            "temperature_c": float(temperature if temperature is not None else project.get("ambient_c") or 20.0),
            "sigma_20c_s_m": reference if temperature is not None else None,
            "alpha_per_k": 0.00393 if temperature is not None else None,
            "source": sigma_source,
            "note": "Isothermal Cu conductivity adjusted from 20 C; roughness omitted" if temperature is not None else "Legacy fixed conductivity; temperature correction and roughness omitted",
        },
        "dielectric": {
            "name": "spps_dielectric",
            "epsilon_r": er,
            "sigma_s_m": 0.0,
            "mu_r": 1.0,
            "loss_tangent": None,
            "source": "dielectric_er from project/baseline; lossless dielectric assumption (no tan delta)",
        },
        "vacuum": {"name": "vacuum", "sigma_s_m": 0.0, "mu_r": 1.0, "epsilon_r": 1.0},
        "core": None,
        "notes": "Stage B is winding-only (no magnetic core). Existing SPPS solved model also included linear lossless core spps_linear (mu_r=1300); see Stage C / existing evidence.",
    }


def _spps_cut_specs(dims: Mapping[str, Any], layer_stack: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Terminal cut sheets exactly matching spps.py: P2 lead cut and S1 lead cut in the ZX plane."""
    names = {str(layer.get("name")): layer for layer in layer_stack}
    foil = dims.get("foil_m")
    lead = dims.get("lead_extension_m")
    required = ("outer_x_m", "outer_y_m", "slot_m")
    if not all(k in dims and _is_number(dims.get(k)) for k in required) or not (_is_number(foil) and _is_number(lead)):
        return []
    cuts = []
    specs = (
        ("I_P", "P", 0.25 * float(dims["outer_x_m"]), -(float(dims["outer_y_m"]) / 2.0 + 0.25 * float(lead)), "P2", 0.5 * float(dims["outer_x_m"])),
        ("I_S", "S", float(dims["slot_m"]), float(dims["outer_y_m"]) / 2.0 + 0.375 * float(lead), "S1", float(dims["outer_x_m"]) - float(dims["slot_m"])),
    )
    for port, obj, origin_x, origin_y, layer_name, width in specs:
        layer = names.get(layer_name)
        z_center = layer.get("z_center_m") if isinstance(layer, Mapping) else None
        cuts.append({
            "port": port,
            "object": obj,
            "cut_name": f"Cut_{port}",
            "plane": "ZX",
            "origin_m": None if z_center is None else [origin_x, origin_y, float(z_center) - float(foil) / 2.0],
            "size_m": {"x": width, "z": float(foil)},
            "y_position_m": origin_y,
            "crosses": f"{layer_name} lead only" if layer is not None else "layer TBD",
            "assignment": "assign_current(cut sheet, amplitude/phase peak phasor, solid=True, swap_direction=False) + MatrixACMagnetic SourceACMagnetic",
            "status": "PLANNED_NOT_EXTRACTED",
        })
    return cuts


def _build_stage_b(project: Mapping[str, Any], root: Path, baseline_winding: Mapping[str, Any], profile: Mapping[str, Any], geom: Mapping[str, Any], warnings: list[str]) -> dict[str, Any]:
    own_warnings = list(warnings) + list(profile.get("warnings", [])) + list(geom.get("warnings", []))
    missing: list[str] = []
    if profile.get("winding_layer_count") is None:
        missing.append("winding.layer_count (4-layer SPPS stack not identified)")
    project_mode = profile.get("winding_layer_count") == 4 or project.get("design_schema") == "PM-V1-R2"
    if project_mode:
        mode = f"PROJECT_{profile.get('winding_layer_count')}L_{profile.get('layer_sequence')}"
        if not geom.get("complete"):
            missing.extend(geom.get("missing", []))
        stack_names = [layer["name"] for layer in geom.get("layer_stack", [])] or ["S1", "P1", "P2", "S2"]
        exc = _resolve_excitation(project, mode="project_required", baseline=baseline_winding, stack_layer_names=stack_names)
        missing.extend(exc["missing"])
        own_warnings.extend(exc["warnings"])
        freq = exc["frequency_hz"]
    else:
        mode = "CANONICAL_4L_SPPS_REFERENCE"
        if not baseline_winding.get("exists"):
            missing.append("baseline:projects/EXPERIMENT-020/winding.json (canonical 4L SPPS reference)")
        # Canonical reference uses baseline geometry/excitation; rebuild stack from baseline data.
        base_data = baseline_winding.get("data") if isinstance(baseline_winding.get("data"), Mapping) else None
        if base_data is not None and not profile.get("is_spss_4layer"):
            base_profile = {"winding_layer_count": 4, "layer_sequence": "SPPS"}
            base_geom = _resolve_winding_geometry({}, {"exists": True, "data": base_data}, base_profile)
            dims_b = base_geom.get("dimensions") or {}
            geom = dict(base_geom)
            own_warnings.extend(w for w in base_geom.get("warnings", []) if w not in own_warnings)
        else:
            dims_b = geom.get("dimensions") or {}
        if not dims_b or "stack_height_m" not in dims_b:
            missing.append("winding.geometry (canonical 4L SPPS baseline unavailable)")
            dims_b = {}
            geom = {**geom, "complete": False, "dimensions": {}, "layer_stack": [], "missing": [], "warnings": []}
        else:
            stack4, _ = _layer_stack_for("SPPS", dims_b["foil_m"], dims_b["dielectric_m"])
            geom = {**geom, "complete": True, "dimensions": dims_b, "layer_stack": stack4, "missing": [], "warnings": list(geom.get("warnings", []))}
        stack_names = [layer["name"] for layer in geom["layer_stack"]] or ["S1", "P1", "P2", "S2"]
        exc = _resolve_excitation(project, mode="spps_baseline_reference", baseline=baseline_winding, stack_layer_names=stack_names)
        missing.extend(exc["missing"])
        own_warnings.extend(exc["warnings"])
        freq = exc["frequency_hz"]
        own_warnings.append("Stage B reference mode: project winding is not 4-layer SPPS; canonical 4-layer SPPS reference geometry/excitation from EXPERIMENT-020 is used, not the project stack")

    input_status = "COMPLETE" if not missing else "MISSING_INPUTS"
    status = "PLANNED" if not missing else "BLOCKED"
    blocked = [] if not missing else ["MISSING_INPUTS"]
    layer_count = len(geom.get("layer_stack", [])) or profile.get("winding_layer_count") or 4
    dims = geom.get("dimensions") or {}
    layer_stack = geom.get("layer_stack") or []
    copper_materials = _winding_materials(project, profile, geom, own_warnings)
    assumptions = [
        "B01: 4 层 SPPS 完整绕组：S1/P1/P2/S2 自上而下（与 spps.py 层中心 z 坐标一致），含 4 层铜箔、3 层介质、P1-P2 串联过孔与 S1-S2 并联过孔、端部回流铜片/桥接铜片与开槽。",
        "B02: 几何优先取项目自显字段（winding / winding.geometry），缺失时只读回退 projects/EXPERIMENT-020/winding.json 并经 dtype/约束告警；这不是厂商图纸。",
        "B03: 项目模式激励取项目频率与 RMS 电流，相位按 180° 反相 MMF 规划假设；若 Np*Ip 与 Ns*Is 偏差 >2% 给出告警（磁化分量未分解）。",
        "B04: 参考模式（非 4 层 SPPS 项目）使用既有 SPPS 100 kHz 端口相量 I_P=1.0-j0.25 A rms、I_S=-2.0 A rms，仅作 4 层 SPPS 平台参考，不代表项目叠层。",
        "B05: 介质无损耗、铜等温、线性材料；EddyCurrent 频域，开启涡流、关闭位移电流，Matrix1 双端口 I_P/I_S。",
        "B06: 无磁芯阶段不做磁芯损耗；AC 铜损/邻近效应由 EddyCurrent 频域求解，DC 电阻只由 DC Conduction，不能互相替代。",
    ]
    limitations = [
        "Stage B 仅 4 层 SPPS 单柱/无磁芯绕组参考；不含磁芯、热、绝缘、制造 DRC。",
        "未执行任何 Stage B 求解；executed=False；所有提取目标状态为 PLANNED_NOT_EXTRACTED。",
        "SPPS 线性无损磁芯的真实历史结果见 existing evidence（已有 SPPS 含磁芯）；本阶段干跑规格不等同于已求解。",
    ]
    terminal_cuts = _spps_cut_specs(dims, layer_stack)
    geometry = {
        "model_scope": "4_LAYER_SPPS_COMPLETE_WINDING_COPPER_VIAS_DIELECTRIC_NO_CORE",
        "mode": mode,
        "project_alignment": mode if project_mode else "CANONICAL_4L_SPPS_REFERENCE_NOT_PROJECT_STACK",
        "units": "SI fields carry _m suffix; modeler presentation is mm via model_units='mm'",
        "geometry_basis": geom.get("geometry_basis", "INCOMPLETE"),
        "dimensions": {k: dims.get(k) for k in (
            "outer_x_m", "outer_y_m", "bore_x_m", "bore_y_m", "foil_m", "dielectric_m",
            "dielectric_er", "via_bore_m", "via_plating_m", "via_outer_diameter_m",
            "slot_m", "lead_extension_m", "clearance_m", "return_leg_m", "yoke_m",
            "window_height_m", "stack_height_m", "layer_pitch_m", "layer_sequence",
            "primary_vias_per_transition", "secondary_vias_total", "via_pitch_m",
        )},
        "layer_stack": layer_stack,
        "terminal_cuts": terminal_cuts,
        "build_features": [
            "4 rectangular copper layer plates with bore cut-out and compliant slot cut (spps.py convention)",
            "end lead copper features: Lead1, Lead2, BridgeP (primary side), BridgeS (secondary side)",
            "interlayer vias: Series (P1-P2 centre), Close (P1-P2 near lead), SLeft and SRight (S1-S2 parallel)",
            "dielectric sheets Dielectric1..3 between adjacent layers (thickness dielectric_m, er dielectric_er)",
            "copper union per winding body P and S; no magnetic core in Stage B",
        ],
        "source_fields": geom.get("sources", {}),
        "warnings": list(geom.get("warnings", [])),
    }
    materials = copper_materials
    regions = {
        "air_region": {"name": "Region", "material": "vacuum", "padding": REGION_PADDING, "purpose": "open boundary around 4-layer winding"},
        "conducting_bodies": ["P (primary copper: P1, P2, leads, BridgeP, Series/Close vias)", "S (secondary copper: S1, S2, BridgeS, SLeft/SRight vias)"],
        "dielectric_bodies": ["Dielectric1", "Dielectric2", "Dielectric3"],
        "core_region": None,
    }
    boundaries = [
        {"name": "region_open_boundary", "type": "natural/open", "detail": "vacuum Region padding 120% absolute offset"},
        {"name": "eddy_effects", "type": "conduction/eddy", "detail": "enable_eddy_effects on P and S = True; enable_displacement_current = False"},
        {"name": "matrix_assignment", "type": "matrix", "detail": "MatrixACMagnetic Matrix1 with SourceACMagnetic(I_P), SourceACMagnetic(I_S)"},
        {"name": "current_cuts", "type": "terminal cuts", "detail": "Cut_I_P across P2 lead (width outer_x - slot), Cut_I_S across S1 lead (width outer_x - slot); each cut crosses one conductor only"},
        {"name": "core_absent", "type": "model scope", "detail": "no magnetic core / gap in Stage B; core variants belong to Stage C"},
    ]
    excitation_list: list[dict[str, Any]] = []
    if exc.get("frequency_hz") is not None:
        if exc.get("phasors"):
            for port_name, ph in exc["phasors"].items():
                i_peak = ph["rms_magnitude_a"] * math.sqrt(2.0)
                excitation_list.append({
                    "case": "B1_EC_coarse", "solver": "EddyCurrent", "solution_type": "EddyCurrent",
                    "frequency_hz": freq, "port": port_name, "terminal": f"cut {port_name}",
                    "type": "current (RMS phasor, converted to peak amplitude)", "rms_magnitude_a": ph["rms_magnitude_a"],
                    "phase_deg": ph["phase_deg"], "amplitude_peak_a": i_peak,
                    "re_peak_a": ph["re_a"] * math.sqrt(2.0), "im_peak_a": ph["im_a"] * math.sqrt(2.0),
                    "convention": "RMS phasor from existing SPPS baseline; AEDT assign_current amplitude is peak",
                    "executed": False, "status": "PLANNED_NOT_EXECUTED",
                })
        else:
            for port_name, port in exc.get("ports", {}).items():
                excitation_list.append({
                    "case": "B1_EC_coarse", "solver": "EddyCurrent", "solution_type": "EddyCurrent",
                    "frequency_hz": freq, "port": port_name, "terminal": f"cut {port_name}",
                    "type": "current (RMS magnitude, planning phasor)", "rms_magnitude_a": port["rms_a"],
                    "phase_deg": port["phase_deg"], "amplitude_peak_a": port["rms_a"] * math.sqrt(2.0),
                    "convention": "RMS magnitude from project; phase is an explicit planning assumption (P=0 deg, S=180 deg opposing MMF); AEDT amplitude is peak",
                    "executed": False, "status": "PLANNED_NOT_EXECUTED",
                })
        excitation_list.append({
            "case": "B_DC_optional", "solver": "DC Conduction", "solution_type": "DC Conduction",
            "frequency_hz": None, "type": "DC current terminals (optional R_dc anchor)",
            "note": "DC excitation setup must not reuse AC frequency keys; planned only",
            "executed": False, "status": "PLANNED_NOT_EXECUTED",
        })
    ports = [
        {"name": "I_P", "kind": "primary current port", "location": "Cut across P2 lead (spps.py Cut_I_P)", "layers": [n for n in [l["name"] for l in layer_stack] if n.startswith("P")]},
        {"name": "I_S", "kind": "secondary current port", "location": "Cut across S1 lead (spps.py Cut_I_S)", "layers": [n for n in [l["name"] for l in layer_stack] if n.startswith("S")]},
    ]
    terminals = [
        {
            "name": cut["port"], "object": cut["object"], "cut_name": cut["cut_name"],
            "plane": cut["plane"], "origin_m": cut["origin_m"], "size_m": cut["size_m"],
            "crosses": cut["crosses"], "assignment": cut["assignment"], "face_id_status": "PLANNED_NOT_EXTRACTED",
        }
        for cut in terminal_cuts
    ] or [{"name": "I_P", "object": "P", "face_id_status": "PLANNED_NOT_EXTRACTED"}, {"name": "I_S", "object": "S", "face_id_status": "PLANNED_NOT_EXTRACTED"}]
    mesh_adaptive = _mesh_adaptive("B", total_layers=len(layer_stack) or None)
    values = {k: v for k, v in geometry["dimensions"].items() if v is not None}
    values["frequency_hz"] = freq
    values["port_currents"] = exc.get("ports") if not exc.get("phasors") else exc.get("phasors")
    values["layer_currents_signed_rms_a"] = exc.get("layer_currents_signed_rms_a", {})
    parameters = {
        "units": "SI",
        "values": values,
        "provenance": {"geometry": geom.get("sources", {}), "excitation": exc.get("sources", {})},
        "mode": mode,
        "layer_count": len(layer_stack) or layer_count,
        "amp_turn": exc.get("amp_turn"),
    }
    ctx = {"status": status, "frequency_hz": freq, "core_loss_readiness": "NOT_REQUIRED", "design_only": False}
    pass_details = {
        "winding_layer_sequence": f"{layer_count}-layer {dims.get('layer_sequence')} stack; layer_stack built top-down",
        "winding_geometry_resolved": "dimensions + layer z-centres resolved" if geom.get("complete") else "winding geometry incomplete",
        "excitation_resolved": f"frequency={freq} Hz, ports={sorted((exc.get('ports') or {}).keys()) or sorted((exc.get('phasors') or {}).keys())}" if not exc.get("missing") else "excitation missing",
        "dc_solver_mapping": "DC Conduction -> optional R_dc anchor",
        "ac_solver_mapping": "EddyCurrent -> AC winding loss / skin-proximity / inductance matrix",
        "core_loss_mapping": "not applicable (no core in Stage B)",
    }
    checks = _checks_stage(missing, pass_details, own_warnings)
    provenance = {
        "baseline_winding": {"relpath": REL_BASELINE_WINDING, "exists": bool(baseline_winding.get("exists")), "sha256": baseline_winding.get("sha256"), "used_keys": geom.get("baseline_used_keys", [])},
        "project_inputs": ["project.winding.*", "project.core.* (not used as geometry in B)"],
        "mode": mode,
    }
    return _stage_common(
        "B", status=status, input_status=input_status, missing=missing, blocked=blocked, warnings=own_warnings,
        assumptions=assumptions, limitations=limitations, geometry=geometry, materials=materials,
        regions=regions, boundaries=boundaries, excitations=excitation_list, ports=ports, terminals=terminals,
        mesh_adaptive=mesh_adaptive, ctx=ctx, parameters=parameters,
        extraction_targets=_extraction_targets("B", ctx), checks=checks, provenance=provenance,
    )


def _layer_stack_for(sequence: str, foil_m: float, dielectric_m: float) -> tuple[list[dict[str, Any]], float]:
    n = len(sequence)
    pitch = foil_m + dielectric_m
    stack = []
    for idx, token in enumerate(sequence):
        name = f"{token}{sequence[: idx + 1].count(token)}"
        z_center = ((n - 1) / 2.0 - idx) * pitch
        stack.append({
            "order": idx + 1, "name": name, "side": token,
            "z_center_m": z_center, "z_min_m": z_center - foil_m / 2.0, "z_max_m": z_center + foil_m / 2.0,
        })
    return stack, n * foil_m + (n - 1) * dielectric_m


def _build_stage_c(project: Mapping[str, Any], root: Path, baseline_winding: Mapping[str, Any], v018: Mapping[str, Any], profile: Mapping[str, Any], geom: Mapping[str, Any], core_info: Mapping[str, Any], warnings: list[str]) -> dict[str, Any]:
    own_warnings = list(warnings) + list(profile.get("warnings", [])) + list(geom.get("warnings", [])) + list(core_info.get("warnings", []))
    missing: list[str] = []
    if profile.get("winding_layer_count") is None and not geom.get("complete"):
        missing.append("winding.layer_count")
    if not geom.get("complete"):
        missing.extend(geom.get("missing", []))
    if not core_info.get("complete"):
        missing.extend(core_info.get("missing", []))
    stack_names = [layer["name"] for layer in geom.get("layer_stack", [])] or ["S1", "P1", "P2", "S2"]
    exc = _resolve_excitation(project, mode="project_required", baseline=baseline_winding, stack_layer_names=stack_names)
    missing.extend(exc["missing"])
    own_warnings.extend(exc["warnings"])
    # dedupe preserving order
    missing = list(dict.fromkeys(missing))
    candidate = bool(profile.get("candidate_only"))
    if candidate:
        missing.extend([
            "candidate.confirmed_netlist (16.5 kW candidate unconfirmed)",
            "candidate.via_roles (unconfirmed)",
            "candidate.excitation_confirmation (per-group excitation unconfirmed)",
        ])
        missing = list(dict.fromkeys(missing))
        status = "DESIGN_ONLY"
        blocked = ["CANDIDATE_PARAMETERS_UNCONFIRMED"]
        input_status = "MISSING_INPUTS"
    elif missing:
        status = "BLOCKED"
        blocked = ["MISSING_INPUTS"]
        input_status = "MISSING_INPUTS"
    else:
        status = "PLANNED"
        blocked = []
        input_status = "COMPLETE"

    freq = exc["frequency_hz"]
    dims = geom.get("dimensions") or {}
    layer_stack = geom.get("layer_stack") or []
    layer_count = len(layer_stack) or profile.get("winding_layer_count") or 4
    core_loss_ready = core_info.get("core_loss_readiness", "BLOCKED_REQUIRES_MATERIAL_CARD")
    copper_materials = _winding_materials(project, profile, geom, own_warnings)
    mu_r = core_info.get("mu_r")
    if mu_r is None and core_info.get("envelope") is not None:
        mu_r = None  # never silently substitute baseline mu_r when core.mu_r missing
    core_material = {
        "name": core_info.get("material"),
        "mu_r": mu_r,
        "mu_r_meaning": "linear relative permeability assumption for low-current EddyCurrent (no nonlinear B-H/saturation)",
        "sigma_s_m": None,
        "temperature_c": core_info.get("temperature_c"),
        "loss_model": core_info.get("loss_model"),
        "core_loss_readiness": core_loss_ready,
        "data_status": core_info.get("data_status"),
        "source": core_info.get("source"),
        "declared_scalars_from_project": core_info.get("declared"),
    }
    materials = {
        "copper": copper_materials["copper"],
        "dielectric": copper_materials["dielectric"],
        "vacuum": copper_materials["vacuum"],
        "core": core_material,
        "notes": "copper/dielectric/vacuum + single linear (or loss-model-gated) core; core conductivity and Steinmetz/CoreLoss validity must come from a qualified material card.",
    }
    geometry = {
        "model_scope": "GAPPED_CORE_PLANAR_TRANSFORMER_SINGLE_POST_TEACHING_ENVELOPE",
        "mode": "PROJECT_4L_SPPS_CORE" if profile.get("is_spss_4layer") else f"PROJECT_{layer_count}L_EXTENSION_CORE",
        "units": "SI fields carry _m suffix; modeler presentation is mm via model_units='mm'",
        "geometry_basis": geom.get("geometry_basis"),
        "dimensions": {k: dims.get(k) for k in (
            "outer_x_m", "outer_y_m", "bore_x_m", "bore_y_m", "foil_m", "dielectric_m",
            "dielectric_er", "via_bore_m", "via_plating_m", "via_outer_diameter_m",
            "slot_m", "lead_extension_m", "clearance_m", "return_leg_m", "yoke_m",
            "window_height_m", "stack_height_m", "layer_pitch_m", "layer_sequence",
            "primary_vias_per_transition", "secondary_vias_total", "via_pitch_m",
        )},
        "layer_stack": layer_stack,
        "terminal_cuts": _spps_cut_specs(dims, layer_stack),
        "core": core_info.get("envelope"),
        "build_features": [
            "Stage B winding stack (copper layers, vias, leads, dielectric sheets)",
            "two yokes (YokeTop, YokeBase), two shared return legs (ReturnLeft, ReturnRight), one centre post split by air gap (PostTop, PostBase)",
            "vacuum Gap body at z in [-gap/2, +gap/2]",
            "core material assignment requires validated material card for any core-loss claim",
        ],
        "source_fields": geom.get("sources", {}),
        "warnings": list(geom.get("warnings", [])) + list(core_info.get("warnings", [])),
    }
    regions = {
        "air_region": {"name": "Region", "material": "vacuum", "padding": REGION_PADDING, "purpose": "open boundary enclosing winding + core"},
        "conducting_bodies": ["P winding", "S winding", "core bodies (if conductive/loss model approved)"],
        "dielectric_bodies": ["Dielectric1..3"],
        "core_bodies": ["YokeTop", "YokeBase", "ReturnLeft", "ReturnRight", "PostTop", "PostBase"],
        "gap_body": {"name": "Gap", "material": "vacuum", "z_range_m": [-float(core_info.get("gap_m") or 0) / 2.0, float(core_info.get("gap_m") or 0) / 2.0]},
    }
    boundaries = [
        {"name": "region_open_boundary", "type": "natural/open", "detail": "vacuum Region padding 120% absolute offset around winding + core"},
        {"name": "eddy_effects", "type": "conduction/eddy", "detail": "enable_eddy_effects on winding P/S = True; displacement current OFF; core eddy effects only if core conductivity from validated card"},
        {"name": "matrix_assignment", "type": "matrix", "detail": "MatrixACMagnetic Matrix1 with SourceACMagnetic(I_P), SourceACMagnetic(I_S)"},
        {"name": "linear_core_assumption", "type": "material/field", "detail": "core mu_r is linear constant; saturation/DC bias/non-sinusoidal operation requires Magnetic Transient escalation, not this EddyCurrent spec"},
        {"name": "core_loss_gate", "type": "loss model", "detail": f"core loss readiness = {core_loss_ready}; CoreLoss cannot be inferred from copper SolidLoss"},
        {"name": "gap_boundary", "type": "air gap", "detail": "Gap body is vacuum; centre post split symmetrically around z=0"},
    ]
    excitation_list: list[dict[str, Any]] = []
    if freq is not None:
        for port_name, port in exc.get("ports", {}).items():
            excitation_list.append({
                "case": "C1_EC_coarse", "solver": "EddyCurrent", "solution_type": "EddyCurrent",
                "frequency_hz": freq, "port": port_name, "terminal": f"cut {port_name}",
                "type": "current (RMS magnitude, planning phasor)", "rms_magnitude_a": port["rms_a"],
                "phase_deg": port["phase_deg"], "amplitude_peak_a": port["rms_a"] * math.sqrt(2.0),
                "convention": "RMS magnitude from project; P=0 deg / S=180 deg anti-phase MMF planning assumption; AEDT amplitude is peak",
                "executed": False, "status": "PLANNED_NOT_EXECUTED",
            })
        excitation_list.append({
            "case": "C_LF_EC_100Hz_optional", "solver": "EddyCurrent", "solution_type": "EddyCurrent",
            "frequency_hz": 100.0, "type": "low-frequency inductance matrix anchor",
            "note": "quasi-DC low-frequency EddyCurrent anchor (cf. V0.1.7 100 Hz) under linear core; NOT DC Conduction and NOT certified R_dc",
            "executed": False, "status": "PLANNED_NOT_EXECUTED",
        })
        excitation_list.append({
            "case": "C_CORE_LOSS_conditional", "solver": "EddyCurrent/CoreLoss or Magnetic Transient",
            "solution_type": "EddyCurrent (conditional) / Magnetic Transient (conditional)",
            "frequency_hz": freq, "type": "core loss excitation (sinusoidal if EddyCurrent)",
            "readiness": "DESIGN_ONLY_MISSING_MATERIAL_CARD" if status == "DESIGN_ONLY" else core_loss_ready,
            "note": "requires validated core material card + loss model/curves; blocked until supplied",
            "executed": False, "status": "PLANNED_NOT_EXECUTED",
        })
    ports = [
        {"name": "I_P", "kind": "primary current port", "location": "Cut across P2 lead (spps.py Cut_I_P)", "layers": [n for n in stack_names if n.startswith("P")]},
        {"name": "I_S", "kind": "secondary current port", "location": "Cut across S1 lead (spps.py Cut_I_S)", "layers": [n for n in stack_names if n.startswith("S")]},
    ]
    c_cuts = _spps_cut_specs(dims, layer_stack)
    terminals = [
        {
            "name": cut["port"], "object": cut["object"], "cut_name": cut["cut_name"],
            "plane": cut["plane"], "origin_m": cut["origin_m"], "size_m": cut["size_m"],
            "crosses": cut["crosses"], "assignment": cut["assignment"], "face_id_status": "PLANNED_NOT_EXTRACTED",
        }
        for cut in c_cuts
    ] or [{"name": "I_P", "object": "P", "face_id_status": "PLANNED_NOT_EXTRACTED"}, {"name": "I_S", "object": "S", "face_id_status": "PLANNED_NOT_EXTRACTED"}]
    mesh_adaptive = _mesh_adaptive("C", total_layers=len(layer_stack) or None)
    values = {k: v for k, v in geometry["dimensions"].items() if v is not None}
    values["frequency_hz"] = freq
    if core_info.get("envelope"):
        values["gap_m"] = core_info["envelope"].get("gap_m")
        values["core_outer_x_m"] = core_info["envelope"].get("outer_x_m")
        values["core_outer_y_m"] = core_info["envelope"].get("outer_y_m")
        values["center_leg_x_m"] = core_info["envelope"].get("center_leg_x_m")
        values["center_leg_y_m"] = core_info["envelope"].get("center_leg_y_m")
        values["yoke_m"] = core_info["envelope"].get("yoke_m")
        values["core_total_height_m"] = core_info["envelope"].get("total_height_m")
    values["core_mu_r"] = mu_r
    values["layer_currents_signed_rms_a"] = exc.get("layer_currents_signed_rms_a", {})
    parameters = {
        "units": "SI",
        "values": values,
        "provenance": {"geometry": geom.get("sources", {}), "excitation": exc.get("sources", {}), "core": "project.core.*"},
        "layer_count": len(layer_stack) or layer_count,
        "amp_turn": exc.get("amp_turn"),
        "declared_core_scalars": core_info.get("declared"),
        "core_loss_readiness": core_loss_ready,
    }
    assumptions = [
        "C01: C 阶段在 B 阶段 4 层 SPPS 完整绕组上增加单柱带气隙磁芯（spps.py 物理布局：上下磁轭 + 两根共享返回柱 + 中间柱气隙 Gap 真空体），几何尺寸来自项目显式字段/SPPS 基线回退，磁芯材料参数（material / mu_r / gap_m）必须来自项目 core。",
        "C02: 3D 磁芯包络默认由绕组几何导出；若项目提供 maxwell_design.inputs.C.core_geometry 则以其为准。项目标量 core.ae_m2/le_m/ve_m3/aw_m2 只作设计对照，若与推导中心柱面积差异 >10% 给出告警，不静默混用。",
        "C03: 磁芯为线性恒定 mu_r 假设（低电流/线性区）；饱和、直流偏置或非正弦工况必须升级 Magnetic Transient 并另立材料/波形/预算计划，不能沿用本 EddyCurrent 规格声称有效。",
        "C04: 磁芯损耗必须由经过验证的材料损耗模型（Steinmetz/CoreLoss 系数及频率/磁通/温度有效范围）或 AC 损耗后处理得到；不能用铜 SolidLoss 代替，也不能把仓库 Steinmetz 摘录自动当作已验证材料卡；当前无已验证磁芯材料卡，core_loss 目标保持 BLOCKED_REQUIRES_MATERIAL_CARD。",
        "C05: 损耗/热点温度由独立热模块计算，Maxwell 仅提供分体损耗密度；局部热点/温升不在本规格求解范围。",
        "C06: 激励为项目 RMS 电流（P=0°、S=180° 反相为规划假设），低频电感锚点用 100 Hz EddyCurrent（准直流，不是 DC Conduction，也不认证 R_dc）；DC 电阻仅由单独 DC Conduction 算例给出。",
    ]
    limitations = [
        "单柱教学包络不是四柱/矩阵变压器，也不是厂商磁芯图纸；核心尺度/材料卡与完整 3D 几何需人工评审。",
        "未执行任何 Stage C 求解；executed=False；磁芯损耗、磁饱和、热、绝缘与端接功率闭合物均未验证。",
        "已有真实 SPPS 结果仅为 100 kHz 低电流线性无损磁芯教学算例（见 existing evidence），不可外推为满载/非线性/磁芯损耗结果。",
    ]
    ctx = {"status": status, "frequency_hz": freq, "core_loss_readiness": core_loss_ready, "design_only": status == "DESIGN_ONLY"}
    pass_details = {
        "winding_geometry": "winding dimensions + layer stack resolved" if geom.get("complete") else "winding geometry missing",
        "core_material_and_gap": f"material={core_info.get('material')}, mu_r={mu_r}, gap_m={core_info.get('gap_m')}",
        "core_3d_envelope": "explicit override" if (core_info.get("envelope") or {}).get("source", "").startswith("project.") else "SPPS baseline-derived teaching envelope (cross-checked against project core scalars)",
        "excitation": f"frequency={freq} Hz, ports={sorted((exc.get('ports') or {}).keys())}" if not exc.get("missing") else "excitation missing",
        "dc_solver_mapping": "DC Conduction -> R_dc only",
        "ac_solver_mapping": "EddyCurrent -> AC copper loss / skin-proximity, inductance matrix at low frequency",
        "core_loss_mapping": f"explicit material curve / CoreLoss / post-processing required; readiness={core_loss_ready}",
        "thermal_mapping": "local hotspot -> separate non-Maxwell thermal module",
    }
    checks = _checks_stage(missing, pass_details, own_warnings)
    provenance = {
        "baseline_winding": {"relpath": REL_BASELINE_WINDING, "exists": bool(baseline_winding.get("exists")), "sha256": baseline_winding.get("sha256"), "used_keys": geom.get("baseline_used_keys", [])},
        "v018_plan": {"relpath": REL_V018_PLAN, "exists": bool(v018.get("exists")), "sha256": v018.get("sha256")},
        "project_inputs": ["project.winding.*", "project.core.*", "project.frequency_hz/switching_frequency_hz", "project.frequency_hz"],
    }
    return _stage_common(
        "C", status=status, input_status=input_status, missing=missing, blocked=blocked, warnings=own_warnings,
        assumptions=assumptions, limitations=limitations, geometry=geometry, materials=materials,
        regions=regions, boundaries=boundaries, excitations=excitation_list, ports=ports, terminals=terminals,
        mesh_adaptive=mesh_adaptive, ctx=ctx, parameters=parameters,
        extraction_targets=_extraction_targets("C", ctx), checks=checks, provenance=provenance,
    )


# ------------------------------ Stages D / E -------------------------------


def _reference_6kw_facts(root: Path) -> dict[str, Any]:
    rec_exists, rec, rec_sha, rec_err = _load_json_file(root / REL_MATRIX6K_RECALC)
    sr_exists, sr, sr_sha, sr_err = _load_json_file(root / REL_MATRIX6K_SR)
    facts: dict[str, Any] = {
        "available": False,
        "note": "6 kW stored-matrix recalculation reference only; NOT a new PM-DOS Maxwell solve; missing terminations/via/SR landing geometry/material curves",
        "recalculation": None,
        "sr_615k_application": None,
        "source_status": "L3_RECALC_FROM_STORED_MATRIX (archived model replay; source .aedtresults retained externally)",
    }
    if rec_exists and isinstance(rec, Mapping):
        facts["available"] = True
        facts["recalculation"] = {
            "relpath": REL_MATRIX6K_RECALC, "sha256": rec_sha, "exists": True,
            "frequency_hz": rec.get("frequency_hz"),
            "sequence": "SPPSSPPS (8-layer, 4P+4S)",
            "lm_4M_uH": rec.get("lm_4M_uH"), "Lsc_nH": rec.get("Lsc_nH"), "Pcu_W": rec.get("Pcu_W"),
            "assumptions": rec.get("assumptions"), "scope": rec.get("scope"),
            "source_class": rec.get("source_class"), "hardware": rec.get("hardware"),
            "model": rec.get("model"), "paper": rec.get("paper"),
        }
    elif rec_exists:
        facts["recalculation"] = {"relpath": REL_MATRIX6K_RECALC, "exists": True, "sha256": rec_sha, "error": rec_err}
    else:
        facts["recalculation"] = {"relpath": REL_MATRIX6K_RECALC, "exists": False}
    if sr_exists and isinstance(sr, Mapping):
        facts["available"] = True
        facts["sr_615k_application"] = {
            "relpath": REL_MATRIX6K_SR, "sha256": sr_sha, "exists": True,
            "frequency_hz": sr.get("frequency_hz"), "state": sr.get("state"), "stage": sr.get("stage"),
            "output_w": sr.get("output_w"), "Pcu_fundamental_matrix_W": sr.get("Pcu_fundamental_matrix_W"),
            "ports": sr.get("ports"), "drive_convention": sr.get("drive_convention"),
            "source": sr.get("source"),
        }
    elif sr_exists:
        facts["sr_615k_application"] = {"relpath": REL_MATRIX6K_SR, "exists": True, "sha256": sr_sha, "error": sr_err}
    else:
        facts["sr_615k_application"] = {"relpath": REL_MATRIX6K_SR, "exists": False}
    facts["missing_inputs"] = [
        "terminations via/SR landing geometry, terminal return straps",
        "complex material curves / validated core-loss material card",
        "four-post core 3D geometry and per-post winding map for 8-layer four-post stage D",
    ]
    return facts


def _reference_16k5_facts(root: Path) -> dict[str, Any]:
    exists, data, sha, err = _load_json_file(root / REL_MATRIX6K_16K5)
    if exists and isinstance(data, Mapping):
        return {
            "available": True, "relpath": REL_MATRIX6K_16K5, "sha256": sha, "exists": True,
            "status": data.get("status"),
            "layers": data.get("layers"),
            "layout_candidate": data.get("layout_candidate"),
            "candidate_hz": data.get("candidate_hz"),
            "group_requirement": data.get("group_requirement"),
            "confirmed_netlist": data.get("confirmed_netlist"),
            "via_roles": data.get("via_roles"),
            "excitation": data.get("excitation"),
            "migration": data.get("migration"),
            "pages": data.get("pages"),
            "candidate_only": True,
            "note": "16.5 kW 16-layer SPPS x 4 is an unconfirmed candidate interface (BLOCKED: confirmed_netlist/via_roles/excitation = null); never a final design.",
            "missing_inputs": [
                "confirmed netlist / layer-to-group connection (candidate confirmed_netlist=null)",
                "via roles per group (candidate via_roles=null)",
                "per-group independent excitation / current phasors (candidate excitation=null)",
                "four-post 3D core geometry & validated material card/curves",
                "terminations (SR pads, return straps, terminal faces)",
                "resonance >400 kHz verification plan and thermal boundaries",
            ],
        }
    if exists:
        return {"available": False, "relpath": REL_MATRIX6K_16K5, "sha256": sha, "exists": True, "error": err, "candidate_only": True}
    return {"available": False, "relpath": REL_MATRIX6K_16K5, "exists": False, "candidate_only": True}


def _stage_de_placeholder(project: Mapping[str, Any], root: Path, profile: Mapping[str, Any], stage: str, mesh_v018: Mapping[str, Any], warnings: list[str]) -> dict[str, Any]:
    target_layers = 8 if stage == "D" else 16
    is_d = stage == "D"
    own_warnings = list(warnings) + list(profile.get("warnings", []))
    w = project.get("winding") if isinstance(project.get("winding"), Mapping) else {}
    seq = profile.get("layer_sequence") if profile.get("winding_layer_count") == target_layers else None
    if seq is None:
        seq = None
    missing = list(FOUR_POST_MISSING_BASE)
    explicit = False
    md = project.get("maxwell_design") if isinstance(project.get("maxwell_design"), Mapping) else {}
    inputs = md.get("inputs") if isinstance(md.get("inputs"), Mapping) else {}
    stage_input = inputs.get(stage) if isinstance(inputs.get(stage), Mapping) else None
    if stage_input is not None:
        required = ("four_post_geometry", "material_card", "winding_map", "terminations", "excitations")
        if all(stage_input.get(k) not in (None, "", {}, []) for k in required):
            explicit = True
    candidate = stage == "E" and bool(profile.get("is_16k5_candidate") or profile.get("candidate_only"))
    if stage == "D" and profile.get("is_6kw_reference"):
        ref6k = _reference_6kw_facts(root)
        ref_block = ref6k
        if not ref6k.get("available"):
            own_warnings.append("6 kW stored-matrix reference artifacts missing/unreadable; stage D facts unavailable")
        own_warnings.append("Stage D (8-layer four-post) is DESIGN_ONLY: 6 kW 8-layer stored-matrix reference is NOT a four-post 3D geometry and NOT a PM-DOS live Maxwell solve")
    elif candidate:
        ref16 = _reference_16k5_facts(root)
        ref_block = ref16
        extra = list(ref16.get("missing_inputs", []))
        missing.extend(extra)
        missing = list(dict.fromkeys(missing))
        own_warnings.append("Stage E 16.5 kW 16-layer SPPS x 4 parameters are CANDIDATE ONLY (group16k5_interface BLOCKED; confirmed_netlist/via_roles/excitation null)")
    else:
        ref_block = None
    if explicit:
        status = "PLANNED"
        missing = []
        input_status = "COMPLETE"
        blocked: list[str] = []
    else:
        status = "DESIGN_ONLY"
        input_status = "MISSING_INPUTS"
        blocked = ["CANDIDATE_PARAMETERS_UNCONFIRMED"] if candidate else ["DESIGN_ONLY_MISSING_3D_INPUTS"]
    layer_count = target_layers
    foil_guess = float(w["foil_thickness_m"]) if _is_number(w.get("foil_thickness_m")) else None
    dims = {
        "target_layer_count": layer_count,
        "project_layer_count": profile.get("winding_layer_count"),
        "project_layer_sequence": profile.get("layer_sequence"),
        "layer_sequence": seq if seq is not None else (f"SPPS x 4 ({target_layers} layers)" if stage == "E" else None),
        "foil_thickness_m": foil_guess,
        "stack_stackup_defined": False,
    }
    if stage == "D":
        core_placeholder = {
            "topology": "FOUR_POST_PLANAR_MATRIX_TRANSFORMER",
            "post_count": 4,
            "outer_x_m": None, "outer_y_m": None,
            "post_centers_m": None, "post_cross_sections_m": None,
            "yoke_m": None, "gap_per_post_m": None,
            "geometry_status": "PLACEHOLDER_NOT_DEFINED",
            "core_material": None,
            "note": "4 柱磁芯（post centres/cross-sections/yoke/gap-per-post）与材料卡均未提供；仅为参数化占位",
        }
        geometry_scope = "8_LAYER_FOUR_POST_PLACEHOLDER_DESIGN_ONLY"
        placement_doc = "8 layers across 4 posts (2 layers per post reference topology) — NOT DEFINED; needs explicit layer-to-post winding map"
        layers_per_post = 2
    else:
        core_placeholder = {
            "topology": "SIXTEEN_LAYER_FOUR_POST_PLANAR_MATRIX_TRANSFORMER",
            "post_count": 4,
            "outer_x_m": None, "outer_y_m": None,
            "post_centers_m": None, "post_cross_sections_m": None,
            "yoke_m": None, "gap_per_post_m": None,
            "geometry_status": "PLACEHOLDER_NOT_DEFINED",
            "core_material": None,
            "candidate_layout": getattr(ref_block, "get", lambda *_: None)("layout_candidate") if isinstance(ref_block, Mapping) else None,
            "note": "16 层四柱（如候选 SPPS x 4）3D 几何、材料卡、逐组连接与孔功能均未确认；仅为参数化占位",
        }
        geometry_scope = "16_LAYER_FOUR_POST_PLACEHOLDER_DESIGN_ONLY"
        placement_doc = "16 layers across 4 posts (4 layers per post candidate SPPS x 4) — candidate only, NOT confirmed"
        layers_per_post = 4
    geometry = {
        "model_scope": geometry_scope,
        "mode": "EXPLICIT_PROJECT_INPUTS" if explicit else "PARAMETERIZED_PLACEHOLDER_DESIGN_ONLY",
        "units": "SI fields carry _m suffix; modeler presentation is mm via model_units='mm'",
        "dimensions": dims,
        "layer_stack": None,
        "four_post_core": core_placeholder,
        "winding_map_placeholder": {
            "layers_per_post_reference": layers_per_post,
            "layer_to_post_map": None,
            "turns_and_polarity": None,
            "note": placement_doc,
        },
        "terminations_placeholder": {
            "via_roles": None,
            "sr_pads": None,
            "return_straps": None,
            "terminal_faces": None,
            "status": "NOT_DEFINED",
        },
        "reference_facts": ref_block,
        "build_features": [
            "PLACEHOLDER ONLY — not directly buildable; no PyAEDT script can be generated until missing inputs are supplied",
        ],
    }
    materials = {
        "copper": {"name": "copper", "sigma_s_m": float(w["sigma_s_m"]) if _is_number(w.get("sigma_s_m")) else None, "mu_r": 1.0, "source": "project.winding.sigma_s_m" if _is_number(w.get("sigma_s_m")) else "NOT_PROVIDED"},
        "core": {"name": None, "material_card": None, "status": "REQUIRES_VALIDATED_MATERIAL_CARD", "missing": ["mu_i", "B_sat(T)", "electrical conductivity / lamination model", "Steinmetz/CoreLoss coefficients with validity range", "provenance/source hash"]},
        "dielectric": {"name": "dielectric", "epsilon_r": None, "loss_tangent": None, "status": "NOT_PROVIDED"},
        "vacuum": {"name": "vacuum", "sigma_s_m": 0.0, "mu_r": 1.0},
        "notes": "four-post core material curves and dielectric properties are NOT available in stock projects",
    }
    regions = {
        "air_region": {"name": "Region", "material": "vacuum", "padding": REGION_PADDING, "purpose": "open boundary (placeholder)"},
        "conducting_bodies": [f"{layer_count} winding layers (layer names/TBD)"],
        "core_bodies": ["4 posts + yokes (geometry TBD)"],
        "core_region": {"status": "PLACEHOLDER_NOT_DEFINED"},
    }
    boundaries = [
        {"name": "region_open_boundary", "type": "natural/open", "detail": "vacuum Region (placeholder)"},
        {"name": "eddy_effects", "type": "conduction/eddy", "detail": "enable_eddy_effects on copper bodies = True; displacement current OFF (planned)"},
        {"name": "matrix_assignment", "type": "matrix", "detail": "planned multiport MatrixACMagnetic (ports TBD after confirmed netlist)"},
        {"name": "four_post_flux_paths", "type": "core topology", "detail": "4-post core geometry/gap per post/magnetic coupling TBD"},
        {"name": "core_loss_gate", "type": "loss model", "detail": "BLOCKED_REQUIRES_MATERIAL_CARD"},
    ]
    excitations = [
        {
            "case": f"{stage}_PLACEHOLDER", "solver": "TBD (EddyCurrent low-frequency / DC Conduction / AC loss)",
            "frequency_hz": getattr(ref_block, "get", lambda *_: None)("candidate_hz") if isinstance(ref_block, Mapping) else None,
            "type": "PLACEHOLDER — per-port RMS phasors, phases and load/short/open conditions not provided",
            "ports": None, "executed": False, "status": "NOT_DEFINED_DESIGN_ONLY",
        }
    ]
    ports = [
        {"name": f"PORT_{i+1}", "kind": "placeholder multiport", "location": "TBD", "defined": False}
        for i in range(4)
    ]
    terminals = [{"name": "TBD", "object": "TBD", "face": "TBD", "face_id_status": "NOT_DEFINED"}]
    mesh_adaptive = _mesh_adaptive(stage, total_layers=layer_count)
    values = {"target_layer_count": layer_count, "project_layer_count": profile.get("winding_layer_count"), "project_layer_sequence": profile.get("layer_sequence")}
    parameters = {
        "units": "SI",
        "values": values,
        "placeholder": True,
        "note": "parameterized placeholder only; numeric 3D dimensions/material curves/excitations intentionally null",
        "reference_facts_available": bool(isinstance(ref_block, Mapping) and ref_block.get("available")),
    }
    assumptions = [
        f"{stage}01: {STAGE_NAMES[stage]} 仅提供参数化占位规格（DESIGN_ONLY），不含可构建的 3D 几何/材料曲线/激励；executed=False。",
        f"{stage}02: 目标层数 {layer_count}（每柱 {layers_per_post} 层为参考拓扑假设，不是确认的层-柱映射）；层序/叠层/端接/孔功能必须由项目显式提供。",
        f"{stage}03: 磁芯损耗、磁通耦合、AC 铜损、热与端接均未定义；core_loss 仍需验证材料卡；热点温度属独立热模块。",
        f"{stage}04: 求解器映射：DC 电阻→DC Conduction；电感/耦合→EddyCurrent 低频或 Magnetostatic；AC 铜损→EddyCurrent 频域；磁芯损耗→显式 Steinmetz/材料曲线或 AC 损耗后处理（不能复用铜损求解）；热→非 Maxwell 热模块。",
    ]
    if stage == "E":
        assumptions.append("E05: 16 层四柱与 16.5 kW SPPS×4 仅候选接口（group16k5_interface status=BLOCKED, confirmed_netlist/via_roles/excitation=null, migration=false）；若项目为 16.5 kW 候选，任何数值仅作候选参考，绝不当定稿。")
    if stage == "D" and profile.get("is_6kw_reference"):
        assumptions.append("D05: 6 kW 八层 SPPSSPPS 存档重算（Lm_4M≈13.06 µH, Lsc≈77.7 nH, Pcu≈46.75 W @615 kHz, gap 0.32 mm, mu_r 1300）仅作只读参考；缺端接/SR 焊盘/过孔落点/完整材料曲线，非四柱 3D 几何。")
    limitations = [
        "DESIGN_ONLY：缺完整 3D 几何、材料曲线与激励确认；preflight 判 BLOCKED/DESIGN_ONLY，build_pyaedt_case_spec 返回 BLOCKED/MISSING_INPUTS 且不写文件。",
        f"并非 {STAGE_NAMES[stage]} 的真实求解结果；无任何 executed 输出。",
    ]
    ctx = {"status": status, "frequency_hz": None, "core_loss_readiness": "BLOCKED_REQUIRES_MATERIAL_CARD", "design_only": True}
    pass_details = {
        "stage_placeholder_contract": f"{stage} placeholder has {layer_count} target layers / 4 posts structure",
        "solver_mapping_documented": "DC Conduction / EddyCurrent / core-loss material curve / non-Maxwell thermal mapped explicitly",
    }
    checks = _checks_stage(missing, pass_details, own_warnings)
    provenance = {
        "v018_plan": {"relpath": REL_V018_PLAN, "exists": bool(mesh_v018.get("exists")), "sha256": mesh_v018.get("sha256")},
        "reference_artifacts": [r for r in [ref_block] if isinstance(r, Mapping)],
        "project_inputs": ["project.winding.layer_count/layer_sequence", "project.winding.sigma_s_m"],
    }
    return _stage_common(
        stage, status=status, input_status=input_status, missing=missing, blocked=blocked, warnings=own_warnings,
        assumptions=assumptions, limitations=limitations, geometry=geometry, materials=materials,
        regions=regions, boundaries=boundaries, excitations=excitations, ports=ports, terminals=terminals,
        mesh_adaptive=mesh_adaptive, ctx=ctx, parameters=parameters,
        extraction_targets=_extraction_targets(stage, ctx), checks=checks, provenance=provenance,
    )


# ------------------------------- Stage F -----------------------------------


def _build_stage_f(project: Mapping[str, Any], root: Path, profile: Mapping[str, Any], v018: Mapping[str, Any], warnings: list[str]) -> dict[str, Any]:
    own_warnings = list(warnings) + list(profile.get("warnings", []))
    missing = list(STAGE_F_MISSING_BASE)
    md = project.get("maxwell_design") if isinstance(project.get("maxwell_design"), Mapping) else {}
    inputs = md.get("inputs") if isinstance(md.get("inputs"), Mapping) else {}
    stage_input = inputs.get("F") if isinstance(inputs.get("F"), Mapping) else None
    explicit = False
    if stage_input is not None:
        required = ("resonant_inductor", "coupling_spec", "geometry", "material_card", "excitations")
        if all(stage_input.get(k) not in (None, "", {}, []) for k in required):
            explicit = True
    candidate16 = bool(profile.get("is_16k5_candidate") or profile.get("candidate_only"))
    ref16 = _reference_16k5_facts(root) if candidate16 else None
    ref6 = _reference_6kw_facts(root) if profile.get("is_6kw_reference") else None
    if candidate16 and isinstance(ref16, Mapping):
        own_warnings.append("Stage F for 16.5 kW candidate inherits unconfirmed candidate interface; resonance >400 kHz requirement noted, Lr/Lr-integration NOT confirmed")
        missing.append("candidate.resonance_above_400khz_and_Lr_confirmation (unconfirmed)")
        missing = list(dict.fromkeys(missing))
    if explicit:
        status, input_status, blocked = "PLANNED", "COMPLETE", []
        missing = []
    else:
        status, input_status, blocked = "DESIGN_ONLY", "MISSING_INPUTS", ["CANDIDATE_PARAMETERS_UNCONFIRMED" if candidate16 else "DESIGN_ONLY_MISSING_3D_INPUTS"]
    geometry = {
        "model_scope": "MAGNETIC_INTEGRATION_TRANSFORMER_PLUS_RESONANT_INDUCTOR_PLACEHOLDER_DESIGN_ONLY",
        "mode": "EXPLICIT_PROJECT_INPUTS" if explicit else "PARAMETERIZED_PLACEHOLDER_DESIGN_ONLY",
        "units": "SI fields carry _m suffix; modeler presentation is mm via model_units='mm'",
        "dimensions": {
            "transformer_layer_count": profile.get("winding_layer_count"),
            "transformer_layer_sequence": profile.get("layer_sequence"),
            "resonant_inductor_target_Lr_H": None,
            "inductor_turns": None,
            "inductor_core_geometry": None,
            "shared_flux_path": None,
        },
        "resonant_inductor_placeholder": {
            "target_Lr_H": None,
            "integration_mode": "UNSPECIFIED (integrated winding vs separate coupled inductor vs leakage-based)",
            "winding_layout": None,
            "core_leg_and_gap": None,
            "coupling_to_transformer": None,
            "saturation_margin": None,
            "status": "PLACEHOLDER_NOT_DEFINED",
        },
        "transformer_part": {
            "source_stage": "C (single-post) / D (8-layer four-post) / E (16-layer four-post) depending on confirmed stack",
            "status": "NOT_CONFIRMED",
        },
        "reference_facts": ref16 if candidate16 else ref6,
        "build_features": ["PLACEHOLDER ONLY — no buildable 3D geometry or PyAEDT script until resonant inductor + coupling inputs are supplied"],
    }
    materials = {
        "copper": {"name": "copper", "sigma_s_m": float(project["winding"]["sigma_s_m"]) if isinstance(project.get("winding"), Mapping) and _is_number(project["winding"].get("sigma_s_m")) else None, "mu_r": 1.0},
        "core_transformer": {"name": None, "material_card": None, "status": "REQUIRES_VALIDATED_MATERIAL_CARD"},
        "core_resonant_inductor": {"name": None, "material_card": None, "status": "REQUIRES_VALIDATED_MATERIAL_CARD"},
        "dielectric": {"name": "dielectric", "epsilon_r": None, "loss_tangent": None, "status": "NOT_PROVIDED"},
        "vacuum": {"name": "vacuum", "sigma_s_m": 0.0, "mu_r": 1.0},
        "notes": "magnetic integration needs material curves for both transformer and resonant inductor cores (possibly shared core); none validated in stock projects",
    }
    regions = {
        "air_region": {"name": "Region", "material": "vacuum", "padding": REGION_PADDING, "purpose": "open boundary (placeholder)"},
        "conducting_bodies": ["transformer windings (TBD)", "resonant inductor winding (TBD)"],
        "core_bodies": ["transformer core (TBD)", "resonant inductor core or shared leg (TBD)"],
    }
    boundaries = [
        {"name": "region_open_boundary", "type": "natural/open", "detail": "vacuum Region (placeholder)"},
        {"name": "eddy_effects", "type": "conduction/eddy", "detail": "enable_eddy_effects on copper bodies = True; displacement current OFF (planned)"},
        {"name": "matrix_assignment", "type": "matrix", "detail": "planned multiport matrix covering transformer ports + resonant inductor port(s)"},
        {"name": "magnetic_coupling_boundary", "type": "coupling region", "detail": "shared/leakage flux coupling definition between transformer and resonant inductor TBD"},
        {"name": "core_loss_gate", "type": "loss model", "detail": "BLOCKED_REQUIRES_MATERIAL_CARD"},
    ]
    excitations = [
        {
            "case": "F_PLACEHOLDER", "solver": "TBD (EddyCurrent low-frequency / DC Conduction / AC loss)",
            "frequency_hz": None,
            "type": "PLACEHOLDER — transformer + resonant inductor port excitations, Lr target and load conditions not provided",
            "ports": None, "executed": False, "status": "NOT_DEFINED_DESIGN_ONLY",
        }
    ]
    ports = [
        {"name": "PRI_P", "kind": "transformer primary placeholder", "defined": False},
        {"name": "SEC_S", "kind": "transformer secondary placeholder", "defined": False},
        {"name": "LR_RESONANT", "kind": "resonant inductor port placeholder", "defined": False},
    ]
    terminals = [{"name": "TBD", "object": "TBD", "face": "TBD", "face_id_status": "NOT_DEFINED"}]
    mesh_adaptive = _mesh_adaptive("F")
    parameters = {
        "units": "SI",
        "values": {
            "transformer_layer_count": profile.get("winding_layer_count"),
            "transformer_layer_sequence": profile.get("layer_sequence"),
            "resonant_inductor_target_Lr_H": None,
            "coupling_k": None,
        },
        "placeholder": True,
        "reference_facts_available": bool((isinstance(ref16, Mapping) and ref16.get("available")) or (isinstance(ref6, Mapping) and ref6.get("available"))),
    }
    assumptions = [
        "F01: F 阶段为「磁集成变压器 + 谐振电感」参数化占位（DESIGN_ONLY）：项目未提供谐振电感目标 Lr、磁集成耦合路径、共享/独立磁芯几何、绕组布置与材料曲线。",
        "F02: 磁集成不是把变压器与电感损耗简单相加：需要明确共享磁通路径/漏感利用方式/耦合系数与饱和裕量；本规格不预设任何拓扑定稿。",
        "F03: 求解器映射：DC 电阻→DC Conduction；自感/互感/耦合与 Lr→EddyCurrent 低频或 Magnetostatic；AC 铜损→EddyCurrent 频域；磁芯损耗→显式材料曲线/CoreLoss 或 AC 损耗后处理；局部热点/热→独立非 Maxwell 热模块。",
        "F04: 6 kW 的 Lr 参考值（论文 70/85 nH 口径，存档重算 Lsc≈77.7 nH 仅作短路漏感代理）不是磁集成谐振电感定稿；16.5 kW 仅候选（谐振频率 >400 kHz 要求，网表/孔功能/激励未确认）。",
    ]
    limitations = [
        "DESIGN_ONLY：缺谐振电感 Lr 目标、3D 磁集成几何、材料曲线、端接与激励确认；不写 spec/脚本文件。",
        "未执行任何 Stage F 求解；executed=False。",
    ]
    ctx = {"status": status, "frequency_hz": None, "core_loss_readiness": "BLOCKED_REQUIRES_MATERIAL_CARD", "design_only": True}
    checks = _checks_stage(missing, {
        "stage_placeholder_contract": "magnetic integration transformer + resonant inductor placeholder with explicit missing checklist",
        "solver_mapping_documented": "DC Conduction / EddyCurrent / material-curve core loss / non-Maxwell thermal mapped explicitly",
    }, own_warnings)
    provenance = {
        "v018_plan": {"relpath": REL_V018_PLAN, "exists": bool(v018.get("exists")), "sha256": v018.get("sha256")},
        "reference_artifacts": [r for r in [ref16, ref6] if isinstance(r, Mapping)],
        "project_inputs": ["project.winding.layer_count/layer_sequence"],
    }
    return _stage_common(
        "F", status=status, input_status=input_status, missing=missing, blocked=blocked, warnings=own_warnings,
        assumptions=assumptions, limitations=limitations, geometry=geometry, materials=materials,
        regions=regions, boundaries=boundaries, excitations=excitations, ports=ports, terminals=terminals,
        mesh_adaptive=mesh_adaptive, ctx=ctx, parameters=parameters,
        extraction_targets=_extraction_targets("F", ctx), checks=checks, provenance=provenance,
    )


# ---------------------------------------------------------------------------
# Public: stage spec assembly
# ---------------------------------------------------------------------------


def _empty_result(schema: str, errors: list[str]) -> dict[str, Any]:
    return {
        "schema_version": schema,
        "module": "planarmag.studio.maxwell_design",
        "ok": False,
        "status": "INVALID_INPUT",
        "errors": list(errors),
        "hardware": HARDWARE_STATUS,
        "executed": False,
        "solver_invoked": False,
    }


def _bind_studio_winding(stage: dict, project: Mapping[str, Any], plan: dict) -> None:
    """Drop historical bridge/cut descriptions when the project uses routed copper."""
    geometry = stage["geometry"]
    layers = geometry["layer_stack"]
    winding = project.get("winding") or {}
    for layer in layers:
        side = layer["side"]
        winding_side = (winding.get("windings") or {}).get(side, {})
        layer["turns"] = winding_side.get("turns_per_layer")
        layer["connection"] = winding_side.get("connection")
        layer.update(plan.get("layer_fields", {}).get(layer["name"], {}))
    geometry.update({
        "model_scope": "STUDIO_ROUTED_COPPER" if stage["stage"] == "B" else "STUDIO_ROUTED_COPPER_WITH_LINEAR_CORE",
        "geometry_hash": plan.get("geometry_hash"), "layout_hash": plan.get("layout_hash"),
        "terminal_cuts": [], "build_features": ["PCB winding paths, plated barrels, pads, four external contacts"],
    })
    if plan:
        geometry["via_groups"] = plan["via_groups"]
        geometry["terminal_geometry"] = plan["terminal_geometry"]
        geometry["tracks"] = plan["tracks"]
        geometry["board"] = plan["board"]
        stage["parameters"]["values"]["layer_fields"] = plan["layer_fields"]
        stage["provenance"]["project_inputs"] = ["project.winding", "project.vias", "PCB geometry", "routed layout"]
        stage["mesh_adaptive"]["adaptive"]["minimum_passes"] = 2
        for target in stage["extraction_targets"]:
            if target["quantity"].startswith("L matrix"):
                target["quantity"] = "L matrix / self & mutual / M"
            if target["quantity"].startswith("AC copper loss"):
                target["quantity"] = "AC copper loss / SolidLoss total + P/S winding bodies including contacts"
        if stage["stage"] == "C" and geometry.get("core"):
            geometry["core"]["source"] = plan["core_source"]
    stage["terminals"] = plan.get("terminals", [])
    stage["regions"]["conducting_bodies"] = ["P", "S"]
    stage["regions"]["air_region"]["padding"] = "Zero on contact plane; absolute padding elsewhere"
    stage["boundaries"] = [b for b in stage["boundaries"] if b["name"] not in ("current_cuts", "region_open_boundary")]
    stage["boundaries"].append({"name": "contact_pairs", "type": "external current faces", "detail": "P_IN/P_OUT and S_IN/S_OUT on region boundary"})
    for port in stage["ports"]:
        side = port["name"][-1]
        port["location"] = f"{side}_IN / {side}_OUT"
    for excitation in stage["excitations"]:
        if excitation.get("port"):
            side = excitation["port"][-1]
            excitation["terminal"] = f"{side}_IN"
            excitation["return_terminal"] = f"{side}_OUT"
            excitation["convention"] = "Peak amplitude from RMS * sqrt(2); opposing terminal normals"
    stage["assumptions"] = ["Sinusoidal port excitation from RMS magnitudes and reference directions.",
                            "Linear materials, no displacement currents or calibrated core losses."]
    stage["limitations"] = ["Geometry and excitation plan only. Native mesh convergence and power balance pending."]
    if not plan.get("layout_hash"):
        stage["warnings"].append("Routed geometry pending. Use maxwell_winding.prepare_maxwell with the resolved design.")


def _build_all_stage_specs(project: Any, root: Path) -> dict[str, Any]:
    schema = "studio_maxwell_stage_specs_v1"
    errors = _validate_project(project)
    if errors:
        result = _empty_result(schema, errors)
        result.update({"stages": [], "by_stage": {}, "hardware": HARDWARE_STATUS})
        return result
    baseline_winding = _load_baseline_winding(root)
    v018 = _load_v018_stage_a(root)
    profile = _resolve_profile(project)
    winding_project = project
    projection = {}
    route_error = None
    if project.get("design_schema") == "PM-V1-R2":
        from planarmag.studio.maxwell_winding import project_stage_inputs

        try:
            winding_project = project_stage_inputs(project, baseline_winding.get("data") or {})
            projection = winding_project["maxwell_design"]["winding_projection"]
        except (ValueError, KeyError, IndexError, TypeError, OverflowError) as exc:
            route_error = f"PCB routing: {exc}"
    winding_geom = _resolve_winding_geometry(winding_project, baseline_winding, profile)
    if route_error:
        winding_geom["missing"].append(route_error)
        winding_geom["complete"] = False
        winding_geom["geometry_basis"] = "INCOMPLETE"
    core_info = _resolve_core(winding_project, winding_geom)
    if projection.get("core_error"):
        core_info["missing"].append(projection["core_error"])
        core_info["complete"] = False
        core_info["envelope"] = None
    warnings: list[str] = []

    stage_a = _build_stage_a(project, root, baseline_winding, v018)
    stage_b = _build_stage_b(winding_project, root, baseline_winding, profile, winding_geom, warnings)
    stage_c = _build_stage_c(winding_project, root, baseline_winding, v018, profile, winding_geom, core_info, warnings)
    if project.get("design_schema") == "PM-V1-R2" or (profile["winding_layer_count"] == 4 and not profile["is_spss_4layer"]):
        _bind_studio_winding(stage_b, winding_project, projection)
        _bind_studio_winding(stage_c, winding_project, projection)
    stage_d = _stage_de_placeholder(project, root, profile, "D", v018, warnings)
    stage_e = _stage_de_placeholder(project, root, profile, "E", v018, warnings)
    stage_f = _build_stage_f(project, root, profile, v018, warnings)
    stage_list = [stage_a, stage_b, stage_c, stage_d, stage_e, stage_f]
    by_stage = {s["stage"]: s for s in stage_list}
    counts: dict[str, int] = {}
    for s in stage_list:
        counts[s["status"]] = counts.get(s["status"], 0) + 1
    top_warnings: list[str] = list(profile.get("warnings", []))
    if not baseline_winding.get("exists"):
        top_warnings.append(f"baseline file missing/unreadable: {REL_BASELINE_WINDING}")
    if not v018.get("exists"):
        top_warnings.append(f"v018 plan artifact missing/unreadable: {REL_V018_PLAN}")
    result = {
        "schema_version": schema,
        "module": "planarmag.studio.maxwell_design",
        "ok": True,
        "status": "DRY_RUN_PLANNED",
        "hardware": HARDWARE_STATUS,
        "executed": False,
        "solver_invoked": False,
        "any_stage_executed": False,
        "project_id": profile["project_id"],
        "project_profile": profile,
        "counts": counts,
        "stage_ids": list(STAGE_IDS),
        "stages": stage_list,
        "by_stage": by_stage,
        "solver_mapping_policy": SOLVER_BY_QUANTITY,
        "solver_by_quantity_policy": SOLVER_BY_QUANTITY,
        "memory_gate_gib": dict(MEMORY_GATE_GIB),
        "memory_gate_floor_gib": MEMORY_GATE_FLOOR_GIB,
        "disk_gate_gib": DISK_GATE_GIB,
        "stage_notes": {
            "A": "2via coupon with pads + floating antipad plane; baseline dry-run geometry from V0.1.8 plan",
            "B": "4-layer project winding (SPPS or PSPS); non-Studio extensions use the EXPERIMENT-020 reference",
            "C": "single gapped post + 4-layer/multi-layer winding; core loss requires validated material card",
            "D": "8-layer four-post placeholder (DESIGN_ONLY unless full explicit inputs)",
            "E": "16-layer four-post placeholder/candidate (DESIGN_ONLY; 16.5 kW candidate never final)",
            "F": "magnetic integration transformer + resonant inductor placeholder (DESIGN_ONLY)",
        },
        "existing_evidence_hint": "call import_existing_maxwell_results() for real existing solver evidence and stage coverage",
        "coverage_summary": {
            "A": "PARTIAL existing coverage (PM020 terminal 16 groups: hz=0 DC Conduction + AC EddyCurrent, bare & landed pads/floating antipad; V0.1.6 benchmark + V0.1.7 low-freq anchor; canonical terminal power balance UNVERIFIED; V0.1.8 standalone DC attempt BLOCKED)",
            "B": "PARTIAL existing coverage (PM020 SPPS coarse/fine 4-layer single-post low-current linear lossless core)",
            "C": "PARTIAL existing coverage (same SPPS linear lossless core + gap 0.2 mm; no core loss/material curve)",
            "D": "NOT_COVERED (6 kW stored-matrix recalculation reference only)",
            "E": "NOT_COVERED (16.5 kW candidate BLOCKED)",
            "F": "NOT_COVERED",
        },
        "baseline": {
            "winding_relpath": REL_BASELINE_WINDING,
            "winding_exists": bool(baseline_winding.get("exists")),
            "winding_sha256": baseline_winding.get("sha256"),
            "v018_plan_relpath": REL_V018_PLAN,
            "v018_plan_exists": bool(v018.get("exists")),
            "v018_plan_sha256": v018.get("sha256"),
        },
        "warnings": list(dict.fromkeys(top_warnings)),
        "limitations": [
            "所有阶段 executed=False；仅干跑规格，不含任何新求解结果、收敛或精度声明。",
            "硬件 NOT_RELEASED：不可制造、上电、绝缘或热签核。",
            "A/B/C 干跑参数部分来自 SPPS 教学基线/规划草案，必须人工评审后才能申请真实运行。",
        ],
    }
    return _jsonable(result)


def maxwell_stage_specs(project: dict, *, root: str | Path | None = None) -> dict:
    """Return structured A–F Maxwell stage dry-run specifications for ``project``."""
    return _build_all_stage_specs(project, _repo_root(root))


def build_stage_plans(project: dict, *, root: str | Path | None = None) -> dict:
    """Alias of :func:`maxwell_stage_specs`."""
    return maxwell_stage_specs(project, root=root)


# ---------------------------------------------------------------------------
# Public: preflight
# ---------------------------------------------------------------------------


def _integrity_checks(root: Path, *, required: Sequence[str], optional: Sequence[str] = ()) -> tuple[list[dict[str, Any]], list[str]]:
    entries: list[dict[str, Any]] = []
    failed: list[str] = []
    seen: set[str] = set()
    for rel in list(required) + list(optional):
        if rel in seen:
            continue
        seen.add(rel)
        is_required = rel in required
        path = root / rel
        exists = path.is_file()
        sha = None
        parse_ok = None
        error = None
        if exists:
            try:
                sha = _sha256_file(path)
                if path.suffix.lower() == ".json":
                    json.loads(path.read_text(encoding="utf-8-sig"))
                    parse_ok = True
            except Exception as exc:
                parse_ok = False
                error = f"{type(exc).__name__}: {exc}"
        else:
            parse_ok = False
        status = "PASS" if exists and parse_ok is not False else ("FAIL" if is_required else "WARN")
        if is_required and status == "FAIL":
            failed.append(f"required file missing/unreadable: {rel}")
        entries.append({
            "relpath": rel, "exists": exists, "required": bool(is_required),
            "sha256": sha, "parse_ok": parse_ok, "status": status, "error": error,
        })
    return entries, failed


def preflight_maxwell_design(stage: str, project: dict, *, root: str | Path | None = None) -> dict:
    """Read-only input/resource/process/file integrity preflight; never launches a solver."""
    schema = "studio_maxwell_preflight_v1"
    stage_token, stage_errors = _normalize_stage(stage)
    if stage_errors:
        out = _empty_result(schema, stage_errors)
        out.update({"stage": stage if isinstance(stage, str) else None, "ready": False, "checks": [], "missing_inputs": []})
        return out
    stage = stage_token
    assert stage is not None
    project_errors = _validate_project(project)
    if project_errors:
        out = _empty_result(schema, project_errors)
        out.update({"stage": stage, "ready": False, "checks": [], "missing_inputs": []})
        return out
    root_path = _repo_root(root)
    specs = _build_all_stage_specs(project, root_path)
    spec = specs["by_stage"][stage]
    missing = list(spec["missing_inputs"])
    input_status = spec["input_status"]
    spec_status = spec["status"]

    checks: list[dict[str, Any]] = []
    blocking: list[str] = []
    # Static input checks
    if missing:
        checks.append({"name": "input_completeness", "status": "FAIL", "detail": f"{len(missing)} missing input(s): " + "; ".join(missing)})
    else:
        checks.append({"name": "input_completeness", "status": "PASS", "detail": "stage inputs resolved for dry-run specification"})
    if spec_status == "DESIGN_ONLY":
        checks.append({"name": "stage_design_only", "status": "WARN", "detail": "DESIGN_ONLY placeholder: missing full 3D geometry/material curves/excitations; not runnable"})
        blocking.append("DESIGN_ONLY_MISSING_3D_INPUTS")
    if input_status == "MISSING_INPUTS":
        blocking.append("MISSING_INPUTS")
    if spec["blocked_reasons"]:
        blocking.extend(r for r in spec["blocked_reasons"] if r not in blocking)

    # Live read-only probes
    memory = _probe_memory()
    available = memory.get("available_gib")
    total = memory.get("total_gib")
    gate = max(float(MEMORY_GATE_GIB[stage]), MEMORY_GATE_FLOOR_GIB)
    if available is None:
        mem_status = "UNVERIFIED"
        mem_passed = False
        blocking.append("MEMORY_PROBE_UNAVAILABLE")
        checks.append({"name": "memory_gate", "status": mem_status, "detail": f"available memory unknown ({memory.get('error')}); gate {gate} GiB fails closed"})
    else:
        mem_passed = available >= gate
        mem_status = "PASS" if mem_passed else "FAIL"
        if not mem_passed:
            blocking.append("MEMORY_BELOW_GATE")
        checks.append({
            "name": "memory_gate", "status": mem_status,
            "detail": f"available {available:.3f} GiB vs stage {stage} gate {gate} GiB (floor {MEMORY_GATE_FLOOR_GIB} GiB, never lowered); source={memory.get('source')}",
        })

    try:
        disk = _probe_disk(root_path)
        disk_passed = disk["free_gib"] >= DISK_GATE_GIB
        disk_status = "PASS" if disk_passed else "FAIL"
        if not disk_passed:
            blocking.append("DISK_BELOW_GATE")
            checks.append({"name": "disk_gate", "status": disk_status, "detail": f"free {disk['free_gib']:.3f} GiB < {DISK_GATE_GIB} GiB at {disk['path']}"})
        else:
            checks.append({"name": "disk_gate", "status": disk_status, "detail": f"free {disk['free_gib']:.3f} GiB >= {DISK_GATE_GIB} GiB at {disk['path']}"})
    except Exception as exc:  # pragma: no cover - platform dependent
        disk = {"error": f"{type(exc).__name__}: {exc}"}
        disk_passed = False
        blocking.append("DISK_PROBE_UNAVAILABLE")
        checks.append({"name": "disk_gate", "status": "UNVERIFIED", "detail": f"disk probe failed: {disk['error']}"})

    procs = _probe_processes()
    running = procs.get("running", [])
    process_passed = bool(procs.get("probe_available")) and not running
    if not procs.get("probe_available"):
        blocking.append("PROCESS_PROBE_UNAVAILABLE")
        checks.append({"name": "aedt_process_gate", "status": "UNVERIFIED", "detail": f"process probe unavailable ({procs.get('error')}); fails closed"})
    elif running:
        blocking.append("EXISTING_AEDT_PROCESS_RUNNING")
        checks.append({
            "name": "aedt_process_gate", "status": "FAIL",
            "detail": "existing monitored process(es) running: " + ", ".join(f"{p['name']}(pid={p['pid']})" for p in running) + "; left untouched, run blocked",
        })
    else:
        checks.append({"name": "aedt_process_gate", "status": "PASS", "detail": "no ansysedt/MAXWELLCOMENGINE/3dedy process observed"})

    # File integrity (read-only hashing/parsing of baseline + existing evidence artifacts)
    baseline_used = bool(spec["provenance"].get("baseline_winding", {}).get("used_keys")) if isinstance(spec.get("provenance"), Mapping) else False
    if stage == "A":
        required_files = [REL_V018_PLAN]
    elif stage in ("B", "C"):
        required_files = [REL_BASELINE_WINDING] if baseline_used else []
    else:
        required_files = []
    optional_files = [
        REL_V018_PLAN, REL_PM020_WINDING_REPORT, REL_PM020_SUMMARY, REL_V016_COMPLETE,
        REL_V017_LOWFREQ, REL_V018_DC, REL_V018_TERMINAL_BALANCE,
    ]
    integrity, integrity_failed = _integrity_checks(root_path, required=required_files, optional=optional_files)
    for entry in integrity:
        checks.append({
            "name": "file_integrity:" + entry["relpath"],
            "status": "PASS" if entry["status"] == "PASS" else ("FAIL" if entry["status"] == "FAIL" else "WARN"),
            "detail": ("exists, json parsed, sha256=" + str(entry["sha256"])[:16] + "...") if entry["status"] == "PASS" else ("missing/unreadable required file" if entry["status"] == "FAIL" else "optional evidence file missing/unreadable"),
        })
        if entry["status"] == "FAIL":
            blocking.append("FILE_INTEGRITY_FAILED")
    if integrity_failed:
        blocking.extend(integrity_failed)

    if spec_status == "BLOCKED":
        overall = "BLOCKED"
    elif spec_status == "DESIGN_ONLY":
        overall = "DESIGN_ONLY"
    elif not (mem_passed and disk_passed and process_passed) or integrity_failed:
        overall = "BLOCKED"
    elif missing or input_status != "COMPLETE":
        overall = "BLOCKED"
    else:
        overall = "READY"
    blocking = list(dict.fromkeys(blocking))
    ready = overall == "READY"
    result = {
        "schema_version": schema,
        "module": "planarmag.studio.maxwell_design",
        "ok": True,
        "status": overall,
        "ready": ready,
        "ready_meaning": "READY only means static inputs + live resource/process gates pass for a future dry-run review; it is NOT execution approval and launches nothing",
        "stage": stage,
        "stage_name": STAGE_NAMES[stage],
        "hardware": HARDWARE_STATUS,
        "executed": False,
        "solver_launched": False,
        "solver_invoked": False,
        "read_only": True,
        "input_status": input_status,
        "stage_spec_status": spec_status,
        "stage_spec_sha256": canonical_sha256(spec),
        "missing_inputs": missing,
        "blocking_reasons": blocking,
        "input_checks": list(spec["preflight"]["checks"]),
        "resource_checks": {
            "memory": {
                "available_gib": None if available is None else round(float(available), 3),
                "total_gib": None if total is None else round(float(total), 3),
                "gate_gib": gate,
                "floor_gib": MEMORY_GATE_FLOOR_GIB,
                "threshold_never_lowered": True,
                "passed": bool(mem_passed),
                "status": mem_status,
                "source": memory.get("source"),
                "error": memory.get("error"),
            },
            "disk": {
                "free_gib": None if "free_gib" not in disk else round(float(disk["free_gib"]), 3),
                "gate_gib": DISK_GATE_GIB,
                "passed": bool(disk_passed),
                "path": disk.get("path"),
                "error": disk.get("error"),
            },
            "processes": {
                "checked_names": procs.get("checked_names", list(MONITORED_PROCESS_NAMES)),
                "probe_available": bool(procs.get("probe_available")),
                "source": procs.get("source"),
                "running": running,
                "aedt_or_engine_running": bool(running),
                "passed": bool(process_passed),
                "error": procs.get("error"),
                "action": "read-only probe; processes are never killed or signalled by this module",
            },
        },
        "file_integrity": integrity,
        "checks": checks,
        "warnings": list(spec["warnings"]),
        "limitations": [
            "只读预检：不降低内存门槛、不启动/调用 AEDT/Maxwell、不结束或干预已有进程。",
            "READY 仅表示干跑评审前置条件通过，不授权真实求解；任何真实运行仍需人工审批、预算与独立证据链。",
            "现有 AEDT 并发会话（若存在）必须保持不动，等待其自然结束后再评审。",
        ],
    }
    return _jsonable(result)


# ---------------------------------------------------------------------------
# Public: PyAEDT case spec (dry-run files only)
# ---------------------------------------------------------------------------


def _simulation_plan(stage: str, spec: Mapping[str, Any]) -> list[dict[str, Any]]:
    freq = None
    for exc in spec.get("excitations", []):
        if isinstance(exc, Mapping) and _is_number(exc.get("frequency_hz")) and exc.get("solver") == "EddyCurrent":
            freq = float(exc["frequency_hz"])
            break
    f_tag = f"{freq:g}Hz" if freq is not None else "freq_tbd"
    if stage == "A":
        return [
            {"case_id": "A1_EC_coarse_100k", "solver": "EddyCurrent", "solution_type": "EddyCurrent", "frequency_hz": 100000.0, "mesh": "coarse", "max_length_m": 0.0002, "max_elements": 150000, "required": True, "executed": False, "status": "PLANNED_NOT_EXECUTED", "targets": ["R_ac", "SolidLoss total + per-body", "terminal V/I/complex power", "J/B grids", "convergence + mesh stats"]},
            {"case_id": "A2_EC_fine_100k", "solver": "EddyCurrent", "solution_type": "EddyCurrent", "frequency_hz": 100000.0, "mesh": "fine", "max_length_m": 0.00015, "max_elements": 300000, "required": True, "executed": False, "status": "PLANNED_NOT_EXECUTED", "targets": ["two-level mesh convergence vs A1"]},
            {"case_id": "A3_EC_coarse_400k_optional", "solver": "EddyCurrent", "solution_type": "EddyCurrent", "frequency_hz": 400000.0, "mesh": "coarse", "max_length_m": 0.0002, "max_elements": 150000, "required": False, "executed": False, "status": "PLANNED_NOT_EXECUTED", "targets": ["400 kHz skin/proximity trend"]},
            {"case_id": "A_DC1_coarse_1A", "solver": "DC Conduction", "solution_type": "DC Conduction", "frequency_hz": None, "mesh": "coarse", "max_length_m": 0.0002, "max_elements": 150000, "required": True, "executed": False, "status": "PLANNED_NOT_EXECUTED", "targets": ["R_dc = P/I^2", "DC terminal voltage"]},
        ]
    if stage == "B":
        return [
            {"case_id": f"B1_EC_coarse_{f_tag}", "solver": "EddyCurrent", "solution_type": "EddyCurrent", "frequency_hz": freq, "mesh": "coarse", "max_length_m": 0.0002, "max_elements": 350000, "required": True, "executed": False, "status": "PLANNED_NOT_EXECUTED", "targets": ["SolidLoss total + P/S split", "port V/I/complex power", "J/B grids", "convergence"]},
            {"case_id": f"B2_EC_fine_{f_tag}", "solver": "EddyCurrent", "solution_type": "EddyCurrent", "frequency_hz": freq, "mesh": "fine", "max_length_m": 0.00015, "max_elements": 600000, "required": False, "executed": False, "status": "PLANNED_NOT_EXECUTED", "targets": ["two-level mesh convergence vs B1"]},
            {"case_id": "B_LF_EC_100Hz_optional", "solver": "EddyCurrent", "solution_type": "EddyCurrent", "frequency_hz": 100.0, "mesh": "coarse", "max_length_m": 0.0002, "max_elements": 350000, "required": False, "executed": False, "status": "PLANNED_NOT_EXECUTED", "targets": ["low-frequency inductance matrix anchor (Lm, Lsc, k; linear core assumed only if core present)"]},
            {"case_id": "B_DC_optional", "solver": "DC Conduction", "solution_type": "DC Conduction", "frequency_hz": None, "mesh": "coarse", "max_length_m": 0.0002, "max_elements": 350000, "required": False, "executed": False, "status": "PLANNED_NOT_EXECUTED", "targets": ["R_dc anchor"]},
        ]
    if stage == "C":
        return [
            {"case_id": f"C1_EC_coarse_{f_tag}", "solver": "EddyCurrent", "solution_type": "EddyCurrent", "frequency_hz": freq, "mesh": "coarse", "max_length_m": 0.0002, "max_elements": 600000, "required": True, "executed": False, "status": "PLANNED_NOT_EXECUTED", "targets": ["SolidLoss per body", "port V/I/complex power", "B in core/gap", "flux-linkage inductance (UNVERIFIED until checked)"]},
            {"case_id": f"C2_EC_fine_{f_tag}_optional", "solver": "EddyCurrent", "solution_type": "EddyCurrent", "frequency_hz": freq, "mesh": "fine", "max_length_m": 0.00015, "max_elements": 1000000, "required": False, "executed": False, "status": "PLANNED_NOT_EXECUTED", "targets": ["two-level mesh convergence vs C1"]},
            {"case_id": "C_LF_EC_100Hz_optional", "solver": "EddyCurrent", "solution_type": "EddyCurrent", "frequency_hz": 100.0, "mesh": "coarse", "max_length_m": 0.0002, "max_elements": 600000, "required": False, "executed": False, "status": "PLANNED_NOT_EXECUTED", "targets": ["low-frequency Lm/Lsc/k anchor under linear lossless core assumption (not certified R_dc)"]},
            {"case_id": "C_CORE_LOSS_conditional", "solver": "EddyCurrent/CoreLoss or Magnetic Transient", "solution_type": "EddyCurrent (conditional) / Magnetic Transient (conditional)", "frequency_hz": freq, "mesh": "coarse", "required": True, "executed": False, "status": "BLOCKED_REQUIRES_MATERIAL_CARD", "targets": ["CoreLoss (W)", "core loss density (W/m^3)"], "blocked_by": "validated core material card/Steinmetz or CoreLoss coefficients with validity range"},
            {"case_id": "C_DC_optional", "solver": "DC Conduction", "solution_type": "DC Conduction", "frequency_hz": None, "mesh": "coarse", "max_length_m": 0.0002, "required": False, "executed": False, "status": "PLANNED_NOT_EXECUTED", "targets": ["R_dc per port"]},
        ]
    return []


def _solver_settings(stage: str, spec: Mapping[str, Any], project: Mapping[str, Any]) -> dict[str, Any]:
    freq = None
    for exc in spec.get("excitations", []):
        if isinstance(exc, Mapping) and _is_number(exc.get("frequency_hz")) and exc.get("solver") == "EddyCurrent":
            freq = float(exc["frequency_hz"])
            break
    settings: dict[str, Any] = {
        "eddy_current": {
            "solution_type": "EddyCurrent",
            "aedt_runtime_category_expected": "AC Magnetic",
            "setup_name": "Setup_EC",
            "setup_props_template": {
                "MaximumPasses": MAXWELL_PASSES,
                "MinimumPasses": MAXWELL_MIN_PASSES,
                "MinimumConvergedPasses": 1,
                "PercentError": MAXWELL_PERCENT_ERROR,
                "Frequency": f"{freq:g}Hz" if freq is not None else None,
                "SolveMatrixAtLast": True,
            },
            "eddy_effects": True,
            "displacement_current": False,
            "matrix_assignment": {"type": "MatrixACMagnetic", "name": "Matrix1", "sources": [p["name"] for p in spec.get("ports", []) if isinstance(p, Mapping) and "name" in p]},
            "frequency_sweep": None,
            "cores": MAXWELL_CORES,
            "note": "Exact cut names / terminal assignment APIs for multi-layer models remain unverified; dry-run settings only.",
        },
        "dc_conduction": {
            "solution_type": "DC Conduction",
            "aedt_setup_template": "DCConduction",
            "setup_name": "Setup_DC",
            "setup_props_template": {
                "MaximumPasses": MAXWELL_PASSES,
                "MinimumPasses": MAXWELL_MIN_PASSES,
                "MinimumConvergedPasses": 1,
                "PercentError": MAXWELL_PERCENT_ERROR,
            },
            "frequency_sweep": None,
            "inlet": "I_in / I_P current terminal",
            "outlet": "Sink_out / S_SINK sink (0 V reference)",
            "cores": MAXWELL_CORES,
            "note": "DCConduction template keys; Frequency/sweep are EddyCurrent-only and must not be set (V0.1.18 API baseline).",
        },
        "magnetostatic": {
            "solution_type": "Magnetostatic",
            "setup_name": "Setup_MS",
            "frequency_hz": None,
            "status": "OPTIONAL_ALTERNATIVE_NOT_EXERCISED",
            "note": "Alternative for pure L matrix extraction when eddy currents are negligible; not exercised in existing repo runs.",
        },
        "magnetic_transient": {
            "solution_type": "Magnetic Transient",
            "status": "CONDITIONAL_ESCALATION_ONLY",
            "condition": "core saturation, DC bias, nonlinear B-H or non-sinusoidal waveforms",
            "note": "Not planned as a default; requires separate material/waveform/budget plan.",
        },
        "core_loss": {
            "status": spec["solver_by_quantity"]["core_loss"]["readiness"],
            "material_loss_model_required": True,
            "steinmetz_or_curve": "must come from validated material card/project curve; NOT inferred from copper SolidLoss",
            "note": "No validated core material card present in stock projects.",
        },
        "thermal": {
            "maxwell_solver": False,
            "tool": "separate thermal module (Icepak/Mechanical/external thermal network)",
            "status": "OUT_OF_SCOPE",
            "note": "Local hotspot/temperature rise never produced by this Maxwell design layer.",
        },
    }
    if spec["geometry"].get("layout_hash"):
        eddy = settings["eddy_current"]
        eddy["setup_name"] = "PM020"
        eddy["setup_props_template"]["MinimumPasses"] = spec["mesh_adaptive"]["adaptive"]["minimum_passes"]
        eddy["note"] = "Routed candidate with four external current faces. Native execution requires the resource preflight."
    return settings


def _render_dry_run_script(stage: str, project_id: str, spec_sha: str, spec_filename: str) -> str:
    safe_pid = re.sub(r"[^A-Za-z0-9._-]+", "_", project_id)[:80] or "project"
    return f'''"""DRY-RUN PREVIEW ONLY - Maxwell stage {stage} PyAEDT case skeleton.

Generated by planarmag.studio.maxwell_design for project {safe_pid}.
This file was written but NEVER executed. It is a human-review preview only:
  * it does NOT load Ansys/PyAEDT modules and does NOT connect to AEDT;
  * it does NOT call any solver routine and produces NO solver result;
  * hardware remains NOT_RELEASED.

To review the intended call sequence, open {spec_filename} (solver-neutral JSON).
Any future live runner must be implemented, reviewed and approved separately.
"""

from __future__ import annotations

import json
from pathlib import Path

SPEC_FILENAME = {spec_filename!r}
EXPECTED_SPEC_SHA256 = {spec_sha!r}
EMBEDDED_SPEC_SHA256 = "@SPEC_SHA256@"
STAGE = {stage!r}
HARDWARE = "NOT_RELEASED"
DRY_RUN_ONLY = True
SOLVER_INVOKED = False


def load_spec_preview() -> dict:
    """Load the sibling JSON specification (read-only, no solver/AEDT import)."""
    path = Path(__file__).with_name(SPEC_FILENAME)
    if not path.is_file():
        return {{"ok": False, "status": "SPEC_FILE_MISSING", "path": str(path)}}
    spec = json.loads(path.read_text(encoding="utf-8"))
    return {{"ok": True, "stage": spec.get("stage"), "status": spec.get("status"), "executed": spec.get("executed"), "spec_sha256": spec.get("spec_sha256")}}


def main() -> int:
    preview = load_spec_preview()
    print("DRY-RUN PREVIEW ONLY - no AEDT launch, no PyAEDT import, no solve, hardware NOT_RELEASED")
    print(json.dumps({{"stage": STAGE, "embedded_spec_sha256": EMBEDDED_SPEC_SHA256, "expected_spec_sha256": EXPECTED_SPEC_SHA256, "preview": preview}}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''.replace("@SPEC_SHA256@", spec_sha)


def build_pyaedt_case_spec(stage: str, project: dict, out_dir: str | Path, *, root: str | Path | None = None, write_script: bool = True) -> dict:
    """Write a deterministic solver-neutral case spec (+ optional dry-run preview script) into out_dir only."""
    schema = "studio_maxwell_case_spec_v1"
    stage_token, stage_errors = _normalize_stage(stage)
    if stage_errors:
        return _empty_result(schema, stage_errors)
    stage = stage_token
    assert stage is not None
    project_errors = _validate_project(project)
    if project_errors:
        out = _empty_result(schema, project_errors)
        out.update({"stage": stage})
        return out
    if not isinstance(out_dir, (str, Path)) or (isinstance(out_dir, str) and not out_dir.strip()):
        out = _empty_result(schema, ["out_dir: must be a non-empty path string or Path"])
        out.update({"stage": stage})
        return out
    out_path = Path(out_dir)
    if out_path.exists() and not out_path.is_dir():
        out = _empty_result(schema, [f"out_dir: exists and is not a directory: {out_path}"])
        out.update({"stage": stage})
        return out
    root_path = _repo_root(root)
    specs = _build_all_stage_specs(project, root_path)
    spec = specs["by_stage"][stage]
    preflight = preflight_maxwell_design(stage, project, root=root_path)
    warnings = list(spec.get("warnings", []))
    if spec["status"] in ("BLOCKED", "DESIGN_ONLY") or spec["input_status"] != "COMPLETE":
        is_blocked_inputs = spec["input_status"] != "COMPLETE" or spec["status"] == "BLOCKED"
        return _jsonable({
            "schema_version": schema,
            "module": "planarmag.studio.maxwell_design",
            "ok": False,
            "status": "BLOCKED",
            "reason": "MISSING_INPUTS" if is_blocked_inputs else "DESIGN_ONLY_MISSING_INPUTS",
            "stage": stage,
            "stage_name": STAGE_NAMES[stage],
            "project_id": specs.get("project_id"),
            "hardware": HARDWARE_STATUS,
            "executed": False,
            "solver_invoked": False,
            "pyaedt_imported": False,
            "written_files": [],
            "missing_inputs": list(spec.get("missing_inputs", [])),
            "blocked_reasons": list(spec.get("blocked_reasons", [])),
            "warnings": warnings,
            "preflight": preflight,
            "spec": None,
            "script": None,
            "note": "Inputs insufficient: no case spec JSON or PyAEDT script was written; nothing was executed.",
        })
    payload: dict[str, Any] = {
        "schema_version": schema,
        "module": "planarmag.studio.maxwell_design",
        "stage": stage,
        "stage_name": STAGE_NAMES[stage],
        "stage_name_en": STAGE_NAMES_EN[stage],
        "project_id": specs.get("project_id"),
        "hardware": HARDWARE_STATUS,
        "status": "DRY_RUN",
        "executed": False,
        "solver_invoked": False,
        "pyaedt_imported": False,
        "solver_neutral": True,
        "solver_by_quantity": spec["solver_by_quantity"],
        "solver_settings": _solver_settings(stage, spec, project),
        "geometry": spec["geometry"],
        "materials": spec["materials"],
        "regions": spec["regions"],
        "boundaries": spec["boundaries"],
        "excitations": spec["excitations"],
        "ports": spec["ports"],
        "terminals": spec["terminals"],
        "mesh_adaptive": spec["mesh_adaptive"],
        "simulation_plan": _simulation_plan(stage, spec),
        "outputs": spec["extraction_targets"],
        "parameters": spec["parameters"],
        "preflight": spec["preflight"],
        "assumptions": spec["assumptions"],
        "limitations": spec["limitations"],
        "warnings": warnings,
        "missing_inputs": [],
        "provenance": spec["provenance"],
        "project_profile": specs.get("project_profile"),
        "baseline": specs.get("baseline"),
    }
    payload = _jsonable(payload)
    spec_sha = canonical_sha256(payload)
    file_obj = dict(payload)
    file_obj["spec_sha256"] = spec_sha
    spec_filename = f"maxwell_{stage}_case_spec.json"
    spec_path = out_path / spec_filename
    spec_text = json.dumps(file_obj, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    written: list[str] = []
    try:
        _atomic_write_text(spec_path, spec_text)
        written.append(str(spec_path))
        spec_file_sha = _sha256_file(spec_path)
        script_info = None
        if write_script:
            script_text = _render_dry_run_script(stage, str(specs.get("project_id")), spec_sha, spec_filename)
            script_path = out_path / f"maxwell_{stage}_pyaedt_dry_run.py"
            _atomic_write_text(script_path, script_text)
            written.append(str(script_path))
            script_info = {
                "filename": script_path.name,
                "path": str(script_path),
                "sha256": _sha256_file(script_path),
                "executed": False,
                "executed_by_this_module": False,
                "pyaedt_imported": False,
                "note": "DRY-RUN preview script only; never executed by this module; it neither imports ansys/pyaedt nor calls any solver",
            }
    except OSError as exc:
        out = _empty_result(schema, [f"out_dir write failed: {type(exc).__name__}: {exc}"])
        out.update({"stage": stage, "status": "BLOCKED", "reason": "OUT_DIR_WRITE_FAILED", "written_files": written})
        return out
    return _jsonable({
        "schema_version": schema,
        "module": "planarmag.studio.maxwell_design",
        "ok": True,
        "status": "DRY_RUN",
        "reason": None,
        "stage": stage,
        "stage_name": STAGE_NAMES[stage],
        "project_id": specs.get("project_id"),
        "hardware": HARDWARE_STATUS,
        "executed": False,
        "solver_invoked": False,
        "pyaedt_imported": False,
        "out_dir": str(out_path),
        "written_files": written,
        "spec_sha256": spec_sha,
        "spec_file_sha256": spec_file_sha,
        "script": script_info,
        "missing_inputs": [],
        "warnings": warnings,
        "preflight": preflight,
        "spec": file_obj,
    })


# ---------------------------------------------------------------------------
# Public: read-only import of existing real Maxwell evidence
# ---------------------------------------------------------------------------


def _missing_block(kind: str, relpaths: Sequence[str]) -> dict[str, Any]:
    return {
        "available": False,
        "status": "MISSING",
        "kind": kind,
        "missing_paths": list(relpaths),
        "note": "artifact file(s) missing; no numeric value fabricated",
    }


def _evidence_entry(evidence_id: str, label: str, relpaths: Sequence[str], loaded: Mapping[str, Any], *, status: str | None = None, source_tier: str | None = None, stage_coverage: Sequence[str] = (), scope: str = "", limitations: Sequence[str] = ()) -> dict[str, Any]:
    files = []
    for rel in relpaths:
        info = loaded.get(rel, {})
        files.append({"relpath": rel, "exists": bool(info.get("exists")), "sha256": info.get("sha256"), "error": info.get("error")})
    present = all(f["exists"] for f in files) and bool(files)
    return {
        "id": evidence_id,
        "label": label,
        "source_tier": source_tier,
        "status": status or ("PRESENT" if present else "MISSING"),
        "available": present,
        "stage_coverage": list(stage_coverage),
        "scope": scope,
        "limitations": list(limitations),
        "files": files,
    }


def import_existing_maxwell_results(*, root: str | Path | None = None) -> dict:
    """Read-only import of existing real Maxwell evidence with explicit coverage/boundaries."""
    root_path = _repo_root(root)
    schema = "studio_maxwell_existing_results_v1"
    relpaths = [
        REL_BASELINE_WINDING, REL_V018_PLAN,
        REL_PM020_WINDING_REPORT, REL_PM020_SUMMARY, REL_PM020_TERMINALS_CSV,
        REL_V014_SUMMARY, REL_V016_COMPLETE, REL_V017_LOWFREQ,
        REL_V018_DC, REL_V018_TERMINAL_BALANCE,
        REL_MATRIX6K_RECALC, REL_MATRIX6K_SR, REL_MATRIX6K_16K5, REL_MATRIX6K_DIFF,
    ]
    loaded: dict[str, dict[str, Any]] = {}
    for rel in relpaths:
        path = root_path / rel
        exists = path.is_file()
        sha = None
        error = None
        if exists:
            try:
                sha = _sha256_file(path)
            except Exception as exc:  # pragma: no cover - defensive
                error = f"{type(exc).__name__}: {exc}"
        loaded[rel] = {"relpath": rel, "exists": exists, "sha256": sha, "error": error}

    def load_json(rel: str) -> tuple[Any, dict[str, Any]]:
        exists, data, sha, error = _load_json_file(root_path / rel)
        loaded[rel] = {"relpath": rel, "exists": exists, "sha256": sha, "error": error}
        return data, loaded[rel]

    missing_sources: list[str] = []
    warnings: list[str] = []
    results: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []

    # ---------------- PM020 SPPS 4-layer ----------------
    spps_report, spps_report_info = load_json(REL_PM020_WINDING_REPORT)
    summary, summary_info = load_json(REL_PM020_SUMMARY)
    winding_input, winding_input_info = load_json(REL_BASELINE_WINDING)
    spps: dict[str, Any]
    spps_runs_rows: list[dict[str, Any]] = []
    if isinstance(spps_report, Mapping) and isinstance(spps_report.get("runs"), list) and spps_report["runs"]:
        runs_by_mesh: dict[str, dict[str, Any]] = {}
        for run in spps_report["runs"]:
            case = run.get("case") if isinstance(run.get("case"), Mapping) else {}
            mesh = str(case.get("mesh") or run.get("case_id", "")).split(".")[-1]
            l_h = run.get("l_h") or [[None, None], [None, None]]
            row = {
                "case_id": run.get("case_id") or (run.get("case") or {}).get("case_id"),
                "mesh": mesh,
                "frequency_hz": (run.get("case") or {}).get("hz"),
                "state": run.get("state"),
                "source_tier": "L3_MAXWELL_3D_EXISTING_SPPS",
                "hardware": run.get("hardware", HARDWARE_STATUS),
                "Lpp_H": l_h[0][0] if len(l_h) > 0 and len(l_h[0]) > 0 else None,
                "Lss_H": l_h[1][1] if len(l_h) > 1 and len(l_h[1]) > 1 else None,
                "M_H": l_h[0][1] if len(l_h) > 0 and len(l_h[0]) > 1 else None,
                "two_M_H": 2.0 * l_h[0][1] if len(l_h) > 0 and len(l_h[0]) > 1 and _is_number(l_h[0][1]) else None,
                "Lm_2M_H": run.get("lm_2m_h"),
                "Lsc_H": run.get("lsc_h"),
                "Lsc_ideal_H": run.get("lsc_ideal_h"),
                "k": run.get("k"),
                "loss_W": run.get("loss_w"),
                "matrix_power_W": run.get("matrix_power_w"),
                "post_mean_bz_rms_T": run.get("post_mean_bz_rms_t"),
                "section_b_rms_max_T": run.get("section_b_rms_max_t"),
                "volume_loss_W": run.get("volume_w"),
                "z_ohm": run.get("z_ohm"),
                "l_h": l_h,
                "i_rms_a": run.get("i_rms_a"),
                "tetrahedra": run.get("tetrahedra"),
                "passes": run.get("passes"),
                "energy_error_pct": (run.get("checks") or {}).get("energy_pct"),
                "run_s": run.get("run_s"),
                "attempt": run.get("attempt"),
                "source": run.get("source"),
                "assumption": run.get("assumption"),
                "material": run.get("material"),
                "scope_note": "PM020 4-layer single-post SPPS teaching case at low current (I_P = 1.0 - j0.25 A rms, I_S = -2.0 A rms, 100 kHz); linear lossless core (mu_r 1300), dielectric and end return plates are modelling assumptions; NOT a product material or complete converter; NOT core-loss/saturation/full-load evidence.",
            }
            spps_runs_rows.append(row)
            runs_by_mesh[mesh] = row
            results.append({
                "kind": "spps_4layer", "stage": "B/C", "case_id": row["case_id"], "mesh": mesh,
                "status": row["state"], "frequency_hz": row["frequency_hz"],
                "metrics": {k: row[k] for k in ("Lpp_H", "Lss_H", "M_H", "two_M_H", "Lm_2M_H", "Lsc_H", "k", "loss_W", "post_mean_bz_rms_T", "tetrahedra", "passes", "energy_error_pct")},
                "scope": "PM020 SPPS low-current linear lossless-core single-post teaching case; NOT full-load/core-loss/thermal",
                "source": row["source"],
            })
        mesh_delta = None
        if "coarse" in runs_by_mesh and "fine" in runs_by_mesh:
            coarse, fine = runs_by_mesh["coarse"], runs_by_mesh["fine"]
            checks_in_file = spps_report.get("checks") if isinstance(spps_report.get("checks"), Mapping) else {}

            def rel_delta(a: Any, b: Any) -> float | None:
                if _is_number(a) and _is_number(b) and float(b) != 0.0:
                    return abs(float(a) - float(b)) / abs(float(b))
                return None

            computed = {
                "lm_2m_h": rel_delta(coarse.get("Lm_2M_H"), fine.get("Lm_2M_H")),
                "lsc_h": rel_delta(coarse.get("Lsc_H"), fine.get("Lsc_H")),
                "loss_w": rel_delta(coarse.get("loss_W"), fine.get("loss_W")),
                "post_mean_bz_rms_t": rel_delta(coarse.get("post_mean_bz_rms_T"), fine.get("post_mean_bz_rms_T")),
            }
            limit = 0.05
            if isinstance(winding_input, Mapping) and isinstance(winding_input.get("limits"), Mapping) and _is_number(winding_input["limits"].get("mesh_fraction")):
                limit = float(winding_input["limits"]["mesh_fraction"])
            passed = all(v is not None and v <= limit for v in computed.values())
            mesh_delta = {
                "definition": "abs(coarse - fine) / abs(fine) (consistent with report/winding.json checks)",
                "computed_fraction": computed,
                "reported_checks_fraction": {k: checks_in_file.get(k) for k in ("lm_2m_h", "lsc_h", "loss_w", "post_mean_bz_rms_t") if k in checks_in_file},
                "limit_fraction": limit,
                "limit_source": "projects/EXPERIMENT-020/winding.json limits.mesh_fraction" if isinstance(winding_input, Mapping) else "assumption 0.05",
                "passed": bool(passed),
                "method": "two-level mesh comparison (coarse 1.1 mm, 80,437 tets, 3 passes; fine 0.75 mm, 118,026 tets, 2 passes)",
            }
        spps = {
            "available": True,
            "status": spps_report.get("state", "UNKNOWN"),
            "evidence_id": "pm020_spps_4layer",
            "source_tier": "L3_MAXWELL_3D_EXISTING_SPPS",
            "solver": "Ansys Maxwell 3D EddyCurrent (AC Magnetic) via PyAEDT; SPPS four-layer single-post model",
            "scope_label": "PM020_SPPS_4LAYER_LOW_CURRENT_LINEAR_LOSSLESS_CORE_SINGLE_POST_TEACHING_CASE",
            "scope": "仅低电流线性无损磁芯 SPPS 单柱教学算例：4 层 SPPS（S1/P1/P2/S2）+ 端部回流片 + 4 过孔 + 线性无损磁芯（mu_r=1300，气隙 0.2 mm）+ 无损介质（er=4.2），100 kHz，铜 58 MS/m、20°C；端口 RMS 相量 I_P=1.0-j0.25 A、I_S=-2.0 A。不对应商品磁材、磁芯损耗、饱和、满载或整机。",
            "frequency_hz": spps_runs_rows[0]["frequency_hz"] if spps_runs_rows else None,
            "excitation": {
                "ports": ["I_P", "I_S"],
                "i_p_rms_phasor_a": {"re": 1.0, "im": -0.25},
                "i_s_rms_phasor_a": {"re": -2.0, "im": 0.0},
                "convention": "RMS phasors, port cuts P2/S1; matrix power = I^H R I",
            },
            "runs": spps_runs_rows,
            "by_mesh": runs_by_mesh,
            "mesh_delta": mesh_delta,
            "assumption": spps_runs_rows[0]["assumption"] if spps_runs_rows else None,
            "material": spps_runs_rows[0]["material"] if spps_runs_rows else None,
            "checks_in_file": spps_report.get("checks"),
            "failed": spps_report.get("failed"),
            "missing": spps_report.get("missing"),
            "attempts": spps_report.get("attempts"),
            "limitations": [
                "低电流线性无损磁芯单柱教学算例，不是完整 3D 变压器定稿（无磁芯损耗/饱和/非线性/热/满载电流）。",
                "两档网格差 <5% 仅说明该 SPPS 教学模型网格变化小，不证明物理准确性或制造/热/绝缘合格。",
                "仅有单柱四层 SPPS，无八层四柱、十六层四柱、磁集成或端接功率闭合证据。",
            ],
            "files": [spps_report_info, summary_info, winding_input_info],
        }
        evidence.append(_evidence_entry(
            "pm020_spps_4layer", "PM020 四层 SPPS 低电流线性无损磁芯单柱教学算例（coarse/fine）",
            [REL_PM020_WINDING_REPORT, REL_PM020_SUMMARY, REL_BASELINE_WINDING], loaded,
            status=spps.get("status"), source_tier=spps["source_tier"], stage_coverage=["B", "C"],
            scope=spps["scope"], limitations=spps["limitations"],
        ))
    else:
        missing_sources.extend([REL_PM020_WINDING_REPORT, REL_PM020_SUMMARY])
        spps = _missing_block("pm020_spps_4layer", [REL_PM020_WINDING_REPORT, REL_PM020_SUMMARY])
        evidence.append(_evidence_entry(
            "pm020_spps_4layer", "PM020 四层 SPPS 教学算例",
            [REL_PM020_WINDING_REPORT, REL_PM020_SUMMARY, REL_BASELINE_WINDING], loaded,
            source_tier="L3_MAXWELL_3D_EXISTING_SPPS", stage_coverage=["B", "C"],
        ))
        warnings.append("PM020 SPPS winding evidence missing/unreadable; no SPPS values imported")

    # ---------------- PM020 terminal 2via DC/AC ----------------
    terminal_2via: dict[str, Any]
    terminal_groups_rows: list[dict[str, Any]] = []
    if isinstance(summary, Mapping) and isinstance(summary.get("groups"), list) and summary["groups"]:
        groups = [g for g in summary["groups"] if isinstance(g, Mapping)]
        for g in groups:
            checks_g = g.get("checks") if isinstance(g.get("checks"), Mapping) else {}
            hz_val = g.get("hz")
            is_dc = _is_number(hz_val) and float(hz_val) == 0.0
            row = {
                "variant": g.get("variant"), "layout": g.get("layout"), "hz": hz_val,
                "solver_solution_type": "DC Conduction" if is_dc else "EddyCurrent (AC Magnetic)",
                "solver_phase": "DC" if is_dc else "AC",
                "loss_formula": "R_dc = P_ohmic / I^2 (DC Conduction)" if is_dc else "R_ac-equivalent from P = I_rms^2 * R (EddyCurrent, drive_rms_a = 1/sqrt(2) A; 1 A peak convention)",
                "mesh": g.get("mesh"), "state": g.get("state"),
                "R_ohm": g.get("R_ohm"), "loss_W": g.get("loss_w"), "L_H": g.get("L_H"),
                "sharing": g.get("sharing"), "unbalance": g.get("unbalance"),
                "surface_grid_j_rms_max_A_m2": g.get("surface_grid_j_rms_max_a_m2"),
                "b_rms_grid_max_T": g.get("b_rms_grid_max_t"),
                "mesh_change_fraction": checks_g.get("mesh_fraction"),
                "repeat_fraction": checks_g.get("coarse_repeat_fraction"),
                "unbalance_abs_change": checks_g.get("unbalance_abs_change"),
                "n_solved": g.get("n_solved"),
                "attempts": g.get("attempts"),
                "mesh_checks": {k: checks_g.get(k) for k in ("mesh_fraction", "j_max_mesh_fraction", "j_p99_mesh_fraction", "l_mesh_fraction", "b_mesh_fraction", "coarse_dc_anchor_fraction", "fine_dc_anchor_fraction") if k in checks_g},
            }
            terminal_groups_rows.append(row)
            results.append({
                "kind": "terminal_2via_group", "stage": "A",
                "case_id": f"{row['variant']}.{row['layout']}.{row['hz']}.{row['mesh']}",
                "status": row["state"], "frequency_hz": row["hz"],
                "solver_solution_type": row["solver_solution_type"],
                "metrics": {k: row[k] for k in ("R_ohm", "loss_W", "L_H", "sharing", "unbalance", "mesh_change_fraction", "surface_grid_j_rms_max_A_m2", "b_rms_grid_max_T")},
                "scope": (
                    "PM020 2-via double-layer copper coupon (axial/transverse, bare/landed with pads+floating antipad plane, "
                    "0/100/100k/400k Hz); hz=0 is real Maxwell 3D DC Conduction, hz>0 is EddyCurrent; NOT a transformer; "
                    "canonical terminal power closure UNVERIFIED"
                ),
                "source": REL_PM020_SUMMARY,
            })
        old_boundary = summary.get("old_boundary") if isinstance(summary.get("old_boundary"), Mapping) else None
        dc_groups = [r for r in terminal_groups_rows if r["solver_solution_type"] == "DC Conduction"]
        ac_groups = [r for r in terminal_groups_rows if r["solver_solution_type"] != "DC Conduction"]
        terminal_2via = {
            "available": True,
            "status": "VERIFIED_WITH_UNVERIFIED_BOUNDARY",
            "evidence_id": "pm020_terminal_2via",
            "source_tier": "L3_MAXWELL_3D_EXISTING_TERMINAL",
            "summary": {
                "counts": summary.get("counts"), "n_groups": len(groups),
                "n_dc_conduction_groups": len(dc_groups), "n_eddy_current_groups": len(ac_groups),
                "n_terminal_csv_rows": None, "hardware": summary.get("hardware"),
            },
            "solver_types": {
                "hz=0": "DC Conduction (verified from run readback.json solution_type='DC Conduction'; R_dc = P_ohmic/I_dc^2)",
                "hz>0": "EddyCurrent (AC Magnetic); 100 Hz / 100 kHz / 400 kHz with I_rms=0.7071 A (1 A peak convention)",
            },
            "scope": "PM020 双过孔双层铜试片（bare 无焊盘/无浮置平面；landed 含 Ø0.8 mm 焊盘与浮置反焊盘铜层 Ø0.7 mm 避让孔）× axial/transverse × 0/100/100000/400000 Hz；hz=0 为真实 Maxwell 3D DC Conduction（4 组），100 Hz/100 kHz/400 kHz 为 EddyCurrent（12 组）；非变压器，无磁芯/热/整机。",
            "groups": terminal_groups_rows,
            "comparisons": summary.get("comparisons") if isinstance(summary.get("comparisons"), list) else None,
            "limits": summary.get("limits"),
            "old_boundary": old_boundary,
            "boundary_notes": [
                "旧 pilot 边界（pilot/pilot-cbb51a）在 summary.old_boundary 标记 FAILED（via_sum_fraction≈0.1909 > 0.05）；历史 9 个 SOLVED 记录未通过独立边界核对，不得隐藏或引用为合格结果。",
                "独立功率闭合：V0.1.8 独立审计 maxwell_terminal_balance_v018 判 INSUFFICIENT_TERMINAL_EVIDENCE / UNVERIFIED（其审计范围 V0.1.4–V0.1.7 共 9 个已解算例均无规范 terminal_evidence：每端子复电流、端电压、复功率）。PM020 terminal summary 同样没有 canonical terminal_evidence 块；terminals.csv 仅有派生诊断列。因此独立端子功率闭合在本导入中仍标 UNVERIFIED。",
                "V0.1.8 另一项独立简化 2via DC Conduction 尝试因内存门槛 BLOCKED（4.177 < 5 GB）；它与 PM020 terminal 已完成的 hz=0 DC Conduction 组不是同一批次，务必区分。",
                "summary 中 16 组为 fine 网格汇总（每组 n_solved=3，含 coarse/fine/repeat），非 16 个独立几何；landed 与 bare 的几何差为焊盘 + 浮置避让层。",
            ],
            "limitations": [
                "简化双过孔铜试片（bare 无焊盘/浮置层；landed 含焊盘+浮置避让层），不含磁芯、完整绕组、热或整机。",
                "hz=0 组为真实 DC Conduction（R_dc）；100 Hz/100 kHz/400 kHz 为 EddyCurrent；V0.1.8 独立简化 2via DC Conduction 仍 BLOCKED（内存门槛 4.177 < 5 GB）。",
                "规范独立端子功率闭合未通过：INSUFFICIENT_TERMINAL_EVIDENCE (UNVERIFIED)；旧 pilot 边界 FAILED 保留可见。",
            ],
            "files": [summary_info, loaded.get(REL_PM020_TERMINALS_CSV, {})],
        }
        if loaded.get(REL_PM020_TERMINALS_CSV, {}).get("exists"):
            with (root_path / REL_PM020_TERMINALS_CSV).open("rb") as handle:
                terminal_2via["summary"]["n_terminal_csv_rows"] = max(0, sum(1 for _ in handle) - 1)
        evidence.append(_evidence_entry(
            "pm020_terminal_2via", "PM020 双过孔端接试片 DC/AC（EddyCurrent 0/100/100k/400k Hz, bare/landed, axial/transverse）",
            [REL_PM020_SUMMARY, REL_PM020_TERMINALS_CSV], loaded,
            status=terminal_2via["status"], source_tier=terminal_2via["source_tier"], stage_coverage=["A"],
            scope=terminal_2via["scope"], limitations=terminal_2via["limitations"],
        ))
    else:
        missing_sources.append(REL_PM020_SUMMARY)
        terminal_2via = _missing_block("pm020_terminal_2via", [REL_PM020_SUMMARY, REL_PM020_TERMINALS_CSV])
        evidence.append(_evidence_entry(
            "pm020_terminal_2via", "PM020 双过孔端接试片", [REL_PM020_SUMMARY, REL_PM020_TERMINALS_CSV], loaded,
            source_tier="L3_MAXWELL_3D_EXISTING_TERMINAL", stage_coverage=["A"],
        ))
        warnings.append("PM020 terminal 2via summary missing/unreadable; no terminal values imported")

    # ---------------- V0.1.6 2via benchmark ----------------
    v016_data, v016_info = load_json(REL_V016_COMPLETE)
    v016: dict[str, Any]
    if isinstance(v016_data, Mapping):
        mesh_conv = v016_data.get("mesh_convergence") if isinstance(v016_data.get("mesh_convergence"), Mapping) else {}
        per_freq = mesh_conv.get("per_frequency") if isinstance(mesh_conv.get("per_frequency"), Mapping) else {}
        case_rows: list[dict[str, Any]] = []
        cases_by_id = {c.get("case_id"): c for c in v016_data.get("cases", []) if isinstance(c, Mapping)}
        for freq_key, fhz in (("100k", 100000.0), ("400k", 400000.0)):
            pf = per_freq.get(freq_key) if isinstance(per_freq.get(freq_key), Mapping) else {}
            for level in ("coarse", "fine"):
                lv = pf.get(level) if isinstance(pf.get(level), Mapping) else {}
                if not lv:
                    continue
                cid_src = lv.get("case_id")
                case_raw = cases_by_id.get(cid_src) if cid_src in cases_by_id else (cases_by_id.get(f"{freq_key}_{level}"))
                raw_loss = None
                if isinstance(case_raw, Mapping) and isinstance(case_raw.get("results"), list) and case_raw["results"]:
                    raw_loss = case_raw["results"][0].get("raw_solid_loss_w")
                row = {
                    "case_id": f"{int(fhz)}Hz_{level}",
                    "source_case_id": cid_src or f"{freq_key}_{level}",
                    "source_relpath": lv.get("source") if str(lv.get("source", "")).startswith("artifacts/") else REL_V016_COMPLETE,
                    "frequency_hz": float(lv.get("frequency_hz") or fhz),
                    "mesh": level,
                    "mesh_max_length_mm": lv.get("mesh_max_length_mm"),
                    "r_ac_mohm": lv.get("r_ac_mohm"),
                    "r_ac_ohm": lv.get("r_ac_equivalent_ohm"),
                    "total_mesh_elements": lv.get("total_mesh_elements"),
                    "top_copper_tets": lv.get("top_copper_tets"),
                    "raw_solid_loss_w": raw_loss,
                    "solve_status": ("SOLVED" if (isinstance(case_raw, Mapping) and case_raw.get("solved")) else ("REFERENCED_V014" if level == "coarse" and freq_key == "100k" else "UNKNOWN")),
                    "state": "VERIFIED_LIVE_BENCHMARK",
                    "executed_by_pm_dos_v016": bool(case_raw.get("solved")) if isinstance(case_raw, Mapping) else None,
                }
                case_rows.append(row)
                results.append({
                    "kind": "v016_2via_benchmark", "stage": "A", "case_id": row["case_id"], "status": row["state"],
                    "frequency_hz": row["frequency_hz"],
                    "metrics": {k: row[k] for k in ("r_ac_mohm", "mesh_max_length_mm", "total_mesh_elements", "top_copper_tets", "raw_solid_loss_w")},
                    "scope": "Simplified 2-layer copper strip + 2 plated via barrel coupon only (no pads/antipads/core/thermal)",
                    "source": row["source_relpath"],
                })
        mesh_summary: dict[str, Any] = {}
        for freq_key, fhz in (("100k", 100000.0), ("400k", 400000.0)):
            pf = per_freq.get(freq_key) if isinstance(per_freq.get(freq_key), Mapping) else {}
            if pf:
                mesh_summary[f"{freq_key}"] = {
                    "frequency_hz": pf.get("frequency_hz", fhz),
                    "coarse_r_ac_mohm": (pf.get("coarse") or {}).get("r_ac_mohm"),
                    "fine_r_ac_mohm": (pf.get("fine") or {}).get("r_ac_mohm"),
                    "delta_r_ac_mohm": pf.get("delta_r_ac_mohm"),
                    "signed_relative_change_pct": pf.get("signed_relative_change_pct"),
                    "abs_relative_change": pf.get("abs_relative_change"),
                    "tolerance_relative": pf.get("tolerance_relative"),
                    "passed": pf.get("passed"),
                }
        v016 = {
            "available": True,
            "evidence_id": "v016_2via_benchmark",
            "status": v016_data.get("status"),
            "verified_live_benchmark": v016_data.get("verified_live_benchmark"),
            "source_tier": v016_data.get("source_tier"),
            "solver": v016_data.get("solver"),
            "run_id": v016_data.get("run_id"),
            "generated_at_utc": v016_data.get("generated_at_utc"),
            "scope": "Simplified two-layer copper strips (12x3x0.035 mm) + two plated via barrels (finished 0.30 mm, 25 um plating, 1.6 mm barrel, 1.0 mm pitch, axial centres 5.5/6.5 mm); NOT a transformer, no capture pads/antipads/core/dielectric loss/thermal.",
            "geometry_signature_sha256": (v016_data.get("geometry") or {}).get("geometry_signature_sha256"),
            "cases": case_rows,
            "mesh_convergence": mesh_summary,
            "mesh_convergence_all_passed": mesh_conv.get("all_passed"),
            "frequency_trend": {
                "coarse": ((v016_data.get("frequency_trend") or {}).get("coarse") if isinstance(v016_data.get("frequency_trend"), Mapping) else None),
                "fine": ((v016_data.get("frequency_trend") or {}).get("fine") if isinstance(v016_data.get("frequency_trend"), Mapping) else None),
                "direction": (v016_data.get("frequency_trend") or {}).get("direction") if isinstance(v016_data.get("frequency_trend"), Mapping) else None,
                "passed": (v016_data.get("frequency_trend") or {}).get("passed") if isinstance(v016_data.get("frequency_trend"), Mapping) else None,
            },
            "reproducibility": {
                "required": (v016_data.get("reproducibility") or {}).get("required"),
                "performed": (v016_data.get("reproducibility") or {}).get("performed"),
                "passed": (v016_data.get("reproducibility") or {}).get("passed"),
                "note": "optional same-geometry/same-mesh 100 kHz reproduction skipped on budget",
            },
            "reference_v014": v016_data.get("reference_v014"),
            "limitations": list(v016_data.get("limitations", [])),
            "files": [v016_info],
        }
        evidence.append(_evidence_entry(
            "v016_2via_benchmark", "V0.1.6 2via 简化试片真实 Maxwell 3D benchmark（coarse/fine, 100/400 kHz）",
            [REL_V016_COMPLETE, REL_V014_SUMMARY], loaded,
            status=str(v016_data.get("status")), source_tier=v016_data.get("source_tier"), stage_coverage=["A"],
            scope=v016["scope"], limitations=v016["limitations"],
        ))
    else:
        missing_sources.append(REL_V016_COMPLETE)
        v016 = _missing_block("v016_2via_benchmark", [REL_V016_COMPLETE])
        evidence.append(_evidence_entry(
            "v016_2via_benchmark", "V0.1.6 2via benchmark", [REL_V016_COMPLETE, REL_V014_SUMMARY], loaded,
            source_tier="L3_MAXWELL_3D_LIVE", stage_coverage=["A"],
        ))
        warnings.append("V0.1.6 2via benchmark summary missing/unreadable")

    # ---------------- V0.1.7 low-frequency anchor ----------------
    v017_data, v017_info = load_json(REL_V017_LOWFREQ)
    v017: dict[str, Any]
    if isinstance(v017_data, Mapping):
        rows17 = []
        for c in v017_data.get("cases", []):
            if not isinstance(c, Mapping):
                continue
            r0 = (c.get("results") or [{}])[0] if isinstance(c.get("results"), list) and c.get("results") else {}
            row = {
                "case_id": c.get("case_id"), "frequency_hz": c.get("frequency_hz"),
                "solved": c.get("solved"), "mesh_max_length_mm": c.get("mesh_max_length_mm"),
                "r_ac_mohm": r0.get("r_ac_mohm"), "r_ac_ohm": r0.get("r_ac_equivalent_ohm"),
                "raw_solid_loss_w": r0.get("raw_solid_loss_w"),
                "postchecks_passed": c.get("postchecks_passed"),
                "geometry_signature_matches_reference_v014": c.get("geometry_signature_matches_reference_v014"),
            }
            rows17.append(row)
            results.append({
                "kind": "v017_lowfreq_anchor", "stage": "A", "case_id": row["case_id"],
                "status": "UNVERIFIED_LIVE" if row["solved"] else "NOT_SOLVED", "frequency_hz": row["frequency_hz"],
                "metrics": {k: row[k] for k in ("r_ac_mohm", "raw_solid_loss_w", "mesh_max_length_mm")},
                "scope": "V0.1.7 low-frequency EddyCurrent quasi-DC anchor (single coarse mesh); NOT DC Conduction, NOT certified R_dc",
                "source": REL_V017_LOWFREQ,
            })
        anchor = v017_data.get("lowfreq_anchor") if isinstance(v017_data.get("lowfreq_anchor"), Mapping) else {}
        v017 = {
            "available": True,
            "evidence_id": "v017_lowfreq_anchor",
            "status": v017_data.get("status"),
            "status_qualifier": v017_data.get("status_qualifier"),
            "is_certified_rdc": v017_data.get("is_certified_rdc"),
            "is_dc_conduction_result": False,
            "source_tier": v017_data.get("source_tier"),
            "solver": v017_data.get("solver"),
            "run_id": v017_data.get("run_id"),
            "generated_at_utc": v017_data.get("generated_at_utc"),
            "anchor": {
                "kind": anchor.get("kind"), "frequency_hz": anchor.get("frequency_hz"),
                "r_ac_mohm": anchor.get("r_ac_mohm"), "r_ac_ohm": anchor.get("r_ac_equivalent_ohm"),
                "raw_solid_loss_w": anchor.get("raw_solid_loss_w"),
                "amplitude_a": anchor.get("amplitude_a"), "amplitude_convention": anchor.get("amplitude_convention"),
                "comparisons": anchor.get("comparisons"),
            },
            "cases": rows17,
            "anchor_checks": v017_data.get("anchor_checks"),
            "postchecks_not_performed": list(v017_data.get("postchecks_not_performed", [])),
            "limitations": list(v017_data.get("limitations", [])),
            "scope": "V0.1.7 100 Hz/1 kHz low-frequency EddyCurrent quasi-DC anchor on simplified 2via coupon (coarse mesh only); explicitly NOT DC Conduction and NOT certified R_dc.",
            "files": [v017_info],
        }
        evidence.append(_evidence_entry(
            "v017_lowfreq_anchor", "V0.1.7 2via 低频 EddyCurrent 准直流锚点（100 Hz / 1 kHz，UNVERIFIED_LIVE）",
            [REL_V017_LOWFREQ], loaded,
            status=str(v017_data.get("status")), source_tier=v017_data.get("source_tier"), stage_coverage=["A"],
            scope=v017["scope"], limitations=v017["limitations"],
        ))
    else:
        missing_sources.append(REL_V017_LOWFREQ)
        v017 = _missing_block("v017_lowfreq_anchor", [REL_V017_LOWFREQ])
        evidence.append(_evidence_entry(
            "v017_lowfreq_anchor", "V0.1.7 2via 低频锚点", [REL_V017_LOWFREQ], loaded,
            source_tier="L3_MAXWELL_3D_LIVE_LOWFREQ_ANCHOR", stage_coverage=["A"],
        ))
        warnings.append("V0.1.7 low-frequency anchor summary missing/unreadable")

    # ---------------- V0.1.8 DC Conduction attempt (BLOCKED) ----------------
    dc_data, dc_info = load_json(REL_V018_DC)
    v018_dc: dict[str, Any]
    if isinstance(dc_data, Mapping):
        pre = dc_data.get("preflight") if isinstance(dc_data.get("preflight"), Mapping) else {}
        v018_dc = {
            "available": True,
            "evidence_id": "v018_dc_conduction_blocked",
            "status": dc_data.get("status"),
            "status_reason": dc_data.get("status_reason"),
            "status_qualifier": dc_data.get("status_qualifier"),
            "is_dc_conduction_result": dc_data.get("is_dc_conduction_result"),
            "is_certified_rdc": dc_data.get("is_certified_rdc"),
            "real_dc_conduction_solved": dc_data.get("real_dc_conduction_solved"),
            "source_tier": dc_data.get("source_tier"),
            "preflight_summary": {
                "memory_gate_gb": pre.get("memory_gate_gb"),
                "memory_available_gb": pre.get("memory_available_gb"),
                "memory_gate_passed": pre.get("memory_gate_passed"),
                "memory_before": pre.get("memory_before"),
            },
            "dc_anchor": dc_data.get("dc_anchor"),
            "postchecks_not_performed": list(dc_data.get("postchecks_not_performed", [])),
            "raw_cleanup_totals": dc_data.get("raw_cleanup_totals"),
            "limitations": list(dc_data.get("limitations", [])),
            "note": "V0.1.8 attempted real DC Conduction and was BLOCKED before AEDT launch by memory gate (available < 5 GB). No DC result exists; r_dc values are null.",
            "files": [dc_info],
        }
        evidence.append(_evidence_entry(
            "v018_dc_conduction_blocked", "V0.1.8 2via DC Conduction 尝试（BLOCKED：内存门槛 <5 GB，无 R_dc 结果）",
            [REL_V018_DC], loaded,
            status=str(dc_data.get("status")), source_tier=dc_data.get("source_tier"), stage_coverage=["A"],
            scope="Preflight-blocked DC Conduction attempt on simplified 2via coupon; zero new solver runs, zero bytes temp.",
            limitations=v018_dc["limitations"],
        ))
    else:
        missing_sources.append(REL_V018_DC)
        v018_dc = _missing_block("v018_dc_conduction_blocked", [REL_V018_DC])
        evidence.append(_evidence_entry(
            "v018_dc_conduction_blocked", "V0.1.8 DC Conduction 尝试", [REL_V018_DC], loaded,
            source_tier="L3_MAXWELL_3D_LIVE_DC_CONDUCTION", stage_coverage=["A"],
        ))

    # ---------------- V0.1.8 terminal balance audit ----------------
    tb_data, tb_info = load_json(REL_V018_TERMINAL_BALANCE)
    terminal_balance: dict[str, Any]
    if isinstance(tb_data, Mapping):
        summary_tb = tb_data.get("summary") if isinstance(tb_data.get("summary"), Mapping) else {}
        terminal_balance = {
            "available": True,
            "evidence_id": "v018_terminal_balance_audit",
            "overall_status": tb_data.get("overall_status"),
            "overall_verdict": tb_data.get("overall_verdict"),
            "terminal_balance_verified": tb_data.get("terminal_balance_verified"),
            "scope": tb_data.get("scope"),
            "scope_note": "Audit covers V0.1.4/V0.1.5/V0.1.6-partial/V0.1.6-complete/V0.1.7 2via summaries only (NOT the PM020 terminal campaign report); dc_conduction_cases=0 refers to those five sources.",
            "summary": {
                "sources_total": summary_tb.get("sources_total"), "sources_found": summary_tb.get("sources_found"),
                "cases_total": summary_tb.get("cases_total"), "cases_solved": summary_tb.get("cases_solved"),
                "cases_failed": summary_tb.get("cases_failed"), "cases_skipped_or_not_run": summary_tb.get("cases_skipped_or_not_run"),
                "solved_cases_with_terminal_currents": summary_tb.get("solved_cases_with_terminal_currents"),
                "solved_cases_with_terminal_voltages_or_drop": summary_tb.get("solved_cases_with_terminal_voltages_or_drop"),
                "solved_cases_with_terminal_complex_power": summary_tb.get("solved_cases_with_terminal_complex_power"),
                "solved_cases_with_canonical_terminal_block": summary_tb.get("solved_cases_with_canonical_terminal_block"),
                "dc_conduction_cases": summary_tb.get("dc_conduction_cases"),
                "solved_terminal_balance_pass": summary_tb.get("solved_terminal_balance_pass"),
                "solved_terminal_balance_fail": summary_tb.get("solved_terminal_balance_fail"),
                "solved_terminal_balance_insufficient": summary_tb.get("solved_terminal_balance_insufficient"),
            },
            "recommended_exports": tb_data.get("recommended_exports"),
            "recommendations": list(tb_data.get("recommendations", [])),
            "limitations": list(tb_data.get("residual_limitations", [])),
            "files": [tb_info],
        }
        evidence.append(_evidence_entry(
            "v018_terminal_balance_audit", "V0.1.8 独立终端电流/复功率/损耗平衡审计（INSUFFICIENT_TERMINAL_EVIDENCE）",
            [REL_V018_TERMINAL_BALANCE], loaded,
            status=str(tb_data.get("overall_status")), stage_coverage=["A"],
            scope=str(tb_data.get("scope")), limitations=terminal_balance["limitations"],
        ))
    else:
        missing_sources.append(REL_V018_TERMINAL_BALANCE)
        terminal_balance = _missing_block("v018_terminal_balance_audit", [REL_V018_TERMINAL_BALANCE])
        evidence.append(_evidence_entry(
            "v018_terminal_balance_audit", "V0.1.8 终端平衡审计", [REL_V018_TERMINAL_BALANCE], loaded,
            stage_coverage=["A"],
        ))

    # ---------------- matrix6k / candidate references ----------------
    ref6k = _reference_6kw_facts(root_path)
    for rel in (REL_MATRIX6K_RECALC, REL_MATRIX6K_SR):
        loaded[rel] = {"relpath": rel, "exists": (root_path / rel).is_file(), "sha256": _sha256_file(root_path / rel) if (root_path / rel).is_file() else None, "error": None}
    ref16k5 = _reference_16k5_facts(root_path)
    loaded[REL_MATRIX6K_16K5] = {"relpath": REL_MATRIX6K_16K5, "exists": (root_path / REL_MATRIX6K_16K5).is_file(), "sha256": _sha256_file(root_path / REL_MATRIX6K_16K5) if (root_path / REL_MATRIX6K_16K5).is_file() else None, "error": None}
    if ref6k.get("available"):
        rec = ref6k.get("recalculation") or {}
        results.append({
            "kind": "matrix6k_reference", "stage": "D/F", "case_id": "6kW_8layer_SPPSSPPS_stored_matrix",
            "status": "L3_RECALC_FROM_STORED_MATRIX", "frequency_hz": rec.get("frequency_hz"),
            "metrics": {"lm_4M_uH": rec.get("lm_4M_uH"), "Lsc_nH": rec.get("Lsc_nH"), "Pcu_W": rec.get("Pcu_W")},
            "scope": "Archived 6 kW 8-layer stored-matrix recalculation reference (NOT a new PM-DOS live Maxwell solve; terminations/material curves missing)",
            "source": REL_MATRIX6K_RECALC,
        })
    if ref16k5.get("available"):
        results.append({
            "kind": "candidate_16k5_interface", "stage": "E/F", "case_id": "16k5_16layer_SPPSx4_candidate",
            "status": str(ref16k5.get("status") or "BLOCKED"), "frequency_hz": ref16k5.get("candidate_hz"),
            "metrics": {"layers": ref16k5.get("layers"), "layout_candidate": ref16k5.get("layout_candidate"), "confirmed_netlist": ref16k5.get("confirmed_netlist"), "via_roles": ref16k5.get("via_roles"), "excitation": ref16k5.get("excitation")},
            "scope": "16.5 kW 16-layer SPPS x 4 candidate interface only (BLOCKED, unconfirmed); never a final design",
            "source": REL_MATRIX6K_16K5,
        })
    if not ref6k.get("available"):
        missing_sources.append(REL_MATRIX6K_RECALC)
    if not ref16k5.get("available"):
        missing_sources.append(REL_MATRIX6K_16K5)
    evidence.append(_evidence_entry(
        "matrix6k_reference", "6 kW 八层存档矩阵重算参考（L3_RECALC_FROM_STORED_MATRIX，非新建模）",
        [REL_MATRIX6K_RECALC, REL_MATRIX6K_SR], {**loaded, REL_MATRIX6K_RECALC: loaded[REL_MATRIX6K_RECALC], REL_MATRIX6K_SR: loaded[REL_MATRIX6K_SR]},
        status="L3_RECALC_FROM_STORED_MATRIX" if ref6k.get("available") else "MISSING",
        source_tier="L3_RECALC_FROM_STORED_MATRIX (stored archived model replay)", stage_coverage=["D", "F"],
        scope="6 kW 8-layer SPPSSPPS archived model replay only; not a new solve and not a four-post 3D model", limitations=ref6k.get("missing_inputs", []),
    ))
    evidence.append(_evidence_entry(
        "group16k5_interface", "16.5 kW 16 层 SPPS×4 候选接口（BLOCKED，未确认）",
        [REL_MATRIX6K_16K5], loaded,
        status=str(ref16k5.get("status") or ("PRESENT" if ref16k5.get("available") else "MISSING")),
        stage_coverage=["E", "F"],
        scope=str(ref16k5.get("note", "")), limitations=ref16k5.get("missing_inputs", []) if ref16k5.get("available") else [],
    ))

    # ---------------- coverage summary ----------------
    spps_ok = bool(spps.get("available"))
    term_ok = bool(terminal_2via.get("available"))
    v016_ok = bool(v016.get("available"))
    v017_ok = bool(v017.get("available"))
    stage_coverage = {
        "A": {
            "covered": bool(term_ok or v016_ok or v017_ok),
            "coverage": "PARTIAL" if (term_ok or v016_ok or v017_ok) else "NONE",
            "fully_covered": False,
            "evidence_ids": [eid for eid, ok in (("pm020_terminal_2via", term_ok), ("v016_2via_benchmark", v016_ok), ("v017_lowfreq_anchor", v017_ok), ("v018_dc_conduction_blocked", True), ("v018_terminal_balance_audit", True)) if ok],
            "summary": "2via 端接试片已有真实 DC Conduction + EddyCurrent 求解：PM020 terminal 16 组（bare/landed × axial/transverse × 0/100/100k/400k Hz；hz=0 为真实 DC Conduction 4 组，landed 含焊盘+浮置反焊盘层）+ V0.1.6 2via benchmark（简化无焊盘 100/400 kHz coarse/fine）+ V0.1.7 100 Hz/1 kHz 准直流锚点；规范独立端子功率闭合仍 UNVERIFIED。",
            "gaps": [
                "独立端子功率闭合 UNVERIFIED（V0.1.8 审计：V0.1.4–V0.1.7 摘要 INSUFFICIENT_TERMINAL_EVIDENCE；PM020 terminal summary 亦无 canonical terminal_evidence）",
                "V0.1.8 独立简化 2via DC Conduction 尝试 BLOCKED（内存 4.177 < 5 GB）；与 PM020 terminal 已完成的 hz=0 DC Conduction 组不同批次",
                "尚无统一导出每端子复电流/电压/复功率的规范 terminal_evidence 以做 KCL/功率闭合核验；A 阶段干跑规格尚未执行",
            ],
        },
        "B": {
            "covered": spps_ok,
            "coverage": "PARTIAL" if spps_ok else "NONE",
            "fully_covered": False,
            "evidence_ids": ["pm020_spps_4layer"] if spps_ok else [],
            "summary": "PM020 SPPS 四层单柱教学算例 coarse/fine 两档真实 VERIFIED（100 kHz 低电流线性无损磁芯）；仅单几何/单频点/低电流。",
            "gaps": ["仅 100 kHz、低电流（I_P≈1.03 A rms / I_S=2 A rms）、线性无损磁芯教学算例", "无独立无磁芯 B 阶段绕组-only 求解", "无多工况/满载/热/端接功率闭合"],
        },
        "C": {
            "covered": spps_ok,
            "coverage": "PARTIAL" if spps_ok else "NONE",
            "fully_covered": False,
            "evidence_ids": ["pm020_spps_4layer"] if spps_ok else [],
            "summary": "现有 SPPS 算例含线性无损单柱磁芯与 0.2 mm 气隙（mu_r=1300），但无磁芯损耗材料曲线/非线性/饱和/热；仅低电流线性教学范围。",
            "gaps": ["磁芯损耗未求解（无验证材料卡/Steinmetz-CoreLoss 有效范围）", "无磁饱和/直流偏置/非线性 B-H 或 Magnetic Transient 证据", "无四柱/多柱磁芯 3D 几何", "无热耦合/局部热点"],
        },
        "D": {
            "covered": False, "coverage": "NONE", "fully_covered": False, "evidence_ids": [],
            "summary": "无八层四柱真实 Maxwell 证据；仅 6 kW 八层 SPPSSPPS 存档矩阵重算参考（L3_RECALC_FROM_STORED_MATRIX，非新建模、非四柱几何，缺端接/材料曲线）。",
            "gaps": ["八层四柱 3D 几何与绕组映射缺失", "端接/SR 焊盘/过孔落点/材料曲线缺失", "无真实求解"],
        },
        "E": {
            "covered": False, "coverage": "NONE", "fully_covered": False, "evidence_ids": [],
            "summary": "无十六层四柱真实 Maxwell 证据；16.5 kW 16 层 SPPS×4 接口为 BLOCKED 候选（confirmed_netlist/via_roles/excitation=null），不可当定稿。",
            "gaps": ["候选网表/孔功能/独立激励未确认", "十六层四柱 3D 几何与材料曲线缺失", "无真实求解"],
        },
        "F": {
            "covered": False, "coverage": "NONE", "fully_covered": False, "evidence_ids": [],
            "summary": "无磁集成变压器+谐振电感真实 Maxwell 证据；Lr 目标、耦合路径、几何与材料曲线缺失，仅占位规格。",
            "gaps": ["谐振电感目标 Lr 与磁集成拓扑未定义", "耦合/共享磁路/屏蔽未定义", "无真实求解"],
        },
        "thermal": {
            "covered": False, "coverage": "NONE", "fully_covered": False, "evidence_ids": [],
            "summary": "局部热点/温升不属于 Maxwell 求解；需独立热模块，当前无热仿真证据。",
            "gaps": ["ambient/对流/辐射/叠层热导/热界面材料边界未定义", "无热求解器结果"],
        },
    }

    any_real = bool(spps_ok or term_ok or v016_ok or v017_ok)
    overall = "PARTIAL_EVIDENCE_PRESENT" if any_real else "NO_EVIDENCE_PRESENT"
    result = {
        "schema_version": schema,
        "module": "planarmag.studio.maxwell_design",
        "ok": True,
        "status": overall,
        "hardware": HARDWARE_STATUS,
        "read_only": True,
        "solver_invoked": False,
        "solver_launched": False,
        "derived_from": "existing repository artifacts read-only; no new solver run; values are quoted/structured from stored files",
        "evidence": evidence,
        "spps": spps,
        "terminal_2via": terminal_2via,
        "v016_2via_benchmark": v016,
        "v017_lowfreq_anchor": v017,
        "v018_dc_conduction": v018_dc,
        "terminal_balance_audit": terminal_balance,
        "matrix6k_reference": ref6k,
        "candidate_16k5_interface": ref16k5,
        "results": results,
        "stage_coverage": stage_coverage,
        "missing_sources": list(dict.fromkeys(missing_sources)),
        "warnings": list(dict.fromkeys(warnings)),
        "limitations": [
            "只读导入既有真实证据；不重新求解、不修改任何原 artifact，不伪造缺失文件数值。",
            "SPPS 仅低电流线性无损磁芯单柱教学算例；2via 仅简化端接试片；端子功率闭合 UNVERIFIED；DC Conduction BLOCKED。",
            "八层四柱/十六层四柱/磁集成/磁芯损耗/热均无真实求解证据；16.5 kW 仅候选且 BLOCKED。",
            "硬件 NOT_RELEASED：不可制造、上电、绝缘或热签核。",
        ],
    }
    return _jsonable(result)
