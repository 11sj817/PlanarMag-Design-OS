# V0.1.8 波形解析模块边界加固验证（waveform_analysis）

- 对象：`src/planarmag/solvers/plecs/waveform_analysis.py`、`tests/test_plecs_waveform_hardening_v018.py`
- 日期：2026-12-29；Python 3.13.13（Windows，`python -B`，offline unittest）
- 证据层级：**离线合成/解析契约软件的边界测试，非实测、非求解器/PLECS/FEM 证据、非硬件验证**；数组输出保持 `SYNTHETIC_ONLY`，解析输出保持 `PARSED_UNVERIFIED`，`hardware_status=NOT_RELEASED`
- 范围：`docs/reviews/analytical_modules_audit_v017.md` 中 waveform_analysis 的 P2-2/P3-4 项；未改主 DB/v003/旧 artifacts/旧测试，未运行求解器或 PLECS，未执行 git commit/push。

## 修复项

### WF-H1（P2-2 summary waveform_csv path could read outside base_dir）
- 修复：Added _resolve_csv_path_detailed: allowed roots are resolved base_dir and (when non-bare) source_name parent; relative paths are tried only against those roots; absolute/.. /symlink/junction candidates are canonicalized with Path.resolve(strict=False) and must stay inside an allowed root; containment is checked before is_file/read; UNC/device paths and UNC base_dir are always rejected; CWD fallback removed. Explicit keyword allow_external_waveform_csv=True (bool validated) opts into outside-root paths (UNC still rejected). Legacy unanchored absolute paths kept only for direct in-memory dict calls with no base_dir/source_name and flagged legacy_unanchored_absolute. Every summary document records source.waveform_csv_path_resolution with requested_path, allowed_roots/labels, resolved, resolved_path, status, reason, opt_in_used, legacy_unanchored_absolute; rejection returns a metadata-only PARSED_UNVERIFIED document with waveform_parsed=False and a not readable/resolvable warning.
- 测试：`test_load_rejects_absolute_outside_path_without_reading`, `test_relative_dotdot_traversal_rejected_for_loader_and_base_dir`, `test_absolute_inside_and_relative_subdir_paths_remain_allowed`, `test_source_name_parent_and_explicit_base_dir_are_allowed_roots`, `test_absent_anchor_does_not_fall_back_to_cwd_or_unanchored_text`, `test_legacy_in_memory_dict_absolute_path_is_flagged_not_anchored`, `test_unc_and_device_paths_rejected_even_with_opt_in`, `test_explicit_external_opt_in_resolves_and_keeps_parsed_unverified`, `test_resolve_waveform_csv_false_records_not_requested`, `test_symlink_escape_rejected_when_symlinks_available`, `test_private_resolver_records_status_and_path_wrapper`

### WF-H2（P2-2 extreme finite inputs produced inf/nan derived fields）
- 修复：Added _require_finite_derived guards across time statistics (diffs/duration/dt/variance/sample rate/Nyquist), window cutoff/duration, trapezoidal terms/total, signal mean/rms/squares/peak_to_peak, instantaneous power/energy/average/RMS/apparent/power_factor/period/energy_per_cycle/reference consistency fields, harmonic duration/dt/deviations/sample rate/Nyquist/DC/AC RMS/periods/Nyquist ratio/Fourier coefficients/amplitudes/relative amplitudes/THD/bandwidth, and automatic fundamental FFT/DFT arithmetic. float(huge int) OverflowError is converted to WaveformValidationError; _summary_csv_consistency handles huge-int metadata without OverflowError; final recursive _assert_finite_tree checks analysis, power and summary documents before return.
- 测试：`test_time_span_overflow_and_tiny_sample_rate_are_rejected`, `test_signal_magnitude_overflow_rejected_in_stats_power_reference`, `test_extreme_harmonics_rejected_without_nonfinite_fields`, `test_moderately_large_finite_values_still_produce_strict_json`, `test_huge_python_integers_rejected_as_waveform_validation_error`, `test_csv_strict_tokens_and_extreme_values`, `test_json_rejects_nonfinite_and_extreme_derived_fields`, `test_summary_extreme_metadata_does_not_crash_or_emit_nonfinite`

### WF-H3（P3-4 duplicate JSON keys silently used the last value）
- 修复：Added _reject_duplicate_json_keys as json.loads object_pairs_hook in _json_loads_strict, so duplicate keys at any nesting level in JSON text/bytes are rejected with WaveformValidationError instead of last-value override. _strict_json_clone reuses the strict loader.
- 测试：`test_duplicate_keys_rejected_in_raw_nested_and_summary_json`, `test_normal_json_without_duplicate_keys_still_parses`

