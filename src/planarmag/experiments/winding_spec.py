"""Four-layer, one-window benchmark. Inputs are SI. Currents use RMS phasors."""
from __future__ import annotations

from typing import Literal

from pydantic import Field, PositiveFloat, PositiveInt, model_validator

from planarmag.experiments.campaign_spec import Record
from planarmag.solvers.maxwell.winding_core_plan_v018 import PlanarCoreSpec, PlanarWinding4LayerSpec


class WindingLimits(Record):
    turn_ratio_fraction: PositiveFloat = Field(lt=1)
    post_flux_fraction: PositiveFloat = Field(lt=1)
    reciprocity_fraction: PositiveFloat = Field(lt=1)
    mesh_fraction: PositiveFloat = Field(lt=1)


class Winding(Record):
    model_version: str = Field(min_length=1)
    assumption: str = Field(min_length=1)
    layers: Literal['SPPS']
    ports: list[str]
    frequency_hz: PositiveInt
    primary_load_rms_a: PositiveFloat
    magnetizing_rms_a: PositiveFloat
    outer_x_m: PositiveFloat
    outer_y_m: PositiveFloat
    bore_x_m: PositiveFloat
    bore_y_m: PositiveFloat
    foil_m: PositiveFloat
    dielectric_m: PositiveFloat
    dielectric_er: PositiveFloat = Field(ge=1)
    via_bore_m: PositiveFloat
    via_plating_m: PositiveFloat
    slot_m: PositiveFloat
    lead_extension_m: PositiveFloat
    clearance_m: PositiveFloat
    return_leg_m: PositiveFloat
    yoke_m: PositiveFloat
    window_height_m: PositiveFloat
    gap_m: PositiveFloat
    linear_mu_r: PositiveFloat = Field(gt=1)
    mesh_m: dict[Literal['coarse','fine'], PositiveFloat]
    limits: WindingLimits

    def layer_spec(self):
        return PlanarWinding4LayerSpec(
            layer_sequence=self.layers, turns_per_layer=1, winding_connections=('series','parallel'),
            primary_current_rms_a=self.primary_load_rms_a, geometry_mode='spiral_turns',
            copper_thickness_m=self.foil_m, dielectric_thickness_m=self.dielectric_m,
            outer_length_m=self.outer_x_m, outer_width_m=self.outer_y_m,
            inner_length_m=self.bore_x_m, inner_width_m=self.bore_y_m,
            frequencies_hz=(self.frequency_hz,))

    def core_spec(self):
        shoulder = 2*(self.return_leg_m+self.clearance_m)
        return PlanarCoreSpec(
            winding_outer_length_m=self.outer_x_m, winding_outer_width_m=self.outer_y_m,
            winding_inner_length_m=self.bore_x_m, winding_inner_width_m=self.bore_y_m,
            winding_stack_height_m=4*self.foil_m+3*self.dielectric_m,
            core_outer_x_m=self.outer_x_m+shoulder, core_outer_y_m=self.outer_y_m+shoulder,
            side_wall_thickness_m=self.return_leg_m, winding_clearance_m=self.clearance_m,
            center_leg_x_m=self.bore_x_m-2*self.clearance_m, center_leg_y_m=self.bore_y_m-2*self.clearance_m,
            back_plate_thickness_m=self.yoke_m, half_height_m=self.yoke_m+self.window_height_m/2,
            air_gap_m=self.gap_m)

    @property
    def currents(self):
        return [complex(self.primary_load_rms_a, -self.magnetizing_rms_a),
                complex(-2*self.primary_load_rms_a)]

    @property
    def layer_z_m(self):
        pitch = self.foil_m+self.dielectric_m
        return {name: (1.5-index)*pitch for index,name in enumerate(('S1','P1','P2','S2'))}

    @model_validator(mode='after')
    def validate_geometry(self):
        if self.ports != ['I_P','I_S']:
            raise ValueError('SPPS requires the ordered P, S cuts')
        if set(self.mesh_m)!={'coarse','fine'} or self.mesh_m['fine']>=self.mesh_m['coarse']:
            raise ValueError('two winding mesh levels required')
        if self.gap_m>=self.window_height_m:
            raise ValueError('no center post')
        diameter = self.via_bore_m+2*self.via_plating_m
        offset = 0.15*self.bore_x_m
        if (diameter>=min(self.lead_extension_m/2, self.outer_x_m/4, (self.outer_y_m-self.bore_y_m)/2)
                or self.slot_m+diameter>=2*offset or offset+self.slot_m/2>=self.outer_x_m/8):
            raise ValueError('winding via, lead or slot would intersect')
        layers = self.layer_spec()
        if (layers.primary_total_turns,layers.secondary_total_turns)!=(2,1):
            raise ValueError('wrong winding ratio')
        self.core_spec()
        return self
