"""Deterministic L0 analytical engine."""

from planarmag.analytical.conductor import *  # noqa: F401,F403
from planarmag.analytical.eddy import (
    slab_ac_resistance_factor,
    slab_dc_resistance_ohm,
    slab_impedance_per_square,
)
from planarmag.analytical.core_loss import (
    core_loss_w,
    fit_steinmetz,
    igse_core_loss_w,
    igse_volumetric_loss,
    steinmetz_k_to_igse_ki,
    volumetric_loss_steinmetz,
)
from planarmag.analytical.core_materials import (
    DEFAULT_DATASET_PATH,
    find_steinmetz_records,
    load_steinmetz_records,
    steinmetz_loss_density,
)
from planarmag.analytical.loss_budget import (
    COPPER_TEMPERATURE_BOUNDS_C,
    CopperBarSpec,
    FoilLayerSpec,
    LossBudgetResult,
    ViaGroupSpec,
    compute_copper_bar_loss,
    compute_foil_layer_loss,
    compute_loss_budget,
    compute_via_group_loss,
)
from planarmag.analytical.transformer import *  # noqa: F401,F403
from planarmag.analytical.thermal import (
    ThermalNetworkResult,
    ThermalResistanceEdge,
    area_from_thermal_resistance,
    cylindrical_radial_thermal_resistance,
    plane_wall_thermal_resistance,
    power_from_temperature_rise,
    rectangular_pillar_thermal_resistance,
    solve_thermal_network_1d,
    temperature_rise_k,
    thermal_conductance_w_per_k,
    thermal_conductivity_from_resistance,
    thermal_resistance_from_temperature_rise,
    thermal_resistance_parallel,
    thermal_resistance_series,
    via_barrel_thermal_resistance,
    via_sleeve_thermal_resistance,
)
from planarmag.analytical.llc import (
    LLC_FHA_LIMITATIONS,
    LlcFhaResult,
    LlcTankParameters,
    llc_fha_ac_load_resistance_ohm,
    llc_fha_gain_complex,
    llc_fha_input_fundamental_peak_v,
    llc_fha_point,
    llc_fha_point_dict,
    llc_fha_sweep,
    llc_fha_tank_parameters,
)
