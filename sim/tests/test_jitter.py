"""Hermetic tests of the R11 fixed-window jitter analysis (issue #56): the
Section 7.4 crossing enclosure, the clock checks, the grade and its controls
on synthetic traces. No PDK, no ngspice, no numpy."""

from __future__ import annotations

import json
import math
import unittest

from harness import jitter as jt
from harness import noisebench as nb
from harness.pdk import REPO_ROOT

VDD, T = 1.8, 62.5e-9
EN = 15e-9
WINDOW = (EN + 5e-6, EN + 5e-6 + 64 * T)


def periods(count, jitter=None):
    return [T + (jitter(i) if jitter else 0.0) for i in range(count)]


def analyse(periods_, *, vdd=VDD, window=WINDOW, min_periods=32, peaks=None, nominal=T, **kw):
    time, value = jt.synthetic_trace(periods_, vdd, peaks=peaks, start_s=EN)
    return time, value, jt.analyse(time, value, vdd=vdd, window_s=window, nominal_period_s=nominal,
                                   min_periods=min_periods, **kw)


def full_swing_setting(**kw):
    return analyse(periods(300, lambda i: 2e-12 * (1 if i % 2 else -1)), **kw)[2]


class CrossingTest(unittest.TestCase):
    def test_crossing_times_and_enclosure(self):
        time, value = jt.synthetic_trace([T] * 4, VDD)
        rises = jt.find_crossings(time, value, VDD / 2, "rising")
        falls = jt.find_crossings(time, value, VDD / 2, "falling")
        self.assertEqual([round(r.t / T, 9) for r in rises], [0.2e-9 / T, 1 + 0.2e-9 / T, 2 + 0.2e-9 / T, 3 + 0.2e-9 / T])
        self.assertTrue(all(math.isclose(f.t - r.t, T / 2) for r, f in zip(rises, falls)))
        for r in rises:
            self.assertGreaterEqual(r.a, r.t0 - 1e-15)
            self.assertLessEqual(r.b, r.t1 + 1e-15)
            self.assertGreater(r.half_width, 0.0)
        self.assertEqual(jt.paired_shift(rises, rises), 0.0)
        with self.assertRaises(ValueError):
            jt.paired_shift(rises, rises[:-1])

    def test_solver_term_widens_the_enclosure(self):
        time, value = jt.synthetic_trace([T] * 4, VDD)
        plain = jt.find_crossings(time, value, VDD / 2, "rising")
        wide = jt.find_crossings(time, value, VDD / 2, "rising", solver_s=1e-12)
        self.assertTrue(all(w.b - w.a > p.b - p.a for w, p in zip(wide, plain)))
        self.assertTrue(all(math.isclose(w.t, p.t) for w, p in zip(wide, plain)))


