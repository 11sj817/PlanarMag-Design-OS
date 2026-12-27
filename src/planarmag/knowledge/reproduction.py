"""Reproduction of the published three-layer impedance-matrix case.

Source (full text read from the local Zotero attachment):
  Jingyi Xie, Mou He, Subin Lin, Wei Chen, "Investigation and Architectural Design
  of Optimal Interconnections Pertaining to Losses in Planar Transformer Windings",
  Electronics 2026, 15(10), 2032.  DOI: 10.3390/electronics15102032.
  Section 2.2, Eqs. (5)-(11), pages 5-7.

Published case data (estimated/typed from the PDF; numbers copied to 8 decimals):
  * 3-layer 2-D axisymmetric Maxwell eddy-current model at 1 MHz,
    foil 3.6 mm x 0.07 mm, interlayer spacing 0.07 mm.
  * Zcoil (ohm) is the published 3x3 complex impedance matrix (Eq. 7).
  * Source branches are modelled by 1e9 ohm parallel resistors (Eq. 8).
  * Two connection schemes are defined by B matrices in Eqs. (9) and (11).
  * Reported coil losses: 1.229 mW (scheme 1) and 0.8726 mW (scheme 2).

Numerical detail: using I = B^T (B Z B^T)^-1 (B Us - B Z Is) and RMS-style
phasors, the coil loss matching the paper's values is 0.5 * Re(I_L^H Zcoil I_L),
i.e. the reported loss is a half factor below the RMS quadratic form (consistent
with peak phasors).  Source-branch 1e9-ohm losses are excluded from the reported
coil loss because including them would give ~2 GW and cannot match the paper.
"""

from __future__ import annotations

import cmath
from typing import Any

import numpy as np

from planarmag.core.io import sha256_file
from planarmag.knowledge.models import EvidenceType, ReproductionResult

XIE_DOI = "10.3390/electronics15102032"
XIE_TITLE = "Investigation and Architectural Design of Optimal Interconnections Pertaining to Losses in Planar Transformer Windings"
SOURCE_PDF = r"D:\文献\ZoteroData\storage\7JH5HAWG\Xie_2026_Electronics_Optimal-Interconnections-Planar-Transformer-Windings.pdf"

ZCOIL_OHM = np.array(
    [
        [0.00562937 + 0.293298j, 0.00437737 + 0.290714j, 0.00418436 + 0.289126j],
        [0.00437737 + 0.290714j, 0.00559308 + 0.292029j, 0.00437737 + 0.290714j],
        [0.00418436 + 0.289126j, 0.00437737 + 0.290714j, 0.00562937 + 0.293298j],
    ],
    dtype=complex,
)

B_SCHEME_1 = np.array(
    [
        [1, 0, 0, -1, 0],
        [-1, 1, 0, 0, 0],
        [0, 0, -1, 0, -1],
    ],
    dtype=float,
)
B_SCHEME_2 = np.array(
    [
        [1, 0, 0, -1, 0],
        [-1, 0, 1, 0, 0],
        [0, -1, 0, 0, -1],
    ],
    dtype=float,
)
I_S = np.array([0, 0, 0, 1, 1], dtype=complex)
U_S = np.zeros(5, dtype=complex)


def _source_impedance_ohm() -> float:
    return 1e9


def solve_impedance_connection(Zcoil: np.ndarray, B: np.ndarray, Is: np.ndarray, Us: np.ndarray, r_source: float = 1e9) -> dict[str, Any]:
    """Solve branch currents/power for the published impedance-matrix method."""
    n_layers = Zcoil.shape[0]
    n_src = len(Is) - n_layers
    Z = np.zeros((n_layers + n_src, n_layers + n_src), dtype=complex)
    Z[:n_layers, :n_layers] = Zcoil
    for k in range(n_src):
        Z[n_layers + k, n_layers + k] = r_source
    if B.shape[1] != Z.shape[0]:
        raise ValueError("B column count must equal number of branches in Z")
    M = B @ Z @ B.T
    I = B.T @ np.linalg.solve(M, B @ Us - B @ Z @ Is)
    I_layers = I[:n_layers]
    p_rms = float(np.real(np.vdot(I_layers, Zcoil @ I_layers)))
    p_published_convention = 0.5 * p_rms
    i_source = I[n_layers:]
    return {
        "branch_currents_a": [complex(x) for x in I],
        "layer_currents_a": [complex(x) for x in I_layers],
        "source_branch_currents_a": [complex(x) for x in i_source],
        "coil_loss_rms_quadratic_w": p_rms,
        "coil_loss_report_convention_w": p_published_convention,
        "source_branch_loss_w": float(np.real(np.sum(np.abs(i_source) ** 2) * r_source)),
    }


