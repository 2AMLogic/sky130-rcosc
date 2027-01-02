"""Nominal L-ramp diagnostics on synthetic, current-balanced traces."""

import unittest

from harness import low_ramp as lr, phasetime as pt


def constant_probe(current=0., cap=0.):
    return pt.RampProbe((0.25, 1.55), (current, current), (cap, cap))


def forced(cap=2e-12):
    probes = {b: constant_probe() for b in lr.BRANCHES}
    probes.update(drive=constant_probe(-100e-6), fixed=constant_probe(cap=cap),
                  total=constant_probe(-100e-6, cap))
    return probes


class BranchTests(unittest.TestCase):
    def setUp(self):
        # At the CAP maximum, switch from charging to discharging. A 2 uA
        # return through the selected gates slows the discharge to 49 mV/ns.
        self.t = [n * 1e-9 for n in (-0.3, -0.1, 0, 0.2, 0.3, 5, 9, 11)]
        self.w = {v: [0.] * len(self.t) for v in lr.SENSE}
        self.w["v(cap)"] = [1.2 - 49e6 * abs(t) for t in self.t]
        for key, ua in (("drive", -100), ("on", 2), ("fixed", 98)):
            self.w[f"i(v_{key})"] = [ua * 1e-6] * len(self.t)

    def test_planted_current_sign_and_clipped_nonuniform_steps(self):
        self.assertLess(lr.check_currents(self.w, False), 1e-18)
        terms = lr.branch_times(self.t, self.w, 0.1e-9, 10e-9, forced())
        self.assertAlmostEqual(terms["on"] * 1e12, -198.)
        for branch, dt in terms.items():
            if branch != "on":
                self.assertAlmostEqual(dt * 1e12, 0.)

    def test_peak_time_voltage_and_rate_do_not_double_count(self):
        phase = {"t_start": 0.1e-9, "t_trip": 10.6e-9, "v_start": 1.1951, "v_trip": 0.6806}
        slow = forced(2.01e-12)
        slow["coarse"] = slow["total"]
        terms = lr.cycle_terms(self.t, self.w, phase, {"original": slow, "tight": slow, "fast": forced()})
        self.assertAlmostEqual(terms["start_time"] * 1e12, 100.)
        self.assertAlmostEqual(terms["fast_start_voltage"] * 1e12, -98.)
        self.assertAlmostEqual(terms["fast_rate"] * 1e12, 51.45)
        self.assertAlmostEqual(terms["fast_middle_on"] * 1e12, -80.)
        self.assertAlmostEqual(terms["fast_edge"] * 1e12, -10.)
        self.assertAlmostEqual(terms["fast_on"] * 1e12, -200.)
        for key in ("tight", "fast"):
            record = lr.breakdown(terms, terms["rerun"] - 3e-12, key)
            self.assertAlmostEqual(record["sum_s"] * 1e12, terms["rerun"] * 1e12)
            self.assertAlmostEqual(record["unexplained_s"] * 1e12, -3.)

    def test_missing_branch_detected_on_either_deck(self):
        self.w["i(v_on)"][3] = 0.
        for forced in (False, True):
            with self.assertRaisesRegex(ValueError, "imbalance"):
                lr.check_currents({**self.w, "i(vcap)": [0.] * len(self.t)}, forced)


class DeckTests(unittest.TestCase):
    def test_only_sense_sources_added_to_running_dut(self):
        base = lr.load(lr.SIM / "comparator-delay").captured_netlist().decode()
        measured = lr.bench("default").captured_netlist().decode()
        self.assertIn("XM_tg_f1_n cap_off ", measured)
        self.assertIn("XM_tg_f6_p cap_on ", measured)
        self.assertIn("XM_tg_d6_p cap_off ", measured)
        for branch in lr.BRANCHES:
            measured = measured.replace(f"V_{branch} cap_{branch} CAP 0\n", "")
            measured = measured.replace(f" cap_{branch} ", " CAP ")
        self.assertEqual(measured, base)
        with self.assertRaisesRegex(ValueError, "unexpected CAP"):
            lr.instrument(base + "Xextra CAP VSS subckt\n")

    def test_fast_pair_recovers_the_known_capacitance(self):
        self.assertIn("2023.333333333n 1.6 2028.333333333n 1.6 2051.666666667n",
                      lr.bench("fast").captured_netlist().decode())
        t, cap, source = [], [], []
        for a, b, va, vb in lr.FAST:
            t.extend([a, b])
            cap.extend([va, vb])
            source.extend([-100e-6 - 2e-12 * (vb - va) / (b - a)] * 2)
        probe = pt.probe_from_waves(t, cap, source, [0.] * 4, 0., 1.8, ramps=lr.FAST)
        for c, i in zip(probe.cap_f, probe.current_a):
            self.assertAlmostEqual(c * 1e12, 2.)
            self.assertAlmostEqual(i * 1e6, -100.)

    def test_held_current_control_has_expected_time_scale(self):
        # A 1 nA return subtracted from -100 uA speeds a 10 ns ramp
        # by about 0.1 ps. Sample only after each voltage transition.
        t, cap = [], []
        for ns, v in lr.HOLDS:
            t.extend([(ns + 1) * 1e-9, (ns + 20) * 1e-9])
            cap.extend([v, v])
        w = {"v(cap)": cap, "v(drv)": [0.] * len(t),
             "i(v_on)": [0.6e-9] * len(t), "i(v_off)": [0.4e-9] * len(t)}
        rows = lr.held_currents(t, w)
        probe = pt.RampProbe(lr.FINE_GRID, (-100e-6,) * len(lr.FINE_GRID), (2e-12,) * len(lr.FINE_GRID))
        self.assertAlmostEqual(lr.omit_held(probe, rows, 1.1, 0.6) * 1e12, -0.1, places=5)
        w["v(drv)"][2] = 1.8
        with self.assertRaises(pt.PhaseError):
            lr.held_currents(t, w)
