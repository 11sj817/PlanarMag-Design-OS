"""BENCHMARK-001 teaching assumptions.

These values are explicitly synthetic benchmark inputs for calculation-engine and
workflow tests.  They are NOT Ennos / Infineon / project manufacturing parameters.
"""

from __future__ import annotations

from planarmag.core.constants import COPPER_RHO_20_OHM_M
from planarmag.core.models import OperatingPoint, Param, ProjectSpec, Provenance, SourceKind, ValidationStatus

BENCHMARK_ID = "BENCHMARK-001"
BENCHMARK_NAME = "PCB副边绕组端接与过孔阵列优化"

FREQUENCY_HZ = 400e3
VIA_GROUP_CURRENT_RMS_A = 66.64
FINISHED_DIAMETER_CANDIDATES_M = (0.20e-3, 0.25e-3, 0.30e-3, 0.40e-3, 0.50e-3)
PLATING_THICKNESS_CANDIDATES_M = (18e-6, 25e-6)
EFFECTIVE_BARREL_LENGTH_M = 1.60e-3
VIA_LOSS_BUDGET_W = 0.25
COPPER_RHO_20_OHM_M = COPPER_RHO_20_OHM_M

TEACHING_ASSUMPTION_NOTE = (
    "Teaching/benchmark assumption only; not an Ennos/Infineon/project manufacturing parameter."
)


def teaching_provenance(description: str = "BENCHMARK-001 teaching assumption") -> Provenance:
    return Provenance(
        source_kind=SourceKind.ENGINEERING_ASSUMPTION,
        source_ref="BENCHMARK-001 specification, section 9",
        version="0.1.0",
        validation_status=ValidationStatus.PROVISIONAL,
        note=f"{description}. {TEACHING_ASSUMPTION_NOTE}",
    )


def benchmark_project_spec() -> ProjectSpec:
    def p(value: float | int | str, unit: str, desc: str) -> Param:
        return Param(value=value, unit=unit, provenance=teaching_provenance(desc), description=desc)

    return ProjectSpec(
        project_id=BENCHMARK_ID,
        design_id="BENCH-001-D001",
        name=BENCHMARK_NAME,
        topology="PCB_secondary_termination_with_studied_400kHz_operating_frequency",
        description=(
            "教学假设基准：验证过孔孔壁直流电阻、最少孔数、孔径反推、孔阵列几何、Dowell 层序筛选、"
            "FEMM 直流电流场端接/均流仿真、文献阻抗矩阵复现与数据驱动修正的最小闭环。"
        ),
        requirements={
            "frequency_hz": p(FREQUENCY_HZ, "Hz", "studied operating frequency; used for skin-depth/Dowell context, not DC via loss"),
            "via_group_current_rms_a": p(VIA_GROUP_CURRENT_RMS_A, "A", "RMS current in the studied via group (not DC output current)"),
            "via_loss_budget_w": p(VIA_LOSS_BUDGET_W, "W", "DC barrel-loss budget for the via group"),
            "effective_barrel_length_m": p(EFFECTIVE_BARREL_LENGTH_M, "m", "effective plated barrel conduction length"),
            "copper_resistivity_20c_ohm_m": p(COPPER_RHO_20_OHM_M, "ohm*m", "copper resistivity at 20 degC"),
            "reference_temperature_c": p(20.0, "degC", "reference temperature for benchmark calculations"),
        },
        constraints={
            "finished_diameter_candidates_m": p(
                ",".join(str(x) for x in FINISHED_DIAMETER_CANDIDATES_M), "m (comma-separated)", "finished hole diameter candidates"
            ),
            "plating_thickness_candidates_m": p(
                ",".join(str(x) for x in PLATING_THICKNESS_CANDIDATES_M), "m (comma-separated)", "via plating thickness candidates"
            ),
            "sharing_factor_ideal": p(1.0, "1", "ideal equal current sharing assumption for analytical screening"),
        },
        tags=["benchmark", "teaching-assumption", "NOT_RELEASED", "via-array", "planar-transformer"],
    )


def benchmark_operating_point() -> OperatingPoint:
    return OperatingPoint(
        operating_point_id="BENCH-001-OP-400K",
        label="400 kHz teaching operating point (current entered separately as via-group RMS)",
        frequency_hz=FREQUENCY_HZ,
        phase_currents_rms_a={"via_group": VIA_GROUP_CURRENT_RMS_A},
        ambient_temp_c=20.0,
        notes=(
            "The 66.64 A value applies ONLY to the studied via group. "
            "No claim is made that it equals DC output current or every secondary turn/ via current. "
            + TEACHING_ASSUMPTION_NOTE
        ),
        provenance=teaching_provenance("BENCHMARK-001 operating point"),
    )
