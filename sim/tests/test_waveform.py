"""CLK_OUT waveform extraction on synthetic oscillator traces."""

from __future__ import annotations

import json
import math
import unittest

from harness import waveform
from harness.oscmodel import SyntheticOscillator

TARGET_HZ = 16.0e6
PERIOD_S = 1.0 / TARGET_HZ


CALIBRATED_CODE = 10


def measured(
    *,
    cycles=40,
    vdd=1.8,
    en_rise_s=0.0,
    start_delay_s=None,
    samples_per_cycle=40,
    exact_corners=True,
    edge_time_s=None,
    **model,
) -> waveform.WaveformMeasurement:
    """Measure one synthetic trace of the calibrated code; ``model`` kwargs
    plant faults on the oscillator."""
    trace = SyntheticOscillator(**model).trace(
        CALIBRATED_CODE,
        cycles=cycles,
        vdd=vdd,
        en_rise_s=en_rise_s,
        start_delay_s=start_delay_s,
        samples_per_cycle=samples_per_cycle,
        exact_corners=exact_corners,
        edge_time_s=edge_time_s,
    )
    return waveform.measure_waveform(trace)


class CrossingTests(unittest.TestCase):
    def test_crossings_are_linearly_interpolated_at_the_level(self):
        up = waveform.Trace(time=(0.0, 1.0, 2.0, 3.0), value=(0.0, 0.0, 1.0, 1.0), vdd=1.0)
        self.assertEqual(waveform.crossings(up, "rising"), [1.5])
        self.assertEqual(waveform.crossings(up, "falling"), [])
        self.assertEqual(waveform.crossings(up, "rising", level=0.25), [1.25])
        down = waveform.Trace(time=(0.0, 1.0, 2.0, 3.0), value=(1.0, 1.0, 0.0, 0.0), vdd=1.0)
        self.assertEqual(waveform.crossings(down, "falling"), [1.5])

    def test_crossing_direction_is_validated(self):
        trace = waveform.Trace(time=(0.0, 1.0), value=(0.0, 1.0), vdd=1.0)
        with self.assertRaises(ValueError):
            waveform.crossings(trace, "sideways")


class TraceValidationTests(unittest.TestCase):
    def test_unusable_samples_are_refused(self):
        good = {"time": (0.0, 1.0, 2.0), "value": (0.0, 1.0, 0.0), "vdd": 1.0}
        for broken in (
            {"time": (0.0, 0.0, 1.0)},
            {"time": (0.0, 1.0, 2.0), "value": (0.0, 1.0)},
            {"time": (0.0, math.nan, 2.0)},
            {"value": (0.0, math.inf, 0.0)},
            {"time": (0.0,), "value": (0.0,)},
            {"vdd": 0.0},
            {"en_rise_s": math.nan},
        ):
            with self.subTest(broken=broken), self.assertRaises(waveform.TraceError):
                waveform.Trace(**{**good, **broken})


