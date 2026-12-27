#!/usr/bin/env python
"""V0.1 literature workflow: Zotero catalog -> structured distillation -> reproduction.

Outputs:
  databases/literature/catalog.jsonl
  databases/knowledge/literature_extractions.jsonl
  databases/knowledge/engineering_knowledge.jsonl
  artifacts/literature/catalog_summary.json
  artifacts/literature/openalex_doi_checks.json
  artifacts/literature/openalex_search_results.jsonl
  artifacts/literature/reproduction_xie2026.json
  artifacts/literature/reproduction_xie2026.md
  artifacts/literature/literature_learning_summary.json
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import sha256_file, write_json, write_jsonl, write_text
from planarmag.knowledge.models import (
    EngineeringKnowledgeEntry,
    EvidenceType,
    ExtractedKnowledge,
    KnowledgeStatus,
    LiteratureRecord,
)
from planarmag.knowledge.openalex import batch_verify, search_openalex
from planarmag.knowledge.reproduction import (
    SOURCE_PDF as XIE_PDF,
    reproduce_xie2026_three_layer,
    reproduction_as_jsonable,
)
from planarmag.knowledge.zotero import export_zotero_catalog, zotero_stats

SEARCH_QUERIES = [
    "Planar Transformer Winding Optimization",
    "PCB Winding Layout",
    "Planar Magnetic Terminations",
    "Via Array AC Resistance",
    "Current Crowding in PCB Vias",
    "Planar Matrix Transformer",
    "High Frequency Winding Loss",
    "Improved Dowell Model",
    "Surrogate Model for Magnetic Components",
    "Machine Learning Assisted Transformer Design",
    "Bayesian Optimization of Magnetic Components",
    "Multi-fidelity Electromagnetic Optimization",
]

DOI_CHECK_LIST = [
    "10.3390/electronics15102032",
    "10.1109/TPEL.2015.2411618",
    "10.1049/iet-pel.2017.0086",
    "10.1109/TPEL.2019.2915029",
    "10.1109/63.931082",
    "10.1049/piee.1966.0236",
    "10.1541/ieejjia.23009691",
    "10.1109/JESTPE.2022.3215623",
    "10.1109/OJIES.2026.3679790",
]


def build_extractions() -> list[ExtractedKnowledge]:
    """Structured distillation. Unknown fields stay None/empty; no invented values."""
    ex: list[ExtractedKnowledge] = []
    ex.append(
        ExtractedKnowledge(
            record_id="zot-5UQXRZWP",
            title="平面变压器绕组损耗的最优互连研究与架构设计 (Investigation and Architectural Design of Optimal Interconnections Pertaining to Losses in Planar Transformer Windings)",
            doi="10.3390/electronics15102032",
            source_locator=f"PDF: {XIE_PDF}; Section 2.1-2.2 and 4.1, Eqs. (1)-(11), Tables 1-3",
            research_object="Winding loss / current sharing of parallel-connected multi-layer planar transformer windings and optimization of inter-layer connections",
            physical_structure="Multi-layer annular/planar PCB windings; 3-layer example (foil 3.6 mm x 0.07 mm, 0.07 mm interlayer spacing); 8-layer 4:1 prototype assembled from two 4-layer PCBs on a PTS18 DMR95 core",
            geometric_parameters={
                "section_2_2_foil_mm": [3.6, 0.07],
                "section_2_2_interlayer_spacing_mm": 0.07,
                "prototype_turns_ratio": "4:1",
                "table_1_copper_um": {"L1": 43.16, "L2": 16.23, "L3": 14.76, "L4": 42.12},
                "table_1_dielectric_um": {"L1-L2": 90, "L2-L3": 723, "L3-L4": 92},
            },
            material_parameters={"core": "DMR95 (DMEGC), PTS18 shape", "copper": "PCB copper (no temperature specified in extracted section)"},
            frequency_hz=1.0e6,
            excitation_conditions="Section 2.2: unit current sources 1 A in the connection loops; impedance matrix obtained from Maxwell 2-D axisymmetric eddy-current simulation at 1 MHz. Section 4.1: secondary shorted, unit current on primary for AC resistance extraction.",
            governing_equations=[
                "I = B^T (B Z B^T)^-1 (B Us - B Z Is) (Eq. 6)",
                "P = Re(I^H Z I) (Eq. 5); reported coil values require 0.5 factor and excluding source-branch 1e9-ohm loss (see local reproduction note)",
                "Zcoil 3x3 values from Eq. (7) used as published input",
            ],
            simulation_method="Maxwell 2-D axisymmetric eddy-current impedance-matrix extraction (Section 2.2); 3-D loss simulation for prototype comparison (Fig. 15)",
            boundary_conditions="2-D axisymmetric model: Z-axis rotational symmetry, balloon boundary, 1 MHz (Section 2.2)",
            experimental_method="Impedance analyzer WK6500B + 1J1011 fixture; secondary shorted, AC resistance = real part of primary impedance reflected; four repeated measurements in Table 3",
            original_results={
                "section_2_2_scheme_1_loss_mW": 1.229,
                "section_2_2_scheme_2_loss_mW": 0.8726,
                "table_2_1MHz_ac_resistance_mohm": {"impedance_analyzer": 84.25, "simulation": 79.93, "theoretical_matrix_method": 73.14},
                "table_2_simulation_minus_measured_mohm": 4.32,
                "table_2_theory_minus_measured_mohm": 11.11,
                "computation_time": {"2D_FEA_per_case_s": 14, "matrix_model_s": 0.156, "ratio": "about 1%"},
                "table_3_average_mohm": {"optimized": 80.55, "sandwich": 94.25, "interleave": 82.69, "symmetrical": 84.25},
            },
            chart_data_note="No figure digitization performed for this record; numeric values are taken from text/tables. The printed scheme-2 current vector in Section 2.2 is internally inconsistent with its reported loss and is flagged in the reproduction report.",
            applicable_range="Matrix method applies to linear multi-layer windings with known layer impedance matrix and arbitrary series/parallel connection; demonstrated at 1 MHz for thin PCB foils. Terminal/connection parts and their fields are excluded in the theoretical calculation (authors' stated cause of 11.11 mOhm deviation).",
            limitations=[
                "Impedance matrix itself requires 2-D/3-D electromagnetic extraction; the fast method only accelerates re-connection studies.",
                "Idealized model excludes external terminals and interlayer connection parts, so it cannot capture 3-D termination/via loss.",
                "Ampere-turn-unbalanced topologies (e.g. flyback/LLC) need careful impedance-matrix/excitation treatment (authors' note in Section 2.2).",
                "A 0.5 factor and exclusion of 1e9-ohm source-branch loss are needed to match reported milliwatt values; source is ambiguous on this convention.",
            ],
            reproducibility="High for the 3-layer case: full Zcoil, B matrices and Is are printed; local reproduction matches both reported losses within 0.03%.",
            evidence_type=EvidenceType.PAPER_SIMULATION,
            status=KnowledgeStatus.REPRODUCED,
            page_or_section_refs=["Section 2.1-2.2, Eqs. (1)-(11), pp. 4-7", "Section 4.1, Tables 1-3, pp. 14-16"],
        )
    )
    ex.append(
        ExtractedKnowledge(
            record_id="zot-e9hz68ie",
            title="A Systematic Approach to Modeling Impedances and Current Distribution in Planar Magnetics",
            doi="10.1109/TPEL.2015.2411618",
            source_locator="Local PDF storage E9HZ68IE, Chen_2016_TPEL_Planar-Impedance-and-Sharing.pdf; Abstract, Section VII",
            research_object="Lumped Modular Layer Model (MLM) for PCB planar magnetics impedances, losses and current sharing",
            physical_structure="Stacked PCB winding layers with modular impedances for magnetic core, air gaps and vias; prototypes including transformers and inductors with various winding patterns",
            material_parameters={},
            governing_equations=["Modular layer impedance network based on 1-D and magnetoquasistatic (MQS) assumptions; captures skin and proximity effects"],
            simulation_method="Compared with previous theories and finite-element models; prototypes measured",
            experimental_method="A group of planar magnetic devices prototyped and measured to clarify applicability boundaries (abstract)",
            original_results={"claim": "Captures skin/proximity effects and predicts impedances, losses, stored reactive energy and current sharing; validated against FEA and experiments"},
            applicable_range="Commonly used planar magnetics under 1-D and MQS assumptions; paper explicitly investigates practical-constraint boundaries",
            limitations=["Lumped 1-D/MQS model; not a full-wave 3-D field solver; detailed error figures not extracted in this V0.1 pass"],
            reproducibility="Not yet reproduced locally; full text available.",
            evidence_type=EvidenceType.PAPER_EXPERIMENT,
            status=KnowledgeStatus.FULLTEXT_READ,
            page_or_section_refs=["Abstract", "Section VII Conclusions"],
        )
    )
    ex.append(
        ExtractedKnowledge(
            record_id="zot-apbktuni",
            title="Numerical modelling of PCB planar inductors: impact of 3D modelling on high-frequency copper loss evaluation",
            doi="10.1049/iet-pel.2017.0086",
            source_locator="Local PDF storage APBKTUNI, Taylor_2017_IET-PEL_PCB-Copper-Loss-2D-3D.pdf; Abstract, Section 5 Conclusion",
            research_object="2-D vs 3-D finite-element copper-loss modelling of PCB planar inductors up to MHz range",
            frequency_hz=1.0e6,
            simulation_method="Frequency-domain 2-D and 3-D finite-element analysis; compared with measurements on PCB prototypes",
            original_results={
                "3D_vs_measurement": "errors lower than 5% on PCB prototype up to a few MHz (Section 5)",
                "2D_vs_measurement": "significant errors, close to 10% from 1 MHz (Section 5)",
                "inductor_with_core": "winding outside the magnetic core is the main source of 2D-vs-3D difference",
            },
            applicable_range="PCB planar magnetic components at high frequency; 2-D may be sufficient for some core-dominated cases but 3-D is needed when winding/field outside the core matters",
            limitations=["Specific prototypes/conditions should be read before transferring numerical error bounds", "Not a direct via-array termination study"],
            reproducibility="Not yet reproduced locally; full text available.",
            evidence_type=EvidenceType.PAPER_EXPERIMENT,
            status=KnowledgeStatus.FULLTEXT_READ,
            page_or_section_refs=["Abstract", "Section 5 Conclusion"],
        )
    )
    ex.append(
        ExtractedKnowledge(
            record_id="zot-x9fs8bfe",
            title="Thermal Modeling and Design Optimization of PCB Vias and Pads",
            doi="10.1109/TPEL.2019.2915029",
            source_locator="Local PDF storage X9FS8BFE, Shen_2020_TPEL_Thermal-Modeling-PCB-Vias-Pads.pdf; Abstract, Section V Conclusions",
            research_object="Analytical thermal resistance models and design optimization for PCB via arrays and thermal pads",
            simulation_method="CFD simulations and experimental measurements verify analytical thermal models and optimal designs",
            original_results={
                "via_spacing": "with other PCB parameters fixed, via-to-via spacing should be designed as small as possible (Section V, item 1)",
                "via_diameter": "there exists an optimal via diameter minimizing PCB via thermal resistance (Section V, item 1)",
                "layout_and_fill": "Pattern II layout and solder filling further reduce via thermal resistance (Section V, item 2)",
            },
            applicable_range="Thermal design of PCB via arrays/pads for SMD cooling; results are thermal, not electrical AC-resistance rules",
            limitations=["Thermal resistance optimization only; current sharing and AC copper loss are separate physics", "Specific numeric optima depend on PCB stackup and boundary conditions"],
            reproducibility="Not yet reproduced locally; full text available.",
            evidence_type=EvidenceType.PAPER_EXPERIMENT,
            status=KnowledgeStatus.FULLTEXT_READ,
            page_or_section_refs=["Abstract", "Section V Conclusions"],
        )
    )
    ex.append(
        ExtractedKnowledge(
            record_id="zot-rz5bkkik",
            title="AC resistance of planar power inductors and the quasidistributed gap technique",
            doi="10.1109/63.931082",
            source_locator="Local PDF storage RZ5BKKIK, 2001_Hu_hu_931082.pdf; Abstract",
            research_object="AC resistance of planar/foil inductors with quasidistributed gaps",
            simulation_method="Finite-element simulations used systematically to develop a broadly applicable model; closed-form AC resistance approximation",
            original_results={
                "quasidistributed_rule": "good approximation of distributed gap if gap pitch / spacing between gap and conductor < 4, or gap pitch comparable to or smaller than a skin depth",
                "gap_length": "large gaps can reduce AC resistance, but for most practical designs gap length has little effect",
            },
            applicable_range="Gapped foil/planar inductors with quasi-distributed gaps; fringing-field loss dominated designs",
            limitations=["Inductor gap/fringing focus, not transformer termination/via arrays", "Rule is for 'good approximation' of a distributed gap, not a universal transformer rule"],
            reproducibility="Not yet reproduced locally; full text available.",
            evidence_type=EvidenceType.PAPER_SIMULATION,
            status=KnowledgeStatus.FULLTEXT_READ,
            page_or_section_refs=["Abstract"],
        )
    )
    ex.append(
        ExtractedKnowledge(
            record_id="zot-nvfhrlfr",
            title="Planar Transformer Design - Options, Design Rules and Tools",
            doi=None,
            source_locator="Local PDF storage NVFHRLFR, Chakkirala_2022_APEC_Planar-Transformer-Design-Rules.pdf; APEC 2022 Industry Session IS01.2, Power Integrations",
            research_object="Manufacturer application presentation on planar transformer constructions, design rules and cost/manufacturing considerations",
            original_results={
                "design_rule_slides_examples": {
                    "line_to_line_space_mils": "2 oz: 6 min; 4 oz: 14 min (presenter table, page 7)",
                    "pad_to_pad_space_mils": "2 oz: 8 min; 4 oz: 14 min (presenter table, page 7)",
                    "via_pad_relation": "D/(D+6), min 3 mil pad overlay (page 7)",
                    "reinforced_isolation_guidance_mm": "0.4 mm dielectric between primary and secondary layers mentioned in design steps (page 14)",
                },
                "manufacturing_notes": ["avoid more than 3 oz inner-layer copper (page 8)", "minimize blind/buried vias", "board thickness tolerance about +/-10% in multilayer PCB (page 8)"],
            },
            applicable_range="Presentation reflects one manufacturer's design examples and recommendations at APEC 2022; use as orientation only",
            limitations=[
                "Industry presentation, not a standalone standard or verified PCB vendor capability for the user's project.",
                "Rules are stackup/copper-weight/process dependent; MUST be confirmed with the chosen PCB manufacturer, not applied globally.",
                "0.4 mm dielectric example cannot be used as proof of reinforced isolation; verify against IEC/UL/GB standards, material datasheet and actual stackup.",
            ],
            reproducibility="N/A (presentation; no physical experiment).",
            evidence_type=EvidenceType.INDUSTRY_PRESENTATION,
            status=KnowledgeStatus.FULLTEXT_READ,
            page_or_section_refs=["pages 5-8, 10, 14, 18"],
        )
    )
    ex.append(
        ExtractedKnowledge(
            record_id="zot-u28zmyct",
            title="Design Optimizations of LLC Resonant Converters with Planar Matrix Transformers",
            doi=None,
            source_locator="Local PDF storage U28ZMYCT, Prakash_2021_VT_LLC-Planar-Matrix-Transformer-Termination.pdf; Abstract, Chapter 2/5 summary",
            research_object="Termination design, shielding/current-sharing and resonant-frequency optimization of LLC converters with planar matrix transformers (400 V/12 V class)",
            original_results={
                "prior_CPES_converter": "800 W, 1 MHz, 400 V/12 V, 97.6% peak efficiency, 900 W/in3 (abstract)",
                "termination_finding": "output filter capacitors split between top/bottom secondary layers form a parallel loop; its parasitic inductance can resonate with capacitance and create an impedance peak that must be kept away from the converter resonant frequency (thesis summary)",
                "reported_final_design": "1 kW, 400 V/12 V, 400 kHz, symmetrical shielding, 10 uF output filter capacitors, 98.15% peak efficiency, 940 W/in3 (Table 5.1 as extracted)",
            },
            applicable_range="Center-tapped secondary planar matrix transformer LLC designs in the thesis' frequency/power class",
            limitations=["Specific to the studied matrix transformer and filter-capacitor topology", "Termination/layout study, not a general via-array AC resistance formula"],
            reproducibility="Not yet reproduced locally; full text available.",
            evidence_type=EvidenceType.PAPER_EXPERIMENT,
            status=KnowledgeStatus.FULLTEXT_READ,
            page_or_section_refs=["Abstract", "Chapter 2 discussion", "Table 5.1"],
        )
    )
    ex.append(
        ExtractedKnowledge(
            record_id="zot-v865a6lv",
            title="Efficient Multiphysics Circuit Simulation for Transformer Optimization Using Hybrid Dowell Artificial Neural Network",
            doi="10.1541/ieejjia.23009691",
            source_locator="Local PDF storage V865A6LV, Wu_2024_IEEJ-JIA_Hybrid-Dowell-ANN.pdf; Abstract",
            research_object="Hybrid analytical Dowell + ANN model (HDANN) for leakage inductance estimation and transformer design optimization",
            simulation_method="Hybrid Dowell analytical equations + artificial neural network integrated into a multiphysics circuit optimization program",
            original_results={"claim": "HDANN is computationally efficient and accurate for leakage inductance within its investigated design scope; design scope and limitations analyzed"},
            applicable_range="Within the transformer conditions investigated by the authors; not automatically valid for arbitrary planar topologies",
            limitations=["ANN data-driven component inherits training-domain limits; details not yet extracted in V0.1"],
            reproducibility="Not yet reproduced locally; full text available.",
            evidence_type=EvidenceType.PAPER_SIMULATION,
            status=KnowledgeStatus.FULLTEXT_READ,
            page_or_section_refs=["Abstract"],
        )
    )
    ex.append(
        ExtractedKnowledge(
            record_id="local-prakash-li-800v-50v",
            title="High-Density, High-Efficiency GaN-Based 800 V/50 V LLC Converter for Future Datacenters",
            doi=None,
            source_locator=r"C:\Users\19863\Desktop\AHB\文献\High-Density_High-Efficiency_GaN-Based_800_V_50_V_LLC_Converter_for_Future_Datacenters.pdf; local copy, 8 pages",
            research_object="6 kW GaN-based 800 V/50 V LLC converter with integrated planar magnetics for data centers",
            physical_structure="Two EI transformers integrated into a four-leg core; 8-layer PCB with 4 primary layers in series and 4 secondary layers in parallel via arrays near SR termination; 6 kW prototype",
            material_parameters={"input_v": 800, "output_v": 50},
            original_results={
                "reported_peak_efficiency_pct": 98.75,
                "reported_power_density_w_per_in3": 2070,
                "secondary_current_sharing_figure2_values_a_approx": "25, 27, 27, 25 (Fig. 12b as printed)",
            },
            applicable_range="Authors' 6 kW hardware demonstration and design approach; not a universal via/termination rule",
            limitations=["Local PDF copy has no DOI in extracted first page; bibliographic venue/year should be verified before formal citation", "Figure digitization not performed"],
            reproducibility="Hardware case; not reproduced. Useful as system-level reference for integrated matrix planar magnetics.",
            evidence_type=EvidenceType.PAPER_EXPERIMENT,
            status=KnowledgeStatus.FULLTEXT_READ,
            page_or_section_refs=["Abstract", "Section V Planar Transformer Design", "Figs. 11-13"],
        )
    )
    ex.append(
        ExtractedKnowledge(
            record_id="local-liu-2026-review",
            title="Advances and Challenges for Magnetic Planarization and Integration - An Overview",
            doi="10.1109/OJIES.2026.3679790",
            source_locator=r"C:\Users\19863\Desktop\AHB\文献\2026-Y. Liu 等-Advances and challenges for magnetic planarization.pdf; DOI printed on first page",
            research_object="Review of magnetic planarization and integration, PCB winding strategies, current sharing, fractional turns, air-gap/fringing effects",
            original_results={
                "themes": ["planarization and integration methods", "PCB winding strategies: current sharing, fractional turns, integrated networks", "air-gap effects and challenges"],
            },
            applicable_range="Overview/review; useful for taxonomy and finding primary sources, not a direct design formula",
            limitations=["Review; specific numerical rules must be traced to the underlying primary papers", "Detailed section notes not completed in V0.1"],
            reproducibility="N/A (review).",
            evidence_type=EvidenceType.REVIEW,
            status=KnowledgeStatus.ABSTRACT_ONLY,
            page_or_section_refs=["Abstract, p. 1"],
        )
    )
    return ex


def build_knowledge_entries() -> list[EngineeringKnowledgeEntry]:
    entries: list[EngineeringKnowledgeEntry] = []

    def add(**kw: Any) -> None:
        entries.append(EngineeringKnowledgeEntry(**kw))

    add(
        entry_id="K-DOWELL-001",
        title="Classical Dowell foil AC resistance factor",
        category="winding_loss_1d",
        statement="For a block of m identical foil layers with tangential 1-D field, the AC/DC resistance factor is F_R = Delta[(sinh 2Delta + sin 2Delta)/(cosh 2Delta - cos 2Delta) + (2/3)(m^2-1)(sinh Delta - sin Delta)/(cosh Delta + cos Delta)], Delta = h/delta.",
        formula="F_R(Delta,m) = Delta*( (sinh(2D)+sin(2D))/(cosh(2D)-cos(2D)) + (2/3)*(m^2-1)*(sinh(D)-sin(D))/(cosh(D)+cos(D)) )",
        variables={"D": "penetration ratio h/delta", "h": "foil thickness (m)", "m": "number of layers in the winding block", "delta": "skin depth (m)"},
        assumptions=["infinite-width foil", "sinusoidal steady state", "tangential 1-D magnetic field", "uniform material properties", "no end/via/fringing fields"],
        limitations=["Not valid for complete 3-D termination/via loss", "Does not include core loss or fringing fields from air gaps", "Round-wire/litz needs modified porosity/effective thickness"],
        units="dimensionless",
        applicable_range="Thin planar foil windings where field is predominantly 1-D across the winding window; screened against the layer-resolved 1-D solver in tests",
        source_ref="P. L. Dowell, 'Effects of eddy currents in transformer windings', Proc. IEE 113(8):1387-1394, 1966",
        source_doi="10.1049/piee.1966.0236",
        evidence_type=EvidenceType.THEORY,
        validation_status=KnowledgeStatus.VALIDATED_INTERNAL,
        related_modules=["M03", "M06"],
    )
    add(
        entry_id="K-DOWELL-002",
        title="Layer-resolved 1-D foil sequence model reproduces classical Dowell",
        category="winding_loss_1d",
        statement="Traversing layers in order and updating tangential field H by I_layer/width while solving H''=gamma^2 H through each foil reproduces the classical Dowell block factor for m identical layers when closed by a return sheet.",
        formula="gamma = sqrt(j*omega*mu*sigma); I_layer_phase = I_rms*exp(j*phi); H_k+1 = H_k + I_k/w; P = sum(w/sigma * integral |J|^2 dx)",
        assumptions=["same 1-D infinite-width assumption as Dowell", "closed magnetic window (sum I_layer/width = 0)"],
        limitations=["Same exclusions as Dowell", "Requires per-layer current phasors; unknown parallel current split is not solved by this module"],
        units="W/m",
        applicable_range="Qualitative/comparative layer-order and MMF-distribution screening; not a replacement for 3-D FEA",
        source_ref="PM-DOS implementation cross-checked against Dowell (1966); unit test matches closed-form Dowell to <1e-9 relative for tested cases",
        source_doi="10.1049/piee.1966.0236",
        evidence_type=EvidenceType.THEORY,
        validation_status=KnowledgeStatus.VALIDATED_INTERNAL,
        related_modules=["M03", "M06"],
    )
    add(
        entry_id="K-VIA-001",
        title="Plated via DC barrel resistance and area",
        category="via_dc",
        statement="For a cylindrical plated barrel of finished hole diameter d and plating thickness t, copper area is A = pi*t*(d+t) and DC resistance is R = rho(T)*L_eff/A.",
        formula="A = pi*t*(d+t); R_dc = rho*L_eff/A; rho(T)=rho20*(1+alpha20*(T-20 C))",
        variables={"d": "finished hole diameter (m)", "t": "plating thickness (m)", "L_eff": "effective conduction length (m)", "rho20": "1.724e-8 ohm*m (benchmark copper)", "alpha20": "3.93e-3 1/K"},
        assumptions=["straight cylindrical barrel", "uniform current density (DC ideal sharing)", "no pad/solder/plug contribution", "constant temperature"],
        limitations=["Only DC barrel; excludes spreading constriction in copper layers, AC skin/proximity, via current imbalance, thermal rise"],
        units="A in m^2; R in ohm",
        applicable_range="Initial sizing and lower-bound DC loss check; BENCHMARK-001 0.30 mm/25 um/1.60 mm gives 0.025525 mm^2, 1.08065 mOhm",
        source_ref="PM-DOS deterministic L0 formula; benchmark reference section 9; validated by independent hand calculation and unit tests",
        source_doi=None,
        evidence_type=EvidenceType.THEORY,
        validation_status=KnowledgeStatus.VALIDATED_INTERNAL,
        related_modules=["M03", "M05", "M10"],
    )
    add(
        entry_id="K-CURRENT-001",
        title="Use actual winding/via-group RMS current waveforms, never DC output current by default",
        category="requirements",
        statement="Winding and via-group currents must come from the actual operating point/harmonic spectrum. DC output current cannot be assumed to be the AC RMS current of every secondary winding or via group.",
        formula="I_rms^2 = sum_k I_rms,k^2; via group current is tied to the specific parallel branch/termination topology",
        assumptions=["topology and current distribution known from M01/M09 or measurement"],
        limitations=["Current split among parallel layers/vias may be non-uniform and frequency-dependent; needs M06/M08 or measurement"],
        units="A_rms",
        applicable_range="All design stages from requirements to via/winding loss",
        source_ref="PM-DOS project requirement (M01) and BENCHMARK-001 teaching note; engineering-control rule",
        source_doi=None,
        evidence_type=EvidenceType.ENGINEERING_ASSUMPTION,
        validation_status=KnowledgeStatus.VALIDATED_INTERNAL,
        related_modules=["M01", "M03", "M09", "M12"],
    )
    add(
        entry_id="K-LIT-XIE-001",
        title="Impedance-matrix method for arbitrary layer connections (Xie 2026)",
        category="literature_reproduced",
        statement="Given a layer impedance matrix Zcoil, arbitrary series/parallel connections are evaluated by I = B^T(BZB^T)^-1(BUs-BZIs); for the published 3-layer case, matching the paper's milliwatt values requires P=0.5*Re(I_L^H Zcoil I_L) and excluding 1e9-ohm source-branch loss.",
        formula="I = B^T (B Z B^T)^-1 (B Us - B Z Is); P_coil = 0.5*Re(I_L^H Zcoil I_L) in reproduced convention",
        assumptions=["known layer impedance matrix", "linear time-invariant sinusoidal steady state", "source branches modeled with 1e9 ohm parallel resistance"],
        limitations=["No terminal/interconnect 3-D fields in theoretical calculation; published B2 printed current triplet inconsistency noted", "Impedance matrix requires external field solver"],
        units="A, ohm, W",
        applicable_range="Connection re-optimization for fixed layer geometry; published case: 3 layers, 1 MHz, foil 3.6 mm x 0.07 mm, 0.07 mm spacing",
        source_ref="Xie et al., Electronics 2026, 15, 2032, Section 2.2, Eqs. (5)-(11), pp. 5-7",
        source_doi="10.3390/electronics15102032",
        evidence_type=EvidenceType.PAPER_SIMULATION,
        validation_status=KnowledgeStatus.REPRODUCED,
        related_modules=["M04", "M06", "M08"],
    )
    add(
        entry_id="K-LIT-CHEN-001",
        title="Modular Layer Model includes vias and layer impedance networks (Chen 2016)",
        category="literature_model",
        statement="The Modular Layer Model represents stacked PCB layers as repeating impedance networks with additional modular impedances for core, air gaps and vias, predicting impedance, losses, stored energy and current sharing under 1-D/MQS assumptions.",
        formula=None,
        assumptions=["1-D and magnetoquasistatic assumptions"],
        limitations=["Lumped model; practical boundaries must be respected; parameters require extraction/validation"],
        units="mixed",
        applicable_range="Planar transformers/inductors with parallel layers; useful model upgrade path beyond classical Dowell",
        source_ref="Chen et al., IEEE TPEL 31(1):560-580, 2016, DOI 10.1109/TPEL.2015.2411618",
        source_doi="10.1109/TPEL.2015.2411618",
        evidence_type=EvidenceType.PAPER_EXPERIMENT,
        validation_status=KnowledgeStatus.FULLTEXT_READ,
        related_modules=["M06", "M07", "M08"],
    )
    add(
        entry_id="K-LIT-TAYLOR-001",
        title="2-D FEA can be insufficient for high-frequency PCB winding loss",
        category="simulation_boundary",
        statement="Taylor et al. report 3-D FEA errors below 5% vs measurement on a PCB prototype up to a few MHz, while 2-D errors approach 10% from 1 MHz; winding outside the magnetic core is the main source of 2-D/3-D difference for a PCB+ferrite inductor.",
        formula=None,
        assumptions=["reported for the authors' prototypes and frequency range"],
        limitations=["Not a universal error bound; use as motivation for 3-D verification of exits/vias"],
        units="percent error",
        applicable_range="PCB planar magnetics at high frequency, especially end windings/terminations outside the core",
        source_ref="Taylor et al., IET Power Electronics 10(14):1966-1974, 2017, Section 5",
        source_doi="10.1049/iet-pel.2017.0086",
        evidence_type=EvidenceType.PAPER_EXPERIMENT,
        validation_status=KnowledgeStatus.FULLTEXT_READ,
        related_modules=["M07", "M08"],
    )
    add(
        entry_id="K-LIT-SHEN-001",
        title="Via-array thermal optimization is a separate objective from electrical via loss",
        category="literature_thermal",
        statement="Shen et al. develop analytical thermal-resistance models for PCB via arrays/pads and report that, with other PCB parameters fixed, smaller via-to-via spacing helps and an optimal via diameter exists for minimum thermal resistance; solder filling and a specific layout also reduce thermal resistance.",
        formula=None,
        assumptions=["thermal-resistance minimization under the studied PCB boundary conditions"],
        limitations=["Do not translate directly into AC electrical loss or current-sharing rules; thermal and electrical optima can differ"],
        units="K/W",
        applicable_range="Thermal design of PCB via arrays/pads; motivates multi-objective thermal/electrical co-design",
        source_ref="Shen et al., IEEE TPEL 35(1):882-900, 2020, Section V Conclusions",
        source_doi="10.1109/TPEL.2019.2915029",
        evidence_type=EvidenceType.PAPER_EXPERIMENT,
        validation_status=KnowledgeStatus.FULLTEXT_READ,
        related_modules=["M08", "M10", "M12"],
    )
    add(
        entry_id="K-LIT-HU-001",
        title="Quasidistributed gap approximation condition (Hu & Sullivan 2001)",
        category="literature_fringing",
        statement="A quasidistributed gap approximates a distributed gap well if gap pitch divided by gap-to-conductor spacing is less than 4, or if gap pitch is comparable to or smaller than the skin depth; for practical designs gap length often has little effect on AC resistance.",
        formula="gap_pitch / gap_to_conductor_spacing < 4 (or gap_pitch <= ~skin_depth)",
        assumptions=["planar/foil gapped inductors as studied by the authors"],
        limitations=["Inductor fringing-field result; do not apply blindly to transformer windings or ungapped cores"],
        units="dimensionless",
        applicable_range="Gapped planar/foil power inductors; useful when gap fringing dominates AC loss",
        source_ref="Hu & Sullivan, IEEE TPEL 16(4):558-567, 2001, Abstract",
        source_doi="10.1109/63.931082",
        evidence_type=EvidenceType.PAPER_SIMULATION,
        validation_status=KnowledgeStatus.FULLTEXT_READ,
        related_modules=["M02", "M06", "M08"],
    )
    add(
        entry_id="K-LIT-CHAKKIRALA-001",
        title="Manufacturer planar design-rule slides are example guidance, not universal limits",
        category="manufacturing_rules",
        statement="Chakkirala (Power Integrations, APEC 2022 industry presentation) lists example line/pad spacing rules tied to copper weight (e.g., 2 oz line-to-line 6 mil min; 4 oz 14 mil min) and mentions a 0.4 mm dielectric example between primary and secondary in a design flow.",
        formula=None,
        assumptions=["illustrative manufacturer presentation; specific PCB stackup and process not controlled by PM-DOS"],
        limitations=["Must be confirmed with the actual PCB vendor and relevant safety standard; not a universal DMN rule", "0.4 mm dielectric example is NOT proof of reinforced isolation"],
        units="mil / mm",
        applicable_range="Orientation for manufacturing review checklist only",
        source_ref="Chakkirala, 'Planar Transformer Design - Options, Design Rules and Tools', APEC 2022 Industry Session IS01.2, pages 5-8, 14",
        source_doi=None,
        evidence_type=EvidenceType.INDUSTRY_PRESENTATION,
        validation_status=KnowledgeStatus.FULLTEXT_READ,
        related_modules=["M02", "M05", "M11"],
    )
    add(
        entry_id="K-LIT-PRAKASH-001",
        title="Split output-capacitor loops can create parallel resonance in matrix-transformer terminations",
        category="termination",
        statement="Prakash (2021) reports that splitting output filter capacitors between top and bottom secondary layers forms a parallel termination loop whose parasitic inductance can resonate with the capacitors, creating an impedance peak that must be kept away from the converter resonant frequency.",
        formula=None,
        assumptions=["center-tapped secondary planar matrix transformer with split output capacitors"],
        limitations=["Topology/geometry specific to the studied converter; needs verification for each termination layout"],
        units="Hz / H / F",
        applicable_range="Termination loop inductance/capacitance co-design; motivates 3-D extraction of termination parasitics",
        source_ref="Prakash, 'Design Optimizations of LLC Resonant Converters with Planar Matrix Transformers', Virginia Tech MS thesis, 2021, Chapter 2 summary",
        source_doi=None,
        evidence_type=EvidenceType.PAPER_EXPERIMENT,
        validation_status=KnowledgeStatus.FULLTEXT_READ,
        related_modules=["M05", "M08", "M09"],
    )
    add(
        entry_id="K-LIT-WU-001",
        title="Hybrid physical + ANN surrogate for transformer optimization (Wu 2024)",
        category="literature_surrogate",
        statement="Wu et al. combine Dowell-type analytical equations with an ANN (HDANN) for leakage-inductance estimation and transformer optimization; the reported accuracy is bounded by the investigated design scope.",
        formula=None,
        assumptions=["data-driven component requires representative training data and scope validation"],
        limitations=["Do not use outside the training/validation scope; ANN is not a substitute for physical verification"],
        units="mixed",
        applicable_range="Motivation for PM-DOS physics-driven residual/correction fitting with domain checks; not yet reproduced locally",
        source_ref="Wu et al., IEEJ Journal of Industry Applications 13(3):327-337, 2024, Abstract",
        source_doi="10.1541/ieejjia.23009691",
        evidence_type=EvidenceType.PAPER_SIMULATION,
        validation_status=KnowledgeStatus.FULLTEXT_READ,
        related_modules=["M10", "M13"],
    )
    add(
        entry_id="K-SAFETY-001",
        title="Simulation or DRC pass is never manufacturing or HV release",
        category="safety_gate",
        statement="For high-voltage/high-power PCBs (including 800 V class), analytical checks, DRC and simulations do not authorize fabrication or energization. Clearance, creepage, dielectric withstand, partial discharge, core saturation, thermal failure, device stress, tolerances, protection and test safety require documented engineering review.",
        formula=None,
        assumptions=["PM-DOS project safety requirement"],
        limitations=["This platform is research/design-support software, not a certified safety assessment tool"],
        units="N/A",
        applicable_range="All projects; 800 V+ hardware remains NOT_RELEASED until formal review and low-energy test plan",
        source_ref="PM-DOS project specification section 11 (safety and engineering quality)",
        source_doi=None,
        evidence_type=EvidenceType.ENGINEERING_ASSUMPTION,
        validation_status=KnowledgeStatus.VALIDATED_INTERNAL,
        related_modules=["M11", "M13", "M14"],
    )
    add(
        entry_id="K-FIT-001",
        title="Physics-driven correction fitting: R_dc_eff = R_dc_ideal * K(x)",
        category="data_fitting",
        statement="Deterministic physics computes R_dc_ideal; a small-data surrogate learns only the dimensionless correction K(x). The V0.1 research release requires TEST and untouched VERIFY2 accuracy gates plus 100% in-domain coverage; out-of-domain predictions fall back to real simulation. Surrogate outputs are not manufacturing release evidence.",
        formula="R_dc_pred = R_dc_ideal(params) * K_pred(features)",
        assumptions=["physics baseline accounts for main trend", "training and independent groups are geometry-disjoint", "out-of-domain queries rejected"],
        limitations=["Current V0.1 model is valid only for the 2-D DC FEMM coupon domain and fixed geometry ranges; not AC/high-frequency loss"],
        units="dimensionless K; ohm output",
        applicable_range="L2 FEMM DC via-array coupon dataset (d=0.30 mm, plating=25 um, fixed 3 mm inlet/4 mm pad/35 um copper in model training v003); see artifacts/models/via-coupon-kgeom-dc/v003/metadata.json applicability_domain",
        source_ref="PM-DOS V0.1 Simulation Data Factory implementation and model registry (artifacts/models/via-coupon-kgeom-dc)",
        source_doi=None,
        evidence_type=EvidenceType.SIMULATION,
        validation_status=KnowledgeStatus.VALIDATED_INTERNAL,
        related_modules=["M10", "M13"],
    )
    return entries


def main() -> int:
    root = ROOT
    lit_dir = root / "databases" / "literature"
    kn_dir = root / "databases" / "knowledge"
    art = root / "artifacts" / "literature"
    lit_dir.mkdir(parents=True, exist_ok=True)
    kn_dir.mkdir(parents=True, exist_ok=True)
    art.mkdir(parents=True, exist_ok=True)

    print("[1/5] Zotero read-only catalog ...")
    stats = zotero_stats()
    records = export_zotero_catalog()
    write_jsonl(lit_dir / "catalog.jsonl", records)
    topic_counts = Counter(t for r in records for t in r.get("research_topics", []))
    coll_counts = Counter(c for r in records for c in r.get("collections", []))
    catalog_summary = {
        "zotero_db": stats.get("path"),
        "zotero_items_total": stats.get("items"),
        "zotero_attachments_total": stats.get("attachments"),
        "catalog_records": len(records),
        "records_with_pdf_attachment": sum(1 for r in records if r.get("fulltext_available")),
        "records_with_doi": sum(1 for r in records if r.get("doi")),
        "by_research_topic": dict(topic_counts.most_common()),
        "by_collection": dict(coll_counts.most_common()),
        "status_counts": {k: sum(1 for r in records if r["evidence_status"] == k) for k in sorted({r["evidence_status"] for r in records})},
        "note": "Catalog metadata comes from the user's Zotero DB in read-only mode. CATALOGED does not mean full text was read or validated.",
    }
    write_json(art / "catalog_summary.json", catalog_summary)
    print(f"      catalog={len(records)} PDFs={catalog_summary['records_with_pdf_attachment']}")

    print("[2/5] Structured distillation + engineering knowledge ...")
    extractions = build_extractions()
    knowledge = build_knowledge_entries()
    write_jsonl(kn_dir / "literature_extractions.jsonl", [e.model_dump(mode="json") for e in extractions])
    write_jsonl(kn_dir / "engineering_knowledge.jsonl", [k.model_dump(mode="json") for k in knowledge])
    print(f"      extractions={len(extractions)}, knowledge_entries={len(knowledge)}")

    print("[3/5] Reproduction of Xie 2026 three-layer case ...")
    repro = reproduce_xie2026_three_layer()
    write_json(art / "reproduction_xie2026.json", reproduction_as_jsonable(repro))
    md_lines = [
        "# Literature reproduction: Xie et al. 2026 three-layer impedance-matrix case",
        "",
        f"- **Record**: {repro.reproduction_id} ({repro.status})",
        f"- **Paper**: {repro.title}",
        f"- **DOI**: {repro.doi}",
        f"- **Case**: {repro.case_name}",
        "",
        "## Comparisons",
        "",
        "| metric | local | published | relative error / note | pass |",
        "|---|---:|---:|---|---|",
    ]
    for c in repro.comparisons:
        loc = c["local"]
        pub = c["published"]
        if isinstance(loc, list):
            loc_s = ", ".join(f"{x:.6g}" for x in loc)
            pub_s = ", ".join(f"{x:.6g}" for x in pub)
            rel = c.get("max_relative_error")
        else:
            loc_s = f"{loc:.6g}"
            pub_s = f"{pub:.6g}"
            rel = c.get("relative_error")
        md_lines.append(f"| {c['metric']} | {loc_s} | {pub_s} | {rel:.3e} | {c['pass']} |")
    md_lines += ["", "## Discrepancies and error sources", ""]
    md_lines += [f"- {d}" for d in repro.discrepancies]
    md_lines += [""] + [f"- {e}" for e in repro.error_sources]
    write_text(art / "reproduction_xie2026.md", "\n".join(md_lines) + "\n")
    print(f"      status={repro.status}")

    print("[4/5] OpenAlex DOI checks ...")
    doi_checks = batch_verify(DOI_CHECK_LIST)
    write_json(art / "openalex_doi_checks.json", doi_checks)
    doi_ok = sum(1 for x in doi_checks if x.get("found"))
    print(f"      {doi_ok}/{len(doi_checks)} DOIs found in OpenAlex")

    print("[5/5] OpenAlex searches (optional online discovery) ...")
    search_results = []
    ok_searches = 0
    for q in SEARCH_QUERIES:
        res = search_openalex(q, rows=3)
        if res.get("status") == "OK":
            ok_searches += 1
        search_results.append(res)
        print(f"      {q}: {res.get('status')} ({len(res.get('results', []))})")
    lines = []
    for res in search_results:
        for item in res.get("results", []):
            lines.append(json.dumps({"query": res["query"], **item}, ensure_ascii=False))
    write_text(art / "openalex_search_results.jsonl", "\n".join(lines) + ("\n" if lines else ""))
    write_json(
        art / "literature_learning_summary.json",
        {
            "catalog": catalog_summary,
            "extractions": len(extractions),
            "knowledge_entries": len(knowledge),
            "reproduction": {"id": repro.reproduction_id, "status": repro.status, "comparisons": repro.comparisons, "discrepancies": repro.discrepancies},
            "openalex_doi_checks": {"requested": len(doi_checks), "found": doi_ok, "details": [{k: x.get(k) for k in ("doi", "found", "title", "year", "venue")} for x in doi_checks]},
            "openalex_search": {"queries": len(SEARCH_QUERIES), "ok": ok_searches, "returned_records": len(lines)},
            "files": {
                "catalog": str((lit_dir / "catalog.jsonl").relative_to(root)),
                "extractions": str((kn_dir / "literature_extractions.jsonl").relative_to(root)),
                "knowledge": str((kn_dir / "engineering_knowledge.jsonl").relative_to(root)),
            },
            "verification_status": "FULLTEXT_READ_FOR_CURATED_RECORDS; CATALOG_ONLY_FOR_REST; NO_UNVERIFIED_RULES_PROMOTED",
        },
    )
    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
