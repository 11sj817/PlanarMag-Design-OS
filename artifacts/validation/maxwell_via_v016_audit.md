# Maxwell 3D 2via V0.1.6 — Independent Read-Only Audit (V0.1.7)

- **Audit verdict:** `VERIFIED_SCOPE_OK`
- **Generated (UTC):** 2026-12-29T03:09:51.876804+00:00
- **Hardware status:** `NOT_RELEASED`
- **Scope:** Independent read-only record-level audit of the V0.1.6 Maxwell 3D 2via coupon benchmark (VERIFIED_LIVE_BENCHMARK) and its partial first attempt / resume provenance; NOT a re-run and NOT transformer/hardware validation.
- **Basis:** VERIFIED_SCOPE_OK: all independent recomputations, provenance, cleanup, validator, history and scope checks pass for the simplified 2via coupon; residual limitations and recommended follow-ups are listed.

## Inputs (SHA-256, read-only)

| Input | Path | Bytes | SHA-256 |
|---|---|---:|---|
| complete_summary | `artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json` | 137,955 | `6b68d517e7d6220101e9b4daa3fab5001c3624721f59ef9064db4cb5f949324d` |
| partial_summary | `artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json` | 118,229 | `6cf97c4273858767e0d31fcd18d329f9b0f2ed3ec236ef0040a1672b7a7791f2` |
| reference_v014 | `artifacts/maxwell_via3d/via3d_live_summary.json` | 38,353 | `2d3e225cab5c6a17745b1f77f196001bba8cc324dc314cfb7b5ffee2d352c496` |
| history_v015 | `artifacts/maxwell_via3d_validation/via3d_validation_summary.json` | 130,496 | `ff850b7ad02e4730b177e1b6010755b30dbee7ed0b271e36702dde2c8e148fdd` |
| validator_v016 | `artifacts/validation/maxwell_via_validation_v016_summary.json` | 22,930 | `d276001b6df03cf923aed53e365b71226ae500ff4573f0556ca54ddb081c9ab8` |
| validator_v015 | `artifacts/validation/maxwell_via_validation_summary.json` | 34,585 | `bcbda9ceea42cae4c36c112edc0b38577c4dd9bee01db214341811f19242490d` |
| anchor_plan_v016 | `artifacts/maxwell_via_anchor_plan_v016.json` | 108,907 | `425297ef5930d4c9d48b2784de4c2a62adc2b2be5b093e559bde1af2b28529e4` |

## Per-case independent recomputation

| Case | Freq (kHz) | Mesh (mm) | Elements | top_copper tets | Passes | SolidLoss (W) | Amp (A) | R_ac recomputed (mΩ) | R_ac reported (mΩ) | Rel diff | Energy Err / Delta (%) | Cleanup files / B |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| 400k_coarse | 400 | 0.2 | 179,100 | 32,172 | 2 | 0.001280656719 | 1 | 2.561313438 | 2.561313438 | 0 | 0.04501 / 0.1047 | 41 / 268,752,471 |
| 100k_fine | 100 | 0.15 | 303,938 | 52,799 | 2 | 0.001207841947 | 1 | 2.415683894 | 2.415683894 | 0 | 0.01853 / 0.09478 | 41 / 454,602,006 |
| 400k_fine | 400 | 0.15 | 303,941 | 53,110 | 2 | 0.001280653432 | 1 | 2.561306864 | 2.561306864 | 0 | 0.02511 / 0.09704 | 41 / 454,767,850 |

### Optional case handling

- `100k_coarse_repro`: required = `false`, status = `SKIPPED_BUDGET`, skipped reason: `skipped: remaining budget 303.8 s - reserve 15 s = 288.8 s < gate 300 s`; performed = `false`, required (repro gate) = `false`, passed = `n/a`.
- Budget-gate arithmetic: remaining 303.8 s − reserve 15 s = 288.8 s < gate 300 s (total budget 580 s, elapsed 277.13 s). Skipped optional case is NOT counted as solved; exact same-mesh reproducibility is explicitly not confirmed.

## Mesh convergence (independently recomputed)

| Pair | Coarse R_ac (mΩ) | Fine R_ac (mΩ) | Elements coarse→fine | top_copper tets coarse→fine | Signed change | Abs change | ≤5% | Elements grew | tets grew |
|---|---:|---:|---|---|---:|---:|---|---|---|
| 100k | 2.416328138 | 2.415683894 | 179,101 → 303,938 | 31,085 → 52,799 | -0.02666% | 0.0002666 | true | true | true |
| 400k | 2.561313438 | 2.561306864 | 179,100 → 303,941 | 32,172 → 53,110 | -0.0002567% | 2.567e-06 | true | true | true |

Note: the 100 kHz coarse point is the read-only V0.1.4 reference; the 400 kHz pair is fully inside the V0.1.6 summary.

## Frequency trend (independently recomputed)

| Mesh | R_ac 100 kHz (mΩ) | R_ac 400 kHz (mΩ) | Ratio 400k/100k | Change | Pass |
|---|---:|---:|---:|---:|---|
| coarse | 2.416328138 | 2.561313438 | 1.060002322 | 6.0002% | true |
| fine | 2.415683894 | 2.561306864 | 1.060282295 | 6.0282% | true |

## Energy posterior

- Max final Energy Error: **0.045006%**; max final Delta Energy: **0.10474%** (target ≤ 1%); all required cases ≤ 1%: `true`.

## Cleanup and provenance reconciliation

