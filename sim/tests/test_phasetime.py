"""The core phase-time extractor against synthetic waveforms with known delays."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import phasetime as pt
from harness.corners import PvtPoint, resolve_corners
from harness.testbench import load
from tests.readonce import replaced_after_first_read

SIM_DIR = Path(__file__).resolve().parents[1]
VDD, R, C = 1.8, 8000.0, 1.7e-12
REFP, REFN = 1.2, 0.6
TAU = R * C
STEP = 0.02e-9
EDGE = 0.1e-9
WINDOW = (0.1e-6, 1.0e-6)


def synthetic(delay_h=2e-9, delay_l=3e-9, switch=0.4e-9):
    """Ideal RC ramps between the events of the phase sequence."""
    end = 1.1e-6
    switches = [(0.02e-6, "H")]
    events = {"v(cmph)": [], "v(cmpl)": [], "v(rn)": [], "v(sn)": []}
    ramps = []
    start, phase, v0 = 0.02e-6, "H", 0.0
    while start < end:
        target, ref, delay = (VDD, REFP, delay_h) if phase == "H" else (0.0, REFN, delay_l)
        trip = start + TAU * math.log((target - v0) / (target - ref))
        decision = trip + delay
        stop = decision + switch
        ramps.append((start, stop, target, v0))
        comp, latch = ("v(cmph)", "v(rn)") if phase == "H" else ("v(cmpl)", "v(sn)")
        events[comp].append((decision, stop + 1e-9))
        events[latch].append((decision + switch / 2, stop + 1.2e-9))
        v0 = target + (v0 - target) * math.exp(-(stop - start) / TAU)
        start, phase = stop, "L" if phase == "H" else "H"
        switches.append((start, phase))

    time = [i * STEP for i in range(int(end / STEP) + 2)]

    def pulses(spans, idle, active):
        out, k = [], 0
        for t in time:
            while k < len(spans) and t > spans[k][1] + EDGE:
                k += 1
            level = 0.0
            if k < len(spans):
                rise, fall = spans[k]
                level = min(max((t - rise) / EDGE + 0.5, 0.0), 1.0)
                level = min(level, min(max((fall - t) / EDGE + 0.5, 0.0), 1.0))
            out.append(idle + (active - idle) * level)
        return out

    drive_spans = [(t, switches[i + 1][0]) for i, (t, p) in enumerate(switches[:-1]) if p == "H"]
    cap, k = [], 0
    for t in time:
        while k < len(ramps) - 1 and t >= ramps[k][1]:
            k += 1
        t0, _, target, v_from = ramps[k]
        cap.append(0.0 if t < t0 else target + (v_from - target) * math.exp(-(t - t0) / TAU))
    waves = {
        "v(cap)": cap,
        "v(refp)": [REFP] * len(time),
        "v(refn)": [REFN] * len(time),
        "v(drv)": pulses(drive_spans, 0.0, VDD),
        "v(cmph)": pulses(events["v(cmph)"], 0.0, VDD),
        "v(cmpl)": pulses(events["v(cmpl)"], 0.0, VDD),
        "v(rn)": pulses(events["v(rn)"], VDD, 0.0),
        "v(sn)": pulses(events["v(sn)"], VDD, 0.0),
    }
    return time, waves


def ideal_probe(v_inf):
    volts = pt.PROBE_GRID
    return pt.RampProbe(volts, tuple((v_inf - v) / R for v in volts), (C,) * len(volts))


PROBES = {"H": ideal_probe(VDD), "L": ideal_probe(0.0)}


def summary(**kwargs):
    time, waves = synthetic(**kwargs)
    return pt.summarize(pt.extract(time, waves, VDD, WINDOW), PROBES)


class ExtractorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nominal = summary()

    def test_known_delays_and_share(self):
        s = self.nominal
        self.assertGreater(s["cycles"], pt.MIN_CYCLES / 3)
        self.assertAlmostEqual(s["phases"]["H"]["delay_s"], 2e-9, delta=3e-12)
        self.assertAlmostEqual(s["phases"]["L"]["delay_s"], 3e-9, delta=3e-12)
        self.assertAlmostEqual(s["phases"]["H"]["switch_s"], 0.4e-9, delta=3e-12)
        self.assertAlmostEqual(s["delay_share"], 5e-9 / s["core_period_s"], delta=2e-4)

    def test_correct_ramp_law_passes_the_timing_check(self):
        self.assertTrue(self.nominal["timing_check"], self.nominal["residual_fraction"])

    def test_wrong_rc_fails_the_timing_check(self):
        time, waves = synthetic()
        off = {k: pt.RampProbe(p.volts, p.current_a, tuple(c * 1.01 for c in p.cap_f))
               for k, p in PROBES.items()}
        s = pt.summarize(pt.extract(time, waves, VDD, WINDOW), off)
        self.assertFalse(s["timing_check"])
        self.assertGreater(s["residual_fraction"], pt.TIMING_LIMIT)

    def test_planted_extra_delay_is_attributed_to_its_phase(self):
        for phase, other, extra in (("H", "L", {"delay_h": 3e-9}), ("L", "H", {"delay_l": 4e-9})):
            with self.subTest(phase=phase):
                planted = summary(**extra)
                got = lambda s, p: s["phases"][p]["delay_s"]
                self.assertAlmostEqual(got(planted, phase) - got(self.nominal, phase), 1e-9, delta=5e-12)
                self.assertAlmostEqual(got(planted, other), got(self.nominal, other), delta=5e-12)

    def test_swapped_decision_nodes_fail(self):
        time, waves = synthetic()
        swapped = {
            "H": {**pt.PHASES["H"], "decision": pt.PHASES["L"]["decision"]},
            "L": {**pt.PHASES["L"], "decision": pt.PHASES["H"]["decision"]},
        }
        with self.assertRaisesRegex(pt.PhaseError, "comparator decision"):
            pt.extract(time, waves, VDD, WINDOW, swapped)
        renamed = {**waves, "v(cmph)": waves["v(cmpl)"], "v(cmpl)": waves["v(cmph)"]}
        with self.assertRaises(pt.PhaseError):
            pt.extract(time, renamed, VDD, WINDOW)

    def test_short_trace_is_refused(self):
        time, waves = synthetic()
        with self.assertRaisesRegex(pt.PhaseError, "before the window end"):
            pt.extract(time, waves, VDD, (0.1e-6, 2e-6))


def probe_waves(v_inf, down=pt.PROBE_DOWN):
    """The probe bench on an ideal RC node pulled to ``v_inf``."""
    time = [i * 0.05e-9 for i in range(int(2.1e-6 / 0.05e-9) + 1)]

    def source(t):
        for t0, t1, v0, v1 in (pt.PROBE_UP, down):
            if t0 <= t <= t1:
                k = (v1 - v0) / (t1 - t0)
                v = v0 + k * (t - t0)
                return v, (v_inf - v) / R - C * k
        return (0.2, 0.0) if t < pt.PROBE_UP[0] else (1.6, 0.0)

    cap, current = zip(*(source(t) for t in time))
    return time, {"v(cap)": cap, "i(vcap)": current, "v(drv)": [v_inf] * len(time)}


def reduce(time, waves, rail):
    return pt.probe_from_waves(time, waves["v(cap)"], waves["i(vcap)"], waves["v(drv)"], rail, VDD)


class ProbeTests(unittest.TestCase):
    def check_law(self, probe):
        law = probe.law(0.5, 1.2)
        self.assertAlmostEqual(law["r_ohm"], R, delta=1.0)
        self.assertAlmostEqual(law["c_f"], C, delta=1e-16)
        self.assertAlmostEqual(law["v_inf"], VDD, delta=1e-3)

    def test_up_and_down_ramps_separate_current_and_capacitance(self):
        self.check_law(reduce(*probe_waves(VDD), VDD))

    def test_each_ramp_uses_its_own_slope(self):
        down = (2.04e-6, 2.095e-6, 1.6, 0.2)
        with mock.patch.object(pt, "PROBE_DOWN", down):
            self.check_law(reduce(*probe_waves(VDD, down), VDD))

    def test_driver_drop_under_load_is_accepted(self):
        # the extremes of the DC sweep of the real probe deck
        time, waves = probe_waves(VDD)
        for rail, level in ((VDD, 1.606), (0.0, 0.096)):
            reduce(time, {**waves, "v(drv)": [level] * len(time)}, rail)

    def test_wrong_or_unsettled_drive_is_refused(self):
        time, waves = probe_waves(VDD)
        with self.assertRaisesRegex(pt.PhaseError, "forced state"):
            reduce(time, waves, 0.0)
        glitch = list(waves["v(drv)"])
        glitch[time.index(next(t for t in time if t > 2.05e-6))] = 0.9
        with self.assertRaisesRegex(pt.PhaseError, "forced state"):
            reduce(time, {**waves, "v(drv)": glitch}, VDD)


class SetupTests(unittest.TestCase):
    def test_manifest_states_the_base_setting(self):
        tb = load(SIM_DIR / "comparator-delay")
        pt.check_manifest(tb)
        for changed in ({"options": ("reltol=1e-4",)}, {"analyses": ("tran 0.05n 3.02u 0 0.1n",)}):
            with self.subTest(**changed), self.assertRaisesRegex(ValueError, "default setting"):
                pt.check_manifest(dataclasses.replace(tb, **changed))

    def test_request_sources_encode_the_code_and_exist_in_both_benches(self):
        rails = pt.bench_supply(VDD, [0.0, VDD])
        self.assertEqual(sum(1 << i for i in range(8) if rails[f"vt{i}"][0]), pt.CODE)
        self.assertEqual({len(v) for v in rails.values()}, {2})
        for bench, drive in (("comparator-delay", None), ("comparator-delay-rc", [0.0])):
            text = load(SIM_DIR / bench).captured_netlist().decode()
            declared = {line.split()[0].lower() for line in text.splitlines() if line.startswith("V")}
            self.assertLessEqual(set(pt.bench_supply(VDD, drive)), declared)


def request_of(label):
    """The parts of a staged request the record checks (nothing for the probe)."""
    if label not in pt.SETTINGS:
        return {}
    analysis, tolerances = pt.SETTINGS[label]
    kind, _, args = analysis.partition(" ")
    return {"analysis": {"kind": kind, "args": args}, "options": {"ngspice_options": dict(tolerances)}}


def unit_id(rails, i):
    """klt's corner id for a unit with several swept rails."""
    joined = "_".join(f"{k}={v[i]:.3f}" for k, v in sorted(rails.items()))
    return f"tt/{joined}V/25C"


