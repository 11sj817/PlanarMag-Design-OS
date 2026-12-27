"""Unified, versioned data protocol for PM-DOS.

All numerical fields are stored in SI units (m, m^2, Hz, A, V, W, ohm, K) unless a
field name or a ``Param.unit`` says otherwise.  Every value must carry provenance.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from planarmag import SCHEMA_VERSION


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:12]}"


class SourceKind(str, Enum):
    MANUFACTURER_CONFIRMED = "MANUFACTURER_CONFIRMED"
    PAPER_EXPERIMENT = "PAPER_EXPERIMENT"
    PAPER_SIMULATION = "PAPER_SIMULATION"
    THEORY = "THEORY"
    ENGINEERING_ASSUMPTION = "ENGINEERING_ASSUMPTION"
    PENDING_VALIDATION = "PENDING_VALIDATION"
    CALCULATED = "CALCULATED"
    SIMULATION = "SIMULATION"
    MEASUREMENT = "MEASUREMENT"


class ValidationStatus(str, Enum):
    UNVALIDATED = "UNVALIDATED"
    PROVISIONAL = "PROVISIONAL"
    VALIDATED_INTERNAL = "VALIDATED_INTERNAL"
    VALIDATED_EXTERNAL = "VALIDATED_EXTERNAL"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"


class EvidenceTier(str, Enum):
    L0_THEORY = "L0_THEORY"
    L1_DOWELL = "L1_DOWELL"
    L2_FEMM_2D = "L2_FEMM_2D"
    L3_MAXWELL_3D = "L3_MAXWELL_3D"
    L4_EXPERIMENT = "L4_EXPERIMENT"


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    PASSED = "PASSED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class AcceptanceStatus(str, Enum):
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    UNVERIFIED = "UNVERIFIED"


class Provenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_kind: SourceKind
    source_ref: str
    version: str = "0.1.0"
    validation_status: ValidationStatus = ValidationStatus.UNVALIDATED
    note: str | None = None


class Param(BaseModel):
    """A scalar parameter with explicit unit and provenance."""

    model_config = ConfigDict(extra="forbid")

    value: float | int | str | bool
    unit: str
    provenance: Provenance
    description: str | None = None


class ArtifactRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_id: str = Field(default_factory=lambda: new_id("art"))
    kind: str
    path: str
    sha256: str | None = None
    description: str | None = None


# ---------------------------------------------------------------------------
# 1. Requirements / working points
# ---------------------------------------------------------------------------


class ProjectSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    project_id: str
    design_id: str
    name: str
    topology: str
    description: str = ""
    requirements: dict[str, Param] = Field(default_factory=dict)
    constraints: dict[str, Param] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=now_utc)


class OperatingPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    operating_point_id: str = Field(default_factory=lambda: new_id("op"))
    label: str
    frequency_hz: float
    input_voltage_v: float | None = None
    output_voltage_v: float | None = None
    output_power_w: float | None = None
    ambient_temp_c: float = 25.0
    load_fraction: float | None = None
    phase_currents_rms_a: dict[str, float] = Field(default_factory=dict)
    notes: str = ""
    provenance: Provenance
    created_at: str = Field(default_factory=now_utc)


# ---------------------------------------------------------------------------
# 2. Materials / cores
# ---------------------------------------------------------------------------


class MaterialSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    material_id: str
    name: str
    kind: Literal["copper", "ferrite", "dielectric", "solder", "other"]
    properties: dict[str, Param] = Field(default_factory=dict)
    provenance: Provenance
    created_at: str = Field(default_factory=now_utc)


class CoreSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    core_id: str
    name: str
    shape: str
    material_id: str
    Ae_m2: float | None = None
    le_m: float | None = None
    Ve_m3: float | None = None
    gap_m: float | None = None
    parameters: dict[str, Param] = Field(default_factory=dict)
    provenance: Provenance
    created_at: str = Field(default_factory=now_utc)


# ---------------------------------------------------------------------------
# 3. Stackup / winding / connection graph
# ---------------------------------------------------------------------------


class LayerSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layer_id: str
    order_index: int
    layer_role: str = "copper"
    winding_id: str | None = None
    side: Literal["primary", "secondary", "auxiliary", "none"] = "none"
    copper_thickness_m: float = 0.0
    copper_width_m: float | None = None
    insulation_to_next_m: float | None = None
    turn_start: int | None = None
    turn_end: int | None = None
    polarity: int = 1
    net_start: str | None = None
    net_end: str | None = None
    geometry_ref: str | None = None


class StackupSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    stackup_id: str
    layer_count: int
    layers: list[LayerSpec] = Field(default_factory=list)
    board_thickness_m: float | None = None
    provenance: Provenance
    created_at: str = Field(default_factory=now_utc)

    @model_validator(mode="after")
    def _check_layer_count(self) -> "StackupSpec":
        if self.layers and self.layer_count != len(self.layers):
            raise ValueError("layer_count must equal len(layers)")
        return self


class WindingSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    winding_id: str
    name: str
    side: Literal["primary", "secondary", "auxiliary"]
    topology: str = "series"
    expected_turns: int | None = None
    expected_polarity: int = 1
    terminal_a: str | None = None
    terminal_b: str | None = None
    layers: list[LayerSpec] = Field(default_factory=list)
    notes: str = ""
    provenance: Provenance


class ViaSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    via_id: str = Field(default_factory=lambda: new_id("via"))
    net: str
    x_m: float
    y_m: float
    finished_diameter_m: float
    plating_thickness_m: float
    barrel_length_m: float
    pad_diameter_m: float | None = None
    antipad_diameter_m: float | None = None
    connected_layers: list[str] = Field(default_factory=list)
    row: int = 0
    col: int = 0
    plating_material: str = "copper"
    provenance: Provenance | None = None


class ConnectionNode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node_id: str
    kind: Literal["terminal", "joint", "via", "internal"] = "joint"
    label: str = ""


class ConnectionEdge(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edge_id: str
    kind: Literal["layer", "via", "interconnect", "terminal"]
    start_node: str
    end_node: str
    winding_id: str | None = None
    layer_id: str | None = None
    turns: int = 0
    polarity: int = 1
    geometry_ref: str | None = None


class Excitation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    excitation_id: str
    winding_id: str
    kind: Literal["voltage", "current"]
    value: float
    unit: str
    positive_node: str
    negative_node: str


class ConnectionGraph(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    graph_id: str = Field(default_factory=lambda: new_id("cg"))
    windings: list[WindingSpec] = Field(default_factory=list)
    nodes: list[ConnectionNode] = Field(default_factory=list)
    edges: list[ConnectionEdge] = Field(default_factory=list)
    excitations: list[Excitation] = Field(default_factory=list)
    provenance: Provenance
    created_at: str = Field(default_factory=now_utc)


# ---------------------------------------------------------------------------
# 4. Geometry / termination
# ---------------------------------------------------------------------------


class Point2D(BaseModel):
    model_config = ConfigDict(extra="forbid")
    x_m: float
    y_m: float


class CopperPolygon(BaseModel):
    model_config = ConfigDict(extra="forbid")

    polygon_id: str
    layer_id: str | None = None
    net: str | None = None
    role: str = "winding"
    points_m: list[Point2D] = Field(min_length=3)


class Cutout(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cutout_id: str
    x_m: float
    y_m: float
    diameter_m: float
    kind: Literal["via_barrel", "mechanical_hole", "antipad"] = "via_barrel"


class GeometrySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    geometry_id: str
    version: str = "0.1.0"
    description: str = ""
    board_outline_m: list[Point2D] = Field(default_factory=list)
    copper_polygons: list[CopperPolygon] = Field(default_factory=list)
    vias: list[ViaSpec] = Field(default_factory=list)
    cutouts: list[Cutout] = Field(default_factory=list)
    parameters: dict[str, Param] = Field(default_factory=dict)
    provenance: Provenance
    created_at: str = Field(default_factory=now_utc)


class TerminationSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    termination_id: str
    winding_id: str
    net: str
    style: Literal["straight", "taper", "branch", "straight_neck", "mixed"]
    geometry_ref: str
    copper_polygon_ids: list[str] = Field(default_factory=list)
    via_ids: list[str] = Field(default_factory=list)
    entry: str = "winding"
    exit: str = "via_array"
    constraints: dict[str, Param] = Field(default_factory=dict)
    provenance: Provenance
    created_at: str = Field(default_factory=now_utc)


# ---------------------------------------------------------------------------
# 5. Simulation / optimization / measurement / validation
# ---------------------------------------------------------------------------


class SimulationSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    simulation_id: str = Field(default_factory=lambda: new_id("sim"))
    project_id: str
    tier: EvidenceTier
    solver: str
    solver_version: str | None = None
    geometry_id: str
    geometry_version: str = "0.1.0"
    material_id: str | None = None
    material_version: str = "0.1.0"
    operating_point_id: str | None = None
    operating_point_version: str = "0.1.0"
    physics: str
    frequency_hz: float | None = None
    settings: dict[str, Any] = Field(default_factory=dict)
    mesh: dict[str, Any] = Field(default_factory=dict)
    convergence: dict[str, Any] = Field(default_factory=dict)
    provenance: Provenance
    created_at: str = Field(default_factory=now_utc)


class SimulationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    result_id: str = Field(default_factory=lambda: new_id("res"))
    simulation_id: str
    geometry_id: str
    material_id: str | None = None
    operating_point_id: str | None = None
    tier: EvidenceTier
    solver: str
    solver_version: str | None = None
    status: Literal["PASSED", "FAILED", "BLOCKED", "UNVERIFIED", "PASSED_WITH_WARNINGS"]
    converged: bool = False
    metrics: dict[str, float] = Field(default_factory=dict)
    units: dict[str, str] = Field(default_factory=dict)
    raw: dict[str, Any] = Field(default_factory=dict)
    artifacts: list[ArtifactRef] = Field(default_factory=list)
    provenance: Provenance
    created_at: str = Field(default_factory=now_utc)


class OptimizationCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str
    design_vector: dict[str, float | int | str]
    objectives: dict[str, float]
    constraints_satisfied: bool = True
    constraint_violations: list[str] = Field(default_factory=list)
    evidence_tier: EvidenceTier
    metrics: dict[str, Any] = Field(default_factory=dict)


class OptimizationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    optimization_id: str = Field(default_factory=lambda: new_id("opt"))
    project_id: str
    objective_names: list[str]
    candidate_count: int
    feasible_count: int
    selected: list[OptimizationCandidate] = Field(default_factory=list)
    candidates: list[OptimizationCandidate] = Field(default_factory=list)
    method: str
    evidence_tier: EvidenceTier
    provenance: Provenance
    created_at: str = Field(default_factory=now_utc)


class MeasurementResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    measurement_id: str = Field(default_factory=lambda: new_id("meas"))
    sample_id: str
    geometry_id: str | None = None
    conditions: dict[str, Any] = Field(default_factory=dict)
    values: dict[str, float] = Field(default_factory=dict)
    uncertainties: dict[str, float] = Field(default_factory=dict)
    units: dict[str, str] = Field(default_factory=dict)
    raw_artifacts: list[ArtifactRef] = Field(default_factory=list)
    provenance: Provenance
    created_at: str = Field(default_factory=now_utc)


class ValidationCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    check_id: str
    description: str
    status: AcceptanceStatus
    expected: Any = None
    observed: Any = None
    evidence_ref: str | None = None


class ValidationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    validation_id: str = Field(default_factory=lambda: new_id("val"))
    target_id: str
    target_revision: str = "0.1.0"
    overall_status: AcceptanceStatus
    checks: list[ValidationCheck] = Field(default_factory=list)
    artifacts: list[ArtifactRef] = Field(default_factory=list)
    notes: str = ""
    created_at: str = Field(default_factory=now_utc)


#: Public protocol objects requested by the PM-DOS specification.
CORE_PROTOCOL_OBJECTS = [
    ProjectSpec,
    OperatingPoint,
    MaterialSpec,
    CoreSpec,
    StackupSpec,
    WindingSpec,
    ConnectionGraph,
    GeometrySpec,
    TerminationSpec,
    ViaSpec,
    SimulationSpec,
    SimulationResult,
    OptimizationResult,
    MeasurementResult,
    ValidationReport,
]