### WF-H4（P3-4 CSV float() accepted Python underscore numeric literals (e.g. 1_0)）
- 修复：Added _parse_strict_csv_number accepting only optional sign + ASCII digits/decimal/exponent, rejecting underscores, hex/float-prefix forms, non-ASCII digits and non-finite values.
- 测试：`test_csv_strict_tokens_and_extreme_values`

### WF-H5（P3-4 period_hz non-integer-cycle warning used DEFAULT_COHERENCE_TOL instead of caller tolerance）
- 修复：_power_energy_from_slices now takes coherence_tol; _analyze passes caller coherence_tol and compute_power_energy gained optional keyword coherence_tol (validated >= 0, default 0.01); warning decision uses that tolerance.
- 测试：`test_period_hz_warning_uses_caller_coherence_tolerance`

### WF-H6（P3-4 public harmonics fields exposed only orders 2..K phases, not fundamental phase）
- 修复：Added opt-in keyword include_fundamental_phase=False to analyze_waveform, compute_harmonics, parse_plecs_waveform_csv_text and parse_plecs_result_json. When true the harmonics mapping adds fundamental_phase_rad = atan2(b1, a1) using the existing phase convention, or None when the fundamental is unavailable/negligible. Default output keys/values remain unchanged so the V0.1.6 contract artifact stays byte-identical.
- 测试：`test_opt_in_fundamental_phase_and_default_schema_compatibility`, `test_fundamental_phase_is_none_when_unavailable_or_negligible`, `test_opt_in_and_opt_in_flags_validation`

### WF-H7（P3-4 power_pair=('v','v') accepted without warning）
- 修复：Kept identical-name power_pair valid (existing behavior) but adds an explicit warning that the product is a squared-trace numerical check, not a voltage-current power pairing.
- 测试：`test_identical_power_pair_names_warn_but_still_analyze`

## 接口与行为变化

- New keyword-only optional args (all default to previous behavior): analyze_waveform/compute_harmonics/parse_plecs_waveform_csv_text/parse_plecs_result_json include_fundamental_phase: bool = False; parse_plecs_result_json allow_external_waveform_csv: bool = False; compute_power_energy coherence_tol: float = 0.01.
- New source metadata field on compact-summary JSON documents only: source.waveform_csv_path_resolution (strict-JSON dict). No schema_version/contract_version change.
- Default analysis/harmonics/power output keys and numeric values for normal inputs unchanged; artifacts/plecs_live/waveform_analysis_contract_v016.json untouched (verified by old test).
- Statuses remain SYNTHETIC_ONLY for in-memory arrays and PARSED_UNVERIFIED for any parsed CSV/JSON artifact; rejected paths are metadata-only PARSED_UNVERIFIED, never promoted.

## 安全边界