class SettingTest(unittest.TestCase):
    def test_complete_window_counts_every_period_and_brackets_the_rms(self):
        s = full_swing_setting()
        self.assertTrue(s.window_complete)
        self.assertEqual(s.n, 63)
        self.assertAlmostEqual(s.mean_s, T, delta=1e-13)
        self.assertAlmostEqual(s.rms_s, 2e-12, delta=1e-14)
        self.assertAlmostEqual(s.cycle_to_cycle_s, 4e-12, delta=1e-15)
        self.assertLessEqual(s.rms_bounds[0], s.rms_s)
        self.assertGreaterEqual(s.rms_bounds[1], s.rms_s)
        self.assertEqual((s.clock_verdict, s.clock_reason), (jt.PASS, "clock_ok"))
        self.assertTrue(s.gap_ok and s.falling_count_ok and not s.level_failures)

    def test_short_trace_is_an_incomplete_window_not_a_failure(self):
        time, value, s = analyse(periods(100), window=(EN + 5e-6, EN + 5e-6 + 256 * T))
        self.assertFalse(s.window_complete)
        self.assertEqual(s.n, 100 - math.ceil(5e-6 / T))
        self.assertEqual((s.clock_verdict, s.clock_reason), (jt.UNRESOLVED, "window_incomplete"))

    def test_completed_window_below_the_period_count_fails(self):
        _, _, s = analyse(periods(300), min_periods=128)
        self.assertGreater(s.n, 0)
        self.assertEqual(s.clock_verdict, jt.FAIL)
        self.assertEqual(s.clock_reason, "fewer_than_128_periods")

    def test_long_gap_and_window_edge_gaps_fail(self):
        p = periods(300, lambda i: 2 * T if i == 80 else 0.0)
        _, _, s = analyse(p)
        self.assertEqual(s.clock_verdict, jt.FAIL)
        self.assertIn("gap_over_two_periods", s.clock_reason)
        self.assertGreater(s.max_gap_bounds[0], 2 * T)
        _, _, s = analyse(periods(300))
        self.assertGreater(s.first_gap_bounds[0], 0.0)
        self.assertLess(s.last_gap_bounds[0], T)

    def test_low_pulse_fails_the_level_and_leaves_the_statistics(self):
        # NC-17 on a synthetic in-limit trace
        clean = full_swing_setting()
        low = full_swing_setting(peaks=[VDD] * 100 + [1.12] + [VDD] * 199)
        self.assertEqual(low.level_failures, [100 - round(5e-6 / T)])
        self.assertEqual(len(low.period_edges), low.n)
        self.assertEqual(low.n, clean.n)
        self.assertAlmostEqual(low.rms_s, clean.rms_s, delta=1e-20)
        self.assertEqual(low.periods, clean.periods)
        self.assertEqual(low.gap_ok, clean.gap_ok)
        self.assertEqual(low.clock_verdict, jt.FAIL)
        time, value = analyse(periods(300, lambda i: 2e-12 * (1 if i % 2 else -1)))[:2]
        s = jt.analyse(time, value, vdd=VDD, window_s=WINDOW, nominal_period_s=T, min_periods=64)
        fault = jt.analyse(time, jt.lower_pulse_peak(value, s, 20, 1.12), vdd=VDD, window_s=WINDOW,
                           nominal_period_s=T, min_periods=64)
        self.assertEqual(fault.level_failures, [20])
        self.assertEqual((fault.n, fault.rms_s, fault.periods), (s.n, s.rms_s, s.periods))
        with self.assertRaises(ValueError):
            jt.lower_pulse_peak(value, s, 20 + s.n, 1.12)


class GradeTest(unittest.TestCase):
    def test_power_scale_and_full_spectrum_composition(self):
        lo, hi = jt.power_scale_bounds(61.2e-12, 61.2e-12, 0.81, 0.81)
        self.assertAlmostEqual(lo, 68e-12, places=14)
        self.assertAlmostEqual(hi, 68e-12, places=14)
        self.assertEqual(jt.power_scale_bounds(1.0, 2.0, 1.0, 4.0), (0.5, 2.0))
        with self.assertRaises(ValueError):
            jt.power_scale_bounds(1.0, 2.0, 0.0, 1.0)
        self.assertAlmostEqual(jt.full_spectrum_interval((0.9, 1.1), 0.05)[0], 0.85)
        self.assertAlmostEqual(jt.full_spectrum_interval((0.9, 1.1), 0.05)[1], 1.15)
        self.assertEqual(jt.full_spectrum_interval((0.02, 1.0), 0.05), (0.0, 1.05))
        self.assertIsNone(jt.full_spectrum_interval((0.9, 1.1), None))
        with self.assertRaises(ValueError):
            jt.full_spectrum_interval((0.9, 1.1), -0.1)

    def test_verdicts(self):
        # NC-19: 68 ps at modeled power fails although 61.2 ps was read
        under = full_swing_setting()
        under.rms_s = 61.2e-12
        self.assertEqual(jt.grade(under, limit_fraction=0.001, in_band=(0.001088, 0.001088), e_out=0.0)[:2],
                         (jt.FAIL, "j_lo_above_limit"))
        self.assertEqual(jt.grade(under, limit_fraction=0.001, in_band=(0.0009, 0.00095), e_out=0.0)[:2],
                         (jt.PASS, "j_hi_at_or_below_limit"))
        self.assertEqual(jt.grade(under, limit_fraction=0.001, in_band=(0.00095, 0.00102), e_out=0.0)[:2],
                         (jt.UNRESOLVED, "interval_crosses_limit"))
        self.assertEqual(jt.grade(under, limit_fraction=0.001, in_band=None, e_out=0.0)[:2],
                         (jt.UNRESOLVED, "in_band_stimulus_unbounded"))
        self.assertEqual(jt.grade(under, limit_fraction=0.001, in_band=(0.0009, 0.00095), e_out=None)[:2],
                         (jt.UNRESOLVED, "omitted_band_unbounded"))
        short = analyse(periods(100), window=(EN + 5e-6, EN + 5e-6 + 256 * T))[2]
        self.assertEqual(jt.grade(short, limit_fraction=0.001, in_band=(0.0, 0.0), e_out=0.0)[:2],
                         (jt.UNRESOLVED, "clock_unresolved:window_incomplete"))
        broken = full_swing_setting(peaks=[1.12] * 300)
        self.assertEqual(jt.grade(broken, limit_fraction=0.001, in_band=(0.0, 0.0), e_out=0.0)[:2],
                         (jt.FAIL, "clock_failure:output_level_miss"))

    def test_noise_off_floor_and_refinement(self):
        on, off = full_swing_setting(), full_swing_setting()
        on.rms_s, off.rms_s = 2e-12, 0.1e-12
        self.assertEqual(jt.noise_off_floor(off, on), (True, 0.05))
        self.assertFalse(jt.noise_off_floor(off, on, ratio=0.04)[0])
        fine = full_swing_setting()
        fine.rms_s = on.rms_s * 1.04
        self.assertAlmostEqual(jt.refinement_change(on, fine), 0.04)


