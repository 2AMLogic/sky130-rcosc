"""Voltage/temperature sweep evaluation at the single nominal trim code."""

from __future__ import annotations

import json
import unittest

from harness import vtsweep
from harness.corners import build_grid, resolve_corners
from harness.oscmodel import SyntheticOscillator
from harness.trim import calibrate

TARGET_HZ = 16.0e6
TEMPERATURES_C = (-40.0, 25.0, 125.0)
SUPPLIES_V = (1.62, 1.8, 1.98)
MODEL = SyntheticOscillator(vdd_gain_per_v=0.02, temp_gain_per_c=-3e-5)


def grid():
    return build_grid(resolve_corners(["tt"]), TEMPERATURES_C, SUPPLIES_V)


def expected_error_pct(point, code):
    frequency = MODEL.frequency_hz(code, point.vdd, point.temp_c)
    return 100.0 * (frequency / TARGET_HZ - 1.0)


def recalibrated(point):
    """The best code for this point alone -- what a per-point recalibration would pick."""
    return min(
        range(32),
        key=lambda code: (abs(MODEL.frequency_hz(code, point.vdd, point.temp_c) - TARGET_HZ), code),
    )


class FixedCodeSweepTests(unittest.TestCase):
    def setUp(self):
        self.nominal_code = calibrate(MODEL.trim_sweep()).code
        self.points = grid()
        calls = []

        def measure(point, code):
            calls.append((point, code))
            return MODEL.frequency_hz(code, point.vdd, point.temp_c)

        self.measurements = vtsweep.collect_vt_sweep(self.points, measure, self.nominal_code)
        self.calls = calls

    def test_the_model_calibrates_to_the_expected_nominal_code(self):
        self.assertEqual(self.nominal_code, 10)

    def test_nominal_code_is_reused_for_every_point(self):
        self.assertEqual(len(self.points), 9)
        self.assertEqual([code for _, code in self.calls], [self.nominal_code] * 9)
        self.assertEqual([point for point, _ in self.calls], self.points)
        self.assertEqual([m.point for m in self.measurements], self.points)
        self.assertEqual({m.trim_code for m in self.measurements}, {self.nominal_code})

    def test_each_point_reports_its_signed_error(self):
        report = vtsweep.evaluate_vt_sweep(self.measurements, nominal_code=self.nominal_code)
        self.assertEqual(len(report.points), 9)
        for error, measurement in zip(report.points, self.measurements):
            with self.subTest(point=measurement.point.corner_id):
                self.assertEqual(error.corner, "tt")
                self.assertEqual(
                    (error.temp_c, error.vdd), (measurement.point.temp_c, measurement.point.vdd)
                )
                self.assertEqual(error.trim_code, self.nominal_code)
                self.assertAlmostEqual(
                    error.error_pct,
                    expected_error_pct(measurement.point, self.nominal_code),
                    places=9,
                )
        nominal = [e for e in report.points if e.temp_c == 25.0 and e.vdd == 1.8]
        self.assertAlmostEqual(nominal[0].error_pct, 0.0, places=12)
        cold_fast = [e for e in report.points if e.temp_c == -40.0 and e.vdd == 1.98][0]
        self.assertAlmostEqual(cold_fast.error_pct, 0.555702, places=9)

    def test_worst_absolute_error_is_reported(self):
        report = vtsweep.evaluate_vt_sweep(self.measurements, nominal_code=self.nominal_code)
        self.assertEqual((report.worst.temp_c, report.worst.vdd), (125.0, 1.62))
        self.assertAlmostEqual(report.worst.error_pct, -0.65892, places=9)
        self.assertAlmostEqual(report.worst_abs_error_pct, 0.65892, places=9)
        self.assertAlmostEqual(
            report.worst_abs_error_pct, max(abs(e.error_pct) for e in report.points), places=12
        )


class RecalibrationControlTests(unittest.TestCase):
    def setUp(self):
        self.nominal_code = calibrate(MODEL.trim_sweep()).code
        self.recalibrated = [
            vtsweep.SweepMeasurement(
                point,
                recalibrated(point),
                MODEL.frequency_hz(recalibrated(point), point.vdd, point.temp_c),
            )
            for point in grid()
        ]

    def test_per_point_recalibration_moves_the_code_and_is_refused(self):
        moved = {m.trim_code for m in self.recalibrated}
        self.assertIn(self.nominal_code, moved)
        self.assertTrue(moved - {self.nominal_code})
        with self.assertRaises(vtsweep.TrimCodeMismatch) as caught:
            vtsweep.evaluate_vt_sweep(self.recalibrated, nominal_code=self.nominal_code)
        self.assertIn("tt_125c_1.62v", str(caught.exception))

    def test_recalibrated_frequencies_cannot_reproduce_the_known_offsets(self):
        honest = vtsweep.evaluate_vt_sweep(
            [
                vtsweep.SweepMeasurement(
                    m.point,
                    self.nominal_code,
                    MODEL.frequency_hz(self.nominal_code, m.point.vdd, m.point.temp_c),
                )
                for m in self.recalibrated
            ],
            nominal_code=self.nominal_code,
        )
        recalculated_worst = max(
            abs(100.0 * (m.frequency_hz / TARGET_HZ - 1.0)) for m in self.recalibrated
        )
        self.assertLess(recalculated_worst, 0.13)
        self.assertAlmostEqual(honest.worst_abs_error_pct, 0.65892, places=9)
        self.assertGreater(honest.worst_abs_error_pct, 5.0 * recalculated_worst)


class LimitTests(unittest.TestCase):
    def setUp(self):
        code = calibrate(MODEL.trim_sweep()).code
        self.measurements = [
            vtsweep.SweepMeasurement(p, code, MODEL.frequency_hz(code, p.vdd, p.temp_c))
            for p in grid()
        ]

    def test_limit_is_applied_to_the_worst_absolute_error(self):
        self.assertTrue(
            vtsweep.evaluate_vt_sweep(
                self.measurements, nominal_code=10, limit_pct=2.5
            ).within_limit
        )
        self.assertFalse(
            vtsweep.evaluate_vt_sweep(
                self.measurements, nominal_code=10, limit_pct=0.5
            ).within_limit
        )
        self.assertIsNone(
            vtsweep.evaluate_vt_sweep(self.measurements, nominal_code=10).within_limit
        )

    def test_report_serialises_to_json(self):
        report = vtsweep.evaluate_vt_sweep(self.measurements, nominal_code=10, limit_pct=2.5)
        json.loads(json.dumps(report.as_dict()))
        self.assertEqual(len(report.as_dict()["points"]), 9)


class ValidationTests(unittest.TestCase):
    def test_empty_and_duplicate_sweeps_are_refused(self):
        with self.assertRaises(ValueError):
            vtsweep.evaluate_vt_sweep([], nominal_code=0)
        point = grid()[0]
        duplicate = [vtsweep.SweepMeasurement(point, 0, 16e6)] * 2
        with self.assertRaises(ValueError):
            vtsweep.evaluate_vt_sweep(duplicate, nominal_code=0)

    def test_measurements_must_carry_a_positive_finite_frequency_and_code(self):
        point = grid()[0]
        for code, frequency in ((0, 0.0), (0, float("nan")), (-1, 16e6), (True, 16e6)):
            with self.subTest(code=code, frequency=frequency), self.assertRaises(ValueError):
                vtsweep.SweepMeasurement(point, code, frequency)

    def test_measure_callable_receives_every_point_once(self):
        points = grid()
        seen = []
        vtsweep.collect_vt_sweep(points, lambda point, code: seen.append(point) or 16e6, 3)
        self.assertEqual(seen, points)
