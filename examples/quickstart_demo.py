#!/usr/bin/env python
"""Quick deterministic example for PM-DOS V0.1 (no external solver needed)."""

from __future__ import annotations

import json

from planarmag.analytical.conductor import min_vias_for_loss, required_via_diameter, via_dc_resistance, via_point

if __name__ == "__main__":
    d = 0.30e-3
    t = 25e-6
    L = 1.60e-3
    I = 66.64
    budget = 0.25
    r = via_dc_resistance(d, t, L)
    print(json.dumps({
        "single_via_resistance_mohm": r * 1e3,
        "min_vias": min_vias_for_loss(I, r, budget),
        "via_point": via_point(d, t, L, I, budget).as_dict(),
        "required_diameter_for_20_vias_mm": required_via_diameter(I, 20, t, L, budget) * 1e3,
    }, indent=2))