- 允许根：Resolved base_dir (loader default = JSON file parent) and non-bare source_name parent; no implicit CWD fallback.
- 规范化：Path.resolve(strict=False) before containment; containment checked before is_file/read.
- 阻断：relative .. escape；absolute path outside allowed roots；symlink/junction target outside allowed roots；UNC/device path (\\server\share, //server/share, \\?\, \\.\)；UNC base_dir
- Opt-in：allow_external_waveform_csv=True resolves outside-root paths explicitly (opt_in_used=True, warning, PARSED_UNVERIFIED); UNC/device paths remain rejected.
- 兼容例外：Direct parse_plecs_result_json(dict) with no base_dir and no source_name retains legacy absolute-path resolution for V0.1.6 compatibility; it is flagged legacy_unanchored_absolute=True and warned as unconfined. Text/bytes JSON and loader/anchored calls do not get this exception.
- 拒绝不读取：Rejected candidates never call load_plecs_waveform_csv/is_file after failed containment; tests assert empty signals and no sentinel content.
- 验证等级：NONE: path resolution/parsing never promotes verification status; all parsed docs remain PARSED_UNVERIFIED and hardware remains NOT_RELEASED.

## 测试结果（本轮实际运行，observation）

- 改动前基线（旧模块）：72 tests，72 passed，0 failures/errors。
- `tests.test_plecs_waveform_analysis`：63 run / 63 passed / 0 skipped。
- `tests.test_plecs_llc_local_v017`：9 run / 9 passed / 0 skipped。
- `tests.test_plecs_waveform_hardening_v018`：27 run / 27 passed / 0 skipped（含临时目录路径穿越、绝对路径、`..`、UNC、symlink 逃逸/根内 symlink、显式 opt-in、非有限/极端输入、重复 JSON 键、CSV 严格数字、基波相位/period_hz 容差/同名 power_pair 等）。
- 旧模块合计：72 run / 72 passed。
- 三模块合计：99 run / 99 passed / 0 skipped / 0 failures / 0 errors。
- 默认输出/契约 artifact：旧测试验证 `build_contract_artifact()` 与 `artifacts/plecs_live/waveform_analysis_contract_v016.json` 数值/结构一致，且 artifact 未被改写（sha256 `e17c0964b7e61a6aac66f592e2aa1f12d29fe34df4c89a603a47893233e84e7b`，与 v017 审计前缀 `e17c0964b7e61a6a` 一致）。
- 未运行：完整仓库测试、CI 脚本、任何求解器（FEMM/Maxwell/PLECS/KiCad）、网络/RPC、硬件/热/绝缘测试。

## 残余限制与风险

- Direct parse_plecs_result_json(in_memory_dict) with no base_dir/source_name and an absolute waveform_csv.path is resolved in flagged legacy unconfined mode for compatibility with existing V0.1.6 test test_summary_tampered_metadata_reports_mismatch_warnings_not_verification; callers parsing untrusted artifacts must use load_plecs_result_json or pass base_dir/source_name (or rely on text/bytes input, which is strictly confined).
- Hard links inside an allowed root cannot be distinguished from normal files; OS-level TOCTOU between canonical containment check and file read is not eliminated by pure path checks.
- Duplicate JSON keys can only be detected for JSON text/bytes; an already-parsed Python dict cannot contain duplicate keys.
- Existing API compatibility requires retaining absolute paths in source.path/resolved_waveform_csv_path and the resolution record; no host-path redaction was added.
- CSV row/sample limit checks still occur after csv.reader materializes rows/lines (memory peak not capped by max_samples); max_samples/max_signals semantics unchanged.
- load_plecs_waveform_csv(path) remains a direct caller-supplied file loader without sandboxing; confinement applies to summary-referenced CSV resolution.
- Finite-value rejection guards arithmetic representability, not physical plausibility; parsed artifacts remain PARSED_UNVERIFIED and is_uniform/THD/energy checks are not convergence/accuracy/energy-balance verification.
- Identical power_pair names warning is informational; power_pair=('v','v') remains accepted for backward compatibility.
- No solver/PLECS/network/RPC call was made; no real PLECS waveform exists in this task and hardware remains NOT_RELEASED.

## 文件与受保护 artifacts

- `src/planarmag/solvers/plecs/waveform_analysis.py`：after sha256 `ad04f9ce3b778be330077e4f5670b2f9adfb48032103c453dd611232fcae4bd4`，125655 B；before sha256 `60908c30882e2a96818c2af844d9bc8ee5c6cd428b255f766d606e77ea4f9204`，95964 B（与 v017 审计一致）。
- `tests/test_plecs_waveform_hardening_v018.py`：after sha256 `e07ce022271422dfb37beb11b50e664a8a5a0721a9d0fa7aa8e8677e582d319b`，39483 B（新文件）。
- `tests/test_plecs_waveform_analysis.py`：sha256 `8ec664102a3a81f11dd970d3c1e4e00b0325c2c7f0987fd87c974596ac5a57b0`，modified_by_this_task=False。
- `tests/test_plecs_llc_local_v017.py`：sha256 `e4dba95fa22562b58ef0717027c6e701f4d89ba241422c30da5f9024782ebe6e`，modified_by_this_task=False。
- `artifacts/plecs_live/waveform_analysis_contract_v016.json`：sha256 `e17c0964b7e61a6aac66f592e2aa1f12d29fe34df4c89a603a47893233e84e7b`，32103 B，modified_by_this_task=False。
- `artifacts/validation/waveform_hardening_v018.json` / `artifacts/validation/waveform_hardening_v018.md`：本任务生成的验证记录。

## 复现

- `python -B -m unittest tests.test_plecs_waveform_analysis tests.test_plecs_llc_local_v017`
- `python -B -m unittest -v tests.test_plecs_waveform_hardening_v018`
- 所有测试临时文件仅在 `D:\Temp\19863\opencode\v018_wave_tmp` 下创建并由 tearDown 清理；验证记录生成后该临时根目录已删除。

> 通过测试仅证明所测离线软件边界行为，不构成 PLECS 仿真、收敛/精度/能量平衡、实测、热/绝缘/制造或硬件发布证据；硬件状态保持 NOT_RELEASED，解析 artifact 仍为 PARSED_UNVERIFIED，合成输入仍为 SYNTHETIC_ONLY。