class MeasurementWindowTests(unittest.TestCase):
    def test_measurement_window_arguments_are_validated(self):
        for bad in ({"band": 0.0}, {"band": 1.0}, {"min_cycles": 1}, {"stall_factor": 1.0}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                waveform.measure_waveform(SyntheticOscillator().trace(), **bad)


class PeriodTests(unittest.TestCase):
    def test_complete_periods_run_between_like_direction_crossings(self):
        measurement = measured(cycles=40)
        self.assertEqual(len(measurement.periods_s), 39)
        for period in measurement.periods_s:
            self.assertAlmostEqual(period, PERIOD_S, delta=PERIOD_S * 1e-9)
        self.assertAlmostEqual(measurement.mean_period_s, PERIOD_S, delta=PERIOD_S * 1e-9)

    def test_frequency_is_the_reciprocal_of_the_mean_steady_state_period(self):
        self.assertAlmostEqual(measured().frequency_hz, TARGET_HZ, delta=1e-3)

    def test_crossing_level_is_half_the_point_supply(self):
        for vdd in (1.62, 1.8, 1.98):
            with self.subTest(vdd=vdd):
                measurement = measured(vdd=vdd)
                self.assertAlmostEqual(measurement.frequency_hz, TARGET_HZ, delta=1e-3)
                self.assertAlmostEqual(measurement.duty_cycle, 0.5, delta=1e-9)

    def test_plain_grid_sampling_bounds_the_crossing_error_to_one_sample_step(self):
        samples = 40
        model = SyntheticOscillator(period_deviation=(0.004, -0.004))
        trace = model.trace(
            CALIBRATED_CODE,
            cycles=40,
            samples_per_cycle=samples,
            exact_corners=False,
            edge_time_s=PERIOD_S / 200,
        )
        step = PERIOD_S / samples
        truth = model.cycle_periods(CALIBRATED_CODE, count=39)
        measurement = waveform.measure_waveform(trace)
        self.assertTrue(measurement.startup.ok, measurement.startup.reason)
        self.assertEqual(len(measurement.periods_s), len(truth))
        for measured_period, true_period in zip(measurement.periods_s, truth):
            self.assertLessEqual(abs(measured_period - true_period), step)
        self.assertLess(
            abs(measurement.frequency_hz * math.fsum(truth) / len(truth) - 1.0),
            step / math.fsum(truth),
        )

    def test_drift_is_the_signed_percent_from_target(self):
        self.assertAlmostEqual(
            measured(base_frequency_hz=16.56e6).drift_pct(TARGET_HZ), 1.0, places=9
        )
        self.assertAlmostEqual(
            measured(base_frequency_hz=16.24e6).drift_pct(TARGET_HZ), -1.0, places=9
        )


class DutyCycleTests(unittest.TestCase):
    def test_duty_cycle_is_high_time_over_complete_periods(self):
        self.assertAlmostEqual(measured(duty_cycle=0.55).duty_cycle, 0.55, delta=1e-9)
        self.assertAlmostEqual(measured(duty_cycle=0.37).duty_cycle, 0.37, delta=1e-9)

    def test_asymmetric_duty_trace_fails_the_acceptance_window(self):
        measurement = measured(duty_cycle=0.55)
        verdict = waveform.evaluate_waveform(
            measurement, waveform.WaveformLimits(duty_window=(0.48, 0.52))
        )
        self.assertFalse(verdict.passed)
        self.assertEqual(verdict.failures, ("duty_cycle",))


class StartupTests(unittest.TestCase):
    def test_startup_time_ends_with_the_first_sustained_cycle(self):
        measurement = measured(en_rise_s=20e-9, start_delay_s=10e-9)
        self.assertTrue(measurement.startup.ok)
        self.assertAlmostEqual(measurement.startup.time_s, 10e-9 + PERIOD_S, delta=1e-15)

    def test_startup_skips_cycles_outside_the_band(self):
        measurement = measured(startup_cycles=3, startup_stretch=0.30, start_delay_s=5e-9)
        self.assertTrue(measurement.startup.ok)
        self.assertAlmostEqual(measurement.startup.time_s, 5e-9 + 4.6 * PERIOD_S, delta=1e-14)
        self.assertEqual(len(measurement.periods_s), 36)
        self.assertAlmostEqual(measurement.frequency_hz, TARGET_HZ, delta=1e-3)

    def test_trace_that_never_starts_reports_startup_failure(self):
        measurement = measured(stall_after_cycles=0)
        self.assertFalse(measurement.startup.ok)
        self.assertIsNone(measurement.startup.time_s)
        self.assertIn("never crossed", measurement.startup.reason)
        self.assertIsNone(measurement.frequency_hz)
        self.assertEqual(measurement.periods_s, ())

    def test_trace_that_stalls_before_steady_state_reports_startup_failure(self):
        measurement = measured(stall_after_cycles=3)
        self.assertFalse(measurement.startup.ok)
        self.assertIn("only 2 cycle(s)", measurement.startup.reason)
        self.assertIsNone(measurement.frequency_hz)
        self.assertIsNone(measurement.duty_cycle)

    def test_trace_that_stops_toggling_reports_startup_failure(self):
        measurement = measured(stall_after_cycles=20, cycles=60)
        self.assertFalse(measurement.startup.ok)
        self.assertIn("stopped toggling", measurement.startup.reason)
        self.assertIsNone(measurement.frequency_hz)

    def test_trace_without_en_edge_reports_startup_unmeasurable(self):
        measurement = measured(en_rise_s=None)
        self.assertFalse(measurement.startup.ok)
        self.assertIn("no EN rising edge", measurement.startup.reason)
        self.assertAlmostEqual(measurement.frequency_hz, TARGET_HZ, delta=1e-3)


class JitterTests(unittest.TestCase):
    def test_period_jitter_is_the_rms_deviation_about_the_mean(self):
        model = SyntheticOscillator(period_deviation=(0.002, -0.002, 0.004, -0.004))
        measurement = waveform.measure_waveform(model.trace(CALIBRATED_CODE, cycles=41))
        periods = model.cycle_periods(CALIBRATED_CODE, count=40)
        mean = math.fsum(periods) / len(periods)
        expected = math.sqrt(math.fsum((p - mean) ** 2 for p in periods) / len(periods))
        self.assertAlmostEqual(measurement.jitter_rms_s, expected, delta=expected * 1e-9)
        self.assertAlmostEqual(
            measurement.jitter_rms_s, PERIOD_S * math.sqrt(1e-5), delta=PERIOD_S * 1e-9
        )
        diffs = [b - a for a, b in zip(periods, periods[1:])]
        expected_c2c = math.sqrt(math.fsum(d * d for d in diffs) / len(diffs))
        self.assertAlmostEqual(
            measurement.cycle_to_cycle_rms_s, expected_c2c, delta=expected_c2c * 1e-9
        )

    def test_constant_period_trace_has_zero_jitter(self):
        measurement = measured()
        self.assertLess(measurement.jitter_rms_s, PERIOD_S * 1e-12)
        self.assertLess(measurement.cycle_to_cycle_rms_s, PERIOD_S * 1e-12)


class AcceptanceTests(unittest.TestCase):
    def test_nominal_trace_passes_the_draft_acceptance_limits(self):
        verdict = waveform.evaluate_waveform(
            measured(), waveform.WaveformLimits(drift_limit_pct=0.5)
        )
        self.assertTrue(verdict.passed)
        self.assertEqual(verdict.failures, ())

    def test_limit_violations_are_named(self):
        model = SyntheticOscillator(startup_cycles=60, startup_stretch=0.3)
        verdict = waveform.evaluate_waveform(
            waveform.measure_waveform(model.trace(cycles=100)),
            waveform.WaveformLimits(startup_max_s=1e-6),
        )
        self.assertEqual(verdict.failures, ("startup",))
        fast = measured(base_frequency_hz=16.56e6)
        verdict = waveform.evaluate_waveform(fast, waveform.WaveformLimits(drift_limit_pct=0.5))
        self.assertEqual(verdict.failures, ("frequency_drift",))
        stalled = waveform.evaluate_waveform(
            measured(stall_after_cycles=0), waveform.WaveformLimits()
        )
        self.assertEqual(stalled.failures, ("startup", "duty_cycle"))

    def test_measurement_serialises_to_json(self):
        for measurement in (measured(), measured(stall_after_cycles=0)):
            json.loads(json.dumps(measurement.as_dict()))
