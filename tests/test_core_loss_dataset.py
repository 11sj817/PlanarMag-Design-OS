"""Read-only validation of the v013 core-loss Steinmetz parameter dataset.

The test reads ``datasets/core_loss/steinmetz_parameters_v013.jsonl`` only; it
never writes to the dataset and never touches the network.  If the file holds
no rows (because no publicly verifiable manufacturer parameters were found),
every content test is skipped with an explicit UNVERIFIED message: the suite
never invents material entries to make itself pass.

Checked invariants
------------------
* strict JSON per line (NaN / Infinity tokens rejected), required schema
  fields present with valid types, every number finite;
* provenance fields present (https source_url, retrieved_at, verification
  status, non-empty notes and source title/table);
* SI conversion consistency for the three source conventions used in v013
  (Ferroxcube Hz/T/mW/cm^3 with temperature polynomial, TDK kHz/mT/kW/m^3 with
  printed k, TDK MDT kHz/mT/kW/m^3 with k derived from the printed P_vsin);
* hand-worked conversion examples, including a real dataset row;
* every row can be evaluated by ``planarmag.analytical.core_loss`` (classical
  Steinmetz always; iGSE conversion only where beta >= alpha, as the module
  requires).
"""

from __future__ import annotations

import json
import math
import re
import unittest
from pathlib import Path
from typing import Any

from planarmag.analytical.core_loss import (
    igse_volumetric_loss,
    steinmetz_k_to_igse_ki,
    volumetric_loss_steinmetz,
)

ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = ROOT / "datasets" / "core_loss" / "steinmetz_parameters_v013.jsonl"

REQUIRED_FIELDS = (
    "material",
    "manufacturer",
    "k_value_as_reported",
    "f_unit_as_reported",
    "b_unit_as_reported",
    "p_unit_as_reported",
    "alpha",
    "beta",
    "k_value_SI_per_m3_Hz_T",
    "f_min_hz",
    "f_max_hz",
    "b_max_t",
    "temp_c",
    "waveform",
    "source_url",
    "source_title",
    "source_page_or_table",
    "retrieved_at",
    "verification_status",
    "notes",
)
STRING_FIELDS = (
    "material",
    "manufacturer",
    "f_unit_as_reported",
    "b_unit_as_reported",
    "p_unit_as_reported",
    "waveform",
    "source_url",
    "source_title",
    "source_page_or_table",
    "retrieved_at",
    "verification_status",
    "notes",
)
NUMERIC_REQUIRED = ("alpha", "beta", "k_value_SI_per_m3_Hz_T", "temp_c")
NUMERIC_OR_NULL = ("k_value_as_reported", "f_min_hz", "f_max_hz", "b_max_t")
ALLOWED_STATUSES = frozenset(
    {
        "PRIMARY_DATASHEET_READ",
        "PRIMARY_MANUFACTURER_FILE_READ",
        "PRIMARY_MANUFACTURER_TOOL_READ",
        "SECONDARY_VERIFIED",
    }
)
# Scale factors to SI: Hz per frequency unit, T per flux-density unit,
# W/m^3 per power-density unit.
F_UNIT_SCALE = {"Hz": 1.0, "kHz": 1.0e3}
B_UNIT_SCALE = {"T": 1.0, "mT": 1.0e-3}
P_UNIT_SCALE = {"W/m^3": 1.0, "mW/cm^3": 1.0e3, "kW/m^3": 1.0e3}
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _reject_non_finite(token: str) -> None:
    raise ValueError(f"JSON constant {token!r} is not allowed (NaN/Infinity)")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _iter_numbers(value: Any):
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        yield float(value)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_numbers(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_numbers(item)


def _k_to_si(k: float, alpha: float, beta: float, f_unit: str, b_unit: str, p_unit: str) -> float:
    """Convert a reported k to the SI convention of ``analytical.core_loss``.

    Source convention:  P[p_unit] = k * f[f_unit]^alpha * B[b_unit]^beta.
    With f_scale (Hz per f_unit), b_scale (T per b_unit) and p_scale
    (W/m^3 per p_unit):

        P[W/m^3] = p_scale * k * (f_hz / f_scale)^alpha * (B_T / b_scale)^beta
                 = [k * p_scale * f_scale**(-alpha) * b_scale**(-beta)]
                   * f_hz**alpha * B_T**beta

    so ``k_SI = k * p_scale * f_scale**(-alpha) * b_scale**(-beta)``.
    """
    return (
        k
        * P_UNIT_SCALE[p_unit]
        * (F_UNIT_SCALE[f_unit] ** (-alpha))
        * (B_UNIT_SCALE[b_unit] ** (-beta))
    )


def _rel_close(observed: float, expected: float, rel_tol: float) -> bool:
    return (
        math.isfinite(observed)
        and math.isfinite(expected)
        and abs(observed - expected) <= rel_tol * max(abs(observed), abs(expected))
    )


def _load_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with DATASET_PATH.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line, parse_constant=_reject_non_finite)
            except Exception as exc:  # noqa: BLE001 - re-raised with line context
                raise AssertionError(f"line {line_no} is not strict JSON: {exc}") from exc
            if not isinstance(obj, dict):
                raise AssertionError(f"line {line_no} is not a JSON object")
            rows.append(obj)
    return rows