class RecordTests(unittest.TestCase):
    """``record`` over fabricated klt reports and waveform files."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        time, waves = synthetic()
        waves["v(en)"] = [VDD if t >= 0.015e-6 else 0.0 for t in time]
        waves["v(clk_out)"] = [VDD if (t % 56e-9) < 28e-9 else 0.0 for t in time]
        for label in pt.SETTINGS:
            self.stage(label, [(unit_id(pt.bench_supply(VDD), 0), time, waves)])
        rails = pt.bench_supply(VDD, [0.0, VDD])
        self.stage("rc", [(unit_id(rails, i), *probe_waves(v)) for i, v in enumerate((0.0, VDD))])

    def stage(self, label, units):
        directory = self.root / "run" / label
        directory.mkdir(parents=True)
        corners = []
        for i, (corner_id, t, vectors) in enumerate(units):
            names = ["time", *vectors]
            doc = {"variables": [{"name": n} for n in names],
                   "points": list(zip(t, *vectors.values()))}
            (directory / f"w{i}.json").write_text(json.dumps(doc))
            corners.append({"corner_id": corner_id, "status": "pass",
                            "artifacts": {"waveform": f"w{i}.json"}})
        report = {"environment": {"backend": {"resolved": "local"}}, "corners": corners}
        (directory / "report.json").write_text(json.dumps(report))
        (directory / f"{label}.request.json").write_text(json.dumps(request_of(label)))

    def record(self, **kwargs):
        point = PvtPoint(resolve_corners(["tt"])[0], 25, VDD)
        with mock.patch.object(pt, "WINDOW_S", (0.1e-6, 1.0e-6)):
            return pt.record(self.root / "run", self.root / "exp", point=point, claim="c",
                             extra={"dut": {"sha256": "0" * 64}}, judged_by={}, **kwargs)

    def relabel(self, label, old, new):
        path = self.root / "run" / label / "report.json"
        path.write_text(path.read_text().replace(old, new))

    def test_record_is_written_from_the_reports(self):
        path, rec = self.record()
        saved = json.loads(path.read_text())
        self.assertEqual((saved["code"], saved["backend"]), (pt.CODE, "local"))
        self.assertTrue(saved["checks"]["timing_within_0.05pct"])
        self.assertEqual(saved["status"], "fail")  # too few periods in a 0.9 us window
        self.assertFalse(saved["checks"]["at_least_64_core_periods"])
        self.assertIn("claims no spec-row signoff", path.with_suffix(".md").read_text())
        self.assertTrue((self.root / "exp" / "runs" / rec["record_id"] / "refined-report.json").is_file())

    def test_a_report_replaced_after_its_read_is_judged_named_and_kept_as_read(self):
        """The record ID's digest suffix and the retained reports come from
        the one read of each report: both solver reports replaced on
        disk right after their reads are named and kept as they were read."""
        base, tight = (self.root / "run" / label / "report.json" for label in ("default", "refined"))
        original = {p: p.read_text() for p in (base, tight)}
        with replaced_after_first_read(base, "{}"), replaced_after_first_read(tight, "{}"):
            _, rec = self.record()
        self.assertEqual((base.read_text(), tight.read_text()), ("{}", "{}"))
        self.assertEqual(rec["record_id"][-6:], hashlib.sha256(original[base].encode()).hexdigest()[:6])
        bundle = self.root / "exp" / "runs" / rec["record_id"]
        self.assertEqual((bundle / "klt-report.json").read_text(), original[base])
        self.assertEqual((bundle / "refined-report.json").read_text(), original[tight])

    def test_a_request_at_other_solver_settings_is_refused(self):
        stale = request_of("default")
        (self.root / "run" / "refined" / "refined.request.json").write_text(json.dumps(stale))
        with self.assertRaisesRegex(ValueError, "refined request asks for"):
            self.record()

    def test_supersedes_names_a_kept_record(self):
        with self.assertRaisesRegex(ValueError, "to supersede"):
            self.record(supersedes="absent")
        records = self.root / "exp" / "records"
        records.mkdir(parents=True)
        (records / "old.json").write_text("{}")
        path, rec = self.record(supersedes="old")
        self.assertEqual(rec["supersedes"], "old")
        self.assertIn("Supersedes `old`", path.with_suffix(".md").read_text())

    def test_another_code_is_refused(self):
        self.relabel("refined", "vt1=0.000", "vt1=1.800")
        with self.assertRaisesRegex(ValueError, "TRIM code"):
            self.record()

    def test_another_supply_is_refused(self):
        self.relabel("rc", "vvdd=1.800", "vvdd=1.620")
        with self.assertRaisesRegex(ValueError, "not at the selected corner"):
            self.record()

    def test_missing_request_is_an_error_not_a_stop_iteration(self):
        (self.root / "run" / "rc" / "rc.request.json").unlink()
        with self.assertRaisesRegex(ValueError, "request.json"):
            self.record()


def envelope(**kwargs):
    """The record ``phasetime.record`` assembles, judged on synthetic waves
    whose core drive stands in for ``CLK_OUT``."""
    time, waves = synthetic(**kwargs)
    waves.update({"v(clk_out)": waves["v(drv)"], "v(en)": [0.0 if t < STEP else VDD for t in time]})
    with mock.patch.object(pt, "WINDOW_S", WINDOW):
        settings = {label: {"analysis": analysis, **tolerances, "max_timestep_s": pt.MAX_STEP_S[label],
                            **pt.analyse(time, waves, VDD, PROBES)}
                    for label, (analysis, tolerances) in pt.SETTINGS.items()}
    judged = pt.verdict(settings)
    return {"record_id": "test", "status": judged["status"], "backend": "local", "corner": "tt",
            "code": pt.CODE, "extra": {"dut": {"sha256": "0" * 64}}, "checks": judged["checks"],
            "period_change_fraction": judged["period_change_fraction"],
            "delay_share_vs_estimate": judged["delay_share_vs_estimate"],
            "delay_sensitivity": judged["delay_sensitivity"], "settings": settings,
            "ramp_law": {"formula": "t = R*C*ln(...)", "source": "synthetic"}}


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rec = envelope()
        cls.text = pt.render(cls.rec)

    def test_latch_and_driver_are_distinct_intervals(self):
        for label, setting in self.rec["settings"].items():
            for phase in "HL":
                phase_times = setting["phases"][phase]
                self.assertAlmostEqual(phase_times["latch_after_decision_s"], 0.2e-9, delta=3e-12)
                self.assertAlmostEqual(phase_times["switch_s"] - phase_times["latch_after_decision_s"],
                                       0.2e-9, delta=3e-12)
                self.assertLessEqual(phase_times["delay_min_s"], phase_times["delay_max_s"])
                self.assertAlmostEqual(phase_times["v_trip_first"], phase_times["v_trip_last"])
        for title in ("H: latch after decision (ns)", "L: driver after latch (ns)",
                      "H: comparator delay min / max (ns)", "B = delay_H + delay_L (ns)",
                      "A = T_core - B (ns)", "trip voltage drift, first to last cycle"):
            self.assertIn(title, self.text)
        self.assertIn("| +0.000 mV |", self.text)

    def test_delay_sensitivity_states_section_5_with_its_assumption(self):
        d = self.rec["settings"]["refined"]["delay_share"]
        plus = self.rec["delay_sensitivity"]["+1"]
        self.assertAlmostEqual(plus["first_order_df_f"], -d)
        self.assertAlmostEqual(plus["finite_df_f"], 1.0 / (1.0 + d) - 1.0)
        self.assertIn("## Delay sensitivity (spec Section 5)", self.text)
        self.assertIn("`df/f = -d * dB/B`", self.text)
        self.assertIn("hold `A` fixed", self.text)
        self.assertIn("records no measurement", self.text)
        self.assertAlmostEqual(pt.delay_sensitivity(0.2)["-0.5"]["finite_df_f"], 1 / 0.9 - 1)

    def test_window_limitations_name_the_settling_and_the_cycle_count(self):
        self.assertIn("## Limitations of this window", self.text)
        self.assertIn(f"`v(refp)` reads {REFP:.4f} V at the window start and {REFP:.4f} V at its end",
                      self.text)
        self.assertIn("settled to the resolution of this record", self.text)
        self.assertIn(f"against Section 7.1's minimum of {pt.MIN_CYCLES}", self.text)
        self.assertIn("Section 7.1's grading window", self.text)
        failed = pt.render({**envelope(), "checks": {**self.rec["checks"],
                                                     "period_change_below_0.05pct": False}})
        self.assertIn("solver-convergence check failed", failed)
        drifting = envelope()
        base = drifting["settings"]["default"]
        base["reference_at_window_v"]["v(refp)"] = [1.162, 1.187]
        base["phases"]["H"].update(v_trip_first=1.168, v_trip_last=1.190)
        unsettled = pt.render(drifting)
        self.assertIn("(+25.00 mV)", unsettled)
        self.assertIn("not steady-state cycles and the mean core period is not a settled period",
                      unsettled)


class DiagnosticTests(unittest.TestCase):
    def test_ideal_ramps_leave_no_error_at_any_offset(self):
        time, waves = synthetic()
        cycles = pt.extract(time, waves, VDD, WINDOW)
        out = pt.ramp_diagnostics(time, waves["v(cap)"], cycles, PROBES)
        for phase in "HL":
            self.assertEqual([r["offset_s"] for r in out[phase]], [0.0, *pt.OFFSETS_S])
            for row in out[phase]:
                self.assertAlmostEqual(row["ramp_law_error_s"], 0.0, delta=20e-12)
                self.assertAlmostEqual(row["quadrature_error_s"], 0.0, delta=20e-12)


class VerdictTests(unittest.TestCase):
    def test_residual_and_convergence_fail_the_record(self):
        def setting(period, ok):
            return {"core_period_s": period, "timing_check": ok, "cycles": 100,
                    "clk_out": {"steady": True}, "delay_share": 0.3}

        good = pt.verdict({"default": setting(28e-9, True), "refined": setting(28.001e-9, True)})
        self.assertEqual(good["status"], "pass")
        self.assertEqual(good["delay_share_vs_estimate"], "above")
        self.assertEqual(pt.verdict({"default": setting(28e-9, False), "refined": setting(28e-9, True)})["status"],
                         "fail")
        moved = pt.verdict({"default": setting(28e-9, True), "refined": setting(28.1e-9, True)})
        self.assertFalse(moved["checks"]["period_change_below_0.05pct"])


if __name__ == "__main__":
    unittest.main()