def reproduce_xie2026_three_layer(source_pdf: str | None = None) -> ReproductionResult:
    r1 = solve_impedance_connection(ZCOIL_OHM, B_SCHEME_1, I_S, U_S, _source_impedance_ohm())
    r2 = solve_impedance_connection(ZCOIL_OHM, B_SCHEME_2, I_S, U_S, _source_impedance_ohm())
    pub_p1 = 1.229e-3
    pub_p2 = 0.8726e-3
    p1 = r1["coil_loss_report_convention_w"]
    p2 = r2["coil_loss_report_convention_w"]
    rel1 = (p1 - pub_p1) / pub_p1
    rel2 = (p2 - pub_p2) / pub_p2
    pub_i1_mag = [abs(-0.0685 + 0.2189j), abs(-0.9315 - 0.2189j), 1.0]
    loc_i1_mag = [abs(x) for x in r1["layer_currents_a"]]
    i1_mag_rel = [abs(a - b) / b for a, b in zip(loc_i1_mag, pub_i1_mag)]
    # The printed scheme-2 current triplet in the paper does not reproduce its own
    # reported loss (it would give 1.0310 mW with the published Zcoil), so only the
    # matrix-equation loss and the current magnitudes are compared and the anomaly
    # is recorded transparently.
    loc_i2_mag = [abs(x) for x in r2["layer_currents_a"]]
    comparisons = [
        {
            "metric": "scheme_1_coil_loss",
            "local": p1,
            "published": pub_p1,
            "unit": "W",
            "relative_error": rel1,
            "pass": abs(rel1) < 0.005,
            "note": "0.5*Re(I_L^H Zcoil I_L), source-branch resistors excluded",
        },
        {
            "metric": "scheme_2_coil_loss",
            "local": p2,
            "published": pub_p2,
            "unit": "W",
            "relative_error": rel2,
            "pass": abs(rel2) < 0.005,
            "note": "matches published 0.8726 mW using published B2 and Zcoil",
        },
        {
            "metric": "scheme_1_layer_current_magnitudes",
            "local": loc_i1_mag,
            "published": pub_i1_mag,
            "unit": "A",
            "relative_error": i1_mag_rel,
            "max_relative_error": max(i1_mag_rel),
            "pass": max(i1_mag_rel) < 0.005,
            "note": "local signs opposite to printed vector; magnitudes match",
        },
    ]
    status = "REPRODUCED" if all(c["pass"] for c in comparisons) else "PARTIAL"
    result = ReproductionResult(
        reproduction_id="REPRO-XIE-2026-3LAYER",
        literature_record_id="zot-5UQXRZWP",
        title=XIE_TITLE,
        doi=XIE_DOI,
        case_name="Three-layer planar foil impedance-matrix connection comparison at 1 MHz (Section 2.2)",
        inputs={
            "frequency_hz": 1e6,
            "foil_mm": [3.6, 0.07],
            "interlayer_spacing_mm": 0.07,
            "Zcoil_ohm": [[complex(x) for x in row] for row in ZCOIL_OHM.tolist()],
            "Z_source_ohm": 1e9,
            "Is": [complex(x) for x in I_S],
            "Us": [complex(x) for x in U_S],
            "B_scheme_1": B_SCHEME_1.tolist(),
            "B_scheme_2": B_SCHEME_2.tolist(),
            "published_source": "Xie et al., Electronics 2026, 15, 2032, Section 2.2, Eqs. (5)-(11), pp. 5-7",
        },
        outputs_local={
            "scheme_1_layer_currents_a": [complex(x) for x in r1["layer_currents_a"]],
            "scheme_1_source_branch_currents_a": [complex(x) for x in r1["source_branch_currents_a"]],
            "scheme_1_coil_loss_w": p1,
            "scheme_2_layer_currents_a": [complex(x) for x in r2["layer_currents_a"]],
            "scheme_2_source_branch_currents_a": [complex(x) for x in r2["source_branch_currents_a"]],
            "scheme_2_coil_loss_w": p2,
            "report_convention": "0.5 * Re(I_L^H Zcoil I_L); source-branch 1e9 ohm loss excluded",
        },
        outputs_published={
            "scheme_1_coil_loss_w": pub_p1,
            "scheme_2_coil_loss_w": pub_p2,
            "scheme_1_layer_currents_a_printed": [-0.0685 + 0.2189j, -0.9315 - 0.2189j, 1.0],
            "scheme_2_layer_currents_a_printed": [-0.5 + 0j, -0.5 + 0j, 1.0 + 0j],
            "scheme_2_printed_currents_recomputed_loss_with_Zcoil_w": float(
                0.5 * np.real(np.vdot(np.array([-0.5, -0.5, 1.0], dtype=complex), ZCOIL_OHM @ np.array([-0.5, -0.5, 1.0], dtype=complex)))
            ),
        },
        comparisons=comparisons,
        discrepancies=[
            "Scheme-1 local layer currents are the negative of the printed complex vector; magnitudes and loss agree within data rounding.",
            "Scheme-2 local layer currents are [0.5, -1.0, 0.5] A; the printed [-0.5, -0.5, 1.0] A vector would yield 1.0310 mW with the published Zcoil, not 0.8726 mW. The matrix equation with the printed B2 reproduces the printed 0.8726 mW exactly. This is recorded as a source inconsistency, not silently corrected.",
            "A 0.5 factor is required to reproduce the reported milliwatt losses; source-branch resistor loss is excluded from the reported coil loss.",
        ],
        error_sources=[
            "Zcoil entries rounded to 8 decimals in the paper (and copied here at the same precision).",
            "Peak-vs-RMS phasor convention (factor 1/2).",
            "Printed scheme-2 current triplet/ordering inconsistency in the source PDF.",
        ],
        status=status,
        evidence_type=EvidenceType.PAPER_SIMULATION,
        artifacts=[str(source_pdf)] if source_pdf else [],
    )
    return result


def reproduction_as_jsonable(res: ReproductionResult) -> dict[str, Any]:
    """Convert complex numbers to JSON-friendly {'real':..,'imag':..} objects."""
    from planarmag.core.io import to_jsonable

    def conv(x: Any) -> Any:
        if isinstance(x, complex):
            return {"real": x.real, "imag": x.imag}
        if isinstance(x, dict):
            return {k: conv(v) for k, v in x.items()}
        if isinstance(x, (list, tuple)):
            return [conv(v) for v in x]
        return x

    return conv(to_jsonable(res))
