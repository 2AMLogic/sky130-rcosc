"""The synthetic behavioural oscillator the hermetic fixtures are built from."""

from __future__ import annotations

import unittest

from harness import oscmodel
from harness.corners import CORNERS, PvtPoint
from harness.waveform import Trace, crossings

PERIOD_S = 1.0 / 16.0e6


class FrequencyTests(unittest.TestCase):
    def test_frequency_follows_code_supply_and_temperature(self):
        model = oscmodel.SyntheticOscillator(vdd_gain_per_v=0.02, temp_gain_per_c=-3e-5)
        self.assertAlmostEqual(model.frequency_hz(10), 16.0e6, places=3)
        self.assertAlmostEqual(
            model.frequency_hz(10, 1.62, 125.0), 16.0e6 * 0.9964 * 0.997, places=3
        )
        self.assertAlmostEqual(model.frequency_hz(0), 16.4e6, places=3)

    def test_trim_sweep_covers_every_code_at_the_point(self):
        point = PvtPoint(CORNERS["ss"], -40.0, 1.62)
        sweep = oscmodel.SyntheticOscillator(trim_bits=4).trim_sweep(point)
        self.assertIs(sweep.point, point)
        self.assertEqual(len(sweep.frequencies_hz), 16)
        self.assertEqual(
            sweep.frequencies_hz,
            tuple(
                oscmodel.SyntheticOscillator(trim_bits=4).frequency_hz(c, 1.62, -40.0)
                for c in range(16)
            ),
        )
        self.assertIs(oscmodel.SyntheticOscillator().trim_sweep().point.corner, CORNERS["tt"])


class CycleTests(unittest.TestCase):
    def test_cycle_periods_carry_startup_stretch_and_jitter(self):
        model = oscmodel.SyntheticOscillator(
            startup_cycles=2, startup_stretch=0.4, period_deviation=(0.01, -0.01)
        )
        periods = model.cycle_periods(10, count=5)
        self.assertAlmostEqual(periods[0], PERIOD_S * 1.4 * 1.01, delta=PERIOD_S * 1e-12)
        self.assertAlmostEqual(periods[1], PERIOD_S * 1.2 * 0.99, delta=PERIOD_S * 1e-12)
        self.assertAlmostEqual(periods[2], PERIOD_S * 1.01, delta=PERIOD_S * 1e-12)
        self.assertAlmostEqual(periods[4], PERIOD_S * 1.01, delta=PERIOD_S * 1e-12)


class TraceTests(unittest.TestCase):
    def test_trace_edges_sit_on_the_declared_period(self):
        trace = oscmodel.SyntheticOscillator().trace(
            10, cycles=12, en_rise_s=1e-9, start_delay_s=2e-9
        )
        self.assertIsInstance(trace, Trace)
        self.assertEqual(trace.vdd, 1.8)
        self.assertEqual(trace.en_rise_s, 1e-9)
        rises = crossings(trace, "rising", trace.vdd / 2)
        self.assertEqual(len(rises), 12)
        self.assertAlmostEqual(rises[0], 3e-9, delta=1e-18)
        for earlier, later in zip(rises, rises[1:]):
            self.assertAlmostEqual(later - earlier, PERIOD_S, delta=PERIOD_S * 1e-9)
        self.assertGreaterEqual(min(trace.value), 0.0)
        self.assertLessEqual(max(trace.value), 1.8)

    def test_trace_samples_every_edge_corner_unless_asked_for_a_plain_grid(self):
        exact = oscmodel.SyntheticOscillator().trace(10, cycles=12, samples_per_cycle=20)
        plain = oscmodel.SyntheticOscillator().trace(
            10, cycles=12, samples_per_cycle=20, exact_corners=False
        )
        self.assertEqual(len(exact.time), len(plain.time) + 12 * 4)
        self.assertEqual(len(plain.time), 13 * 20 + 1)

    def test_stalled_model_emits_only_the_cycles_before_the_stall(self):
        trace = oscmodel.SyntheticOscillator(stall_after_cycles=4).trace(10, cycles=12)
        self.assertEqual(len(crossings(trace, "rising", trace.vdd / 2)), 4)
        self.assertEqual(trace.value[-1], 0.0)

    def test_impossible_geometries_are_refused(self):
        with self.assertRaises(ValueError):
            oscmodel.SyntheticOscillator(duty_cycle=0.5).trace(10, edge_time_s=PERIOD_S)
        with self.assertRaises(ValueError):
            oscmodel.SyntheticOscillator().trace(10, en_rise_s=0.0, start_delay_s=0.0)
        with self.assertRaises(ValueError):
            oscmodel.SyntheticOscillator(period_deviation=(1.5,)).trace(10)
        with self.assertRaises(ValueError):
            oscmodel.SyntheticOscillator().trace(10, samples_per_cycle=0)
