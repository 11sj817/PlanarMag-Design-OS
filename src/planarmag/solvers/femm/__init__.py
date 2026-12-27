"""FEMM 2-D current-flow adapter."""

from planarmag.solvers.femm.adapter import (
    FemmSession,
    FemmViaCoupon,
    femm_environment,
    solve_via_coupon,
)

__all__ = ["FemmSession", "FemmViaCoupon", "femm_environment", "solve_via_coupon"]
