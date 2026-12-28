"""Hermetic tests of the R11 noise stimulus and its estimator on synthetic
noise (issue #31). No PDK and no ngspice; the sample and estimator tests need
numpy (CI installs it)."""

from __future__ import annotations

import json
import math
import unittest

from harness import noisebench as nb
from harness import noisestim as ns
from harness.pdk import REPO_ROOT, SIM_DIR

try:
    import numpy as np
except ImportError:  # pragma: no cover - environment dependent
    np = None

needs_numpy = unittest.skipIf(np is None, "numpy not installed (sim/requirements-noise.txt)")

T0, RATIO, STAGES = 2.5e-10, 2, 24
INTERVALS = ns.stage_intervals(T0, RATIO, STAGES)
FREQS = ns.log_frequencies(390.625, 2.5e8, 1)
FIT_FREQS = ns.log_frequencies(390.625, 2.5e8, 4)


def source(name, white, flicker, ef=1.0, stream=None, gain=1.0):
    variances = ns.fit_variances(white, flicker, ef, INTERVALS, FIT_FREQS)
    return ns.Source(name, stream or name, variances, white, flicker, ef, gain)


class StageDesignTest(unittest.TestCase):
    def test_band_edges_are_analysis_frequencies(self):
        self.assertEqual((FIT_FREQS[0], FIT_FREQS[-1]), (390.625, 2.5e8))

    def test_fit_holds_density_across_the_band(self):
        dense = ns.log_frequencies(390.625, 2.5e8, 17)
        for white, flicker, ef in ((1e-23, 0, 1), (0, 1e-18, 1), (1e-24, 1e-19, 0.85),
                                   (1e-24, 1e-17, 1.2)):
            v = ns.fit_variances(white, flicker, ef, INTERVALS, FIT_FREQS)
            self.assertTrue(all(x >= 0 for x in v))
            self.assertLess(ns.fit_error(v, INTERVALS, white, flicker, ef, dense), 0.05)

    def test_empty_target_is_refused(self):
        with self.assertRaises(ValueError):
            ns.fit_variances(0, 0, 1, INTERVALS, FIT_FREQS)


class VerdictTest(unittest.TestCase):
    def test_straddling_intervals_are_unresolved(self):
        self.assertEqual(ns.density_verdict(0.9, 1.1), ns.PASS)
        self.assertEqual(ns.density_verdict(1.1, 1.25), ns.UNRESOLVED)
        self.assertEqual(ns.density_verdict(1.25, 1.4), ns.FAIL)
        self.assertEqual(ns.coherency_verdict(0.1, 0.05), ns.PASS)
        self.assertEqual(ns.coherency_verdict(0.18, 0.05), ns.UNRESOLVED)
        self.assertEqual(ns.coherency_verdict(0.9, 0.05), ns.FAIL)

    def test_intervals_narrow_with_records_and_widen_with_splitting(self):
        width = lambda k, a: (lambda lo, hi: hi - lo)(*ns.density_interval(1.0, k, a))
        self.assertLess(width(8192, 1e-6), width(1024, 1e-6))
        self.assertLess(width(1024, 1e-2), width(1024, 1e-6))
        self.assertLess(ns.coherency_halfwidth(8192, 1e-6), ns.coherency_halfwidth(1024, 1e-6))

    def test_every_interval_is_counted(self):
        self.assertEqual(ns.interval_count(3, 10), 10 * (3 + 3))


class InventoryTest(unittest.TestCase):
    def test_plan_accounts_for_every_device_of_the_netlist(self):
        plan = json.loads((SIM_DIR / "noise-stimulus" / "plan.json").read_text())
        devices = nb.parse_devices((REPO_ROOT / plan["dut"]["path"]).read_text())
        names, left = nb.inventory(devices, plan["included"], plan["point"]["trim_code"])
        self.assertEqual(len(names) + sum(map(len, left.values())), len(devices))
        self.assertNotIn("other", left)
        self.assertEqual(len(names), 88)
        self.assertIn(f"trim transmission gate that is off at code {plan['point']['trim_code']}", left)
        self.assertEqual(nb.terminals(devices["XM_cmp_h_in_l"]), ("cmp_h_dl", "cmp_h_src"))
        self.assertEqual(nb.terminals(devices["XR_tim"]), ("CAP", "DRV"))

    def test_bias_cells_cover_a_fast_edge_between_solver_points(self):
        dev = {"kind": "M", "nodes": ["d", "g", "0", "0"]}
        volts = {"d": [0.9, 0.9], "g": [0.0, 1.8], "0": [0.0, 0.0]}
        cells = nb.bias_cells(dev, [0.0, 1e-9], volts, 0.01)
        gates = {round(k[1], 2) for k in cells}
        self.assertGreaterEqual(len(gates), 180)
        self.assertAlmostEqual(sum(cells.values()), 1e-9)