class ControlTest(unittest.TestCase):
    def test_lowered_peak_keeps_off_grid_crossings(self):
        time, value = jt.synthetic_trace([T] * 120, VDD, start_s=EN, step_s=0.0503e-9)
        kw = dict(vdd=VDD, window_s=WINDOW, nominal_period_s=T, min_periods=32, level_fraction=0.45)
        s = jt.analyse(time, value, **kw)
        low = jt.lower_pulse_peak(value, s, 10, 1.12)
        for direction in ("rising", "falling"):
            before = jt.find_crossings(time, value, VDD * 0.45, direction)
            after = jt.find_crossings(time, low, VDD * 0.45, direction)
            self.assertEqual(len(before), len(after))
            self.assertLess(jt.paired_shift(before, after), 1e-18)
        self.assertEqual(jt.analyse(time, low, **kw).level_failures, [10])

    def test_composed_verdict(self):
        def compose(verdict, reason="r", nc5=True, ref=(0.04, None)):
            ref = None if ref is None else (ref[0], ref[1] or verdict)
            return jt.compose_verdict(verdict, reason, nc5_pass=nc5, refinement=ref, max_change=0.1)

        self.assertEqual(compose(jt.PASS), (jt.PASS, "r"))
        self.assertEqual(compose(jt.PASS, nc5=False), (jt.UNRESOLVED, "nc5_failed"))
        self.assertEqual(compose(jt.PASS, nc5=None), (jt.UNRESOLVED, "nc5_not_run"))
        self.assertEqual(compose(jt.PASS, ref=None), (jt.UNRESOLVED, "half_step_not_run"))
        self.assertEqual(compose(jt.PASS, ref=(-0.11, None)), (jt.UNRESOLVED, "half_step_change_over_limit"))
        self.assertEqual(compose(jt.FAIL, "j_lo_above_limit", nc5=False)[0], jt.UNRESOLVED)
        self.assertEqual(compose(jt.FAIL, "clock_failure:x", nc5=False, ref=None)[0], jt.FAIL)
        self.assertEqual(compose(jt.FAIL, "clock_failure:x", ref=(0.0, jt.PASS)),
                         (jt.UNRESOLVED, "half_step_verdict_differs"))

    def test_dead_noise_off_trace_is_not_a_floor(self):
        on = full_swing_setting()
        dead = jt.analyse([0.0, 1e-4], [0.0, 0.0], vdd=VDD, window_s=WINDOW, nominal_period_s=T,
                          min_periods=32)
        self.assertEqual(jt.noise_off_floor(dead, on), (False, None))


