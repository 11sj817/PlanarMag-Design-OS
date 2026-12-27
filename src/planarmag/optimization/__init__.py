"""Deterministic optimization and Pareto screening."""

from planarmag.optimization.via_optimizer import (
    TEACHING_GEOMETRY_RULES,
    optimize_via_array,
    pareto_indices,
    scan_via_candidates,
)

__all__ = ["TEACHING_GEOMETRY_RULES", "scan_via_candidates", "pareto_indices", "optimize_via_array"]
