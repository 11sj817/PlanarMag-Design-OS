# L4 Measurement Hardening Validation V0.1.8

- **Status:** `VERIFIED_SOFTWARE_BEHAVIOR_ONLY`
- **Generated (UTC):** 2026-12-29T05:23:28.705500+00:00
- **Hardware status:** `NOT_RELEASED`
- **Real L4 measurements in read-only DB check:** `0`
- **Scope:** V0.1.8 hardening of `planarmag.experiments.l4_measurements` (strict/preflight intake modes, formal acceptance gate, synthetic-record conversion quarantine, audit P3-5 fixes). Software tests only; not experimental evidence and not hardware release.

## Bound source files (SHA-256)

| Path | Bytes | SHA-256 |
|---|---:|---|
| `src/planarmag/experiments/l4_measurements.py` | 94,986 | `7d295bb2e5dd0727a80ecbf07918dad57c61165316e4e4cc91dd5e432083cab4` |
| `tests/test_l4_hardening_v018.py` | 28,352 | `289b261fc6a896add4f71bed007fc07c79f4bfcf79abc9a23fc59104b14b0108` |

Existing synthetic example artifact untouched:
`artifacts/workflows/l4_measurement_intake_example_v016.json` (`d8bbc4eb70c11e1e29a9e1c4fbbdd898dfaaff7bdc86927ed078d10c0f4d94df`, `contains_real_measurements=false`).

## Tests executed

| Module | Command | Tests | Result | Duration (s) |
|---|---|---:|---|---:|
| `tests.test_l4_measurements` | `python -B -m unittest tests.test_l4_measurements -v` | 69 | OK (failures=0, errors=0) | 0.464 |
| `tests.test_l4_hardening_v018` | `python -B -m unittest tests.test_l4_hardening_v018 -v` | 21 | OK (failures=0, errors=0) | 0.126 |
| **Total** | | **90** | **OK** | |

## Hardening coverage

| Audit item | Area | Summary |
|---|---|---|
| `P2-3a` | default preflight mode vs strict acceptance | validate_l4_record/parse_l4_text/load_l4_records accept strict=False default; results expose mode (preflight\|strict), strict, preflight, archive_root_provided, formal_acceptance, acceptance_status and formal_acceptance_blockers (record + IntakeResult + summary/as_dict). strict=True requires explicit archive_root, rejects missing/tampered/size-mismatch/non-file raw files, rejects synthetic records; formal_acceptance true only when strict + archive_root + no errors + every raw file HASH_VERIFIED + non-synthetic. require_formal_acceptance guard and formally_accepted_records accessor added. |
| `P2-3b` | synthetic record conversion boundary | L4MeasurementRecord.synthetic_tags() detects data_class marker and uppercase SYNTHETIC_* tags in any string field. to_measurement_result(allow_synthetic_demo=False) returns SyntheticRecordQuarantine (NOT a MeasurementResult) for synthetic/tagged records; explicit allow_synthetic_demo=True returns a demo MeasurementResult with source_kind=PENDING_VALIDATION, UNVALIDATED, provenance note marker and conditions synthetic_demo/not_measurement_evidence/synthetic_tags_detected/formal_acceptance=False. Measured clean conversion remains source_kind=MEASUREMENT with explicit direct-conversion/not-formal markers. validate_l4_record rejects synthetic/tagged records by default; inconsistent measured+tag rejected even with allow_synthetic_example=True; strict rejects synthetic; compare_l4_to_reference refuses tagged records unless allow_synthetic_example=True and marks demo rows. |
| `P3-5` | reference/compare/convert details | Huge integer reference values raise ValueError (no raw OverflowError); mapping key vs inner measurement_id mismatch raises ValueError; reference text fields reject absolute host paths, file URIs and control characters (https URLs allowed); duplicate measurement_id in record sequence raises ValueError; convert_to_si rejects zero/underflow for positive quantities; report units add mK, degF (5/9 K interval) and degC/W with conversion provenance still required; compare report adds source_intake_mode/strict/formal_acceptance/acceptance_status and formal_acceptance_required_for_calibration=True. |

## Read-only real-L4 check

- Database: `databases/simulation_factory.sqlite` (565,248 B, SHA-256 `3a6a0cc4f241723bb6c4d7831de366e151106985ede21ca98a4786bada284c5c`), opened `sqlite URI mode=ro + PRAGMA query_only=ON`.
- Tables: `active_rounds`, `models`, `runs`, `samples`; `measurements` table present: `False`.
- Sample tiers (`samples.tier`): `{"L1_DOWELL": 24, "L2_FEMM_2D": 58}`; total `82`; L4 `0`.
- No database, model, dataset, example artifact or prior validation artifact was modified by this validation; no experimental data was added.

## Compatibility / migration notes

- Record schema_version 0.1.0 and record_type L4_MEASUREMENT_RECORD_V016 are unchanged; no DB migration.
- Legacy preflight RecordValidation.ok / IntakeResult.ok semantics preserved for existing tests, but formal_acceptance is always False unless strict=True + archive_root + all raw HASH_VERIFIED.
- Synthetic to_measurement_result() default now returns SyntheticRecordQuarantine (not MeasurementResult); callers must opt in with allow_synthetic_demo=True for demo output and must not treat it as measurement evidence.
- Existing synthetic example artifact is untouched and still rejected by measured-data intake; validate_l4_example_artifact reports acceptance_status=SYNTHETIC_EXAMPLE_NOT_MEASUREMENT and formal_acceptance=False.
- Reference mapping with mismatched key/inner measurement_id and references containing host paths now fail closed (ValueError) instead of being silently accepted/echoed.

## Residual limitations

- No real L4 measurement exists (DB samples L4=0); tests prove software behavior only. Hardware remains NOT_RELEASED.
- formal_acceptance is a raw-file archive gate only; records stay UNVERIFIED_L4_IMPORT. It does not validate experimental method, calibration adequacy, uncertainty budget accuracy or independent review.
- Strict mode does not elevate non-raw warnings (e.g., missing calibration block, nominal geometry) to errors; downstream review must evaluate them.
- Synthetic detection relies on explicit data_class marker / uppercase SYNTHETIC_* tags, not semantic detection of arbitrary mislabeled prose; it cannot prevent deliberate mislabeling of fabricated data.
- No DB persistence/calibration path is implemented in this module; callers must call require_formal_acceptance / use formally_accepted_records before any future persistence or calibration integration.
- TOCTOU/file locking of the read-only archive root is not implemented; files are hashed once during validation.

Machine-readable report: `artifacts/validation/l4_hardening_v018.json`.
Policy document: `docs/workflows/l4_measurement_hardening_v018.md`.
