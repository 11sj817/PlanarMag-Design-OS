"""Unified protocol model, schema and serialization tests."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from planarmag.core.constants import COPPER_RHO_20_OHM_M
from planarmag.core.io import canonical_json, sha256_obj, write_json
from planarmag.core.models import (
    CORE_PROTOCOL_OBJECTS,
    ArtifactRef,
    ConnectionGraph,
    ConnectionNode,
    CopperPolygon,
    CoreSpec,
    Cutout,
    EvidenceTier,
    GeometrySpec,
    LayerSpec,
    MaterialSpec,
    MeasurementResult,
    OperatingPoint,
    OptimizationCandidate,
    OptimizationResult,
    Param,
    Point2D,
    ProjectSpec,
    Provenance,
    SimulationResult,
    SimulationSpec,
    SourceKind,
    StackupSpec,
    TerminationSpec,
    ValidationCheck,
    ValidationReport,
    ViaSpec,
    WindingSpec,
    AcceptanceStatus,
    ValidationStatus,
)
from planarmag.requirements.benchmark import benchmark_operating_point, benchmark_project_spec

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PROV = Provenance(source_kind=SourceKind.THEORY, source_ref="unit-test", validation_status=ValidationStatus.PROVISIONAL)


def sample_objects() -> dict[str, object]:
    spec = benchmark_project_spec()
    op = benchmark_operating_point()
    mat = MaterialSpec(material_id="Cu", name="Copper", kind="copper", properties={"rho20": Param(value=COPPER_RHO_20_OHM_M, unit="ohm*m", provenance=SAMPLE_PROV)}, provenance=SAMPLE_PROV)
    core = CoreSpec(core_id="C1", name="EF32", shape="EF", material_id="N87", Ae_m2=1e-4, le_m=7e-2, Ve_m3=7e-6, gap_m=1e-3, provenance=SAMPLE_PROV)
    layer = LayerSpec(layer_id="L1", order_index=0, winding_id="W1", side="primary", copper_thickness_m=35e-6, copper_width_m=5e-3)
    stack = StackupSpec(stackup_id="ST1", layer_count=1, layers=[layer], provenance=SAMPLE_PROV)
    winding = WindingSpec(winding_id="W1", name="Primary", side="primary", expected_turns=1, terminal_a="A", terminal_b="B", layers=[layer], provenance=SAMPLE_PROV)
    via = ViaSpec(via_id="V1", net="N1", x_m=0, y_m=0, finished_diameter_m=0.3e-3, plating_thickness_m=25e-6, barrel_length_m=1.6e-3)
    conn = ConnectionGraph(windings=[winding], nodes=[ConnectionNode(node_id="A"), ConnectionNode(node_id="B")], provenance=SAMPLE_PROV)
    geom = GeometrySpec(
        geometry_id="G1",
        copper_polygons=[CopperPolygon(polygon_id="P1", points_m=[Point2D(x_m=0, y_m=0), Point2D(x_m=1e-3, y_m=0), Point2D(x_m=1e-3, y_m=1e-3)])],
        vias=[via],
        cutouts=[Cutout(cutout_id="H1", x_m=0, y_m=0, diameter_m=0.3e-3)],
        provenance=SAMPLE_PROV,
    )
    term = TerminationSpec(termination_id="T1", winding_id="W1", net="N1", style="taper", geometry_ref="G1", provenance=SAMPLE_PROV)
    sim_spec = SimulationSpec(project_id="BENCHMARK-001", tier=EvidenceTier.L2_FEMM_2D, solver="FEMM", geometry_id="G1", physics="DC conduction", provenance=SAMPLE_PROV)
    sim_res = SimulationResult(simulation_id=sim_spec.simulation_id, geometry_id="G1", tier=EvidenceTier.L2_FEMM_2D, solver="FEMM", status="PASSED", converged=True, metrics={"r": 1.0}, units={"r": "ohm"}, artifacts=[ArtifactRef(kind="json", path="a.json")], provenance=SAMPLE_PROV)
    opt = OptimizationResult(
        project_id="BENCHMARK-001",
        objective_names=["loss"],
        candidate_count=1,
        feasible_count=1,
        selected=[OptimizationCandidate(candidate_id="C1", design_vector={"n": 20}, objectives={"loss": 0.24}, evidence_tier=EvidenceTier.L0_THEORY)],
        method="enumeration",
        evidence_tier=EvidenceTier.L0_THEORY,
        provenance=SAMPLE_PROV,
    )
    meas = MeasurementResult(sample_id="S1", values={"Lm": 12e-6}, units={"Lm": "H"}, provenance=SAMPLE_PROV)
    val = ValidationReport(target_id="BENCHMARK-001", overall_status=AcceptanceStatus.VERIFIED, checks=[ValidationCheck(check_id="c1", description="check", status=AcceptanceStatus.VERIFIED)])
    return {
        "ProjectSpec": spec,
        "OperatingPoint": op,
        "MaterialSpec": mat,
        "CoreSpec": core,
        "StackupSpec": stack,
        "WindingSpec": winding,
        "ConnectionGraph": conn,
        "GeometrySpec": geom,
        "TerminationSpec": term,
        "ViaSpec": via,
        "SimulationSpec": sim_spec,
        "SimulationResult": sim_res,
        "OptimizationResult": opt,
        "MeasurementResult": meas,
        "ValidationReport": val,
    }


class TestProtocol(unittest.TestCase):
    def test_all_fifteen_protocol_objects_exist(self):
        self.assertEqual(len(CORE_PROTOCOL_OBJECTS), 15)
        names = {c.__name__ for c in CORE_PROTOCOL_OBJECTS}
        self.assertEqual(names, {n for n in ["ProjectSpec", "OperatingPoint", "MaterialSpec", "CoreSpec", "StackupSpec", "WindingSpec", "ConnectionGraph", "GeometrySpec", "TerminationSpec", "ViaSpec", "SimulationSpec", "SimulationResult", "OptimizationResult", "MeasurementResult", "ValidationReport"]})

    def test_schemas_validate_model_instances(self):
        objs = sample_objects()
        for cls in CORE_PROTOCOL_OBJECTS:
            name = cls.__name__
            instance = objs[name]
            schema = cls.model_json_schema()
            Draft202012Validator(schema).validate(instance.model_dump(mode="json"))
            schema_file = ROOT / "schemas" / f"{name}.schema.json"
            self.assertTrue(schema_file.exists(), str(schema_file))
            loaded = json.loads(schema_file.read_text(encoding="utf-8"))
            Draft202012Validator(loaded).validate(instance.model_dump(mode="json"))

    def test_param_requires_provenance_and_unit(self):
        with self.assertRaises(Exception):
            Param(value=1.0, unit="A")  # type: ignore[call-arg]
        p = Param(value=1.0, unit="A", provenance=SAMPLE_PROV)
        self.assertEqual(p.unit, "A")

    def test_roundtrip_and_hash_determinism(self):
        spec = benchmark_project_spec()
        restored = ProjectSpec.model_validate_json(spec.model_dump_json())
        self.assertEqual(spec.project_id, restored.project_id)
        self.assertEqual(sha256_obj(spec), sha256_obj(restored))
        self.assertEqual(canonical_json({"b": 1, "a": 2}), '{"a":2,"b":1}')

    def test_benchmark_spec_marks_teaching_assumption(self):
        spec = benchmark_project_spec()
        self.assertEqual(spec.project_id, "BENCHMARK-001")
        for p in spec.requirements.values():
            self.assertIn("Teaching/benchmark assumption only", p.provenance.note or "")
        op = benchmark_operating_point()
        self.assertEqual(op.frequency_hz, 400e3)
        self.assertEqual(op.phase_currents_rms_a["via_group"], 66.64)
        self.assertIn("ONLY", op.notes)

    def test_stackup_layer_count_consistency(self):
        with self.assertRaises(Exception):
            StackupSpec(stackup_id="X", layer_count=2, layers=[LayerSpec(layer_id="L1", order_index=0)], provenance=SAMPLE_PROV)


if __name__ == "__main__":
    unittest.main()
