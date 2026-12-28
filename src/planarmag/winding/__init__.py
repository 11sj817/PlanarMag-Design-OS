"""Winding topology, connection graph and deterministic synthesis utilities."""

from planarmag.winding.graph import CheckFinding, WindingCheckResult, check_winding_graph
from planarmag.winding.synthesis import (
    LayerSequence,
    SynthesizedLayer,
    WindingLayerConfig,
    WindingSummary,
    WindingSynthesisResult,
    build_connection_graph,
    build_layer_sequence,
    synthesize_winding,
    to_foil_layers,
)

__all__ = [
    "CheckFinding",
    "LayerSequence",
    "SynthesizedLayer",
    "WindingCheckResult",
    "WindingLayerConfig",
    "WindingSummary",
    "WindingSynthesisResult",
    "build_connection_graph",
    "build_layer_sequence",
    "check_winding_graph",
    "synthesize_winding",
    "to_foil_layers",
]
