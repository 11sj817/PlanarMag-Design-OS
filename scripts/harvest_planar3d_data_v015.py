#!/usr/bin/env python
"""Harvest small, permissively licensed public planar-winding / planar-transformer numeric data (V0.1.5).

Outputs (all relative to the project root):

* ``datasets/external/planar3d/licenses/*-LICENSE.md`` -- verbatim MIT / Apache-2.0 texts.
* ``datasets/external/planar3d/sources/...`` -- verbatim small upstream docs / raw ``.tab`` tables and
  PM-DOS provenance wrappers around verbatim upstream JSON objects (``records[0]`` unchanged).
* ``datasets/external/planar3d/README.md`` -- generated local inventory and limitations.
* ``datasets/external/planar3d_benchmarks_v015.json`` -- the machine-readable benchmark manifest:
  ``datasets`` context, ``upstream_files``, ``upstream_referenced_only``, ``local_files``,
  ``repositories_checked``, ``gaps_and_not_collected``, ``limitations`` and ``cases`` (records that
  satisfy ``datasets/SCHEMA.md``: source_url, commit, license, retrieved_at, status).

Policy
------
* Only MIT / Apache-2.0 / BSD sources are copied. GPL, unlicensed, non-whitelisted (e.g. CC-BY-4.0
  data) repositories are recorded in the research notes / manifest but never downloaded here.
* Every upstream file is fetched at a pinned commit from ``raw.githubusercontent.com`` and its SHA-256
  and byte count are verified against constants recorded on 2026-12-28 before any output is written.
* All numbers are parsed from the fetched bytes (JSON / CSV / TSV / documented source lines); nothing
  is invented or retyped by hand. If an expected key, header or hash is missing the script aborts
  without writing.
* Every record is an UNVERIFIED external reference (``verification_status =
  UNVERIFIED_EXTERNAL_REFERENCE``); none is a PM-DOS solver result, an L2/L3/L4 PM-DOS dataset or
  training data. No solver is started and no GitHub token is read or printed.

Usage
-----
    python scripts/harvest_planar3d_data_v015.py
    python -m unittest tests.test_external_planar3d_data -v
    python scripts/validate_datasets.py
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "datasets" / "external"
DATA_DIR = EXT / "planar3d"
MANIFEST_PATH = EXT / "planar3d_benchmarks_v015.json"
DOC_REF = "docs/research/github_planar3d_data_v015.md"
WRAPPER_SCHEMA_VERSION = "pmdos-external-provenance-wrapper-v015"
MANIFEST_SCHEMA_VERSION = "planar3d-benchmarks-v015"
GEN = "scripts/harvest_planar3d_data_v015.py"
DEFAULT_RETRIEVED_AT = None  # UTC now unless --retrieved-at is given

CASE_USAGE = (
    "External reference benchmark only (UNVERIFIED_EXTERNAL_REFERENCE); third-party simulation or "
    "secondary citation, not a PM-DOS solver result, not validated for training, not hardware/"
    "insulation/thermal release evidence."
)
WRAPPER_NOTE = (
    "PM-DOS provenance wrapper for a verbatim upstream JSON file (datasets/SCHEMA.md provenance "
    "contract). records[0] is the upstream JSON object unchanged (same parsed value; delete every "
    "other top-level field to recover the upstream document). upstream_sha256 hashes the raw "
    "downloaded bytes (re-download from upstream_url to verify); upstream_canonical_sha256 hashes "
    "records[0] canonically so offline tests can prove the payload was not altered."
)

# ----------------------------------------------------------------------------------------------
# Pinned upstream files (SHA-256 verified on 2026-12-28; see docs/research/github_planar3d_data_v015.md)
# ----------------------------------------------------------------------------------------------
KICAD = {
    "repo": "johnatmorlock/kicad-pcb-magnetics",
    "commit": "208a79489a2ba72296f2033d8a19f99e55ad7ccf",
    "license": "MIT",
}
FBW = {
    "repo": "woutershans/FBW-open",
    "commit": "252c7c85dabcaf6904393ac2c2ddeb6680109f31",
    "license": "MIT",
}
LITZGEN = {
    "repo": "jonahsaunders/litzgen",
    "commit": "12712b55060f1d835db7b7953a0fc86cc16aa7dc",
    "license": "MIT",
}
PYETK = {
    "repo": "ansys/ansys-pyetk",
    "commit": "d513c9630a547163a020e1fd29aa022741de2873",
    "license": "Apache-2.0",
}

# Stored upstream files: (repo_key, upstream_path, local_path, role, packaging, expected_bytes, expected_sha256)
STORED_FILES = [
    (KICAD, "LICENSE", "licenses/kicad-pcb-magnetics-LICENSE.md", "license_text", "verbatim", 1070,
     "e5b91d665be31a4dc00ddb339a70d518f1a3138e408d99ccc005abdbcee3fd35"),
    (KICAD, "benchmarks/jlcpcb_8l_fasthenry/README.md",
     "sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_README.md", "upstream_readme", "verbatim", 5701,
     "2043dc36508fba46725626d6803aaae3939303ccb448e83ec6e4610f79760d65"),
    (KICAD, "benchmarks/jlcpcb_8l_fasthenry/cases.json",
     "sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_cases.json", "upstream_json_wrapped", "wrapper_v015",
     2962, "e562e30ecaf1ccc96c07d19eed5f8cf319330c74b94dcfc15823831bf2a6853d"),
    (KICAD, "benchmarks/jlcpcb_8l_fasthenry/results.json",
     "sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_results.json", "upstream_json_wrapped", "wrapper_v015",
     77562, "9f9dfbbc75fcc90c3f3bad35be102689246766ef9ecdbd2ee8bb701132d60441"),
    (KICAD, "benchmarks/p66_p70_mhz_validation/README.md",
     "sources/kicad-pcb-magnetics/p66_p70_mhz_validation_README.md", "upstream_readme", "verbatim", 9857,
     "c21f68e6069057c7735498fa1542436cc3be18245b4ad1187e211868447029b2"),
    (KICAD, "benchmarks/p66_p70_mhz_validation/results.json",
     "sources/kicad-pcb-magnetics/p66_p70_mhz_validation_results.json", "upstream_json_wrapped",
     "wrapper_v015", 24249, "dd7e061d59d53296fc872d6fcaa83dc11f43c307d6c6068bcf6e06ec2d41910d"),
    (FBW, "LICENSE", "licenses/FBW-open-LICENSE.md", "license_text", "verbatim", 1069,
     "8d5fc49519e39152505561e0551c6a88db3bec11511161be437ada5a98a6a15f"),
    (FBW, "data/README.md", "sources/FBW-open/data_README.md", "upstream_readme", "verbatim", 3808,
     "2a5913d6e3f8aa43c6b5f05eb48b5029e6219b483a0ce19b5bd167a9b4ccb298"),
    (FBW, "data/ansys_fr_vs_freq_fbw.tab", "sources/FBW-open/ansys_fr_vs_freq_fbw.tab",
     "upstream_raw_table", "verbatim", 30368,
     "28bda646353182b808053436adf2d4efd58626f233f46921172360e786c080f5"),
    (FBW, "data/ansys_fr_vs_freq_int.tab", "sources/FBW-open/ansys_fr_vs_freq_int.tab",
     "upstream_raw_table", "verbatim", 30388,
     "81b4cdeeafb10fae83f9f853d19bee8b9f337dab046359a39e68a5c6f3cabb0e"),
    (LITZGEN, "LICENSE", "licenses/litzgen-LICENSE.md", "license_text", "verbatim", 1071,
     "aa4e2015ceae60f505a6154114d9ea8f2155c1e98b945fbec5b0644ce62deb3a"),
    (LITZGEN, "docs/DESIGN.md", "sources/litzgen/DESIGN.md", "upstream_design_doc", "verbatim", 13968,
     "19e83cd21ed748d2524f70b8c6c0f51fb1474c6b4747fbf33dbc306b0c3c9365"),
    (LITZGEN, "examples/paper_coil.json", "sources/litzgen/paper_coil.json", "upstream_json_wrapped",
     "wrapper_v015", 863, "ccbb679ae4b6c219a974f4ac357c3f85be63a077eb28dac681fe665fe33b8e54"),
    (PYETK, "LICENSE", "licenses/ansys-pyetk-LICENSE.md", "license_text", "verbatim", 11388,
     "8d7da2b2d97ac13d64af8a03f296204fe7c0ee771075b4abf0f44e613e001550"),
    (PYETK, "tests/backend/json_files/EP_planar_rectangular.json",
     "sources/ansys-pyetk/EP_planar_rectangular.json", "upstream_json_wrapped", "wrapper_v015", 9569,
     "2400fedf2be6c38b040cd2c5a3093e89cd55a01e3c0aab779e8e71c2f5e097e6"),
    (PYETK, "tests/backend/json_files/EI_planar_rectangular.json",
     "sources/ansys-pyetk/EI_planar_rectangular.json", "upstream_json_wrapped", "wrapper_v015", 11192,
     "c7308e21999920ba67b1248a15a56a390677e482d35315bc749b5562762f0dba"),
    (PYETK, "tests/backend/json_files/RM_planar_rectangular.json",
     "sources/ansys-pyetk/RM_planar_rectangular.json", "upstream_json_wrapped", "wrapper_v015", 15252,
     "713716329a7b89b60c2db59977d3bab732eaee3c833dae85eed1bf4a7c1a11f9"),
]

# Downloaded only to read values/line numbers; never written into datasets/.
REFERENCED_ONLY_FILES = [
    (KICAD, "benchmarks/jlcpcb_8l_fasthenry/results.csv", 12193,
     "baf3515f94d3c496b63e4360716890aab44884a094fa99315da08886d14be9a0",
     "CSV duplicate of the wrapped JSON results; values are taken from results.json"),
    (KICAD, "benchmarks/p66_p70_mhz_validation/results.csv", 7676,
     "4b7484b0e888820eda43ecaf293918920705da3e67bb7d424eecff3ebaa50d60",
     "CSV duplicate of the wrapped JSON rows; values are taken from results.json"),
    (KICAD, "planar_engine/benchmarks/published.py", 9873,
     "2af77ff31b150fc2c7b80183e8e0b31d87fbe45a1c9ac1963e632ded119962a7",
     "source-code constants with citations; six benchmark records extracted with source_line anchors"),
    (PYETK, "tests/backend/tests_backend_api/test_winding.py", 2271,
     "2470972f3e6f1124a32b58ece7e072849dfd98a434f329836e3b07c8d16879b4",
     "pytest assertion with the expected planar winding volume (EI config)"),
]

# Repository meta snapshot (GitHub REST API, 2026-12-28 UTC), used for the manifest/docs only.
REPOSITORIES_CHECKED = [
    ("johnatmorlock/kicad-pcb-magnetics", "MIT", "MIT", "main", "208a79489a2ba72296f2033d8a19f99e55ad7ccf", "2026-12-25T13:08:33Z",
     "LICENSE, benchmarks/jlcpcb_8l_fasthenry/{README.md,cases.json,results.json,results.csv}, benchmarks/p66_p70_mhz_validation/{README.md,results.json,results.csv}, planar_engine/benchmarks/published.py",
     "16 FastHenry-vs-analytic 8-layer PCB spiral cases (L, R_dc+via, R_ac 100 kHz/1 MHz/5 MHz); 35 MHz validation rows (P55-P70); 6 published planar transformer/spiral references",
     "COLLECTED",
     "MIT; small JSON/README files copied verbatim/wrapped. Values are the repo author's own FastHenry/xfemm runs and secondary paper transcriptions (unverified here)."),
    ("woutershans/FBW-open", "MIT", "MIT", "main", "252c7c85dabcaf6904393ac2c2ddeb6680109f31", "2026-09-16T13:15:50Z",
     "LICENSE, README.md, data/README.md, data/ansys_fr_vs_freq_fbw.tab, data/ansys_fr_vs_freq_int.tab, code/fig09_fr_vs_frequency.py, code/fig11_litz_wire_fr.py, fbwmt/design.py",
     "ANSYS Maxwell SolidLoss vs frequency (0.2-10000 kHz) and copper weight (1-6 oz) for FBW vs INT windings (858 rows/file); LCR measurements (fig11 docstring says Litz wire, not collected)",
     "COLLECTED_PARTIAL",
     "MIT; ANSYS tables + docs copied. Solver dimensionality/stackup not documented in data README. LCR CSVs are described as Litz-wire measurements and were not labelled planar."),
    ("jonahsaunders/litzgen", "MIT", "MIT", "main", "12712b55060f1d835db7b7953a0fc86cc16aa7dc", "2026-09-25T18:50:23Z",
     "LICENSE, README.md, docs/DESIGN.md, examples/paper_coil.json",
     "Table I PCB Litz coil (160 mm, 5 turns, 4x4 strands of 0.8 mm, 4 layers, 70 um Cu, via 0.2/0.45/0.02 mm): measured L/ESR/Q, HFSS values, LitzGen predictions; Dowell/analytic checks",
     "COLLECTED",
     "MIT; DESIGN.md + wrapped paper_coil.json copied; paper/HFSS/LitzGen values extracted (secondary citation, not re-simulated)."),
    ("ansys/ansys-pyetk", "Apache-2.0", "Apache-2.0", "main", "d513c9630a547163a020e1fd29aa022741de2873", "2026-12-27T21:06:25Z",
     "LICENSE, tests/backend/json_files/{EP,EI,RM}_planar_rectangular.json, tests/backend/tests_backend_api/test_winding.py, tests/backend/tests_backend_api/test_whole_model.py",
     "Planar transformer solver input configs (EP20/EI14/RM12, 8/8/15 layers, 1 kHz-1 MHz sweeps); one expected winding volume assertion (EI planar)",
     "COLLECTED",
     "Apache-2.0; three small planar configs wrapped + one test value extracted. Inputs only, no solved field/loss results in the repository."),
    ("Charlies993/PyECSim", "MIT", "MIT", "main", "4eb3e29c74bee65612042e90cef2ded459460d54", "2025-09-18T03:57:31Z",
     "README.md, tree (5 files: LICENSE, algorithm_loader.py, example.py, simulation_loader.py)",
     "No numeric data files; Maxwell 3D eddy-current/planar coil/flat-plate scripting helpers only",
     "NO_NUMERIC_DATA", "Scripts only; nothing to collect."),
    ("WurthElektronik/Ansyas", "MIT", "MIT", "master", "15242a639832dd9167c278a76b973047b2525996", "2026-06-10T07:43:24Z",
     "LICENSE, tree (52 files), tests/mas_files/*.json, examples/*.json, src/Ansyas",
     "MAS input fixtures only (simple_inductor/test files 2-2.5 KB; examples up to 3.4 MB); no solved numeric outputs",
     "NO_NUMERIC_RESULTS", "Input/automation repo; example files exceed 200 KB and carry no result data."),
    ("kform-danish-office/Kicad-Planar-Magnetics-generator", "MIT", "MIT", "main", "0c5006c416f223328f9c4fefe7b430c93512e7a4", "2026-06-18T20:31:11Z",
     "LICENSE, README.md, designs/topology_comparison.txt, designs/wirewound_to_planar.txt, tests/test_planarmag.py",
     "Design-estimate tables from the tool's own analytic model (e.g. 220 W 150 kHz topology currents, DCR ~384.6 mOhm); no external/FEM/measured validation data",
     "NOT_COLLECTED", "Self-referential estimates, not independent reference data; not useful as external validation."),
    ("thalesmaoa/magfem", "MIT (LICENSE file; API NOASSERTION)", "NOASSERTION", "main", "d4291cb9ac66d90608e723a4ebb4d07c39a86c0c", "2026-09-27T15:48:39Z",
     "LICENSE, tree (239 blobs), docs/en/theory/validation.md, web/src/data/femm-matlib.json",
     "General FEMM-like magnetostatic/thermal FEM app; no planar transformer/via numeric dataset; femm-matlib.json is third-party FEMM data (Aladdin license)",
     "NO_RELEVANT_DATA", "MIT code but the only data file carries a third-party license; nothing planar-specific to collect."),
    ("impedora/validation", "CC-BY-4.0 data + MIT code", "CC-BY-4.0", "main", "30e23c5e58441ec6ac533a0107921cb37255cf0c", "2026-11-28T15:32:56Z",
     "README.md, tree (44 blobs: fullwave/cases.json, fullwave/results.json, impedora/comparison.csv, impedora/*.s2p, reference/*_fem.py, docs/*.md)",
     "OUTSTANDING PCB via/trace 3D FEM (Palace) S-parameters 1-50 GHz, 20+ Touchstone cases, geometry in cases.json, comparison.csv (62 KB), SE/FEM reference checks",
     "EXCLUDED_LICENSE", "Data/docs are CC-BY-4.0 (code MIT); CC-BY-4.0 is not in the strict MIT/Apache/BSD collection whitelist of this task, so not copied. Highest-value follow-up if CC-BY-4.0 is approved."),
    ("UIMicro/schematic-lens-pcb", "Apache-2.0", "Apache-2.0", "main", "ef8baf656232bdb59aef3ab7dfe8e0af992108dc", "2026-07-26T19:40:26Z",
     "LICENSE, README.md, tree (21 blobs), examples/synthetic-two-layer-bus.json, web/example-result.json",
     "2D DC sheet FEM cross-check with one plated via; fixture is explicitly synthetic; example result 363 KB > 200 KB; no measured or 3D AC data",
     "NOT_COLLECTED", "Synthetic DC fixture only; result file exceeds size cap; not an independent AC/3D reference."),
    ("gerhardmalberg/pcb-thermal-lab", "Apache-2.0", "Apache-2.0", "main", "df0f63b753a11d865cbe7128c5cdfece37c38258", "2026-11-15T16:45:52Z",
     "LICENSE, README.md, docs/cases.md, docs/validation.md, examples/layered-via/case.json, tree (78 blobs)",
     "Elmer FEM PCB thermal pipeline; layered-via case is an explicit synthetic 0.1 W board; validation compares CPU vs CUDA (8.64e-7 degC) and transient backends; no measurement",
     "NO_EXPERIMENTAL_DATA", "Synthetic thermal self-consistency only; no measured via/planar temperature reference."),
    ("jonahsaunders/planar-studio", "MIT", "MIT", "main", "e3ac18772a52aea8a5be1343e3c0fca703572d37", "2026-12-25T02:18:29Z",
     "README.md, examples/validation/README.md, examples/measured-inductor/{impedance.csv,reactance.csv}, examples/inductor-coupons/measurement.template.json, tree pattern scan",
     "Validation records adapt published measurements under CC BY 4.0; measured-inductor example is tiny plot-digitized demo data; no raw planar-transformer FEM/measurement table",
     "NOT_COLLECTED", "Underlying published validation numbers are CC-BY-4.0 adaptations; example CSVs are plot-digitized demo values; not copied."),
    ("Sunidhi-Satika/Planar_Transformer", "None (unlicensed)", "None", "main", "2c30093df581b1f131aecf438c26b0724dc02987", "2026-12-07T10:32:00Z",
     "README/tree from earlier V0.1.3/V0.1.4 review (122 blobs), README-reported Maxwell3D/Q3D values",
     "3.3 kW planar LLC transformer: README reports Maxwell 3D Lm=192.7 uH, leakage 4.55 uH, Q3D C(P,S)=86 pF; .aedt projects tracked, results not",
     "EXCLUDED_LICENSE", "No LICENSE -> all rights reserved; README values only noted as reference, no files or data copied."),
    ("jcarno/PowerMagProject", "None (unlicensed)", "None", "main", "3ecdba01e4f25019686856cc366512e45f9f2691", "2025-04-04T17:12:48Z",
     "tree (512 blobs), 'Planar Transformer/Core Type Transformer Design' folder, many .mat/.xlsx/.TXT files (up to 6.5 MB each) and third-party GPL/LGPL libraries",
     "MATLAB textbook code/matrices (planar transformer design experiments, FEA/measurement .mat data) but no license and mixed third-party libraries",
     "EXCLUDED_LICENSE", "Unlicensed and includes GPL/LGPL components; no files copied."),
    ("OpenMagnetics/MKF", "MIT", "MIT", "main", "2c075e97255ef3c99ef0435aed32417e57b9116c", "2026-12-28T11:38:33Z",
     "HEAD metadata + tree checked; v013 extraction remains pinned at 77c5c1149ac61f7981189b4bdfab683e1567d0b4",
     "2D OMFEM R_ac/R_dc planar/foil test values already collected in datasets/external/mkf_winding_loss_reference_v013.json (11 groups / 86 points); no 3D Maxwell dataset",
     "ALREADY_COLLECTED_V013", "No new copy for v015; HEAD moved since the v013 pin, existing dataset left untouched."),
    ("OpenMagnetics/PyOpenMagnetics", "MIT", "MIT", "main", "5eb8229bed7e69a5e8893293e7abcb1eb7f504c3", "2026-12-20T22:42:52Z",
     "LICENSE, tree (95 blobs: Python wrapper, examples, tests)",
     "Python bindings/examples for MKF; no independent 3D/measured numeric tables",
     "NO_NUMERIC_DATA", "Wrapper only; not run."),
    ("OpenMagnetics/MVB", "MIT", "MIT", "main", "65a45b2c0d2247b15cb1dcd6bf5b805d7b4fdfa4", "2026-09-13T09:55:17Z",
     "README.md, tree (81 blobs incl. tests/testData/*.json 59-450 KB)",
     "FreeCAD model-builder inputs (MAS JSON), no solved electromagnetic results; most files >200 KB",
     "NO_NUMERIC_RESULTS", "Geometry-input fixtures only, not validation data."),
    ("upb-lea/FEM_Magnetics_Toolbox", "GPL-3.0", "GPL-3.0", "main", "260f8f584ef4ba699f34975fe5fdc411168e380e", "2026-12-22T08:18:44Z",
     "LICENSE, tree (717 blobs): femmt/examples/{PCB_planar/planar_transformer.py,basic_planar_transformer.py,basic_planar_transformer_interleaved.py}, tests/integration/fixtures/{geometry,log,thermal}_planar_transformer_interleaved.json",
     "Planar transformer FEM examples and logged fixtures (own GPL toolbox outputs); also foil/planar examples",
     "EXCLUDED_LICENSE", "GPL-3.0 strong copyleft; read-only reference, no files/data copied."),
    ("magnetic-trowel/HaslamPCB", "GPL-3.0", "GPL-3.0", "main", "9c666db8f1cdf51e7f0e5b48f3149a9ca0d2d89a", "2026-12-28T12:30:35Z",
     "repo metadata only (code search hit tools/research/physics/pw_peec.py)",
     "PCB physics helper repo; no permissively licensed planar transformer/via measurement table identified",
     "EXCLUDED_LICENSE", "GPL-3.0; not inspected further."),
    ("junyunPE/knowledge-aware-ANN-for-planar-magnetic-loss-modeling", "None (unlicensed)", "None", "main", "01492ad42fec61a2c11c12e073d7278f7153a9d3", "2023-09-06T12:09:28Z",
     "metadata + prior V0.1.3 review (README/tree: CSV datasets, planar winding loss ANN)",
     "Planar winding loss CSV datasets exist but repository has no license",
     "EXCLUDED_LICENSE", "No license -> not copied; only recorded as existing."),
    ("wondersure/Magnetic-Field-Simulation-Planar-Coil", "None (unlicensed)", "None", "master", "e6bd8f6176a26b20f6740469bbc30034fa589299", "2024-02-25T09:54:36Z",
     "repo metadata/search result only",
     "Small Biot-Savart planar coil field script; no dataset; unlicensed",
     "EXCLUDED_LICENSE", "No license; not copied."),
    ("Fierceman26/PhyHarness", "MIT", "MIT", "main", "9f0e7dc6a1c0a4fb0fa9a676c58be42b9b4f35c8", "2026-12-23T04:05:29Z",
     "repo tree filtered for planar/transformer/via/eddy/winding/maxwell (109 blobs, 0 matches)",
     "No planar transformer/via numeric data files",
     "NO_RELEVANT_DATA", "Not relevant after tree filter."),
    ("XiangZhangPE/APM_reference_plot", "None (unlicensed)", "None", "master", "05f93cdaf8c6c83908c1a28e51176f1d983cafff", "2025-04-03T20:09:58Z",
     "repo metadata + tree (77 blobs: data/llc.csv, fbps.csv, APM_review_*.csv, bibliography)",
     "Literature efficiency/power-density survey CSV for converters (not component-level planar transformer numeric data); no license",
     "EXCLUDED_LICENSE", "No license and not planar-component-level data; not copied."),
    ("dzimmanck/python-planar-magnetics", "Apache-2.0", "Apache-2.0", "main", "1626c2940d6432e4818d3516cea5c1e323ef0b11", "2025-05-05T16:14:55Z",
     "metadata + earlier V0.1.3 review (geometry/DCR/KiCad generation)",
     "No numeric validation dataset; analytic DCR helpers only",
     "NO_NUMERIC_DATA", "Geometry generator; nothing to collect."),
    ("upb-lea/kicad_planar_winding_generator", "MIT", "MIT", "main", "527b2a225ed1987dcb38fd09c97043b79a764d82", "2026-07-22T00:55:12Z",
     "metadata + earlier V0.1.3 review (pcbnew plugin)",
     "No numeric validation dataset; geometry generator plugin only",
     "NO_NUMERIC_DATA", "Geometry generator; nothing to collect."),
]

# ----------------------------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------------------------
def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def raw_url(repo: str, commit: str, path: str) -> str:
    return f"https://raw.githubusercontent.com/{repo}/{commit}/{path}"


def blob_url(repo: str, commit: str, path: str, line: int | None = None) -> str:
    url = f"https://github.com/{repo}/blob/{commit}/{path}"
    return f"{url}#L{line}" if line else url


def fetch_pinned(repo: str, commit: str, path: str, expected_bytes: int, expected_sha256: str) -> bytes:
    url = raw_url(repo, commit, path)
    last_err: Exception | None = None
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "pmdos-planar3d-harvest-v015"})
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = resp.read()
            if len(data) != expected_bytes:
                raise RuntimeError(f"byte count mismatch for {url}: got {len(data)}, expected {expected_bytes}")
            got = sha256_hex(data)
            if got != expected_sha256:
                raise RuntimeError(f"sha256 mismatch for {url}: got {got}, expected {expected_sha256}")
            return data
        except Exception as exc:  # noqa: BLE001 - retry network errors, never hash mismatches
            last_err = exc
            if "mismatch" in str(exc):
                raise
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"download failed for {url}: {last_err}")


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def dump_pretty(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def ensure_finite_tree(value: Any, path: str = "$") -> None:
    """Recursively reject NaN/Infinity before building any output."""
    if isinstance(value, dict):
        for k, v in value.items():
            ensure_finite_tree(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            ensure_finite_tree(v, f"{path}[{i}]")
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"non-finite number at {path}")


def make_case(
    *,
    case_id: str,
    dataset_id: str,
    record_type: str,
    evidence_type: str,
    src: dict[str, str],
    path: str,
    retrieved_at: str,
    line: int | None = None,
    locator: str | None = None,
    fields: dict[str, Any],
    notes: str | None = None,
) -> dict[str, Any]:
    repo, commit, lic = src["repo"], src["commit"], src["license"]
    s_url = blob_url(repo, commit, path, line)
    r_url = raw_url(repo, commit, path)
    rec: dict[str, Any] = {
        "case_id": case_id,
        "dataset_id": dataset_id,
        "record_type": record_type,
        "evidence_type": evidence_type,
        "source_repo": repo,
        "source_path": path,
        "source_line": line,
        "source_locator": locator or (f"line {line}" if line else path),
        "source_url": s_url,
        "raw_url": r_url,
        "commit": commit,
        "license": lic,
        "retrieved_at": retrieved_at,
        "usage": CASE_USAGE,
        "status": "UNVERIFIED",
        "verification_status": "UNVERIFIED_EXTERNAL_REFERENCE",
        "provenance": {
            "source_url": s_url,
            "commit": commit,
            "license": lic,
            "retrieved_at": retrieved_at,
            "verification_status": "UNVERIFIED_EXTERNAL_REFERENCE",
        },
    }
    rec.update(fields)
    if notes:
        rec["notes"] = notes
    return rec


def make_wrapper(
    meta: dict[str, str],
    path: str,
    raw_bytes: bytes,
    local_rel: str,
    retrieved_at: str,
    usage: str,
) -> dict[str, Any]:
    obj = json.loads(raw_bytes.decode("utf-8-sig"))
    ensure_finite_tree(obj)
    canonical = canonical_json(obj).encode("utf-8")
    license_file = {
        KICAD["repo"]: "planar3d/licenses/kicad-pcb-magnetics-LICENSE.md",
        FBW["repo"]: "planar3d/licenses/FBW-open-LICENSE.md",
        LITZGEN["repo"]: "planar3d/licenses/litzgen-LICENSE.md",
        PYETK["repo"]: "planar3d/licenses/ansys-pyetk-LICENSE.md",
    }[meta["repo"]]
    wrapper = {
        "schema_version": WRAPPER_SCHEMA_VERSION,
        "wrapper_note": WRAPPER_NOTE,
        "source_repo": meta["repo"],
        "source_url": raw_url(meta["repo"], meta["commit"], path),
        "upstream_url": blob_url(meta["repo"], meta["commit"], path),
        "source_path": path,
        "commit": meta["commit"],
        "license": meta["license"],
        "license_file": license_file,
        "usage": usage,
        "source_type": "external_reference_data",
        "retrieved_at": retrieved_at,
        "upstream_bytes": len(raw_bytes),
        "upstream_sha256": sha256_hex(raw_bytes),
        "upstream_canonical_sha256": sha256_hex(canonical),
        "status": "UNVERIFIED",
        "verification_status": "UNVERIFIED_EXTERNAL_REFERENCE",
        "local_path_hint": local_rel,
        "records": [obj],
    }
    return wrapper


# ----------------------------------------------------------------------------------------------
# Parsers / case builders
# ----------------------------------------------------------------------------------------------
def parse_fbw_tab(raw: bytes, name: str) -> dict[str, Any]:
    lines = raw.decode("utf-8").splitlines()
    if len(lines) != 859:
        raise ValueError(f"{name}: expected 859 lines, got {len(lines)}")
    header = [c.strip().strip('"') for c in lines[0].split("\t")]
    if header != ["oz []", "Freq [kHz]", "SolidLoss [W]"]:
        raise ValueError(f"{name}: unexpected header {header}")
    rows = []
    for idx, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) != 3:
            raise ValueError(f"{name}:{idx}: expected 3 columns")
        oz, f_khz, loss_w = float(parts[0]), float(parts[1]), float(parts[2])
        if not all(math.isfinite(x) for x in (oz, f_khz, loss_w)) or loss_w <= 0 or f_khz <= 0:
            raise ValueError(f"{name}:{idx}: non-finite or non-positive value")
        rows.append({"line": idx, "oz": oz, "freq_khz": f_khz, "loss_w": loss_w})
    oz_values = sorted({r["oz"] for r in rows})
    if oz_values != [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]:
        raise ValueError(f"{name}: unexpected oz values {oz_values}")
    for oz in oz_values:
        sub = [r for r in rows if r["oz"] == oz]
        if len(sub) != 143 or sub[0]["freq_khz"] != 0.2 or sub[-1]["freq_khz"] != 10000.0:
            raise ValueError(f"{name}: unexpected sweep shape for oz={oz}")
    return {"header": header, "rows": rows, "oz_values": oz_values}


def select_fbw_points(parsed: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    targets = [
        ("0p2khz", 0.2),
        ("100khz", 100.0),
        ("1mhz", 1000.0),
        ("10mhz", 10000.0),
    ]
    out: dict[str, list[dict[str, Any]]] = {}
    for oz in parsed["oz_values"]:
        sub = [r for r in parsed["rows"] if r["oz"] == oz]
        for label, target in targets:
            if label == "0p2khz":
                best = sub[0]
                if best["freq_khz"] != 0.2:
                    raise ValueError("first row is not 0.2 kHz")
            else:
                best = min(sub, key=lambda r: abs(r["freq_khz"] - target))
                if abs(best["freq_khz"] - target) / target > 0.01:
                    raise ValueError(f"no grid row near {target} kHz")
            out.setdefault(label, []).append(best)
    return out


def build_kicad_cases(
    kicad_jlc: dict[str, Any],
    kicad_p66: dict[str, Any],
    published_text: str,
    retrieved_at: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # ---- A. JLCPCB 8-layer 2 oz FastHenry benchmark (16 rows) -------------------------------
    jlc_path = "benchmarks/jlcpcb_8l_fasthenry/results.json"
    jlc_keys = [
        "shape", "size_mm", "variant", "turns_per_layer", "total_turns", "w_mm", "s_mm",
        "L_pred_uH", "L_fh_uH", "L_err_pct",
        "R_dc_pred_mohm", "R_dc_fh_mohm", "R_dc_err_pct",
        "via_barrel_R_mohm", "R_dc_pred_plus_vias_mohm", "R_dc_plus_vias_err_pct",
        "R_ac_100k_pred_mohm", "R_ac_100k_fh_mohm", "R_ac_100k_err_pct", "FR_100k_pred", "FR_100k_fh",
        "ac_100k_status", "L_100k_fh_uH",
        "R_ac_1M_pred_mohm", "R_ac_1M_fh_mohm", "R_ac_1M_err_pct", "FR_1M_pred", "FR_1M_fh",
        "ac_1M_status", "L_1M_fh_uH",
        "R_ac_5M_pred_mohm", "R_ac_5M_fh_mohm", "R_ac_5M_err_pct", "FR_5M_pred", "FR_5M_fh",
        "ac_5M_status", "L_5M_fh_uH", "ac_note",
    ]
    rows = kicad_jlc["rows"]
    if len(rows) != 16:
        raise ValueError("jlcpcb results.json: expected 16 rows")
    for i, row in enumerate(rows):
        fields = {k: row.get(k) for k in jlc_keys}
        cases.append(
            make_case(
                case_id="kicad_jlcpcb8l__" + row["case"],
                dataset_id="kicad_pcb_magnetics_jlcpcb_8l_fasthenry",
                record_type="fasthenry_peec_benchmark",
                evidence_type="3D_PEEC_SIMULATION_EXTERNAL",
                src=KICAD, path=jlc_path, retrieved_at=retrieved_at,
                locator=f"rows[{i}]",
                fields=fields,
                notes=(
                    "FastHenry 3.0.1 3D magnetoquasistatic PEEC reference vs the repository author's "
                    "analytic model; air-core 8-layer 2 oz PCB spiral; not measurement/FEM; AC skipped "
                    "for 3 large coils where ac_*_status is not 'ok' (null values preserved)."
                ),
            )
        )
    kicad_jlc_context = {
        "meta": kicad_jlc["meta"],
        "summary": kicad_jlc["summary"],
        "frequencies_hz": [0, 100000.0, 1000000.0, 5000000.0],
        "stackup_from_readme": (
            "JLCPCB 8-layer, 2 oz copper on all 8 layers (70.0 um per layer); dielectric gaps "
            "130/260/130/260/130/260/130 um (README.md table says 180/120/260/120/260/120/180 um; "
            "results.json meta records 130/260/... um - discrepancy noted, use meta when reproducing); "
            "25 um via barrel plating; rho_20=1.7241e-8 ohm*m, T_cu=20 C."
        ),
        "discrepancy_note": (
            "README.md lists dielectric gaps 180/120/260/120/260/120/180 um while results.json meta "
            "records [130,260,130,260,130,260,130] um; both are recorded verbatim and neither was "
            "resolved here."
        ),
    }

    # ---- B. P66-P70 MHz validation rows (35 rows) -------------------------------------------
    p66_path = "benchmarks/p66_p70_mhz_validation/results.json"
    prows = kicad_p66["rows"]
    if len(prows) != 35:
        raise ValueError("p66_p70 results.json: expected 35 rows")
    for i, row in enumerate(prows):
        ref_src = str(row.get("ref_source", ""))
        if ref_src.startswith("Paper"):
            ev = "PAPER_SECONDARY_TRANSCRIPTION"
        elif ref_src.startswith("FastHenry"):
            ev = "3D_PEEC_SIMULATION_EXTERNAL"
        elif ref_src.startswith("Exact 1D"):
            ev = "ANALYTICAL_1D_REFERENCE"
        else:
            ev = "EXTERNAL_REFERENCE_ROW"
        fields = {
            "paper": row.get("paper"),
            "metric": row.get("metric"),
            "unit": row.get("unit"),
            "frequency_hz": row.get("freq_hz"),
            "reference_source": row.get("ref_source"),
            "reference_value": row.get("ref_value"),
            "fasthenry_or_fem_value": row.get("fh_or_fem_value"),
            "repo_analytic_engine_model": row.get("engine_model"),
            "repo_analytic_engine_value": row.get("engine_value"),
            "rel_err_pct_repo_engine_vs_ref": row.get("rel_err_pct"),
            "fh_or_fem_err_pct": row.get("fh_or_fem_err_pct"),
            "upstream_notes": row.get("notes"),
        }
        cases.append(
            make_case(
                case_id="kicad_mhz__" + row["case_id"],
                dataset_id="kicad_pcb_magnetics_p66_p70_mhz_validation",
                record_type="mhz_planar_validation_row",
                evidence_type=ev,
                src=KICAD, path=p66_path, retrieved_at=retrieved_at,
                locator=f"rows[{i}]",
                fields=fields,
                notes=(
                    "From the repository's MHz validation table (P66-P70, P54, P55, P64); 'reference' "
                    "values may be transcriptions from papers, live FastHenry 3.0.1 runs or exact 1D "
                    "formulas as stated in reference_source. Not independently re-derived here."
                ),
            )
        )
    kicad_p66_context = {k: v for k, v in kicad_p66.items() if k != "rows"}

    # ---- C. Published planar benchmarks extracted from published.py -------------------------
    pub_path = "planar_engine/benchmarks/published.py"
    pub_lines = published_text.splitlines()

    def find_line(needle: str) -> tuple[int, str]:
        matches = [(i, ln) for i, ln in enumerate(pub_lines, 1) if needle in ln]
        if len(matches) != 1:
            raise ValueError(f"published.py: needle {needle!r} matched {len(matches)} lines")
        return matches[0]

    def literal_after(line: str, key: str) -> float:
        m = re.search(rf"\b{re.escape(key)}\s*=\s*([-+0-9.eE]+)", line)
        if not m:
            raise ValueError(f"published.py: key {key} not found in line: {line.strip()}")
        return float(m.group(1))

    # EPC9149 / EPC9174
    epc_specs = [
        ("epc9149", "build_epc9149_benchmark", "EPC9149_1MHz_1kW"),
        ("epc9174", "build_epc9174_benchmark", "EPC9174_1MHz_1p2kW"),
    ]
    for bid, fn, xfmr_name in epc_specs:
        fn_line, _ = find_line(f"def {fn}(")
        block = pub_lines[fn_line - 1: fn_line + 30]
        block_text = "\n".join(block)
        end_line = fn_line + next(i for i, ln in enumerate(block) if ln.strip() == ")")
        call_line, call_text = find_line(f'_build_epc_matrix_xfmr("{xfmr_name}"')
        gap_m = float(re.search(r"gap_m=([0-9.eE+-]+)", call_text).group(1))
        # locate fields inside the benchmark function block
        seg = pub_lines[fn_line - 1: end_line]
        joined = "\n".join(seg)
        def seg_val(key: str) -> float:
            m = re.search(rf"^\s*{re.escape(key)}=([-+0-9.eE]+)", joined, flags=re.M)
            if not m:
                raise ValueError(f"published.py {fn}: missing {key}")
            return float(m.group(1))
        src_line_no, src_line_text = next(
            (i, ln) for i, ln in enumerate(pub_lines, 1)
            if i >= fn_line and f"source=" in ln and "EPC" in ln
        )
        cases.append(
            make_case(
                case_id=f"kicad_published__{bid}",
                dataset_id="kicad_pcb_magnetics_published_benchmarks",
                record_type="published_planar_transformer_reference",
                evidence_type="MANUFACTURER_DOCUMENT_SECONDARY",
                src=KICAD, path=pub_path, retrieved_at=retrieved_at,
                line=fn_line,
                locator=f"lines {fn_line}-{end_line}",
                fields={
                    "benchmark_id": bid,
                    "title": re.search(r'"""(.*?)"""', "\n".join(pub_lines[fn_line - 1: fn_line + 2]), flags=re.S).group(1).strip(),
                    "cited_source": re.search(r'source="([^"]+)"', joined).group(1),
                    "v_pri_v": seg_val("v_pri_v"),
                    "i_pri_rms_a": seg_val("i_pri_rms_a"),
                    "i_sec_rms_a": seg_val("i_sec_rms_a"),
                    "p_out_w": seg_val("p_out_w"),
                    "freq_hz": seg_val("freq_hz"),
                    "ref_lm_h": seg_val("ref_lm_h"),
                    "ref_llk_h": seg_val("ref_llk_h"),
                    "ref_p_cu_w": seg_val("ref_p_cu_w"),
                    "ref_p_core_w": seg_val("ref_p_core_w"),
                    "ref_p_total_w": seg_val("ref_p_total_w"),
                    "geometry_gap_m": gap_m,
                    "geometry_summary": re.search(r'notes="([^"]+)"', joined).group(1),
                    "source_line_range": [fn_line, end_line],
                    "source_call_line": call_line,
                    "source_citation_line": src_line_no,
                },
                notes=(
                    "Constants transcribed in the repository source from EPC9149-EPC9174 Transformer "
                    "Overview / How2AppNote022; secondary manufacturer-document values, not measured "
                    "or solved by PM-DOS. EPC estimate excludes proximity/fringing loss (repo comment)."
                ),
            )
        )

    # Ouyang 2012 measured planar transformer sequences
    spec_lines = []
    for ln_no, ln in enumerate(pub_lines, 1):
        if '"ouyang2012_' in ln and ln.strip().endswith(",") and ln.strip().startswith("("):
            spec_lines.append((ln_no, ln.strip().rstrip(",")))
    if len(spec_lines) != 3:
        raise ValueError(f"published.py: expected 3 Ouyang spec tuples, got {len(spec_lines)}")
    for ln_no, tup_text in spec_lines:
        bid, title, seq, rdc, rac, llk, cstr = ast.literal_eval(tup_text)
        cases.append(
            make_case(
                case_id=f"kicad_published__{bid}",
                dataset_id="kicad_pcb_magnetics_published_benchmarks",
                record_type="published_planar_transformer_reference",
                evidence_type="PAPER_EXPERIMENT_SECONDARY",
                src=KICAD, path=pub_path, retrieved_at=retrieved_at,
                line=ln_no,
                locator=f"specs tuple line {ln_no}",
                fields={
                    "benchmark_id": bid,
                    "title": title,
                    "cited_source": "Z. Ouyang, O. C. Thomsen, M. A. E. Andersen, IEEE TIE vol. 59 no. 7 (2012), Tables I-II",
                    "winding_sequence": seq,
                    "freq_hz": 50e3,
                    "ref_rdc_ohm": rdc,
                    "ref_rac_ohm": rac,
                    "ref_llk_h": llk,
                    "ref_ciw_f": cstr,
                    "conditions": (
                        "EELP64/N87, 8:4 turns, 4 primary layers in series, 4 secondary layers in "
                        "parallel, 2 oz secondary Cu, 0.1 mm Kapton (Er~3.4); repo notes 'measured on "
                        "impedance analyzer at 50 kHz'"
                    ),
                    "source_line_range": [145, 198],
                },
                notes=(
                    "Secondary transcription of Ouyang 2012 Tables I-II (50 kHz measured impedance-"
                    "analyzer values per repo source); original paper not re-read here."
                ),
            )
        )

    # Spiral 2-layer 20 mm 5-turn reference
    sp_fn_line, _ = find_line("def build_spiral_2l_20mm_benchmark(")
    sp_block = "\n".join(pub_lines[sp_fn_line - 1: sp_fn_line + 40])
    sp_end = sp_fn_line + max(
        i for i, ln in enumerate(pub_lines[sp_fn_line - 1: sp_fn_line + 40]) if ln == "    )"
    )
    def sp_val(key: str) -> float:
        m = re.search(rf"^\s*{re.escape(key)}=([-+0-9.eE]+)", sp_block, flags=re.M)
        if not m:
            raise ValueError(f"published.py spiral: missing {key}")
        return float(m.group(1))
    cases.append(
        make_case(
            case_id="kicad_published__spiral2l_20mm_5mhz",
            dataset_id="kicad_pcb_magnetics_published_benchmarks",
            record_type="published_planar_spiral_reference",
            evidence_type="3D_PEEC_SIMULATION_SECONDARY",
            src=KICAD, path=pub_path, retrieved_at=retrieved_at,
            line=sp_fn_line,
            locator=f"lines {sp_fn_line}-{sp_end}",
            fields={
                "benchmark_id": "spiral2l_20mm_5mhz",
                "title": "2-Layer 20mm 5T Planar Spiral Inductor (5 MHz)",
                "cited_source": "FastHenry 3.0.1 & Greenhouse benchmark (Mohan JSSC 1999)",
                "outer_diameter_m": sp_val("outer_diameter_m"),
                "turns_per_layer": int(sp_val("turns_per_layer")),
                "trace_width_m": sp_val("trace_width_m"),
                "trace_spacing_m": sp_val("trace_spacing_m"),
                "num_layers": int(sp_val("num_layers")),
                "copper_oz": sp_val("copper_oz"),
                "dielectric_thickness_m": sp_val("dielectric_thickness_m"),
                "dielectric_er": sp_val("dielectric_er"),
                "via_drill_m": sp_val("via_drill_m"),
                "temp_c": sp_val("temp_c"),
                "freq_hz": sp_val("freq_hz"),
                "ref_lm_h": sp_val("ref_lm_h"),
                "ref_rdc_ohm": sp_val("ref_rdc_ohm"),
                "ref_rac_ohm": sp_val("ref_rac_ohm"),
                "ref_lm_note": "repo comment: FastHenry 3.0.1 reference at 100 kHz (2.198 uH Greenhouse)",
                "ref_rdc_note": "repo comment: FastHenry DC resistance",
                "ref_rac_note": "repo comment: FastHenry 5 MHz AC resistance",
                "source_line_range": [sp_fn_line, sp_end],
            },
            notes="Quoted FastHenry 3.0.1 reference values in repo source; not re-run here.",
        )
    )

    context = {
        "dataset_id": "kicad_pcb_magnetics_published_benchmarks",
        "values_origin": "Constants parsed from planar_engine/benchmarks/published.py at the pinned commit.",
    }
    return cases, {"jlc": kicad_jlc_context, "p66": kicad_p66_context, "published": context}


def build_fbw_cases(
    fbw_fbw: dict[str, Any], fbw_int: dict[str, Any], retrieved_at: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    file_stats: dict[str, Any] = {}
    for tag, parsed, src_path, local_name in [
        ("fbw", fbw_fbw, "data/ansys_fr_vs_freq_fbw.tab", "fbw"),
        ("int", fbw_int, "data/ansys_fr_vs_freq_int.tab", "int"),
    ]:
        dataset_id = f"fbw_open_ansys_fr_vs_freq_{local_name}"
        selected = select_fbw_points(parsed)
        for label, picks in selected.items():
            for row in picks:
                oz = row["oz"]
                freq = row["freq_khz"]
                cases.append(
                    make_case(
                        case_id=f"fbw_open_{tag}_oz{int(oz)}_{label}",
                        dataset_id=dataset_id,
                        record_type="maxwell_winding_loss_sweep_point",
                        evidence_type="FEM_SIMULATION_EXTERNAL_UNSPECIFIED_DIMENSION",
                        src=FBW, path=src_path, retrieved_at=retrieved_at,
                        line=row["line"],
                        locator=f"{src_path}:{row['line']}",
                        fields={
                            "winding": "FBW (field-balanced winding)" if tag == "fbw" else "INT (interleaved winding)",
                            "copper_thickness_oz": oz,
                            "frequency_khz": freq,
                            "solid_loss_w": row["loss_w"],
                            "tab_line": row["line"],
                            "tab_header": parsed["header"],
                            "solver": "ANSYS Maxwell FEA per data/README.md; dimensionality and setup are not documented in the repository",
                        },
                        notes=(
                            "Selected exact grid rows from the upstream TAB file (all 858 rows are kept "
                            "verbatim in the local .tab file). SolidLoss [W] is for the full simulated "
                            "winding at the stated copper weight and frequency; excitation/current and "
                            "stackup are not specified in data/README.md."
                        ),
                    )
                )
        file_stats[local_name] = {
            "source_file": src_path,
            "header": parsed["header"],
            "numeric_rows": len(parsed["rows"]),
            "oz_values": parsed["oz_values"],
            "points_per_oz": 143,
            "frequency_khz_min": 0.2,
            "frequency_khz_max": 10000.0,
            "first_row_loss_w_by_oz": {
                str(int(oz)): next(r["loss_w"] for r in parsed["rows"] if r["oz"] == oz)
                for oz in parsed["oz_values"]
            },
            "last_row_loss_w_by_oz": {
                str(int(oz)): [r for r in parsed["rows"] if r["oz"] == oz][-1]["loss_w"]
                for oz in parsed["oz_values"]
            },
        }
    return cases, {"file_stats": file_stats}


def build_litzgen_cases(
    design_md: str, paper_coil: dict[str, Any], retrieved_at: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = design_md.splitlines()

    def line_with(needle: str) -> tuple[int, str]:
        hits = [(i, ln) for i, ln in enumerate(lines, 1) if needle in ln]
        if len(hits) != 1:
            raise ValueError(f"DESIGN.md: needle {needle!r} matched {len(hits)} lines")
        return hits[0]

    dataset_id = "litzgen_paper_coil_validation"
    src_path = "docs/DESIGN.md"

    def cells(line: str) -> list[str]:
        if not line.strip().startswith("|") or not line.strip().endswith("|"):
            raise ValueError(f"not a markdown table row: {line!r}")
        return [c.strip() for c in line.strip().strip("|").split("|")]

    def arrow_cell(cell: str) -> tuple[float, float, float]:
        m = re.fullmatch(r"([0-9.]+) → ([0-9.]+) \(([+-]?[0-9.]+) %\)", cell)
        if not m:
            raise ValueError(f"unexpected arrow cell: {cell!r}")
        return float(m.group(1)), float(m.group(2)), float(m.group(3))

    l119, t119 = line_with("| Inductance (µH) | 3.25 | 3.33 | 3.44 | 3.475 |")
    c119 = cells(t119)
    if len(c119) != 5:
        raise ValueError("DESIGN.md inductance row changed")
    l120, t120 = line_with("| ESR (mΩ) | – | 383 | 425 | 345 |")
    c120 = cells(t120)
    l121, t121 = line_with("| Q | – | 369 | 344.5 | 429 |")
    c121 = cells(t121)
    l122, t122 = line_with("| ESR, 6.4 → 7.2 MHz | – | – | 347 → 552 (+59 %) | 335 → 356 (+6 %) |")
    c122 = cells(t122)
    if len(c120) != 5 or len(c121) != 5 or len(c122) != 5:
        raise ValueError("DESIGN.md table row shape changed")
    m119_start, m119_end, m119_pct = arrow_cell(c122[3])
    p122_start, p122_end, p122_pct = arrow_cell(c122[4])
    if c119[1] == "–":
        raise ValueError("expected paper calculated inductance")
    if c120[1] != "–" or c121[1] != "–" or c122[1] != "–" or c122[2] != "–":
        raise ValueError("unexpected non-dash cells in litzgen validation table")

    cases = [
        make_case(
            case_id="litzgen_paper_coil_6p78mhz_inductance",
            dataset_id=dataset_id, record_type="pcb_litz_coil_validation",
            evidence_type="MIXED_MEASUREMENT_SIMULATION_SECONDARY", src=LITZGEN,
            path=src_path, retrieved_at=retrieved_at, line=l119,
            fields={
                "quantity": "inductance",
                "frequency_hz": 6.78e6,
                "paper_calculated_uh": float(c119[1]),
                "paper_hfss_uh": float(c119[2]),
                "paper_measured_uh": float(c119[3]),
                "litzgen_predicted_uh": float(c119[4]),
                "source_row_text": t119.strip(),
            },
            notes="Paper-calculated / HFSS / measured values as tabulated in the repository doc; LitzGen is a third-party model prediction. Secondary citation.",
        ),
        make_case(
            case_id="litzgen_paper_coil_6p78mhz_esr",
            dataset_id=dataset_id, record_type="pcb_litz_coil_validation",
            evidence_type="MIXED_MEASUREMENT_SIMULATION_SECONDARY", src=LITZGEN,
            path=src_path, retrieved_at=retrieved_at, line=l120,
            fields={
                "quantity": "esr",
                "frequency_hz": 6.78e6,
                "paper_hfss_mohm": float(c120[2]),
                "paper_measured_mohm": float(c120[3]),
                "litzgen_predicted_mohm": float(c120[4]),
                "source_row_text": t120.strip(),
            },
            notes="AC resistance (ESR) at 6.78 MHz for the 160 mm 5-turn 4x4-strand PCB Litz coil; HFSS/measured from the paper per repo doc.",
        ),
        make_case(
            case_id="litzgen_paper_coil_6p78mhz_q",
            dataset_id=dataset_id, record_type="pcb_litz_coil_validation",
            evidence_type="MIXED_MEASUREMENT_SIMULATION_SECONDARY", src=LITZGEN,
            path=src_path, retrieved_at=retrieved_at, line=l121,
            fields={
                "quantity": "Q",
                "frequency_hz": 6.78e6,
                "paper_hfss_q": float(c121[2]),
                "paper_measured_q": float(c121[3]),
                "litzgen_predicted_q": float(c121[4]),
                "source_row_text": t121.strip(),
            },
            notes="Quality factor at 6.78 MHz; secondary citation from repo doc.",
        ),
        make_case(
            case_id="litzgen_paper_coil_esr_frequency_band",
            dataset_id=dataset_id, record_type="pcb_litz_coil_validation",
            evidence_type="MIXED_MEASUREMENT_SIMULATION_SECONDARY", src=LITZGEN,
            path=src_path, retrieved_at=retrieved_at, line=l122,
            fields={
                "quantity": "esr_frequency_band",
                "frequency_start_hz": 6.4e6,
                "frequency_end_hz": 7.2e6,
                "paper_measured_esr_start_mohm": m119_start,
                "paper_measured_esr_end_mohm": m119_end,
                "paper_measured_change_pct": m119_pct,
                "litzgen_predicted_esr_start_mohm": p122_start,
                "litzgen_predicted_esr_end_mohm": p122_end,
                "litzgen_predicted_change_pct": p122_pct,
                "source_row_text": t122.strip(),
            },
            notes="Measured ESR rises +59% over 6.4-7.2 MHz while the quasi-static model predicts +6%; repo doc points to capacitive/self-resonance effects. Secondary citation.",
        ),
    ]

    l_via, t_via = line_with("0.83 mΩ per via here")
    m_via = re.search(r"([0-9.]+) mΩ per via here", t_via)
    if not m_via:
        raise ValueError("via resistance literal not parsed")
    cases.append(
        make_case(
            case_id="litzgen_via_barrel_resistance_model",
            dataset_id=dataset_id, record_type="via_barrel_model_parameter",
            evidence_type="THIRD_PARTY_MODEL_VALUE", src=LITZGEN,
            path=src_path, retrieved_at=retrieved_at, line=l_via,
            fields={
                "resistance_per_via_mohm": float(m_via.group(1)),
                "source_row_text": t_via.strip(),
            },
            notes="LitzGen model value for one plated via barrel (adjacent-layer blind/buried via, 0.2 mm drill, 0.02 mm plating) with Dowell foil skin correction; model value, not measurement.",
        )
    )

    context = {
        "paper_coil_parameters": paper_coil,
        "units_note": (
            "examples/paper_coil.json values are in mm (docs/DESIGN.md: 160 mm OD, 0.8 mm strands, "
            "70 um copper, via drill 0.2 mm / pad 0.45 mm / plating 0.02 mm); geometry has 4 layers, "
            "4x4 strands, 5 turns, 944 blind/buried vias per LitzGen generation."
        ),
    }
    return cases, context


def build_pyetk_cases(
    configs: dict[str, dict[str, Any]], test_winding_text: str, retrieved_at: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for fname, cfg in configs.items():
        core = cfg["core"]
        layers = cfg["winding"]["layers"]
        layer_rows = []
        for lname, lval in layers.items():
            layer_rows.append({
                "layer": lname,
                "conductor_type": lval["conductor"]["type"],
                "material": lval["conductor"]["material"],
                "width_mm": lval["conductor"]["width"],
                "height_mm": lval["conductor"]["height"],
                "turns": lval["turns"]["quantity"],
                "turns_spacing": lval["turns"]["spacing"],
                "turns_distance_mm": lval["turns"]["distance"],
                "segments_number": lval["segments_number"],
            })
        setup = cfg["settings"]["analysis_setup"]
        sweep = setup["frequency_sweep"]
        mats = cfg["materials"]
        copper = mats.get("Copper", {})
        cases.append(
            make_case(
                case_id=f"pyetk_{fname.replace('_planar_rectangular.json', '').lower()}_planar_rectangular_config",
                dataset_id="ansys_pyetk_planar_configs",
                record_type="solver_input_config_reference",
                evidence_type="SIMULATION_INPUT_CONFIG",
                src=PYETK,
                path=f"tests/backend/json_files/{fname}",
                retrieved_at=retrieved_at,
                locator=f"tests/backend/json_files/{fname}",
                fields={
                    "json_version": cfg.get("json_version"),
                    "core": {
                        "supplier": core.get("supplier"),
                        "type": core.get("type"),
                        "model": core.get("model"),
                        "material": core.get("material"),
                        "dimensions_mm": core.get("dimensions"),
                        "airgap": core.get("airgap"),
                    },
                    "winding_layer_type": cfg["winding"]["layer_type"],
                    "num_layers": len(layers),
                    "layer_summary": layer_rows,
                    "layer_unit_note": "dimensions/width/height in mm per PyETK core/winding conventions (EP20 D_1=24.0 mm); not restated inside JSON fields",
                    "bobbin_board_thickness_mm": cfg["bobbin"].get("board_thickness"),
                    "circuit": cfg.get("circuit"),
                    "analysis_setup": setup,
                    "full_model": cfg["settings"].get("full_model"),
                    "region_offset": cfg["settings"].get("region_offset"),
                    "copper_conductivity_s_per_m": copper.get("conductivity"),
                    "material_names": sorted(mats.keys()),
                    "source_units_note": "frequencies in Hz; core dimensions in mm; conductivity in S/m as stored in the config",
                    "local_wrapped_file": f"planar3d/sources/ansys-pyetk/{fname}",
                },
                notes=(
                    "Ansys Electronic Transformer Toolkit (PyETK) backend JSON input config for a "
                    "planar-transformer model (Maxwell 3D toolkit workflow per repository tests/docs). "
                    "Inputs/settings only - no solved field, loss or impedance values are shipped in "
                    "the repository."
                ),
            )
        )

    hits = [(i, ln) for i, ln in enumerate(test_winding_text.splitlines(), 1) if "28.413999191615822" in ln]
    if len(hits) != 1:
        raise ValueError("test_winding.py: expected one volume assertion line")
    vol_line, vol_text = hits[0]
    m = re.search(r"abs\(winding\.volume - \(([0-9.]+)\)\)", vol_text)
    if not m:
        raise ValueError("test_winding.py: volume literal not parsed")
    expected_volume = float(m.group(1))
    cases.append(
        make_case(
            case_id="pyetk_ei_planar_winding_volume_expected",
            dataset_id="ansys_pyetk_planar_configs",
            record_type="unit_test_expected_geometry_value",
            evidence_type="UNIT_TEST_ASSERTION",
            src=PYETK,
            path="tests/backend/tests_backend_api/test_winding.py",
            retrieved_at=retrieved_at,
            line=vol_line,
            fields={
                "related_config": "EI_planar_rectangular.json",
                "expected_winding_volume": expected_volume,
                "tolerance_expression": "round(abs(winding.volume - expected), 4) < 1e-5",
                "unit_note": "winding.volume is in PyETK backend model units; the test does not state the unit (likely mm^3 for the mm config) - UNVERIFIED",
                "source_row_text": vol_text.strip(),
            },
            notes="Geometry sanity value asserted by the repository unit test (requires Ansys AEDT/PyETK backend to run; not executed here).",
        )
    )
    return cases, {"note": "Planar config inputs only; the repository's whole-model Maxwell3D tests use a non-planar RM wound fixture."}


def build_manifest(
    all_files: dict[str, bytes],
    upstream_entries: list[dict[str, Any]],
    referenced_entries: list[dict[str, Any]],
    datasets_meta: list[dict[str, Any]],
    cases: list[dict[str, Any]],
    retrieved_at: str,
) -> dict[str, Any]:
    local_files = []
    for rel, data in sorted(all_files.items()):
        local_files.append({
            "path": rel,
            "bytes": len(data),
            "sha256": sha256_hex(data),
        })
    manifest = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "manifest_id": "planar3d_benchmarks_v015",
        "generated_at": retrieved_at,
        "retrieved_at": retrieved_at,
        "doc_ref": DOC_REF,
        "data_dir": "planar3d",
        "generator": GEN,
        "source_type": "external_reference_benchmark_manifest",
        "usage": (
            "Curated small public numeric reference data for external validation of planar winding / "
            "planar transformer models (FEMM AC, Maxwell 3D, Dowell) and for planning solver cross-"
            "checks. Every case is UNVERIFIED_EXTERNAL_REFERENCE: not produced by PM-DOS, not a "
            "training set, not a design-release input."
        ),
        "license": (
            "Mixed, per file/record: MIT (johnatmorlock/kicad-pcb-magnetics, woutershans/FBW-open, "
            "jonahsaunders/litzgen) and Apache-2.0 (ansys/ansys-pyetk). GPL, unlicensed and "
            "CC-BY-4.0-only sources were not copied."
        ),
        "status": "UNVERIFIED",
        "policy": (
            "Only MIT/Apache-2.0/BSD numeric data may be copied; GPL, unlicensed and other non-"
            "whitelisted sources are recorded only. Each upstream file is pinned to a commit with "
            "SHA-256; no solver is started; no token is used; files under 200 KB each and under 1 MB "
            "total."
        ),
        "datasets": datasets_meta,
        "upstream_files": upstream_entries,
        "upstream_referenced_only": referenced_entries,
        "local_files": local_files,
        "local_file_count": len(local_files),
        "local_total_bytes": sum(x["bytes"] for x in local_files),
        "repositories_checked": [
            {
                "repo": r[0], "license": r[1], "api_license": r[2], "default_branch": r[3],
                "head_commit": r[4], "pushed_at_utc": r[5], "files_inspected": r[6],
                "numeric_data_found": r[7], "reuse_decision": r[8], "notes": r[9],
            }
            for r in REPOSITORIES_CHECKED
        ],
        "gaps_and_not_collected": [
            {
                "topic": "PCB via 3D FEM / measured via S-parameters",
                "source": "impedora/validation (https://github.com/impedora/validation, commit 30e23c5e58441ec6ac533a0107921cb37255cf0c)",
                "license": "Data/docs CC-BY-4.0; code MIT",
                "reason": "CC-BY-4.0 data is not in the strict MIT/Apache-2.0/BSD collection whitelist; not copied. Would be the top candidate if CC-BY-4.0 is approved (20+ cases, 1-50 GHz, Palace 3D FEM, Touchstone, cases.json 15 KB, comparison.csv 62 KB).",
            },
            {
                "topic": "Planar LLC transformer Maxwell 3D / Q3D values",
                "source": "Sunidhi-Satika/Planar_Transformer (commit 2c30093df581b1f131aecf438c26b0724dc02987)",
                "license": "None",
                "reason": "Unlicensed; README-reported Lm/Llk/C values were not copied or used as data.",
            },
            {
                "topic": "Litz-wire LCR measurements in FBW-open data/",
                "source": "woutershans/FBW-open data/exp_lrc_dut{1,2,3}_{int,fbw}.csv",
                "license": "MIT",
                "reason": "code/fig11_litz_wire_fr.py describes these as Litz-wire AC resistance / leakage inductance measurements, not PCB planar windings; omitted to avoid mislabeling under planar3d.",
            },
            {
                "topic": "Planar-studio published validation records",
                "source": "jonahsaunders/planar-studio (commit e3ac18772a52aea8a5be1343e3c0fca703572d37)",
                "license": "MIT repository; adapted numeric inputs CC-BY-4.0",
                "reason": "Published measured series are CC-BY-4.0 adaptations; measured-inductor example CSVs are tiny plot-digitized demo values; not copied.",
            },
            {
                "topic": "PCB thermal via / 2D DC via fixtures",
                "source": "gerhardmalberg/pcb-thermal-lab, UIMicro/schematic-lens-pcb",
                "license": "Apache-2.0",
                "reason": "Synthetic fixtures only (0.1 W thermal board; synthetic DC bus) with no measured/3D-EM reference values; example-result.json 363 KB > 200 KB; not collected.",
            },
            {
                "topic": "OpenMagnetics/MKF planar/foil R_ac/R_dc",
                "source": "datasets/external/mkf_winding_loss_reference_v013.json (v013, pinned at 77c5c1149ac61f7981189b4bdfab683e1567d0b4)",
                "license": "MIT",
                "reason": "Already collected in V0.1.3 (2D OMFEM values, 11 groups / 86 points); no duplicate copy in v015.",
            },
        ],
        "limitations": [
            "All cases are UNVERIFIED_EXTERNAL_REFERENCE: third-party numbers quoted from repositories, not reproduced by PM-DOS (no FEM/PEEC/HFSS/FastHenry solver was run).",
            "Several values are secondary transcriptions from papers or vendor documents (P55-P70 rows, EPC9149/EPC9174, Ouyang 2012, Kale & Wicht WPTCE 2026 via litzgen docs); the original papers/documents were not re-read in this task.",
            "No qualifying MIT/Apache-2.0/BSD PCB-via 3D FEM or measured via numeric dataset was found; planar3d contains no direct via current-crowding validation data.",
            "FBW-open ANSYS tables document only oz / frequency / SolidLoss; excitation, stackup and solver dimensionality are not stated in the data README.",
            "kicad-pcb-magnetics FastHenry values are 3D PEEC (not FEM) for air-core PCB spirals; the repo README and results.json meta disagree on dielectric gaps (180/120/... vs 130/260/... um).",
            "litzgen values combine paper measurements, HFSS and a third-party model for a 4-layer PCB Litz coil with 944 microvias - not a standard foil/sheet planar winding coupon.",
            "Copper/material conventions differ between sources (e.g. rho=1.7241e-8 ohm*m at 20 C in kicad-pcb-magnetics; 1.724e-8/3.93e-3 in FBW design.py; PyETK copper 58 MS/m); align explicitly before comparison.",
            "Datasets do not authorize hardware fabrication or release; hardware remains NOT_RELEASED.",
        ],
        "cases": cases,
    }
    ensure_finite_tree({k: v for k, v in manifest.items() if k != "cases"})
    ensure_finite_tree(cases)
    ids = [c["case_id"] for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case_id values")
    return manifest


def build_readme(manifest: dict[str, Any], retrieved_at: str) -> str:
    lines = []
    lines.append("# datasets/external/planar3d — 平面绕组 / 平面变压器公开数值参考（v015）")
    lines.append("")
    lines.append("> 本目录只收录许可证清晰（MIT / Apache-2.0）、固定 commit、可追溯的小型公开数值参考数据。")
    lines.append("> 由 `scripts/harvest_planar3d_data_v015.py` 生成；主清单：`datasets/external/planar3d_benchmarks_v015.json`；")
    lines.append("> 调研文档：`docs/research/github_planar3d_data_v015.md`；离线测试：`python -m unittest tests.test_external_planar3d_data -v`。")
    lines.append(f"> 生成时间（UTC）：`{retrieved_at}`。")
    lines.append("")
    lines.append("## 1. 来源与许可")
    lines.append("")
    lines.append("| 仓库 | 固定 commit | 许可证 | 本地保留文件 | 用途 |")
    lines.append("|---|---|---|---|---|")
    lines.append("| [johnatmorlock/kicad-pcb-magnetics](https://github.com/johnatmorlock/kicad-pcb-magnetics) | `208a79489a2ba72296f2033d8a19f99e55ad7ccf` | MIT | `licenses/kicad-pcb-magnetics-LICENSE.md`、`sources/kicad-pcb-magnetics/*` | 16 个 8 层 2 oz PCB 平面螺旋的 FastHenry 3.0.1 vs 解析模型（L、R_dc+via、100 kHz/1 MHz/5 MHz R_ac）；35 行 P55–P70 MHz 验证表；6 条公开发表平面变压器/螺旋参考（EPC9149/EPC9174、Ouyang 2012、2L 20 mm 螺旋） |")
    lines.append("| [woutershans/FBW-open](https://github.com/woutershans/FBW-open) | `252c7c85dabcaf6904393ac2c2ddeb6680109f31` | MIT | `licenses/FBW-open-LICENSE.md`、`sources/FBW-open/*` | ANSYS Maxwell SolidLoss 扫频（0.2–10000 kHz × 1–6 oz，FBW vs INT 各 858 行，原始 `.tab` + 选取点）；Litz 线 LCR 测量未收录 |")
    lines.append("| [jonahsaunders/litzgen](https://github.com/jonahsaunders/litzgen) | `12712b55060f1d835db7b7953a0fc86cc16aa7dc` | MIT | `licenses/litzgen-LICENSE.md`、`sources/litzgen/DESIGN.md`、`sources/litzgen/paper_coil.json` | 160 mm 5 匝 4×4 股 PCB Litz 线圈：实测/HFSS/LitzGen 的 L、ESR、Q（6.78 MHz）与 6.4→7.2 MHz ESR 频带；单过孔桶阻模型值 0.83 mΩ |")
    lines.append("| [ansys/ansys-pyetk](https://github.com/ansys/ansys-pyetk) | `d513c9630a547163a020e1fd29aa022741de2873` | Apache-2.0 | `licenses/ansys-pyetk-LICENSE.md`、`sources/ansys-pyetk/{EP,EI,RM}_planar_rectangular.json` | PyETK 平面变压器 Maxwell 3D 输入配置（EP20/EI14/RM12；8/8/15 层；1 kHz–1 MHz 扫频）；EI 绕组体积单测断言值 28.413999191615822（单位未明示） |")
    lines.append("")
    lines.append("## 2. 文件清单与 SHA-256")
    lines.append("")
    lines.append("| 文件（相对 `datasets/external/`） | 字节 | SHA-256 |")
    lines.append("|---|---:|---|")
    listed = [f for f in manifest["local_files"] if f["path"] != "planar3d/README.md"]
    for f in listed:
        lines.append(f"| `{f['path']}` | {f['bytes']} | `{f['sha256']}` |")
    lines.append("")
    listed_bytes = sum(f["bytes"] for f in listed)
    lines.append(f"以上条目不含本 `README.md`（共 {len(listed)} 个文件、{listed_bytes} 字节）；本 README 自身的大小、SHA-256 以及 `planar3d/` 合计值见主清单 `planar3d_benchmarks_v015.json` 的 `local_files` / `local_total_bytes`。主清单另计，总大小仍远低于 1 MB；单个文件均 < 200 KB。")
    lines.append("")
    lines.append("## 3. 校验器说明")
    lines.append("")
    lines.append("- `sources/FBW-open/ansys_fr_vs_freq_fbw.tab` 与 `ansys_fr_vs_freq_int.tab` 是逐字保留的上游 ASCII `.tab` 原始表；按 `datasets/SCHEMA.md` 它们不是 JSON 数据文件，`scripts/validate_datasets.py` 会报 2 条 `unsupported_file_type` WARN（不 FAIL，文件在 `skipped.other_files` 中列出）。表中数值已在主清单 `cases` 中按精确网格点结构化（每文件 858 行 = 6 个铜重 × 143 个频点；清单收录每铜重的 0.2/≈100/1000/10000 kHz 共 48 个点），并由离线测试重新解析核对。")
    lines.append("- `.md` 文件（LICENSE、上游 README/DESIGN 文档、本 README）被校验器作为文档跳过（`documentation_files`），不解析；其余 `.json` 文件全部为带 provenance 的包装对象或主清单。")
    lines.append("- 包装对象（`pmdos-external-provenance-wrapper-v015`）：`records[0]` 为上游 JSON 对象原样（语义不变），顶层含 `source_repo`/`source_url`/`upstream_url`/`source_path`/`commit`/`license`/`license_file`/`usage`/`retrieved_at`/`upstream_bytes`/`upstream_sha256`/`upstream_canonical_sha256`/`status`。")
    lines.append("")
    lines.append("## 4. 必读限制")
    lines.append("")
    for lim in manifest["limitations"]:
        lines.append(f"- {lim}")
    lines.append("")
    lines.append("## 5. 复现")
    lines.append("")
    lines.append("```powershell")
    lines.append("python scripts/harvest_planar3d_data_v015.py")
    lines.append("python -m unittest tests.test_external_planar3d_data -v")
    lines.append("python scripts/validate_datasets.py")
    lines.append("```")
    lines.append("")
    lines.append("脚本只访问 `raw.githubusercontent.com` 的固定 commit URL，并校验记录的 SHA-256 与字节数；任何不匹配即中止且不写输出。")
    lines.append("")
    return "\n".join(lines)


# ----------------------------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--retrieved-at", default=None, help="ISO-8601 UTC timestamp to record (default: now)")
    parser.add_argument("--check", action="store_true", help="download + verify and print a summary without writing files")
    args = parser.parse_args(argv)

    retrieved_at = args.retrieved_at or utc_now()
    if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", retrieved_at):
        raise SystemExit("--retrieved-at must look like YYYY-MM-DDTHH:MM:SSZ")

    metas = {m["repo"]: m for m in (KICAD, FBW, LITZGEN, PYETK)}

    # ---- 1. Download and verify every pinned upstream file ---------------------------------
    downloaded: dict[tuple[str, str], bytes] = {}
    for meta, upath, local_rel, role, packaging, nbytes, sha in STORED_FILES:
        key = (meta["repo"], upath)
        if key not in downloaded:
            downloaded[key] = fetch_pinned(meta["repo"], meta["commit"], upath, nbytes, sha)
        if key not in downloaded:
            raise RuntimeError("unreachable")
    for meta, upath, nbytes, sha, _purpose in REFERENCED_ONLY_FILES:
        key = (meta["repo"], upath)
        if key not in downloaded:
            downloaded[key] = fetch_pinned(meta["repo"], meta["commit"], upath, nbytes, sha)

    # ---- 2. Build local output bytes (all in memory; write only after full validation) ------
    all_files: dict[str, bytes] = {}          # relative to datasets/external/ (inside planar3d/)
    upstream_entries: list[dict[str, Any]] = []
    referenced_entries: list[dict[str, Any]] = []

    wrapper_usage_by_path = {
        "benchmarks/jlcpcb_8l_fasthenry/cases.json":
            "Input geometries of the 16-case JLCPCB 8-layer 2 oz PCB planar spiral FastHenry benchmark (wrapped upstream JSON; reference data only).",
        "benchmarks/jlcpcb_8l_fasthenry/results.json":
            "FastHenry 3.0.1 vs analytic planar spiral benchmark results (16 rows: L, R_dc+via, R_ac at 100 kHz/1 MHz/5 MHz; wrapped upstream JSON; reference data only).",
        "benchmarks/p66_p70_mhz_validation/results.json":
            "MHz planar magnetics validation rows (35 rows, P55-P70: paper/FastHenry/exact-1D reference values; wrapped upstream JSON; reference data only).",
        "examples/paper_coil.json":
            "Geometry/stackup parameters of the 160 mm 5-turn 4x4 PCB Litz coil from Kale & Wicht (WPTCE 2026) (wrapped upstream JSON; reference data only).",
        "tests/backend/json_files/EP_planar_rectangular.json":
            "PyETK planar transformer input config: EP20/3F3 core, 8 planar copper layers, 1 kHz-1 MHz sweep (wrapped upstream JSON; solver input only, no results).",
        "tests/backend/json_files/EI_planar_rectangular.json":
            "PyETK planar transformer input config: EI E14/3.5/5R/3F3 core, 8 planar copper layers, 1 kHz-1 MHz sweep (wrapped upstream JSON; solver input only, no results).",
        "tests/backend/json_files/RM_planar_rectangular.json":
            "PyETK planar transformer input config: RM12/I/3C90 core, 15 planar copper layers, 50 kHz-500 kHz sweep (wrapped upstream JSON; solver input only, no results).",
    }

    for meta, upath, local_rel, role, packaging, nbytes, sha in STORED_FILES:
        raw = downloaded[(meta["repo"], upath)]
        ext_rel = f"planar3d/{local_rel}"
        if role == "upstream_json_wrapped":
            if packaging != "wrapper_v015":
                raise ValueError(f"unexpected packaging for {upath}")
            wrapper = make_wrapper(meta, upath, raw, ext_rel, retrieved_at, wrapper_usage_by_path[upath])
            data = dump_pretty(wrapper).encode("utf-8")
            packaging_desc = WRAPPER_SCHEMA_VERSION
            local_sha = sha256_hex(data)
        else:
            if packaging != "verbatim":
                raise ValueError(f"unexpected packaging for {upath}")
            data = raw
            packaging_desc = "verbatim"
            local_sha = sha256_hex(data)
        if len(data) >= 200 * 1024:
            raise ValueError(f"local file exceeds 200 KB: {local_rel} ({len(data)} bytes)")
        all_files[ext_rel] = data
        upstream_entries.append({
            "local_path": ext_rel,
            "role": role,
            "packaging": packaging_desc,
            "bytes": len(data),
            "sha256": local_sha,
            "source_repo": meta["repo"],
            "source_path": upath,
            "source_url": raw_url(meta["repo"], meta["commit"], upath),
            "upstream_url": blob_url(meta["repo"], meta["commit"], upath),
            "commit": meta["commit"],
            "license": meta["license"],
            "upstream_bytes": nbytes,
            "upstream_sha256": sha,
            "retrieved_at": retrieved_at,
        })
        if role == "upstream_json_wrapped":
            upstream_entries[-1]["upstream_canonical_sha256"] = sha256_hex(canonical_json(json.loads(raw.decode("utf-8-sig"))).encode("utf-8"))

    for meta, upath, nbytes, sha, purpose in REFERENCED_ONLY_FILES:
        referenced_entries.append({
            "source_repo": meta["repo"],
            "source_path": upath,
            "source_url": raw_url(meta["repo"], meta["commit"], upath),
            "upstream_url": blob_url(meta["repo"], meta["commit"], upath),
            "commit": meta["commit"],
            "license": meta["license"],
            "upstream_bytes": nbytes,
            "upstream_sha256": sha,
            "used_for": purpose,
            "stored_locally": False,
            "retrieved_at": retrieved_at,
        })

    # ---- 3. Parse data & build case records ------------------------------------------------
    kicad_jlc = json.loads(downloaded[(KICAD["repo"], "benchmarks/jlcpcb_8l_fasthenry/results.json")].decode("utf-8-sig"))
    kicad_p66 = json.loads(downloaded[(KICAD["repo"], "benchmarks/p66_p70_mhz_validation/results.json")].decode("utf-8-sig"))
    published_text = downloaded[(KICAD["repo"], "planar_engine/benchmarks/published.py")].decode("utf-8")
    kicad_cases, kicad_ctx = build_kicad_cases(kicad_jlc, kicad_p66, published_text, retrieved_at)

    fbw_fbw = parse_fbw_tab(downloaded[(FBW["repo"], "data/ansys_fr_vs_freq_fbw.tab")], "ansys_fr_vs_freq_fbw.tab")
    fbw_int = parse_fbw_tab(downloaded[(FBW["repo"], "data/ansys_fr_vs_freq_int.tab")], "ansys_fr_vs_freq_int.tab")
    fbw_cases, fbw_ctx = build_fbw_cases(fbw_fbw, fbw_int, retrieved_at)

    design_md = downloaded[(LITZGEN["repo"], "docs/DESIGN.md")].decode("utf-8")
    paper_coil = json.loads(downloaded[(LITZGEN["repo"], "examples/paper_coil.json")].decode("utf-8-sig"))
    litz_cases, litz_ctx = build_litzgen_cases(design_md, paper_coil, retrieved_at)

    pyetk_configs = {}
    for fname in ("EP_planar_rectangular.json", "EI_planar_rectangular.json", "RM_planar_rectangular.json"):
        pyetk_configs[fname] = json.loads(downloaded[(PYETK["repo"], f"tests/backend/json_files/{fname}")].decode("utf-8-sig"))
    test_winding_text = downloaded[(PYETK["repo"], "tests/backend/tests_backend_api/test_winding.py")].decode("utf-8")
    pyetk_cases, pyetk_ctx = build_pyetk_cases(pyetk_configs, test_winding_text, retrieved_at)

    datasets_meta = [
        {
            "dataset_id": "kicad_pcb_magnetics_jlcpcb_8l_fasthenry",
            "title": "JLCPCB 8-layer 2 oz planar spiral benchmark: analytic model vs FastHenry 3.0.1 (16 cases)",
            "source_repo": KICAD["repo"], "commit": KICAD["commit"], "license": "MIT",
            "evidence_type": "3D_PEEC_SIMULATION_EXTERNAL (FastHenry 3.0.1 magnetoquasistatic PEEC; not FEM, not measurement)",
            "case_count": 16,
            "local_files": ["planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_results.json",
                            "planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_cases.json",
                            "planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_README.md"],
            "context": kicad_ctx["jlc"],
            "validates": "3D planar multi-layer spiral L / R_dc(+via) / R_ac up to 5 MHz and failure of 1D Dowell at high frequency; air-core, no ferrite core.",
            "caveats": [
                "Values are the repository author's own FastHenry 3.0.1 runs (not re-run here).",
                "PEEC/FastHenry is not FEA; no ferrite core or fringing field.",
                "README dielectric gaps (180/120/... um) and results.json meta gaps (130/260/... um) disagree; see context.discrepancy_note.",
                "Three 50-100 mm high-turn circular cases skip AC (null fields, ac_*_status/ac_note).",
            ],
        },
        {
            "dataset_id": "kicad_pcb_magnetics_p66_p70_mhz_validation",
            "title": "MHz planar magnetics validation rows P55-P70 (35 checks): paper, FastHenry 3.0.1, exact 1D",
            "source_repo": KICAD["repo"], "commit": KICAD["commit"], "license": "MIT",
            "evidence_type": "MIXED: PAPER_SECONDARY_TRANSCRIPTION / 3D_PEEC_SIMULATION_EXTERNAL / ANALYTICAL_1D_REFERENCE",
            "case_count": 35,
            "local_files": ["planar3d/sources/kicad-pcb-magnetics/p66_p70_mhz_validation_results.json",
                            "planar3d/sources/kicad-pcb-magnetics/p66_p70_mhz_validation_README.md"],
            "context": kicad_ctx["p66"],
            "validates": "L, R_dc, R_ac/ESR, F_R, Q, C, SRF of planar spirals and PCB/foil planar transformers at 50 kHz-6.78 MHz; P55/P64 planar-transformer comparisons; P67 ground-plane spiral VNA values.",
            "caveats": [
                "Many reference values are secondary transcriptions from papers (P66-P70, P54, P55, P64); originals not re-read for this dataset.",
                "Some rows compare the repo's analytic engine to FastHenry/exact 1D, not to experiment.",
                "P67 geometry: 1-layer 17-turn square spiral 51 mm OD, 1 mm w, 0.25 mm s, 140 um Cu, 1.3 mm FR-4 over continuous bottom Cu plane (README).",
            ],
        },
        {
            "dataset_id": "kicad_pcb_magnetics_published_benchmarks",
            "title": "Published planar transformer / spiral benchmarks quoted in published.py (EPC9149, EPC9174, Ouyang 2012 x3, 2L 20 mm spiral)",
            "source_repo": KICAD["repo"], "commit": KICAD["commit"], "license": "MIT",
            "evidence_type": "SECONDARY CITATIONS: manufacturer document / paper experiment / FastHenry reference",
            "case_count": 6,
            "local_files": ["planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_README.md",
                            "planar3d/sources/kicad-pcb-magnetics/p66_p70_mhz_validation_README.md"],
            "context": kicad_ctx["published"],
            "validates": "Planar matrix transformer loss/Lm/Llk targets (EPC9149 1 kW, EPC9174 1.2 kW at 1 MHz), interleaving-dependent 50 kHz R_dc/R_ac/Llk/C (Ouyang 2012), 2-layer 20 mm spiral R_dc/R_ac/Lm (FastHenry).",
            "caveats": [
                "Extracted from planar_engine/benchmarks/published.py (not copied as source); constants were transcribed there by the repo author from papers/vendor docs.",
                "EPC values are vendor-document estimates excluding proximity/fringing loss (per repo comment), not measurements.",
                "Ouyang 2012 and spiral values are secondary transcriptions.",
            ],
        },
        {
            "dataset_id": "fbw_open_ansys_fr_vs_freq_fbw",
            "title": "ANSYS Maxwell SolidLoss vs frequency and copper weight for FBW winding (858 rows, 0.2-10000 kHz, 1-6 oz)",
            "source_repo": FBW["repo"], "commit": FBW["commit"], "license": "MIT",
            "evidence_type": "FEM_SIMULATION_EXTERNAL_UNSPECIFIED_DIMENSION",
            "case_count": 24,
            "local_files": ["planar3d/sources/FBW-open/ansys_fr_vs_freq_fbw.tab",
                            "planar3d/sources/FBW-open/data_README.md"],
            "context": fbw_ctx["file_stats"]["fbw"],
            "validates": "Frequency/copper-thickness trend of winding AC loss for a field-balanced winding (compare with INT counterpart); repo keywords list PCB windings/planar magnetics and fbwmt/design.py uses PCB Dowell formulas, but the TAB README does not state stackup/dimension/excitation.",
            "caveats": [
                "Raw ASCII .tab verbatim copy (858 numeric rows); selected rows (24) are in cases, full table is in the file.",
                "ANSYS Maxwell dimensionality (2D/3D), excitation, current and exact geometry are not documented in data/README.md.",
                "Normalisation: fig09 script uses Fr = P(f)/P(first point) per oz group.",
            ],
        },
        {
            "dataset_id": "fbw_open_ansys_fr_vs_freq_int",
            "title": "ANSYS Maxwell SolidLoss vs frequency and copper weight for INT winding (858 rows, 0.2-10000 kHz, 1-6 oz)",
            "source_repo": FBW["repo"], "commit": FBW["commit"], "license": "MIT",
            "evidence_type": "FEM_SIMULATION_EXTERNAL_UNSPECIFIED_DIMENSION",
            "case_count": 24,
            "local_files": ["planar3d/sources/FBW-open/ansys_fr_vs_freq_int.tab",
                            "planar3d/sources/FBW-open/data_README.md"],
            "context": fbw_ctx["file_stats"]["int"],
            "validates": "Reference interleaved winding loss for direct comparison with the FBW table.",
            "caveats": [
                "Same caveats as the FBW table (dimension/setup/stackup not documented in data README).",
                "Raw ASCII .tab verbatim copy (858 numeric rows).",
            ],
        },
        {
            "dataset_id": "litzgen_paper_coil_validation",
            "title": "PCB Litz coil (160 mm, 5 turns, 4x4 strands, 4 layers): measured / HFSS / LitzGen L, ESR, Q at 6.78 MHz",
            "source_repo": LITZGEN["repo"], "commit": LITZGEN["commit"], "license": "MIT",
            "evidence_type": "MIXED_MEASUREMENT_SIMULATION_SECONDARY + THIRD_PARTY_MODEL_VALUE",
            "case_count": 5,
            "local_files": ["planar3d/sources/litzgen/DESIGN.md",
                            "planar3d/sources/litzgen/paper_coil.json",
                            "planar3d/licenses/litzgen-LICENSE.md"],
            "context": litz_ctx,
            "validates": "AC resistance (ESR) and L/Q of a multi-layer PCB coil with 944 blind/buried vias (paper measured 425 mOhm / 3.44 uH vs HFSS 383 mOhm / 3.33 uH at 6.78 MHz); ESR frequency sensitivity 6.4-7.2 MHz.",
            "caveats": [
                "Values are secondary citations from Kale & Wicht (WPTCE 2026) via LitzGen docs; paper not re-read here.",
                "LitzGen predictions are a third-party model, not PM-DOS output.",
                "4-layer 4x4 Pcb Litz coil with microvias - not a simple planar foil coupon; quasi-static model excludes self-capacitance.",
            ],
        },
        {
            "dataset_id": "ansys_pyetk_planar_configs",
            "title": "PyETK planar-transformer solver input configs (EP20, EI14, RM12) and one expected winding-volume assertion",
            "source_repo": PYETK["repo"], "commit": PYETK["commit"], "license": "Apache-2.0",
            "evidence_type": "SIMULATION_INPUT_CONFIG + UNIT_TEST_ASSERTION",
            "case_count": 4,
            "local_files": ["planar3d/sources/ansys-pyetk/EP_planar_rectangular.json",
                            "planar3d/sources/ansys-pyetk/EI_planar_rectangular.json",
                            "planar3d/sources/ansys-pyetk/RM_planar_rectangular.json"],
            "context": pyetk_ctx,
            "validates": "Ready geometry/stackup/excitation/sweep definitions for Maxwell 3D planar transformer cases (EP20/EI14: 8 layers 0.07 mm thick, 0.178-1.37 mm wide, 1 kHz-1 MHz; RM12: 15 layers 4.0x0.7 mm, 50-500 kHz) and EI winding geometry volume check 28.413999191615822 (unit not stated in test).",
            "caveats": [
                "Solver inputs only: no solved fields, losses, inductance or impedance results are included in the repository fixtures.",
                "Requires Ansys AEDT/PyETK to run; not executed here.",
                "Electrical/thermal validation of these configs is UNVERIFIED.",
            ],
        },
    ]

    cases = kicad_cases + fbw_cases + litz_cases + pyetk_cases

    # ---- 4. README + manifest --------------------------------------------------------------
    # build_manifest needs the local files; add README first with a placeholder pass, then finalise.
    # Compute README after manifest metadata exists by a two-step build.
    # README table excludes README itself (a file cannot contain its own hash), so the README text
    # depends only on the other files; the manifest is built after README exists and records its hash.
    manifest_pre = build_manifest(dict(all_files), upstream_entries, referenced_entries, datasets_meta, cases, retrieved_at)
    readme_text = build_readme(manifest_pre, retrieved_at)
    all_files["planar3d/README.md"] = readme_text.encode("utf-8")
    manifest = build_manifest(all_files, upstream_entries, referenced_entries, datasets_meta, cases, retrieved_at)
    if build_readme(manifest, retrieved_at) != readme_text:
        raise RuntimeError("README text unexpectedly changed after adding README to the manifest")

    # ---- 5. Final guards -------------------------------------------------------------------
    if len(cases) < 100:
        raise ValueError("unexpectedly few cases")
    if len(all_files) != len({k.lower() for k in all_files}):
        raise ValueError("duplicate local path (case-insensitive)")
    total_local = sum(len(v) for v in all_files.values())
    if total_local >= 1024 * 1024:
        raise ValueError(f"planar3d local files total {total_local} bytes >= 1 MB")
    for rel, data in all_files.items():
        if len(data) >= 200 * 1024:
            raise ValueError(f"{rel}: {len(data)} bytes >= 200 KB")
    manifest_text = dump_pretty(manifest)
    if len(manifest_text.encode("utf-8")) >= 1024 * 1024:
        raise ValueError("manifest >= 1 MB")

    print(f"verified upstream files: {len(downloaded)} (stored {len(STORED_FILES)}, referenced-only {len(REFERENCED_ONLY_FILES)})")
    print(f"planar3d local files: {len(all_files)} totaling {total_local} bytes")
    print(f"cases: {len(cases)} (kicad {len(kicad_cases)}, fbw {len(fbw_cases)}, litzgen {len(litz_cases)}, pyetk {len(pyetk_cases)})")
    print(f"manifest bytes: {len(manifest_text.encode('utf-8'))}")
    if args.check:
        print("--check: no files written")
        return 0

    # ---- 6. Write outputs atomically -------------------------------------------------------
    written = set()
    for rel, data in sorted(all_files.items()):
        path = EXT / rel
        atomic_write_bytes(path, data)
        written.add(path.resolve())
    atomic_write_text(MANIFEST_PATH, manifest_text)

    # Remove stale generated files inside planar3d that are no longer produced (only our own dir).
    expected = {(EXT / rel).resolve() for rel in all_files} | {MANIFEST_PATH.resolve()}
    for path in DATA_DIR.rglob("*"):
        if path.is_file() and path.resolve() not in expected:
            print(f"WARNING: unexpected stale file left in planar3d: {path.relative_to(EXT).as_posix()}")

    print(f"wrote {len(all_files)} files under datasets/external/planar3d and {MANIFEST_PATH.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
