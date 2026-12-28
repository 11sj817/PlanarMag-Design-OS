"""Parameterized geometry generation and 2-D drawings."""

from planarmag.geometry.plot import plot_copper_exit_variants, plot_via_layout
from planarmag.geometry.spiral import (
    SpiralSpec,
    SpiralTurn,
    SpiralWinding,
    copper_resistivity_ohm_m,
    dc_resistance_ohm,
    generate_spiral_winding,
    point_in_polygon,
    polygon_is_simple,
    segments_cross_properly,
    segments_intersect,
    shoelace_area,
)
from planarmag.geometry.trace import (
    CopperExitDesign,
    copper_exit_variants,
    make_copper_exit,
    polygon_area,
)
from planarmag.geometry.via_array import (
    ViaArraySpec,
    array_bounding_box,
    check_via_layout,
    generate_via_array,
    layout_manufacturability,
)

__all__ = [
    "ViaArraySpec",
    "generate_via_array",
    "array_bounding_box",
    "check_via_layout",
    "layout_manufacturability",
    "CopperExitDesign",
    "make_copper_exit",
    "copper_exit_variants",
    "polygon_area",
    "plot_via_layout",
    "plot_copper_exit_variants",
    "SpiralSpec",
    "SpiralTurn",
    "SpiralWinding",
    "generate_spiral_winding",
    "copper_resistivity_ohm_m",
    "dc_resistance_ohm",
    "shoelace_area",
    "segments_intersect",
    "segments_cross_properly",
    "point_in_polygon",
    "polygon_is_simple",
]