class RecordTest(unittest.TestCase):
    PLAN = {"dut": {"path": "x", "sha256": "y"}, "generator": {"seed": 1},
            "point": {"corner": "tt", "temp_c": 25, "vdd": VDD, "load_f": 2e-14, "trim_code": 139},
            "jitter": {"en_rise_s": EN, "window_after_en_s": [5e-6, 5e-6 + 64 * T], "min_periods": 32,
                       "level_fraction": 0.5,
                       "limits": {"fraction": 0.001, "noise_off_ratio": 0.1, "half_step_change": 0.1}}}
    STIMULUS = {"record_id": "s", "grade": {"main": {"sources": [{"interval": [0.9, 1.1]}]}}}

    def unit(self, count=200, jitter_s=0.0, shift=0.0, dead=False):
        time, value = jt.synthetic_trace(periods(count, lambda i: jitter_s * (1 if i % 2 else -1)),
                                         VDD, start_s=EN + shift)
        if dead:
            value = [0.0] * len(value)
        return {"time": time, "value": value, "trace_end_s": time[-1], "stop_s": time[-1], "noise": True,
                "tmax_s": 2e-10, "solver": {}, "runtime_s": 1.0, "samples": len(time), "sources": 0,
                "deck_sha256": "", "deck_bytes": 0, "ngspice": "", "record_id": "r"}

    def record(self, **units):
        units = {k.replace("_", "-"): v for k, v in units.items()}
        rec = jt.record(self.PLAN, self.STIMULUS, units, missing=[])
        json.dumps(rec, allow_nan=False)
        rec["record_id"] = "r"
        jt.render(rec)
        return rec

    def test_solver_term_comes_from_the_noise_off_pair(self):
        rec = self.record(noise_on=self.unit(jitter_s=2e-12), noise_off=self.unit(),
                          noise_off_half=self.unit(shift=3e-12))
        self.assertEqual(rec["noise_on"]["solver_term_ps"], "3.000")
        rec = self.record(noise_on=self.unit(jitter_s=2e-12), noise_off=self.unit(),
                          noise_on_half=self.unit(jitter_s=2e-12))
        self.assertIsNone(rec["noise_on"]["solver_term_ps"])

    def test_mismatched_pair_leaves_the_term_unbounded(self):
        for half, why in ((self.unit(count=150), "crossing counts"), (self.unit(count=90), "stops before")):
            rec = self.record(noise_on=self.unit(jitter_s=2e-12), noise_off=self.unit(), noise_off_half=half)
            self.assertIsNone(rec["noise_on"]["solver_term_ps"])
            self.assertIn(why, rec["solver_term_basis"])
            self.assertEqual(rec["r11_verdict"], jt.UNRESOLVED)

    def test_dead_noise_off_unit_is_recorded_as_a_failed_nc5(self):
        rec = self.record(noise_on=self.unit(jitter_s=2e-12), noise_off=self.unit(dead=True))
        self.assertEqual(rec["nc5"], {"pass": False, "ratio": None, "limit": 0.1})


class PlanTest(unittest.TestCase):
    def test_plan_declares_the_run_before_it_is_graded(self):
        plan = json.loads((REPO_ROOT / "sim/noise-stimulus/plan.json").read_text())
        self.assertEqual(plan["dut"]["sha256"], "adc604e04027a5d334aaa48e2a08771bc5fda19e956b13d29e8594f5c2f8ffe1")
        self.assertEqual(plan["point"]["trim_code"], 139)
        j = plan["jitter"]
        self.assertEqual(j["window_after_en_s"], [5e-6, 261e-6])
        self.assertEqual(j["seeds"], [plan["generator"]["seed"]])
        self.assertEqual(j["solver"]["half_step"]["tmax_s"], j["solver"]["grading"]["tmax_s"] / 2)
        self.assertEqual(j["limits"], {"fraction": 0.001, "noise_off_ratio": 0.1, "half_step_change": 0.1})

    def test_inventory_names_the_code_and_refuses_a_mismatched_declaration(self):
        devices = {"XM_tg_f0_n": {"kind": "M", "nodes": ["CAP", "TRIM0", "CF0", "VSS"], "rest": []},
                   "XM_tg_f2_n": {"kind": "M", "nodes": ["CAP", "TRIM2", "CF2", "VSS"], "rest": []},
                   "XM_t0_b_n": {"kind": "M", "nodes": [], "rest": []},
                   "XC_f0": {"kind": "C", "nodes": ["CF0", "VSS"], "rest": []}}
        names, left = nb.inventory(devices, {"conducting trim gates at code 139": ["XM_tg_f0_n"]}, 139)
        self.assertEqual(names, ["XM_tg_f0_n"])
        self.assertEqual(left["trim transmission gate that is off at code 139"], ["XM_tg_f2_n"])
        self.assertEqual(left["trim select logic, static at a held code"], ["XM_t0_b_n"])
        self.assertEqual(left["capacitor: the model has no noise source"], ["XC_f0"])
        with self.assertRaises(ValueError):
            nb.inventory(devices, {"conducting trim gates at code 139": ["XM_tg_f0_n"]}, 125)


if __name__ == "__main__":
    unittest.main()