class TestCoreLossDataset(unittest.TestCase):
    rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        if not DATASET_PATH.is_file():
            raise AssertionError(f"dataset file missing: {DATASET_PATH}")
        cls.rows = _load_rows()
        if not cls.rows:
            raise unittest.SkipTest(
                "v013 dataset has 0 entries: no publicly verifiable Steinmetz parameters were read. "
                "Material parameters remain UNVERIFIED; synthetic entries must not be substituted."
            )

    def test_required_fields_types_and_finite_numbers(self) -> None:
        for index, row in enumerate(self.rows):
            record = row.get("record_id", f"row#{index}")
            with self.subTest(record=record):
                for field in REQUIRED_FIELDS:
                    self.assertIn(field, row, f"missing required field {field!r}")
                for field in STRING_FIELDS:
                    self.assertIsInstance(row[field], str, f"{field} must be a string")
                    self.assertTrue(row[field].strip(), f"{field} must be non-empty")
                for field in NUMERIC_REQUIRED:
                    self.assertTrue(_is_number(row[field]), f"{field} must be numeric, got {row[field]!r}")
                for field in NUMERIC_OR_NULL:
                    value = row[field]
                    self.assertTrue(
                        value is None or _is_number(value),
                        f"{field} must be numeric or null, got {value!r}",
                    )
                for value in _iter_numbers(row):
                    self.assertTrue(math.isfinite(value), f"non-finite number in row: {value!r}")

    def test_schema_values_and_source_provenance(self) -> None:
        for row in self.rows:
            record = row["record_id"]
            with self.subTest(record=record):
                self.assertEqual(row["waveform"], "sinusoidal")
                self.assertIn(row["verification_status"], ALLOWED_STATUSES)
                self.assertTrue(
                    row["source_url"].startswith("https://"),
                    f"source_url must be an https URL, got {row['source_url']!r}",
                )
                self.assertRegex(row["retrieved_at"], DATE_PATTERN)
                self.assertGreater(row["alpha"], 0.0)
                self.assertGreater(row["beta"], 0.0)
                self.assertGreater(row["k_value_SI_per_m3_Hz_T"], 0.0)
                self.assertGreaterEqual(row["temp_c"], -40.0)
                self.assertLessEqual(row["temp_c"], 200.0)
                self.assertIn(row["f_unit_as_reported"], F_UNIT_SCALE)
                self.assertIn(row["b_unit_as_reported"], B_UNIT_SCALE)
                self.assertIn(row["p_unit_as_reported"], P_UNIT_SCALE)
                if row["k_value_as_reported"] is not None:
                    self.assertGreater(row["k_value_as_reported"], 0.0)
                for field in ("f_min_hz", "f_max_hz"):
                    if row[field] is not None:
                        self.assertGreater(row[field], 0.0)
                if row["f_min_hz"] is not None and row["f_max_hz"] is not None:
                    self.assertLess(row["f_min_hz"], row["f_max_hz"])
                if row["b_max_t"] is not None:
                    self.assertGreater(row["b_max_t"], 0.0)
                    self.assertLessEqual(row["b_max_t"], 1.0)
                if row["beta"] < row["alpha"]:
                    # Such a row cannot be converted to iGSE k_i; the limitation must be stated.
                    self.assertIn("beta < alpha", row["notes"])
                if row["k_value_as_reported"] is None:
                    # k not printed by the source: the derivation must be recorded.
                    for field in (
                        "reference_f_hz",
                        "reference_b_t",
                        "reference_pv_kw_per_m3",
                        "k_value_derived_source_units",
                    ):
                        self.assertIn(field, row, f"derived-k row missing {field!r}")
                        self.assertTrue(_is_number(row[field]), f"{field} must be numeric")

    def test_record_ids_are_unique(self) -> None:
        ids = [row.get("record_id") for row in self.rows]
        self.assertTrue(all(isinstance(value, str) and value for value in ids), "every row needs a non-empty record_id")
        self.assertEqual(len(ids), len(set(ids)), "record_id values must be unique")

    # ------------------------------------------------------------------
    # Unit conversion: hand-worked samples
    # ------------------------------------------------------------------

    def test_k_to_si_hand_worked_examples(self) -> None:
        # (a) kHz / mT / kW/m^3, alpha=2, beta=3, k=1:
        #     k_SI = 1 * 1000 * 1000^-2 * (1e-3)^-3 = 1000 * 1e-6 * 1e9 = 1.0e6
        self.assertAlmostEqual(_k_to_si(1.0, 2.0, 3.0, "kHz", "mT", "kW/m^3"), 1.0e6, delta=1.0e-6)
        # Physical round trip at f = 100 kHz (1e5 Hz), B = 0.1 T:
        #     source: 1 * 100^2 * 100^3 = 1e10 kW/m^3 = 1e13 W/m^3
        #     SI:     1e6 * (1e5)^2 * 0.1^3 = 1e6 * 1e10 * 1e-3 = 1e13 W/m^3
        self.assertAlmostEqual(volumetric_loss_steinmetz(1.0e5, 0.1, 1.0e6, 2.0, 3.0), 1.0e13, delta=1.0e6)

        # (b) Hz / T / mW/cm^3, alpha=1.5, beta=2.5, k=2:
        #     1 mW/cm^3 = 1000 W/m^3, units of f and B already SI ->
        #     k_SI = 2 * 1000 = 2000
        self.assertAlmostEqual(_k_to_si(2.0, 1.5, 2.5, "Hz", "T", "mW/cm^3"), 2000.0, delta=1.0e-9)

        # (c) kHz / mT / kW/m^3, alpha=1.4, beta=2.8, k=3:
        #     k_SI = 3 * 1000 * 1000^-1.4 * (1e-3)^-2.8
        #          = 3 * 1000^(1 - 1.4 + 2.8) = 3 * 1000^2.4
        #     1000^2.4 = 10^7.2 = 1.5848931924611125e7 -> 4.754679577383337e7
        self.assertAlmostEqual(_k_to_si(3.0, 1.4, 2.8, "kHz", "mT", "kW/m^3"), 4.754679577383337e7, delta=1.0e-3)

        # (d) already SI -> identity
        self.assertEqual(_k_to_si(5.0, 1.7, 2.9, "Hz", "T", "W/m^3"), 5.0)

        # (e) TDK PC95 100 C constants (k=2.735e-8, alpha=1.903, beta=2.664):
        #     k_SI = 2.735e-8 * 1000^(1 + 2.664 - 1.903) = 2.735e-8 * 1000^1.761
        #     1000^1.761 = 10^5.283 = 1.91866...e5 -> 5.247559005733238e-3
        self.assertAlmostEqual(
            _k_to_si(2.735e-8, 1.903, 2.664, "kHz", "mT", "kW/m^3"),
            0.005247559005733238,
            delta=1.0e-12,
        )

    def test_k_si_matches_reported_units(self) -> None:
        for row in self.rows:
            record = row["record_id"]
            with self.subTest(record=record):
                k_si = row["k_value_SI_per_m3_Hz_T"]
                alpha, beta = row["alpha"], row["beta"]
                units = (
                    row["f_unit_as_reported"],
                    row["b_unit_as_reported"],
                    row["p_unit_as_reported"],
                )

                if "temperature_factor" in row:
                    # Ferroxcube convention: k_value_as_reported is the printed Cm of
                    # Pv[mW/cm^3] = Cm * f[Hz]^x * B[T]^y * (ct2*T^2 - ct1*T + ct0) / 1000.
                    # 1 mW/cm^3 = 1000 W/m^3 cancels the /1000, so
                    # k_SI(T) = Cm * (ct2*T^2 - ct1*T + ct0).
                    self.assertEqual(units, ("Hz", "T", "mW/cm^3"))
                    self.assertIsNotNone(row["k_value_as_reported"])
                    tf = row["temperature_factor"]
                    self.assertEqual(tf["model"], "ct2*T_c^2 - ct1*T_c + ct0")
                    t_c = row["temp_c"]
                    factor = tf["ct2"] * t_c * t_c - tf["ct1"] * t_c + tf["ct0"]
                    self.assertTrue(
                        _rel_close(factor, tf["value_at_temp_c"], 1e-9),
                        f"temperature factor {factor!r} != recorded {tf['value_at_temp_c']!r}",
                    )
                    expected = row["k_value_as_reported"] * factor
                    self.assertTrue(_rel_close(k_si, expected, 1e-9), f"k_SI {k_si!r} != Cm*tf(T) {expected!r}")
                    # Round trip through the classical Steinmetz function at f=100 kHz, B=0.1 T.
                    f_hz, b_t = 1.0e5, 0.1
                    expected_pv = row["k_value_as_reported"] * (f_hz**alpha) * (b_t**beta) * factor
                    pv = volumetric_loss_steinmetz(f_hz, b_t, k_si, alpha, beta)
                    self.assertTrue(_rel_close(pv, expected_pv, 1e-9))
                elif row["k_value_as_reported"] is not None:
                    # Generic source convention with a printed k.
                    expected = _k_to_si(row["k_value_as_reported"], alpha, beta, *units)
                    self.assertTrue(_rel_close(k_si, expected, 1e-9), f"k_SI {k_si!r} != converted {expected!r}")
                else:
                    # k not printed by the tool: checked from the recorded reference point.
                    self.assertEqual(units, ("kHz", "mT", "kW/m^3"))
                    f_khz = row["reference_f_hz"] / 1000.0
                    b_mt = row["reference_b_t"] * 1000.0
                    k_src = row["reference_pv_kw_per_m3"] / ((f_khz**alpha) * (b_mt**beta))
                    self.assertTrue(
                        _rel_close(row["k_value_derived_source_units"], k_src, 1e-12),
                        f"derived source-unit k {row['k_value_derived_source_units']!r} != {k_src!r}",
                    )
                    expected = _k_to_si(k_src, alpha, beta, "kHz", "mT", "kW/m^3")
                    self.assertTrue(_rel_close(k_si, expected, 1e-9), f"k_SI {k_si!r} != converted {expected!r}")
                    pv = volumetric_loss_steinmetz(
                        row["reference_f_hz"], row["reference_b_t"], k_si, alpha, beta
                    )
                    self.assertTrue(
                        _rel_close(pv, row["reference_pv_kw_per_m3"] * 1000.0, 1e-9),
                        "SI model at the reference point must reproduce P_vsin",
                    )

    def test_ferroxcube_3c90_temperature_factor_hand_worked(self) -> None:
        matches = [row for row in self.rows if row.get("record_id") == "ferroxcube_3c90_row7"]
        self.assertEqual(len(matches), 1, "expected exactly one ferroxcube_3c90_row7 record")
        row = matches[0]
        self.assertEqual(row["material"], "3C90")
        self.assertEqual(row["manufacturer"], "Ferroxcube")
        self.assertEqual(row["verification_status"], "PRIMARY_MANUFACTURER_FILE_READ")
        self.assertEqual(row["alpha"], 1.46)
        self.assertEqual(row["beta"], 2.75)
        # Hand calculation at T = 100 C:
        #     ct2*T^2 - ct1*T + ct0 = 0.000165*10000 - 0.031*100 + 2.45
        #                           = 1.65 - 3.10 + 2.45 = 1.0
        #     k_SI = Cm * factor = 3.2 * 1.0 = 3.2
        self.assertAlmostEqual(row["temperature_factor"]["value_at_temp_c"], 1.0, delta=1e-12)
        self.assertAlmostEqual(row["k_value_SI_per_m3_Hz_T"], 3.2, delta=1e-12)
        # Hand evaluation of Pv at 100 kHz, 200 mT, 100 C:
        #     Pv = 3.2 * (1e5)^1.46 * (0.2)^2.75 = 763804.946... W/m^3
        pv = volumetric_loss_steinmetz(1.0e5, 0.2, row["k_value_SI_per_m3_Hz_T"], row["alpha"], row["beta"])
        self.assertAlmostEqual(pv, 763804.9461517682, delta=1.0e-3)

    # ------------------------------------------------------------------
    # Usability with the L0 core-loss module
    # ------------------------------------------------------------------

    def _representative_point(self, row: dict[str, Any]) -> tuple[float, float]:
        if row.get("reference_f_hz") is not None:
            return float(row["reference_f_hz"]), float(row["reference_b_t"])
        if row["f_min_hz"] is not None and row["f_max_hz"] is not None:
            f_rep = math.sqrt(row["f_min_hz"] * row["f_max_hz"])
            b_rep = min(row["b_max_t"], 0.1) if row["b_max_t"] is not None else 0.1
            return f_rep, b_rep
        return 1.0e5, 0.1

    def test_rows_are_usable_by_core_loss_module(self) -> None:
        n_samples = 720
        for row in self.rows:
            record = row["record_id"]
            alpha, beta, k_si = row["alpha"], row["beta"], row["k_value_SI_per_m3_Hz_T"]
            f_rep, b_rep = self._representative_point(row)
            with self.subTest(record=record):
                pv = volumetric_loss_steinmetz(f_rep, b_rep, k_si, alpha, beta)
                self.assertGreater(pv, 0.0)
                self.assertTrue(math.isfinite(pv))
                if beta < alpha:
                    with self.assertRaises(ValueError):
                        steinmetz_k_to_igse_ki(k_si, alpha, beta)
                else:
                    k_i = steinmetz_k_to_igse_ki(k_si, alpha, beta)
                    self.assertGreater(k_i, 0.0)
                    self.assertTrue(math.isfinite(k_i))
                    period = 1.0 / f_rep
                    t_s = [i * period / n_samples for i in range(n_samples + 1)]
                    b_t = [b_rep * math.sin(2.0 * math.pi * i / n_samples) for i in range(n_samples + 1)]
                    pv_igse = igse_volumetric_loss(b_t, t_s, k_i, alpha, beta)
                    self.assertTrue(
                        _rel_close(pv_igse, pv, 1.0e-3),
                        f"iGSE on a pure sinusoid {pv_igse!r} vs classical {pv!r}",
                    )

    def test_target_materials_are_covered(self) -> None:
        materials = {row["material"] for row in self.rows}
        for expected in ("3C90", "3C95", "3F3", "N87", "PC95"):
            self.assertIn(expected, materials)


if __name__ == "__main__":
    unittest.main()
