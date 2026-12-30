"""Validated input contract for the PM-DOS terminal DOE and instrumented LLC replay."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, model_validator

Name = Annotated[str, Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9_-]{0,45}$')]


class Record(BaseModel):
    model_config = ConfigDict(extra='forbid',allow_inf_nan=False,strict=True)


class Copper(Record):
    sigma_s_m: PositiveFloat
    temperature_c: float
    mu_r: Literal[1]


class Geometry(Record):
    length_m: PositiveFloat
    width_m: PositiveFloat
    foil_m: PositiveFloat
    drill_m: PositiveFloat
    plating_m: PositiveFloat
    height_m: PositiveFloat
    pad_m: PositiveFloat
    antipad_m: PositiveFloat


class Limits(Record):
    energy_pct: PositiveFloat = Field(lt=100)
    kcl_fraction: PositiveFloat
    via_sum_fraction: PositiveFloat
    power_fraction: PositiveFloat
    mesh_fraction: PositiveFloat
    repeat_fraction: PositiveFloat
    dc_anchor_fraction: PositiveFloat
    steady_fraction: PositiveFloat
    plecs_balance_fraction: PositiveFloat

    @model_validator(mode='after')
    def fractions(self):
        if any(value >= 1 for name, value in self.model_dump().items() if name.endswith('_fraction')):
            raise ValueError('fractional limits must be strictly between zero and one')
        return self


class Rim(Record):
    """Surface mesh on the two via walls and four pads, with separate field sampling distances."""

    global_m: PositiveFloat
    selection: Literal['outer_barrel_and_pad_faces']
    half_span_m: PositiveFloat
    pitch_m: PositiveFloat
    offset_m: PositiveFloat
    corner: Literal['sharp']
    sampling_fraction: PositiveFloat = Field(le=0.05)


class TransitionBands(Rim):
    selection: Literal['transition_bands']
    band_width_m: PositiveFloat


class Budget(Record):
    max_passes: int = Field(ge=2,le=24)
    case_s: int = Field(ge=30,le=1800)
    campaign_s: int = Field(ge=30,le=14400)
    retries: int = Field(ge=0,le=2)
    min_free_gib: PositiveFloat


class Tools(Record):
    aedt: str
    pyaedt: str
    plecs: Literal['4.7']
    femm: Literal['4.2']
    cores: int = Field(ge=1,le=2)


class Window(Record):
    cycles: int = Field(ge=4,le=24,multiple_of=2)
    samples_per_cycle: int = Field(ge=64,le=400)
    timeout_s: int = Field(ge=10,le=600)
    drive_hz: PositiveFloat = Field(description='Nominal frequency for diagnostics only. Actual period uses rising edges.')


class Constraints(Record):
    min_land_m: PositiveFloat
    min_clearance_m: PositiveFloat


class Versions(Record):
    material: Name
    geometry: Name
    operating_point: Name


class Campaign(Record):
    id: Name
    objective: str = Field(min_length=1)
    model_version: str = Field(pattern=r'^[A-Za-z0-9_.-]+$')
    units: Literal['SI']
    output: str
    solver: Tools
    material: Copper
    geometry: Geometry
    ports: list[str]
    current_peak_a: PositiveFloat
    frequencies_hz: list[Annotated[int,Field(ge=0)]] = Field(min_length=1,max_length=32)
    layouts: dict[Name,list[list[float]]]
    mesh_m: dict[Literal['coarse','fine'],PositiveFloat]
    limits: Limits
    budget: Budget
    plecs: Window
    constraints: Constraints
    versions: Versions

    @model_validator(mode='after')
    def validate_physics(self):
        if self.model_version == 'terminal-rim-1.0' and not hasattr(self, 'rim'):
            raise ValueError('local mesh parameters required for terminal-rim-1.0')
        if self.ports != ['top_xmin_in','bottom_xmin_out']:
            raise ValueError('unexpected terminal polarity')
        if self.output != 'artifacts/experiments/'+self.id or Path(self.output).is_absolute():
            raise ValueError('output must be the campaign-specific directory')
        if len(set(self.frequencies_hz))!=len(self.frequencies_hz):
            raise ValueError('duplicate frequency')
        if set(self.mesh_m)!={'coarse','fine'} or self.mesh_m['fine']>=self.mesh_m['coarse']:
            raise ValueError('two distinct mesh levels required')
        if self.budget.case_s>self.budget.campaign_s:
            raise ValueError('invalid budget')
        if not -40<=self.material.temperature_c<=180 or self.material.sigma_s_m>1e8:
            raise ValueError('check units: temperature in C and conductivity in S/m')
        if len(set(k.lower() for k in self.layouts))!=len(self.layouts):
            raise ValueError('layout names must be distinct on Windows')
        g = self.geometry
        if g.height_m<=4*g.foil_m or g.width_m>=g.length_m or g.drill_m+2*g.plating_m>=0.00052:
            raise ValueError('coil or field grid dimensions unsupported')
        if (g.pad_m-g.drill_m)/2<self.constraints.min_land_m or (g.antipad_m-g.drill_m)/2-g.plating_m<self.constraints.min_clearance_m:
            raise ValueError('annular land or reference clearance too small')
        if not self.layouts or len(self.layouts)>32:
            raise ValueError('layout count')
        seen = set()
        for points in self.layouts.values():
            if len(points)!=2 or any(len(point)!=2 for point in points):
                raise ValueError('two x,y centers required')
            key = tuple(sorted(map(tuple,points)))
            radius = max(0.00038,g.pad_m/2,g.antipad_m/2)
            if (key in seen or math.dist(*points)<=2*radius
                    or max(abs(a-b) for a,b in zip(*points))<=0.00038+g.drill_m/2+g.plating_m):
                raise ValueError('duplicate layout or overlapping pads')
            if any(min(x-0.0005,g.length_m-0.0005-x,g.width_m/2-abs(y))<=radius for x,y in points):
                raise ValueError('edge or plane violation')
            seen.add(key)
        return self


class RimCampaign(Campaign):
    model_version: Literal['terminal-rim-1.0']
    rim: Rim | TransitionBands

    @model_validator(mode='after')
    def validate_refinement(self):
        g, rim = self.geometry, self.rim
        wall = g.drill_m / 2 + g.plating_m
        if 0 in self.frequencies_hz or self.mesh_m['coarse'] >= rim.global_m:
            raise ValueError('local refinement requires AC and smaller elements than the background')
        if isinstance(rim, TransitionBands):
            if not self.mesh_m['coarse'] < rim.band_width_m < min(g.foil_m, rim.half_span_m - wall):
                raise ValueError('band must fit between foil faces and cover at least one local element')
        if not wall < rim.half_span_m < g.pad_m / 2:
            raise ValueError('field grids must span each barrel inside the pad radius')
        if not 0 < rim.offset_m < g.foil_m / 2:
            raise ValueError('invalid foil depth')
        steps = rim.half_span_m / rim.pitch_m
        if not 20 <= steps <= 160 or not math.isclose(steps, 2 * round(steps / 2), abs_tol=1e-10):
            raise ValueError('nested grid needs an even number of steps per half span')
        return self