@needs_numpy
class SampleTest(unittest.TestCase):
    def test_samples_replay_and_are_random_access(self):
        whole = ns.unit_samples(7, "a", 3, 0, 64)
        np.testing.assert_array_equal(ns.unit_samples(7, "a", 3, 13, 20), whole[13:33])
        for other in (ns.unit_samples(8, "a", 3, 0, 64), ns.unit_samples(7, "b", 3, 0, 64),
                      ns.unit_samples(7, "a", 4, 0, 64)):
            self.assertFalse(np.allclose(other, whole))

    def test_samples_are_unit_gaussian(self):
        x = ns.unit_samples(1, "a", 0, 0, 200_000)
        self.assertAlmostEqual(float(x.mean()), 0.0, delta=0.01)
        self.assertAlmostEqual(float(x.std()), 1.0, delta=0.01)

    def test_composite_is_the_interpolated_stage_sum(self):
        got = ns.composite_samples(5, "a", [4.0, 9.0], 2, 3, 4)
        u0, u1 = ns.unit_samples(5, "a", 0, 0, 8), ns.unit_samples(5, "a", 1, 0, 8)
        want = [2 * u0[n] + 3 * ((u1[n // 2] + u1[(n + 1) // 2]) / 2) for n in range(3, 7)]
        np.testing.assert_allclose(got, want)


@needs_numpy
class EstimatorTest(unittest.TestCase):
    records, segment, alpha = 2048, 32, 1e-5

    def run_(self, *sources):
        return ns.qualify(list(sources), INTERVALS, FREQS, 11, self.records,
                          self.segment, self.alpha)

    def test_independent_white_and_flicker_sources_pass(self):
        r = self.run_(source("a", 1e-23, 0), source("b", 1e-24, 1e-18),
                      source("c", 0, 1e-19, 0.9))
        self.assertEqual(r["verdict"], ns.PASS, r)
        self.assertEqual(r["pair_count"], 3)

    def test_duplicated_realization_passes_density_and_fails_the_pair(self):
        r = self.run_(source("a", 1e-24, 1e-18), source("b", 1e-24, 1e-18, stream="a"))
        self.assertEqual([s["verdict"] for s in r["sources"]], [ns.PASS, ns.PASS])
        self.assertEqual(r["pair_verdict"], ns.FAIL)
        self.assertGreater(r["worst_pair_difference"], 0.999)

    def test_modeled_correlation_is_accepted_only_when_declared(self):
        pair = [source("a", 1e-23, 0), source("b", 1e-23, 0, stream="a")]
        r = ns.qualify(pair, INTERVALS, FREQS, 11, self.records, self.segment, self.alpha,
                       modeled={("a", "b"): 1 + 0j})
        self.assertEqual(r["pair_verdict"], ns.PASS)

    def test_amplitude_raised_thirty_percent_fails_density(self):
        r = self.run_(source("a", 1e-24, 1e-18, gain=1.3))
        self.assertEqual(r["sources"][0]["verdict"], ns.FAIL)
        self.assertAlmostEqual(r["sources"][0]["worst_ratio"], 1.69, delta=0.25)

    def test_wrong_spectral_shape_fails_density(self):
        white = source("a", 1e-23, 0)
        claimed_flicker = ns.Source("a", "a", white.variances, 0.0, 1e-19, 1.0)
        self.assertEqual(self.run_(claimed_flicker)["verdict"], ns.FAIL)


if __name__ == "__main__":
    unittest.main()