- First partial attempt: **88 files / 723,384,279 B** (read-only preserved summary).
- Reused cases (`400k_coarse`, `100k_fine`): **82 files / 723,354,477 B** (deep-equal reused from partial; not deleted again).
- New resume case (`400k_fine`): **41 files / 454,767,850 B**.
- Campaign `raw_cleanup_total` (reused + new): **123 files / 1,178,122,327 B**.
- First-attempt failed construct retained: **6 files / 29,802 B** (included in partial total, excluded from campaign solved-case total).
- Actual first+resume deletions: **129 files / 1,178,152,129 B**; difference vs campaign total: 6 files / 29,802 B (explained by failed construct: `true`).

## V0.1.4 reference, validator and V0.1.5 history

- V0.1.4 reference: sha256 `2d3e225cab5c6a17745b1f77f196001bba8cc324dc314cfb7b5ffee2d352c496` matches, schema `maxwell_via3d_live_v1`, status `UNVERIFIED_LIVE` (not overwritten / not promoted), 179101 elements / 31085 tets, R_ac=2.416328138 mΩ, geometry signature `e7d8dd920e0fb08422e9a0c5963a8a962bf12c56ff317a6657c5b49da3d90815`.
- Independent validator (v016): `VERIFIED` / file `VERIFIED` (3 points, 20 checks PASS); input SHA-256 matches; mesh comparison frequencies: 400000 Hz.
- V0.1.5 history: sha256 `ff850b7ad02e4730b177e1b6010755b30dbee7ed0b271e36702dde2c8e148fdd`, status `FAILED`, failed required cases: 400k_coarse, 100k_fine, 400k_fine; optional `100k_coarse_repro` SOLVED with R_ac=2.416328138 mΩ, exact V0.1.4 match: `true`.

## Checks summary

- PASS: 46 · CONCERN: 0 · FAIL: 0
- All audit checks PASS; see JSON report for the full list.

### Audit notes

- checkpoint_meta.completed_case_ids includes the skipped optional case '100k_coarse_repro' (finalized records, not solved cases); campaign counts, criteria and validator correctly treat it as skipped. Recommend clarifying the field label.
- First partial 400k_fine failure is recorded as runner FAILED at stage 'construct' (AEDT gRPC session startup); the attribution to manual process-cleanup interference is narrative context and cannot be independently proven from the retained JSON.
- Independent validator's mesh convergence comparison is at 400 kHz within v016 (179100 -> 303941 elements, relative change 2.57e-6); the 100 kHz pair uses the externally referenced V0.1.4 100 kHz coarse summary (verified separately here by hash/fields).

## Residual limitations

- Simplified 2via coupon only: two 12x3x0.035 mm copper strips + two plated via barrels (inner 0.30 mm, plating 25 um, barrel 1.6 mm, pitch 1.0 mm); no capture pads, antipads, dielectric loss, magnetic core, temperature dependence, surface roughness, full winding or transformer stackup. This is NOT transformer-level validation.
- Peak-phasor convention R_ac = 2*SolidLoss/I_peak^2 is inherited from the separately validated block benchmark; there is no on-coupon DC / low-frequency anchor, terminal current balance, terminal power balance or field export. Those remain planned only in artifacts/maxwell_via_anchor_plan_v016.json (all executed=false).
- Mesh convergence is a two-level copper-mesh check (0.20 -> 0.15 mm max edge): the 100 kHz pair reuses the read-only V0.1.4 100 kHz coarse solve (UNVERIFIED_LIVE single-point reference, verified here by SHA-256/fields), while the independent validator's in-file mesh comparison covers 400 kHz only. Not a formal asymptotic multi-level grid study.
- Optional exact 100 kHz coarse-mesh reproduction (100k_coarse_repro) was skipped on budget (288.8 s usable < 300 s gate); exact same-mesh reproducibility vs V0.1.4 is therefore NOT confirmed. The reported 100 kHz -0.0267% is a mesh-change comparison (V0.1.4 coarse vs new fine).
- Raw .aedt/.aedtresults files were deleted after SHA-256 manifests; this audit verifies retained-summary internal consistency and cross-file provenance hashes, not the deleted raw solver files, and did not re-run AEDT.
- First partial 400k_fine failure root-cause wording ('manual process cleanup interference') is narrative; the summary itself only records runner FAILED at stage 'construct' with an AEDT gRPC startup error at 0 analyze calls / 0 results.
- Hardware remains NOT_RELEASED; no fabrication, insulation, thermal or energization claim.

## Recommendations

- Execute the dry-run anchor plan (DC conduction anchor, 100 Hz-1 kHz low-frequency anchor, 100 kHz terminal current/power balance, optional field export) under an explicit AEDT budget before using this coupon R_ac for loss/thermal/design decisions.
- Treat R_ac = 2.416-2.561 mOhm as a validated simplified-coupon benchmark only (L3 research evidence); do not propagate to full planar-transformer or production loss models without coupon-to-winding validation.
- If exact reproducibility is required, run the optional 100k_coarse_repro case with sufficient budget (gate 300 s usable) and compare against V0.1.4 R_ac=2.416328138 mOhm within 1%.
- Rename/clarify checkpoint_meta.completed_case_ids so skipped optional cases are not labeled 'completed' (campaign counts already handle it correctly).
- Keep scripts/audit_maxwell_via_v016.py in read-only CI: it independently re-derives R_ac, mesh change, frequency trend, energy posterior, cleanup and validator/history cross-checks without importing the runner or launching AEDT.

_Hardware remains NOT_RELEASED. This record-level audit does not re-run AEDT and does not validate a complete transformer, DC anchor, thermal design or terminal power balance._
