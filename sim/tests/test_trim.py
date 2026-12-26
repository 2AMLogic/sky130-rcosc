"""One-point digital trim calibration at the nominal (25 °C, 1.80 V) point."""

from __future__ import annotations

import json
import unittest

from harness import trim
from harness.corners import CORNERS, PvtPoint

TARGET_HZ = 16.0e6
CODES = 32


def sweep(frequencies, temp_c=25.0, vdd=1.8) -> trim.TrimSweep:
    return trim.TrimSweep(
        point=PvtPoint(CORNERS["tt"], temp_c, vdd), frequencies_hz=tuple(frequencies)
    )


def ramp(code_zero_hz, step_hz, codes=CODES):
    return sweep(code_zero_hz + step_hz * code for code in range(codes))


def planted(frequencies, code, frequency) -> list[float]:
    frequencies = list(frequencies)
    frequencies[code] = frequency
    return frequencies


class MonotonicityTests(unittest.TestCase):
    def test_strict_sweeps_are_recognised_in_either_direction(self):
        for step, direction in ((-40e3, "decreasing"), (40e3, "increasing")):
            with self.subTest(direction=direction):
                result = trim.check_monotonicity(ramp(16e6, step))
                self.assertTrue(result.strict)
                self.assertEqual(result.direction, direction)
                self.assertEqual(result.violations, ())

    def test_every_adjacent_pair_is_checked(self):
        frequencies = ramp(16.4e6, -40e3).frequencies_hz
        for code in range(CODES - 1):
            with self.subTest(code=code):
                broken = trim.check_monotonicity(
                    sweep(planted(frequencies, code + 1, frequencies[code] + 5e3))
                )
                self.assertFalse(broken.strict)
                self.assertEqual(
                    [(v.low_code, v.high_code) for v in broken.violations], [(code, code + 1)]
                )

    def test_a_plateau_is_not_strict(self):
        frequencies = ramp(16.4e6, -40e3).frequencies_hz
        result = trim.check_monotonicity(sweep(planted(frequencies, 7, frequencies[6])))
        self.assertFalse(result.strict)
        self.assertEqual([(v.low_code, v.high_code) for v in result.violations], [(6, 7)])

    def test_a_flat_sweep_has_no_direction(self):
        result = trim.check_monotonicity(sweep([16e6] * CODES))
        self.assertFalse(result.strict)
        self.assertIsNone(result.direction)
        self.assertEqual(len(result.violations), CODES - 1)


class CalibrationTests(unittest.TestCase):
    def test_interior_code_is_returned_unclipped(self):
        result = trim.calibrate(ramp(16.4e6, -40e3), TARGET_HZ)
        self.assertEqual(result.code, 10)
        self.assertAlmostEqual(result.frequency_hz, TARGET_HZ, places=3)
        self.assertAlmostEqual(result.error_hz, 0.0, places=3)
        self.assertAlmostEqual(result.error_pct, 0.0, places=12)
        self.assertFalse(result.clipped)
        self.assertIsNone(result.clip_end)
        self.assertTrue(result.monotonicity.strict)
        self.assertEqual(
            (result.bracket.low_code, result.bracket.high_code, result.bracket.inside),
            (10, 11, True),
        )
        self.assertEqual((result.bits, result.margin_codes), (5, 10))

    def test_closest_measured_code_wins_between_bracket_ends(self):
        low = trim.calibrate(ramp(16.4e6, -40e3), 16.03e6)
        self.assertEqual((low.code, low.bracket.low_code, low.bracket.high_code), (9, 9, 10))
        self.assertAlmostEqual(low.error_hz, 10e3, places=3)
        self.assertAlmostEqual(low.error_pct, 100.0 * 10e3 / 16.03e6, places=9)
        high = trim.calibrate(ramp(16.4e6, -40e3), 16.01e6)
        self.assertEqual(high.code, 10)
        self.assertAlmostEqual(high.error_hz, -10e3, places=3)

    def test_increasing_sweep_calibrates(self):
        result = trim.calibrate(ramp(15.8e6, 40e3), TARGET_HZ)
        self.assertEqual(result.code, 5)
        self.assertEqual(result.monotonicity.direction, "increasing")
        self.assertFalse(result.clipped)
        self.assertEqual((result.bracket.low_code, result.bracket.high_code), (5, 6))

    def test_non_monotone_step_is_refused_before_the_search(self):
        frequencies = ramp(16.4e6, -40e3).frequencies_hz
        broken = sweep(planted(frequencies, 7, frequencies[6] + 5e3))
        with self.assertRaises(trim.NonMonotoneTrim) as caught:
            trim.calibrate(broken, TARGET_HZ)
        self.assertRegex(str(caught.exception), r"code 6 -> 7")
        with self.assertRaises(trim.NonMonotoneTrim):
            trim.bracket(broken, TARGET_HZ)

    def test_clipping_at_the_low_end_is_flagged(self):
        for step in (-40e3, 40e3):
            with self.subTest(step=step):
                result = trim.calibrate(ramp(16.2e6 if step > 0 else 15.6e6, step), TARGET_HZ)
                self.assertEqual(result.code, 0)
                self.assertTrue(result.clipped)
                self.assertEqual(result.clip_end, "low")
                self.assertFalse(result.bracket.inside)
                self.assertEqual((result.bracket.low_code, result.bracket.high_code), (0, 1))
                self.assertEqual(result.margin_codes, 0)

    def test_clipping_at_the_high_end_is_flagged(self):
        for step, code_zero in ((-40e3, 17.3e6), (40e3, 14.6e6)):
            with self.subTest(step=step):
                result = trim.calibrate(ramp(code_zero, step), TARGET_HZ)
                self.assertEqual(result.code, CODES - 1)
                self.assertTrue(result.clipped)
                self.assertEqual(result.clip_end, "high")
                self.assertFalse(result.bracket.inside)
                self.assertEqual(
                    (result.bracket.low_code, result.bracket.high_code), (CODES - 2, CODES - 1)
                )

    def test_end_code_is_flagged_even_with_the_target_inside_the_bracket(self):
        result = trim.calibrate(ramp(16.01e6, -40e3), TARGET_HZ)
        self.assertEqual(result.code, 0)
        self.assertTrue(result.bracket.inside)
        self.assertTrue(result.clipped)
        self.assertEqual(result.clip_end, "low")

    def test_signed_error_is_reported_for_a_clipped_result(self):
        low = trim.calibrate(ramp(15.6e6, -40e3), TARGET_HZ)
        self.assertAlmostEqual(low.error_hz, -400e3, places=3)
        self.assertAlmostEqual(low.error_pct, -2.5, places=9)
        high = trim.calibrate(ramp(17.3e6, -40e3), TARGET_HZ)
        self.assertAlmostEqual(high.error_hz, 60e3, places=3)
        self.assertAlmostEqual(high.error_pct, 0.375, places=9)

    def test_bits_follow_the_code_count(self):
        self.assertEqual(trim.calibrate(ramp(16.4e6, -40e3, codes=64), TARGET_HZ).bits, 6)
        self.assertEqual(trim.calibrate(ramp(16.4e6, -40e3, codes=64), TARGET_HZ).code, 10)

    def test_result_serialises_to_json(self):
        json.loads(json.dumps(trim.calibrate(ramp(16.4e6, -40e3), TARGET_HZ).as_dict()))


class SweepValidationTests(unittest.TestCase):
    def test_code_count_must_be_a_power_of_two_of_at_least_two(self):
        for frequencies in ((), (16e6,), (16e6, 15.9e6, 15.8e6)):
            with self.subTest(count=len(frequencies)), self.assertRaises(trim.TrimSweepError):
                sweep(frequencies)

    def test_frequencies_must_be_finite_and_positive(self):
        good = ramp(16.4e6, -40e3).frequencies_hz
        for bad in (0.0, -1.0, float("nan"), float("inf")):
            with self.subTest(bad=bad), self.assertRaises(trim.TrimSweepError):
                sweep(planted(good, 4, bad))

    def test_sweep_must_be_taken_at_the_calibration_point(self):
        for point in ({"temp_c": 27.0}, {"vdd": 1.62}):
            with self.subTest(point=point), self.assertRaises(trim.TrimSweepError):
                trim.calibrate(sweep(ramp(16.4e6, -40e3).frequencies_hz, **point), TARGET_HZ)
        relaxed = trim.calibrate(
            sweep(ramp(16.4e6, -40e3).frequencies_hz, temp_c=27.0), TARGET_HZ, temp_c=27.0
        )
        self.assertEqual(relaxed.code, 10)

    def test_a_non_finite_point_is_refused_on_either_side(self):
        frequencies = ramp(16.4e6, -40e3).frequencies_hz
        for bad in (float("nan"), float("inf")):
            for field in ("temp_c", "vdd"):
                given = {field: bad}
                for side, sweep_kwargs, calibrate_kwargs in (
                    ("argument", {}, given),
                    ("sweep", given, {}),
                    ("both", given, given),
                ):
                    with self.subTest(bad=bad, field=field, side=side), self.assertRaises(
                        trim.TrimSweepError
                    ):
                        trim.calibrate(
                            sweep(frequencies, **sweep_kwargs), TARGET_HZ, **calibrate_kwargs
                        )

    def test_target_must_be_a_positive_frequency(self):
        for target in (0.0, -16e6, float("nan")):
            with self.subTest(target=target), self.assertRaises(ValueError):
                trim.calibrate(ramp(16.4e6, -40e3), target)
