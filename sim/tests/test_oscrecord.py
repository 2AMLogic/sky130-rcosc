"""Oscillator record writer, DUT embedding and measure-form requests."""

import copy
import hashlib
import io
import json
import re
import shutil
import statistics
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from harness import cli, cornerprobe, klt_sim, oscrecord, targets, testbench
from harness.corners import Corner, PvtPoint
from tests.readonce import replaced_after_first_read

SIM = Path(__file__).resolve().parents[1]
POINT = PvtPoint(Corner("tt", ("tt",)), 25, 1.8)


def corner_id(code: int, process: str = "tt") -> str:
    bits = "_".join(f"vt{i}={1.8 if code >> i & 1 else 0:.3f}" for i in range(8))
    return f"{process}/{bits}_vvdd=1.800V/25C"


def report(*units, backend="local"):
    return {"corners": list(units), "environment": {"backend": {"resolved": backend}},
            "provenance": {"klt_version": "1", "pdk": {"version": "r"}}}


def unit(code, process="tt", **values):
    return {"corner_id": corner_id(code, process), "status": "pass",
            "measurements": [{"name": k, "value": v} for k, v in values.items()]}


def sweep(codes):
    return {c: 23.0e6 - c * 0.05e6 for c in codes}

#: ``TimingNumericalCheckTest.stage``'s default: the report stays a local run.
UNBATCHED = object()


class OscRecordCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "design").mkdir()
        shutil.copy(SIM.parent / "design/rcosc.spice", self.root / "design")
        for experiment in ("oscillator", "oscillator-convergence", "oscillator-timing"):
            shutil.copytree(SIM / experiment / "testbench", self.root / "sim" / experiment / "testbench")

    def reject(self, experiment, report_path, options, expected, corner="tt"):
        out = self.root / "sim" / experiment
        error = io.StringIO()
        with redirect_stderr(error), redirect_stdout(io.StringIO()):
            rc = cli.main(["osc-record", str(out / "testbench/tb.json"), str(report_path),
                           "--corners", corner, *options])
        self.assertNotEqual(rc, 0)
        self.assertIn(expected, error.getvalue())
        self.assertFalse((out / "records").exists())
        self.assertFalse((out / "runs").exists())

    def test_replay_all_retained_timing_pairs(self):
        """The three fleet pairs of 2026-12-27 were taken before the bench
        read the core probes, so they replay against the retained copy of that
        bench (``tests/fixtures/timing-bench-20261227``) exactly as written,
        without the core-stopped reading and comparison."""
        retained = SIM / "tests/fixtures/timing-bench-20261227/sim/oscillator-timing/testbench"
        for corner, stem in (("tt", "20261227-171200-266e01"), ("hh", "20261227-171200-c3d447"),
                             ("ll", "20261227-164246-771779")):
            with self.subTest(corner=corner):
                experiment = self.root / "sim/oscillator-timing"
                shutil.rmtree(experiment / "testbench")
                shutil.copytree(retained, experiment / "testbench")
                bundle = SIM / "oscillator-timing/runs" / stem
                stdout = io.StringIO()
                with redirect_stdout(stdout):
                    rc = cli.main(["osc-record", str(experiment), str(bundle / "klt-report.json"),
                                   "--timing", "--corners", corner, "--refined-report",
                                   str(bundle / "refined-klt-report.json")])
                self.assertEqual(rc, 0)
                path = Path(stdout.getvalue().split("record: ")[1].split(" (")[0])
                replay = json.loads(path.read_text())
                original = json.loads((SIM / "oscillator-timing/records" / f"{stem}.json").read_text())
                self.assertEqual(replay["units"], original["units"])
                self.assertEqual(replay["numerical_check"], original["numerical_check"])
                self.assertNotIn("core_standby_max_v", replay["units"][0])
                self.assertNotIn("R10_core_stopped", replay["units"][0]["comparisons"])
                self.assertEqual(path.with_suffix(".md").read_text().replace(path.stem, stem),
                                 (SIM / "oscillator-timing/records" / f"{stem}.md").read_text())

    def test_replay_the_timing_pair_with_the_core_probes(self):
        """A pair taken with the committed bench replays exactly, the
        core-stopped comparison graded."""
        experiment = self.root / "sim/oscillator-timing"
        for corner, stem in (("tt", "20261228-012049-69fe74"), ("hh", "20261228-012049-388a0c"),
                             ("ll", "20261228-012611-8c55af")):
            with self.subTest(corner=corner):
                bundle = SIM / "oscillator-timing/runs" / stem
                stdout = io.StringIO()
                with redirect_stdout(stdout):
                    rc = cli.main(["osc-record", str(experiment), str(bundle / "klt-report.json"),
                                   "--timing", "--corners", corner, "--refined-report",
                                   str(bundle / "refined-klt-report.json")])
                self.assertEqual(rc, 0)
                path = Path(stdout.getvalue().split("record: ")[1].split(" (")[0])
                replay = json.loads(path.read_text())
                original = json.loads((SIM / "oscillator-timing/records" / f"{stem}.json").read_text())
                self.assertEqual(replay["units"], original["units"])
                self.assertEqual(replay["numerical_check"], original["numerical_check"])
                self.assertTrue(all(u["comparisons"]["R10_core_stopped"] for u in replay["units"]))
                self.assertEqual(path.with_suffix(".md").read_text().replace(path.stem, stem),
                                 (SIM / "oscillator-timing/records" / f"{stem}.md").read_text())

    def test_a_sweep_replaced_after_its_first_read_is_recorded_as_read(self):
        """The verdict, the record ID's digest suffix and the retained report
        come from the one read of the report: a full sweep replaced on disk
        right after that read (here by one that reads 14 MHz at code 140) is
        judged, named and kept as it was read."""
        body = report(*(unit(c, f_clk=f, voh=1.8, vol=0.0) for c, f in sweep(range(256)).items()))
        body["environment"]["netlist_sha256"] = testbench.load(SIM / "oscillator").netlist_sha256
        original = json.dumps(body)
        replaced = json.dumps(report(*(unit(c, f_clk=f, voh=1.8, vol=0.0)
                                       for c, f in shifted(range(256), 0.875).items())))
        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "report.json"
            report_path.write_text(original)
            out = self.root / "sim/oscillator"
            stdout = io.StringIO()
            with replaced_after_first_read(report_path, replaced), redirect_stdout(stdout):
                rc = cli.main(["osc-record", str(out / "testbench/tb.json"), str(report_path), "--corners", "tt"])
            self.assertEqual(rc, 0)
            self.assertEqual(report_path.read_text(), replaced)
            path = Path(stdout.getvalue().split("record: ")[1].split(" (")[0])
            rec = json.loads(path.read_text())
            self.assertEqual((rec["status"], rec["judge"]["code_opt"], rec["codes"]["140"]), ("pass", 140, 16e6))
            self.assertEqual(rec["record_id"][-6:], hashlib.sha256(original.encode()).hexdigest()[:6])
            self.assertNotEqual(rec["record_id"][-6:], hashlib.sha256(replaced.encode()).hexdigest()[:6])
            self.assertEqual((out / "runs" / rec["record_id"] / "klt-report.json").read_text(), original)

    def test_mode_must_match_the_experiment_before_recording(self):
        timing = SIM / "oscillator-timing/runs/20261224-100430-806fb1/klt-report.json"
        sweep = SIM / "oscillator/runs/20261226-182410-b4c2a1/klt-report.json"
        self.reject("oscillator-convergence", timing, ["--timing"], "--timing")
        self.reject("oscillator-convergence", sweep, [], "--refined-report", corner="hh")
        self.reject("oscillator-timing", timing, [], "--timing")
        self.reject("oscillator", sweep, ["--refined-report", str(sweep)], "--refined-report")

    def test_previous_dut_is_rejected_even_in_the_right_mode(self):
        self.reject("oscillator-timing", SIM / "oscillator-timing/runs/20261224-100430-806fb1/klt-report.json",
                    ["--timing"], "netlist digest")
        self.reject("oscillator", SIM / "oscillator/runs/20261226-182410-b4c2a1/klt-report.json",
                    [], "netlist digest", corner="hh")

    def test_convergence_rejects_a_set_envelope(self):
        pair = SIM / "oscillator-convergence/runs/20261226-214227-976c3c"
        self.reject("oscillator-convergence", pair / "klt-report.json",
                    ["--refined-report", str(pair / "refined-klt-report.json"), "--set-report", "absent.json"],
                    "--set-report", corner="ll")


class OscRecordTest(unittest.TestCase):
    def test_code_of_round_trips(self):
        for code in (0, 1, 99, 128, 255):
            self.assertEqual(oscrecord.code_of(corner_id(code)), code)

    def test_full_sweep_calibrates(self):
        result = oscrecord.judge(sweep(range(256)), POINT, full=True)
        self.assertEqual(result["code_opt"], 140)
        self.assertTrue(result["comparisons"]["sweep_complete"])

    def test_gapped_or_truncated_sweep_is_not_calibrated(self):
        for codes in (range(0, 256, 2), range(128)):
            result = oscrecord.judge(sweep(codes), POINT, full=True)
            self.assertFalse(result["comparisons"]["sweep_complete"])
            self.assertNotIn("code_opt", result)

    def test_no_adjacent_pair_grades_no_step(self):
        result = oscrecord.judge(sweep([99]), POINT, full=False)
        self.assertIsNone(result["max_abs_step_hz"])
        self.assertIsNone(result["comparisons"]["R3_step_le_80k"])
        self.assertIsNone(result["comparisons"]["R3_direction"])

    def test_one_collapsed_unit_is_not_masked(self):
        units = [unit(0, voh=1.8, vol=0.0), unit(1, voh=1.0, vol=0.5)]
        self.assertEqual(oscrecord.worst_levels(units), (1.0, 0.5))

    def test_qualified_names_are_not_reported_missing(self):
        qualified = report(unit(3, **{"tran.f_clk": 16e6, "tran.voh": 1.8, "tran.vol": 0.0}))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            path.write_text(json.dumps(qualified))
            _, rec = oscrecord.record(path, Path(tmp), full=False, point=POINT,
                                      claim="c")
            self.assertEqual(rec["status"], "fail")
            self.assertIn("R3_direction", rec["judge"]["ungraded"])
            self.assertEqual(rec["report_problems"], [])
            markdown = next((Path(tmp) / "records").glob("*.md")).read_text()
            self.assertIn("largest adjacent step: n/a", markdown)

    def write(self, tmp, body, **kwargs):
        path = Path(tmp) / "report.json"
        path.write_text(json.dumps(body))
        kwargs = {"full": False, "point": POINT, "claim": "c", **kwargs}
        return oscrecord.record(path, Path(tmp), **kwargs)

    def test_retained_report_is_redacted(self):
        body = report(unit(3, f_clk=16e6, voh=1.8, vol=0.0))
        body["environment"]["ngspice_binary"] = f"{Path.home()}/bin/ngspice"
        with tempfile.TemporaryDirectory() as tmp:
            _, rec = self.write(tmp, body)
            kept = (Path(tmp) / "runs" / rec["record_id"] / "klt-report.json").read_text()
        self.assertTrue(rec["report_redacted"])
        self.assertIn("$HOME/bin/ngspice", kept)
        self.assertNotIn(str(Path.home()), kept)

    def test_provenance_comes_from_the_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, rec = self.write(tmp, report(unit(3, f_clk=16e6), backend="batch"))
        self.assertEqual(rec["backend"], "batch")
        self.assertEqual(rec["provenance"]["pdk"], {"version": "r"})

    def test_judge_stamp_is_kept_when_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, rec = self.write(tmp, report(unit(3, f_clk=16e6)), judged_by={"harness_version": "1"})
            self.assertEqual(rec["judged_by"], {"harness_version": "1"})
        with tempfile.TemporaryDirectory() as tmp:
            _, plain = self.write(tmp, report(unit(3, f_clk=16e6)))
        self.assertNotIn("judged_by", plain)

    def refused(self):
        """A sharded batch report every unit of which the fleet refused to launch."""
        body = report(*[unit(c) for c in range(4)], backend="batch")
        for u in body["corners"]:
            u["status"] = "error"
            u["diagnostics"] = [{"severity": "error", "code": "lost_shard", "message": "shared vCPU budget exceeded"}]
        body["environment"]["remote"] = {
            "unlaunched_shards": 2, "unrun_units": 4, "resumable": True, "shard_map": "out/batch-shards.json",
            "job_ceiling": {"unit_count": 4, "job_unit_count": 2, "job_bound_s": 240.0, "exceeds_ceiling": False},
            "run": {"observed_launched_jobs": 0},
        }
        return body

    def test_problems_are_grouped_by_reason_with_a_count(self):
        body = self.refused()
        body["corners"][0]["status"] = "fail"
        body["corners"][0]["diagnostics"] = []
        problems = oscrecord.unit_problems(body["corners"])
        self.assertEqual(problems[0], "3 unit(s) are 'error' (lost_shard): shared vCPU budget exceeded")
        self.assertEqual(problems[1], "1 unit(s) are 'fail'")
        self.assertTrue(problems[2].startswith("4 unit(s) carry no f_clk reading (first "))

    def test_fleet_refusal_is_recorded_as_an_error_with_its_cause(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            path.write_text(json.dumps(self.refused()))
            _, rec = oscrecord.record(path, Path(tmp), full=True, point=POINT, claim="c")
            markdown = next((Path(tmp) / "records").glob("*.md")).read_text()
        self.assertEqual(rec["status"], "error")
        self.assertEqual(rec["codes"], {})
        self.assertEqual(rec["fleet"]["unrun_units"], 4)
        self.assertTrue(rec["fleet"]["resumable"])
        self.assertEqual(rec["fleet"]["job_ceiling"]["job_bound_s"], 240.0)
        self.assertIn("4 unit(s) are 'error' (lost_shard): shared vCPU budget exceeded", markdown)
        self.assertIn("4 of 4 unit(s) never ran: 2 shard(s) left submitted", markdown)
        self.assertIn("0 code(s); nothing graded", markdown)
        for claim in ("R2 graded", "Span:", "residual", "Declared trim direction"):
            self.assertNotIn(claim, markdown)

    def test_a_local_report_carries_no_fleet_block(self):
        self.assertIsNone(oscrecord.fleet_state(report(unit(3, f_clk=16e6))))

    def test_set_envelope_is_kept_and_summarised(self):
        envelope = {
            "schema_version": 1, "status": "error", "request_count": 3, "max_in_flight": 1,
            "submitted": 1, "refused": 3, "refused_codes": ["not_launched"],
            "requests": [
                {"index": 0, "request": f"{Path.home()}/s/tt/tt.request.json", "status": "error",
                 "exit_code": 4, "job_ids": ["klt-sim-a", "klt-sim-b"],
                 "error": {"code": "not_launched", "message": "still pending"}},
                {"index": 1, "request": f"{Path.home()}/s/ll/ll.request.json", "status": "error",
                 "exit_code": 4, "job_ids": [], "error": {"code": "not_launched"}},
            ],
        }
        summary = oscrecord.set_summary(envelope)
        self.assertEqual(summary["refused_codes"], ["not_launched"])
        self.assertEqual(summary["members"][0], {
            "index": 0, "request": "tt.request.json", "status": "error", "exit_code": 4,
            "error_code": "not_launched", "job_ids": ["klt-sim-a", "klt-sim-b"]})
        self.assertEqual(summary["members"][1]["job_ids"], [])
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "set-report.json").write_text(json.dumps(envelope))
            path = Path(tmp) / "report.json"
            path.write_text(json.dumps(self.refused()))
            _, rec = oscrecord.record(path, Path(tmp), full=True, point=POINT, claim="c",
                                      set_report=Path(tmp) / "set-report.json")
            kept = (Path(tmp) / "runs" / rec["record_id"] / "set-report.json").read_text()
            markdown = (Path(tmp) / "records" / f"{rec['record_id']}.md").read_text()
        self.assertEqual(rec["fleet"]["set"]["members"][1]["request"], "ll.request.json")
        self.assertIn("$HOME/s/tt/tt.request.json", kept)
        self.assertNotIn(str(Path.home()), kept)
        self.assertIn("member 1 `ll.request.json` error (not_launched)", markdown)

    def test_a_run_that_completed_in_a_set_is_not_said_to_have_unrun_units(self):
        body = report(*[unit(c, f_clk=f, voh=1.8, vol=0.0) for c, f in sweep(range(256)).items()],
                      backend="batch")
        envelope = {"request_count": 1, "requests": [
            {"index": 0, "request": "tt.request.json", "status": "ok", "exit_code": 0, "job_ids": ["klt-sim-a"]}]}
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "set-report.json").write_text(json.dumps(envelope))
            _, rec = self.write(tmp, body, full=True, set_report=Path(tmp) / "set-report.json")
            markdown = (Path(tmp) / "records" / f"{rec['record_id']}.md").read_text()
        self.assertEqual(rec["status"], "pass")
        self.assertEqual(list(rec["fleet"]), ["set"])
        self.assertIn("member 0 `tt.request.json` ok, 1 job(s)", markdown)
        for claim in ("never ran", "## Fleet", "--resume"):
            self.assertNotIn(claim, markdown)

    def test_a_set_envelope_replaced_after_its_read_is_kept_as_summarised(self):
        """The set summary and the retained envelope come from the one read
        of the envelope: one replaced on disk right after that read is
        summarised and kept as it was read."""
        envelope = {"request_count": 1, "requests": [
            {"index": 0, "request": "tt.request.json", "status": "ok", "exit_code": 0, "job_ids": ["klt-sim-a"]}]}
        body = report(*[unit(c, f_clk=f, voh=1.8, vol=0.0) for c, f in sweep(range(256)).items()],
                      backend="batch")
        with tempfile.TemporaryDirectory() as tmp:
            set_report = Path(tmp) / "set-report.json"
            set_report.write_text(json.dumps(envelope))
            with replaced_after_first_read(set_report, json.dumps({"request_count": 0, "requests": []})):
                _, rec = self.write(tmp, body, full=True, set_report=set_report)
            self.assertEqual(json.loads(set_report.read_text()), {"request_count": 0, "requests": []})
            self.assertEqual(rec["fleet"]["set"]["members"][0]["job_ids"], ["klt-sim-a"])
            kept = (Path(tmp) / "runs" / rec["record_id"] / "set-report.json").read_text()
            self.assertEqual(json.loads(kept), envelope)

    def test_mislabelled_run_is_refused(self):
        body = report(unit(3, f_clk=16e6))
        wrong = [{"backend": "batch"},
                 {"point": PvtPoint(Corner("hh", ("hh",)), 25, 1.8)},
                 {"point": PvtPoint(Corner("tt", ("tt",)), 85, 1.8)},
                 {"point": PvtPoint(Corner("tt", ("tt",)), 25, 1.62)}]
        for kwargs in wrong:
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(ValueError):
                    self.write(tmp, body, **kwargs)
                self.assertFalse((Path(tmp) / "records").exists())

    def test_timing_readings(self):
        u = unit(5, i_active=-80e-6, i_standby_1=-7e-9, i_standby_2=-9e-9,
                 i_standby_3=-8e-9, clk_standby_max=0.01, voh=1.8, vol=0.0)
        for name, times in (("t_start", [200e-9]), ("f_clk", [0.0, 10.0, 20.0]),
                            ("n_fall", [5.0, 16.0])):
            u["measurements"].append({"name": name, "value": 1.0, "crossings": {"times": times}})
        result = oscrecord.timing_of(u, 1.8)
        self.assertAlmostEqual(result["startup_s"], 185e-9)
        self.assertEqual((result["duty_min"], result["duty_max"]), (0.5, 0.6))
        self.assertFalse(result["comparisons"]["R8_duty_48_to_52pct"])
        self.assertAlmostEqual(result["i_standby_max_a"], 9e-9)
        self.assertIsNone(oscrecord.timing_of(unit(5), 1.8)["comparisons"]["R9_active_le_120uA"])

    def test_standby_windows_read_every_window_and_the_peak(self):
        u = unit(5, i_active=-80e-6, i_standby_00=-7e-9, i_standby_01=-9.5e-9, i_standby_02=-9e-9,
                 i_standby_peak=-9.6e-9, clk_standby_max=0.01, voh=1.8, vol=0.0)
        result = oscrecord.timing_of(u, 1.8)
        self.assertEqual((result["i_standby_windows"], result["i_standby_first_a"], result["i_standby_last_a"]),
                         (3, 7e-9, 9e-9))
        self.assertAlmostEqual(result["i_standby_max_a"], 9.5e-9)
        self.assertAlmostEqual(result["i_standby_peak_a"], 9.6e-9)
        self.assertTrue(result["comparisons"]["R10_standby_le_200nA"])
        self.assertTrue(result["comparisons"]["R10_peak_le_200nA"])
        unreadable = unit(5, i_standby_00=-7e-9, i_standby_01=None, i_standby_02=-9e-9)
        self.assertEqual(oscrecord.timing_of(unreadable, 1.8)["i_standby_windows"], 1)
        bare = oscrecord.timing_of(unit(5), 1.8)
        self.assertEqual((bare["i_standby_windows"], bare["i_standby_max_a"], bare["i_standby_peak_a"]), (0, None, None))
        self.assertIsNone(bare["comparisons"]["R10_standby_le_200nA"])
        self.assertIsNone(bare["comparisons"]["R10_peak_le_200nA"])
        spike = oscrecord.timing_of(unit(5, i_standby_00=-7e-9, i_standby_peak=-300e-9), 1.8)["comparisons"]
        self.assertTrue(spike["R10_standby_le_200nA"])
        self.assertFalse(spike["R10_peak_le_200nA"])

    def test_core_probes_show_a_stopped_core_and_grade_without_clk(self):
        """CHG, DRV and CAP over the standby interval: all three below
        0.1 VDD grade the core stopped; one excursion fails it; a unit
        without all three leaves it ungraded, whatever CLK_OUT reads."""
        def core(**probes):
            return oscrecord.timing_of(unit(5, clk_standby_max=0.01, **probes), 1.8)
        stopped = core(chg_standby_max=1e-7, drv_standby_max=2e-7, cap_standby_max=1e-3)
        self.assertAlmostEqual(stopped["core_standby_max_v"], 1e-3)
        self.assertTrue(stopped["comparisons"]["R10_core_stopped"])
        self.assertTrue(stopped["comparisons"]["R10_clk_below_0.1VDD"])
        charging = core(chg_standby_max=1.8, drv_standby_max=2e-7, cap_standby_max=1e-3)
        self.assertAlmostEqual(charging["core_standby_max_v"], 1.8)
        self.assertFalse(charging["comparisons"]["R10_core_stopped"])
        self.assertTrue(charging["comparisons"]["R10_clk_below_0.1VDD"])
        for partial in ({"chg_standby_max": 1e-7, "drv_standby_max": 1e-7},
                        {"drv_standby_max": 1e-7, "cap_standby_max": 1e-7}, {}):
            with self.subTest(probes=partial):
                self.assertIsNone(core(**partial)["core_standby_max_v"])
                self.assertIsNone(core(**partial)["comparisons"]["R10_core_stopped"])
        just_above = core(chg_standby_max=0.1 * 1.8 * 1.001, drv_standby_max=0.0, cap_standby_max=0.0)
        self.assertFalse(just_above["comparisons"]["R10_core_stopped"])
        without = oscrecord.timing_of(unit(5, clk_standby_max=0.01), 1.8, standby_probes=False)
        self.assertEqual(("core_standby_max_v" in without, "R10_core_stopped" in without["comparisons"]),
                         (False, False))

    def test_standby_monotone_reading(self):
        def monotone(*windows):
            values = {f"i_standby_{i:02d}": -w for i, w in enumerate(windows)}
            return oscrecord.timing_of(unit(5, **values), 1.8)["i_standby_monotone"]
        self.assertTrue(monotone(7e-9, 6.9e-9, 6.9e-9, 6.8e-9))
        self.assertFalse(monotone(7e-9, 6.9e-9, 7.1e-9, 6.8e-9))
        self.assertIsNone(monotone(7e-9))
        self.assertIsNone(monotone())
        unreadable = unit(5, i_standby_00=-7e-9, i_standby_01=None, i_standby_02=-9e-9)
        self.assertIsNone(oscrecord.timing_of(unreadable, 1.8)["i_standby_monotone"])

    def test_the_record_grades_against_the_shared_targets(self):
        def timing(startup_s, falls):
            u = unit(5, i_active=-80e-6, i_standby_1=-7e-9, i_standby_2=-9e-9,
                     i_standby_3=-8e-9, clk_standby_max=0.01, voh=1.8, vol=0.0)
            for name, times in (("t_start", [oscrecord.EN_RISE_S + startup_s]),
                                ("f_clk", [0.0, 1.0, 2.0]), ("n_fall", falls)):
                u["measurements"].append({"name": name, "value": 1.0, "crossings": {"times": times}})
            return oscrecord.timing_of(u, 1.8)["comparisons"]

        f_nom = targets.TARGET_FREQUENCY_HZ
        both_bounds = [targets.DUTY_MIN, 1.0 + targets.DUTY_MAX]
        on_the_bounds = timing(targets.STARTUP_MAX_S, both_bounds)
        self.assertTrue(on_the_bounds["R7_first_rise_le_2us"])
        self.assertTrue(on_the_bounds["R8_duty_48_to_52pct"])
        past_startup = timing(targets.STARTUP_MAX_S + 1e-9, both_bounds)
        self.assertFalse(past_startup["R7_first_rise_le_2us"])
        self.assertTrue(past_startup["R8_duty_48_to_52pct"])
        for duty in (targets.DUTY_MIN - 1e-3, targets.DUTY_MAX + 1e-3):
            with self.subTest(duty=duty):
                off_duty = timing(targets.STARTUP_MAX_S, [duty])
                self.assertTrue(off_duty["R7_first_rise_le_2us"])
                self.assertFalse(off_duty["R8_duty_48_to_52pct"])
        exact = oscrecord.spot_check([100, 140, 200], [f_nom + 0.5e6, f_nom, f_nom - 0.5e6])
        self.assertEqual((exact["code_opt"], exact["interior"]), (140, True))


EXTREME = PvtPoint(Corner("ll", ("ll",)), 25, 1.8)


def shifted(codes, scale):
    """A sweep whose frequency at every code is ``scale`` times the nominal one."""
    return {c: scale * (23.0e6 - c * 0.05e6) for c in codes}


class TimingNumericalCheckTest(unittest.TestCase):
    """Spec Section 7.3's numerical check of the timing bench's current
    windows: the bench at its own settings and at ``--solver refined-currents``
    recorded together, every shared window's two means and their ``dI`` kept."""

    PDK = type("P", (), {"model_lib_rel": "libs.tech/combined/sky130.lib.spice", "variant": "sky130A",
                         "design_include_rel": None})()
    RETAINED = SIM / "oscillator-timing/runs/20261227-112531-7a66c5/klt-report.json"

    def setUp(self):
        self.bench = testbench.load(SIM / "oscillator-timing")

    def stage(self, home, setting, solver, scale=1.0, name="oscillator-timing", pin=UNBATCHED, worker_pin=None):
        """A staged request over code 139 at ``solver`` and the retained local
        timing report as that request's run: the transient echoed per unit, the
        measurement stamp in the init, the solver options reported, and every
        current reading scaled by ``scale``. Unless ``pin`` is ``UNBATCHED``,
        the report is reshaped as a one-unit fleet job whose worker reports
        ``worker_pin``, by default the request's ``pin`` (``None``: an unpinned
        lone worker, as the fleet runs a one-unit request)."""
        directory = home / setting
        directory.mkdir()
        request = klt_sim.build_request(self.bench, self.PDK, [Corner("tt", ("tt",))],
                                        netlist=Path(directory / "frozen/timing.spice"), solver=solver,
                                        supply_v=ConvergenceTest.code_supply((139,)),
                                        threads_per_worker=None if pin is UNBATCHED or pin is None else pin)
        request_path = klt_sim.write_request(request, directory / f"{name}.request.json")
        body = json.loads(self.RETAINED.read_text())
        env = body["environment"]
        env["ngspice_init"]["lines"] = list(request["options"]["ngspice_init"])
        env["ngspice_options"] = request["options"].get("ngspice_options", {})
        env["threads_per_worker"] = 1
        for unit in body["corners"]:
            unit["analysis_args"] = request["analysis"]["args"]
            # the retained local report predates the core probes: stand them in
            unit["measurements"].extend(
                {"name": name, "value": value, "status": "pass"}
                for name, value in (("chg_standby_max", 1e-7), ("drv_standby_max", 1e-7),
                                    ("cap_standby_max", 1e-3)))
            for m in unit["measurements"]:
                if m["name"] == "i_active" or m["name"].startswith("i_standby_"):
                    m["value"] *= scale
        if pin is not UNBATCHED:
            env["backend"] = {"resolved": "batch"}
            env["remote"] = {"job_id": f"klt-sim-{setting}", "corner_ids": [u["corner_id"] for u in body["corners"]],
                             "worker_environment": {
                                 "ngspice_init": {"source": "request", "lines": list(request["options"]["ngspice_init"])},
                                 "threads_per_worker": pin if worker_pin is None else worker_pin,
                                 "simulator": {"binary_sha256": "a" * 64, "version_banner": "ngspice-47"},
                             }}
        report_path = directory / ("klt-report.json" if setting == "default" else "refined-klt-report.json")
        report_path.write_text(json.dumps(body))
        return request_path, report_path

    def output_bench(self, experiment):
        return replace(self.bench, directory=Path(experiment) / "testbench")

    def record(self, home, setting="default", **kwargs):
        report = home / setting / ("klt-report.json" if setting == "default" else "refined-klt-report.json")
        return oscrecord.record_timing(
            report, home / "experiment", point=POINT, claim=self.bench.claim, tb=self.bench,
            extra={"dut": self.bench.dut, "netlist_sha256": self.bench.netlist_sha256},
            refined_report_path=home / "refined" / "refined-klt-report.json", **kwargs)

    def test_the_check_keeps_every_shared_current_window_and_its_dI(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.stage(home, "default", "default")
            self.stage(home, "refined", "refined-currents", scale=1.001)
            path, rec = self.record(home)
            self.assertEqual(rec["status"], "pass")
            check = rec["numerical_check"]
            self.assertEqual(check["status"], "unresolved")
            self.assertIsNone(check["charge_bound_q_c"])
            self.assertEqual(check["solver_settings"]["default"]["reltol"], 1e-3)
            self.assertEqual(check["solver_settings"]["refined"]["abstol"], 1e-13)
            self.assertAlmostEqual(check["solver_settings"]["refined"]["tmax_s"], 0.1e-9)
            code, = check["codes"].values()
            self.assertIn("i_active", code["windows"])
            self.assertIn("i_standby_peak", code["windows"])
            self.assertEqual(len([n for n in code["windows"] if n.startswith("i_standby_")]), 40)
            active = code["windows"]["i_active"]
            self.assertAlmostEqual(active["dI_a"], active["previous_a"] * 1e-3, delta=active["previous_a"] * 1e-9)
            self.assertEqual(code["standby_peak_dI_a"], code["windows"]["i_standby_peak"]["dI_a"])
            self.assertEqual(code["max_standby_window_dI_a"], max(
                w["dI_a"] for n, w in code["windows"].items() if n.startswith("i_standby_") and n != "i_standby_peak"))
            self.assertLess(code["max_standby_window_dI_a"], code["standby_peak_dI_a"])
            self.assertEqual(code["dF_hz"], 0.0)
            bundle = path.parent.parent / "runs" / rec["record_id"]
            self.assertEqual(sorted(p.name for p in bundle.iterdir()),
                             ["default-request.json", "klt-report.json", "refined-klt-report.json", "refined-request.json"])
            for setting in ("default", "refined"):
                request = json.loads((bundle / f"{setting}-request.json").read_text())
                self.assertEqual(request["netlist"], "$REQUEST_DIR/frozen/timing.spice")
            _, replay = oscrecord.record_timing(
                bundle / "klt-report.json", home / "replay", point=POINT, claim=self.bench.claim, tb=self.bench,
                refined_report_path=bundle / "refined-klt-report.json")
            self.assertEqual(replay["numerical_check"], check)
            markdown = path.with_suffix(".md").read_text()
            self.assertIn("## Numerical check of the current integrals (spec Section 7.3)", markdown)
            self.assertIn("| i_active |", markdown)
            self.assertIn("abstol 1e-13", markdown)
            self.assertIn("largest standby window `dI`", markdown)
            self.assertIn("standby peak `dI`", markdown)
            # Without the rerun the record carries no check.
            _, plain = oscrecord.record_timing(
                home / "default" / "klt-report.json", home / "plain", point=POINT, claim=self.bench.claim,
                extra={"dut": self.bench.dut, "netlist_sha256": self.bench.netlist_sha256})
            self.assertNotIn("numerical_check", plain)

    def test_a_refined_report_or_request_replaced_after_its_read_is_kept_as_verified(self):
        """The retained refined report and both requests are the ones the
        pair was verified against: each replaced on disk right after its
        read stays under ``runs/`` as it was read, redacted as before."""
        for setting, name, staged in (("refined", "refined-klt-report.json", "refined-klt-report.json"),
                                      ("default", "default-request.json", "oscillator-timing.request.json"),
                                      ("refined", "refined-request.json", "oscillator-timing.request.json")):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                self.stage(home, "default", "default")
                self.stage(home, "refined", "refined-currents", scale=1.001)
                target = home / setting / staged
                with replaced_after_first_read(target, "{}") as first:
                    path, rec = self.record(home)
                self.assertEqual(rec["status"], "pass")
                self.assertEqual(target.read_text(), "{}")
                expected = home / "expected.json"
                cornerprobe.retain_bytes(first[0], expected, staging_dir=target.parent)
                kept = path.parent.parent / "runs" / rec["record_id"] / name
                self.assertEqual(kept.read_text(), expected.read_text())

    def test_the_rerun_must_be_the_bench_at_a_refined_setting(self):
        def refuses(home, message):
            with self.assertRaisesRegex(ValueError, message):
                self.record(home)
            self.assertFalse((home / "experiment").exists())

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.stage(home, "default", "default")
            self.stage(home, "refined", "default")
            refuses(home, "Section 7.3 rerun")
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.stage(home, "default", "default")
            _, refined = self.stage(home, "refined", "refined-currents")
            body = json.loads(refined.read_text())
            body["environment"]["netlist_sha256"] = "0" * 64
            refined.write_text(json.dumps(body))
            refuses(home, "netlist digest")
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.stage(home, "default", "default")
            _, refined = self.stage(home, "refined", "refined-currents")
            body = json.loads(refined.read_text())
            body["corners"][0]["analysis_args"] = "0.05n 33.1u 0 0.2n"
            refined.write_text(json.dumps(body))
            refuses(home, "executed transient differs")
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.stage(home, "default", "default")
            self.stage(home, "refined", "refined-currents")
            (home / "refined" / "oscillator-timing.request.json").unlink()
            refuses(home, "no staged request")

    def test_timing_rejects_the_convergence_solver_and_wrong_default_bench(self):
        for solver, message in (("refined", "abstol"), ("refined-currents", "default solver options")):
            with self.subTest(solver=solver), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                default, _ = self.stage(home, "default", "default")
                self.stage(home, "refined", solver)
                if solver == "refined-currents":
                    body = json.loads(default.read_text())
                    body["options"]["ngspice_options"] = {"reltol": 1e-3}
                    default.write_text(json.dumps(body))
                with self.assertRaisesRegex(ValueError, message):
                    self.record(home)
                self.assertFalse((home / "experiment").exists())

    def test_timing_rejects_wrong_refinements(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            default, _ = self.stage(home, "default", "default")
            refined, _ = self.stage(home, "refined", "refined-currents")
            before = json.loads(default.read_text())
            after = json.loads(refined.read_text())
            for name, value in (("reltol", 1e-3), ("abstol", 1e-12), ("chgtol", 1e-14), ("vntol", 1e-7)):
                changed = copy.deepcopy(after)
                changed["options"]["ngspice_options"][name] = value
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                    oscrecord.check_refinement(before, changed, solver="refined-currents")
            after["analysis"]["args"] = "0.05n 33.1u 0 0.05n"
            with self.assertRaisesRegex(ValueError, "Section 7.3"):
                oscrecord.check_refinement(before, after, solver="refined-currents")

    def test_incomplete_or_mismatched_timing_pairs_leave_no_files(self):
        cases = (
            ("report status", lambda body: body.update(status="error")),
            ("unit status", lambda body: body["corners"][0].update(status="error")),
            ("request planning", lambda body: body["corners"].clear()),
            ("request planning", lambda body: body["corners"].append(body["corners"][0])),
            ("f_clk", lambda body: body["corners"][0]["measurements"][1].update(value=None)),
            ("i_active", lambda body: body["corners"][0]["measurements"][3].update(value=float("nan"))),
            ("i_standby_00", lambda body: body["corners"][0]["measurements"].pop(4)),
            ("i_standby_peak", lambda body: next(m for m in body["corners"][0]["measurements"]
                                                  if m["name"] == "i_standby_peak").update(status="fail")),
            ("different executed stimuli", lambda body: body["corners"][0]["supply_v"].update(vt0=1.2)),
            ("same corners and models", lambda body: body["environment"]["corner_section_libs"][0].update(
                sha256="f" * 64)),
        )
        for setting in ("default", "refined"):
            with tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                _, default = self.stage(home, "default", "default")
                _, refined = self.stage(home, "refined", "refined-currents")
                path = default if setting == "default" else refined
                original = path.read_text()
                for message, edit in cases:
                    with self.subTest(setting=setting, message=message):
                        body = json.loads(original)
                        edit(body)
                        path.write_text(json.dumps(body))
                        with self.assertRaisesRegex(ValueError, message):
                            self.record(home)
                        self.assertFalse((home / "experiment").exists())

    def test_both_requests_must_read_the_corner_s_own_models(self):
        def section(body):
            body["corners"]["process"][0]["sections"][0]["section"] = "ss"

        def library(body):
            body["corners"]["process"][0]["sections"][0]["lib"] = "other.lib.spice"

        for edit in (section, library, lambda body: body["models"].update(lib="other.lib.spice")):
            with tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                requests = [self.stage(home, "default", "default")[0],
                            self.stage(home, "refined", "refined-currents")[0]]
                for path in requests:
                    body = json.loads(path.read_text())
                    edit(body)
                    path.write_text(json.dumps(body))
                with self.assertRaisesRegex(ValueError, "model (library|sections)"):
                    self.record(home)
                self.assertFalse((home / "experiment").exists())

    def test_a_local_pair_needs_an_identified_build_and_thread_count(self):
        for edit in (lambda env: env.pop("threads_per_worker"), lambda env: env.pop("engine_version"),
                     lambda env: env.pop("engine_build")):
            with tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                reports = [self.stage(home, "default", "default")[1],
                           self.stage(home, "refined", "refined-currents")[1]]
                for path in reports:
                    body = json.loads(path.read_text())
                    edit(body["environment"])
                    path.write_text(json.dumps(body))
                with self.assertRaisesRegex(ValueError, "cannot be verified"):
                    self.record(home)
                self.assertFalse((home / "experiment").exists())

    def test_fleet_evidence_must_agree_with_the_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.stage(home, "default", "default", pin=1)
            _, refined = self.stage(home, "refined", "refined-currents", pin=1)
            body = json.loads(refined.read_text())
            job = body["environment"]["remote"]
            job["runner_corner_section_libs"] = [{"sha256": "f" * 64}]
            refined.write_text(json.dumps(body))
            with self.assertRaisesRegex(ValueError, "worker model digests"):
                self.record(home)
            del job["runner_corner_section_libs"]
            job["worker_environment"]["ngspice_init"]["lines"].insert(0, "set num_threads=2")
            refined.write_text(json.dumps(body))
            with self.assertRaisesRegex(ValueError, "thread count conflicts"):
                self.record(home)
            self.assertFalse((home / "experiment").exists())

    def test_both_workers_must_honor_the_pin_even_if_they_agree(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.stage(home, "default", "default", pin=1, worker_pin=2)
            self.stage(home, "refined", "refined-currents", pin=1, worker_pin=2)
            with self.assertRaisesRegex(ValueError, "requested pin 1"):
                self.record(home)
            self.assertFalse((home / "experiment").exists())

    def test_a_fleet_rerun_needs_a_pinned_thread_setting_on_both_runs(self):
        """A one-unit fleet job's lone worker keeps the ambient thread setting
        unless the request pins it, and reports no pin: the record cannot
        verify the setting the two runs executed with, so it refuses them."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.stage(home, "default", "default", pin=None)
            self.stage(home, "refined", "refined-currents", pin=None)
            with self.assertRaisesRegex(ValueError, "cannot be verified"):
                self.record(home)
            self.assertFalse((home / "experiment").exists())
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            _, default = self.stage(home, "default", "default", pin=1)
            _, refined = self.stage(home, "refined", "refined-currents", pin=1)
            self.assertEqual(json.loads(default.read_text())["environment"]["remote"]["worker_environment"]
                             ["threads_per_worker"], 1)
            path, rec = self.record(home)
            self.assertEqual(rec["status"], "pass")
            self.assertEqual(rec["backend"], "batch")
            self.assertIn("numerical_check", rec)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.stage(home, "default", "default", pin=1)
            self.stage(home, "refined", "refined-currents", pin=1, worker_pin=2)
            with self.assertRaisesRegex(ValueError, "requested pin 1"):
                self.record(home)
            self.assertFalse((home / "experiment").exists())
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.stage(home, "default", "default", pin=1)
            self.stage(home, "refined", "refined-currents", pin=2)
            with self.assertRaisesRegex(ValueError, "different initialization or thread settings"):
                self.record(home)

    def test_the_refined_currents_request_is_the_section_7_3_refinement(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            for setting, solver in (("default", "default"), ("refined", "refined-currents")):
                directory = home / setting
                directory.mkdir()
                request = klt_sim.build_request(self.bench, self.PDK, [Corner("tt", ("tt",))],
                                                netlist=Path(directory / "frozen/timing.spice"), solver=solver,
                                                supply_v=ConvergenceTest.code_supply((139,)))
                klt_sim.write_request(request, directory / "r.request.json")
            default = json.loads((home / "default" / "r.request.json").read_text())
            refined = json.loads((home / "refined" / "r.request.json").read_text())
            self.assertEqual(default["analysis"], {"kind": "tran", "args": "0.05n 33.1u 0 0.2n"})
            self.assertEqual(refined["analysis"], {"kind": "tran", "args": "0.05n 33.1u 0 0.1n"})
            self.assertEqual(refined["options"]["ngspice_options"],
                             {"reltol": 1e-4, "abstol": 1e-13, "vntol": 1e-6, "chgtol": 1e-15})
            self.assertNotIn("ngspice_options", default["options"])
            self.assertEqual(default["measurements"], refined["measurements"])
            settings = oscrecord.check_refinement(default, refined, solver="refined-currents")
            self.assertEqual(settings["refined"]["tmax_s"] * 2, settings["default"]["tmax_s"])
        with self.assertRaisesRegex(ValueError, "solver must be one of"):
            klt_sim.build_request(self.bench, self.PDK, [Corner("tt", ("tt",))], netlist=Path("n.spice"),
                                  solver="refined-current", supply_v=ConvergenceTest.code_supply((139,)))


class SpotCheckTest(unittest.TestCase):
    """R4's interior-code condition graded from the codes a spot check holds."""

    def spot(self, codes, scale=1.0, direction=-1):
        table = shifted(codes, scale)
        ordered = sorted(table)
        return oscrecord.spot_check(ordered, [table[k] for k in ordered], declared_direction=direction)

    def test_adjacent_bracket_resolves_the_code(self):
        result = self.spot([100, 139, 140, 141, 200])
        self.assertEqual(result["code_opt"], 140)
        self.assertTrue(result["interior"])

    def test_bracket_with_a_gap_is_interior_when_it_holds_no_end_code(self):
        result = self.spot([100, 200])
        self.assertEqual(result["code_opt_range"], [100, 200])
        self.assertTrue(result["interior"])
        self.assertNotIn("code_opt", result)

    def test_bracket_with_a_gap_over_an_end_code_is_ungraded(self):
        self.assertIsNone(self.spot([0, 200])["interior"])
        self.assertIsNone(self.spot([100, 255])["interior"])

    def test_fast_extreme_target_beyond_the_end_code_is_a_clip(self):
        # every code 60 % too fast: even code 255 (16.4 MHz) cannot slow down to 16 MHz
        result = self.spot([0, 64, 128, 192, 255], scale=1.6)
        self.assertFalse(result["interior"])
        self.assertEqual(result["clip_end"], "high")

    def test_slow_extreme_target_below_the_end_code_is_a_clip(self):
        # every code 40 % too slow: even code 0 (13.8 MHz) cannot reach 16 MHz
        result = self.spot([0, 64, 128], scale=0.6)
        self.assertFalse(result["interior"])
        self.assertEqual(result["clip_end"], "low")

    def test_beyond_the_range_without_an_end_code_is_ungraded(self):
        self.assertIsNone(self.spot([64, 128, 192], scale=1.6)["interior"])
        self.assertIsNone(self.spot([64, 128, 192], scale=0.6)["interior"])

    def test_non_monotone_or_single_code_is_ungraded(self):
        table = {10: 20e6, 20: 19e6, 30: 19.5e6}
        self.assertIsNone(oscrecord.spot_check([10, 20, 30], [20e6, 19e6, 19.5e6])["interior"])
        self.assertIsNone(self.spot([140])["interior"])

    def test_an_exact_hit_is_that_code(self):
        table = {100: 16.5e6, 140: 16.0e6, 200: 15.5e6}
        result = oscrecord.spot_check([100, 140, 200], [16.5e6, 16.0e6, 15.5e6])
        self.assertEqual((result["code_opt"], result["interior"]), (140, True))

    def test_subset_record_grades_the_interior_code(self):
        # five codes around where a 32 % fast sweep crosses 16 MHz, two of them adjacent pairs
        body = report(*[unit(c, "ll", f_clk=f, voh=1.8, vol=0.0)
                        for c, f in shifted([215, 217, 218, 219, 221], 1.32).items()])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            path.write_text(json.dumps(body))
            _, rec = oscrecord.record(path, Path(tmp), full=False, point=EXTREME, claim="c")
            markdown = next((Path(tmp) / "records").glob("*.md")).read_text()
        self.assertEqual(rec["status"], "pass")
        self.assertEqual(rec["judge"]["code_opt"], 218)
        self.assertTrue(rec["judge"]["comparisons"]["R4_interior_code"])
        self.assertTrue(rec["judge"]["comparisons"]["R5_within_0.5pct"])
        self.assertEqual(rec["judge"]["ungraded"], [])
        self.assertIn("subset spot check", markdown)

    def test_passive_extreme_full_sweep_is_not_asked_for_the_reference_span(self):
        # every code 32 % too fast (the spec's fast passive extreme): the sweep no longer
        # reaches 12 MHz, which only the reference corner must, and code_opt moves up
        result = oscrecord.judge(shifted(range(256), 1.32), EXTREME, full=True, reference=False)
        self.assertNotIn("R4_span_reaches_12.0_to_20.64_MHz", result["comparisons"])
        self.assertNotIn("R2_15.92_to_16.08_MHz", result["comparisons"])
        self.assertTrue(result["comparisons"]["R4_interior_code"])
        self.assertEqual(result["code_opt"], 218)
        self.assertEqual((result["unused_codes_low_end"], result["unused_codes_high_end"]), (218, 37))
        reference = oscrecord.judge(shifted(range(256), 1.32), POINT, full=True)
        self.assertFalse(reference["comparisons"]["R4_span_reaches_12.0_to_20.64_MHz"])
        self.assertTrue(reference["comparisons"]["R4_interior_code"])

    def test_record_passes_reference_flag_from_the_corner(self):
        body = report(*[unit(c, "hh", f_clk=f, voh=1.8, vol=0.0)
                        for c, f in shifted(range(256), 0.79).items()])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            path.write_text(json.dumps(body))
            _, rec = oscrecord.record(path, Path(tmp), full=True,
                                      point=PvtPoint(Corner("hh", ("hh",)), 25, 1.8), claim="c")
        self.assertFalse(rec["judge"]["reference_sweep"])
        self.assertTrue(rec["judge"]["comparisons"]["R4_interior_code"])
        self.assertEqual(rec["status"], "pass")


class DutTest(unittest.TestCase):
    DUT = b"** comment\nR1 a b 1k\n.end\n"

    def test_embed_returns_body_hash(self):
        out, body = testbench.embed_dut(b"* @dut@\n", self.DUT, "d.spice",
                                        hashlib.sha256(self.DUT).hexdigest(), Path("tb.json"))
        self.assertEqual(out, b"R1 a b 1k\n")
        self.assertEqual(body, hashlib.sha256(b"R1 a b 1k").hexdigest())

    def test_marker_must_be_the_whole_line(self):
        with self.assertRaisesRegex(ValueError, "exactly once"):
            testbench.embed_dut(b"* @dut@ (code sweep)\n", self.DUT, "d.spice",
                                hashlib.sha256(self.DUT).hexdigest(), Path("tb.json"))

    def test_sha_mismatch_raises(self):
        with self.assertRaisesRegex(ValueError, "sha256 mismatch"):
            testbench.embed_dut(b"* @dut@\n", self.DUT, "d.spice", "0" * 64, Path("tb.json"))


class MeasureFormsRequestTest(unittest.TestCase):
    def test_scalar_request_shape(self):
        sim = Path(__file__).resolve().parents[1]
        for name in ("oscillator", "oscillator-timing"):
            tb = testbench.load(sim / name)
            pdk = type("P", (), {"model_lib_rel": "libs.tech/combined/sky130.lib.spice", "variant": "sky130A",
                                 "design_include_rel": None})()
            request = klt_sim.build_request(tb, pdk, [Corner("tt", ("tt",))],
                                            netlist=Path("n.spice"))
            self.assertNotIn("analysis_steps", request)
            self.assertEqual(request["analysis"]["kind"], "tran")
            names = [m["name"] for m in request["measurements"]]
            self.assertIn("f_clk", names)
            self.assertIn("voh", names)
            self.assertNotIn("tran1.", json.dumps(request["measurements"]))

    def test_sharding_and_capacity_retries_reach_the_request(self):
        sim = Path(__file__).resolve().parents[1]
        tb = testbench.load(sim / "oscillator")
        pdk = type("P", (), {"model_lib_rel": "libs.tech/combined/sky130.lib.spice", "variant": "sky130A",
                              "design_include_rel": None})()
        request = klt_sim.build_request(tb, pdk, [Corner("tt", ("tt",))], netlist=Path("n.spice"),
                                        timeout_s=60, hosts=5, capacity_retries=0)
        self.assertEqual(request["remote"], {"hosts": 5})
        self.assertEqual(request["batch"], {"capacity_retries": 0})
        self.assertEqual(request["options"]["timeout_s"], 60)
        for bad in ({"hosts": 0}, {"hosts": 2.5}, {"hosts": True}, {"capacity_retries": -1}):
            with self.assertRaises(ValueError):
                klt_sim.build_request(tb, pdk, [Corner("tt", ("tt",))], netlist=Path("n.spice"), **bad)
        plain = klt_sim.build_request(tb, pdk, [Corner("tt", ("tt",))], netlist=Path("n.spice"))
        self.assertNotIn("remote", plain)
        self.assertNotIn("batch", plain)


class ConvergenceTest(unittest.TestCase):
    """The pairwise solver check of spec Section 7.1 (two settings, one pair)."""

    #: The convergence bench as it stood on the keeper netlist (sha256
    #: 8c6f6a20...), which the retained pair `runs/20261226-214227-976c3c`
    #: was measured on. A report is only recorded against the bench that
    #: produced it, so that bundle is replayed on this one, not on the
    #: committed netlist.
    RETAINED = SIM / "tests/fixtures/keeper-netlist/sim/oscillator-convergence"

    def setUp(self):
        self.bench = testbench.load(SIM / "oscillator-convergence")
        self.retained_bench = testbench.load(self.RETAINED)

    def output_bench(self, experiment):
        return replace(self.bench, directory=Path(experiment) / "testbench")

    def retained_output_bench(self, experiment):
        return replace(self.retained_bench, directory=Path(experiment) / "testbench")

    def default_sweep(self):
        return {48: 20.55e6, 49: 20.50e6, 50: 20.478e6}

    def refined_sweep(self):
        return {48: 20.57e6, 49: 20.5269e6, 50: 20.48e6}

    def test_a_converged_pair_passes_at_both_settings(self):
        default = {1: 27.6884e6, 2: 27.6290e6}
        refined = {1: 27.6922e6, 2: 27.6300e6}
        check = oscrecord.convergence(default, refined, default_counts={1: 443, 2: 442},
                                     refined_counts={1: 443, 2: 442})
        pair, = check["pairs"]
        self.assertEqual(pair["codes"], [1, 2])
        self.assertAlmostEqual(pair["step_default_hz"] / 1e3, 59.4, places=2)
        self.assertAlmostEqual(pair["step_refined_hz"] / 1e3, 62.2, places=2)
        self.assertAlmostEqual(pair["solver_delta_hz"] / 1e3, 4.8, places=2)
        self.assertEqual(pair["solver_verdict"], "pass")
        self.assertEqual(pair["verdict"], "unresolved")
        self.assertIsNone(pair["u_hz"])
        self.assertIsNone(check["comparisons"]["R3_pairs_pass"])
        self.assertTrue(check["comparisons"]["solver_converged_le_0.05pct"])
        self.assertEqual(check["pair_verdicts"], ["unresolved"])

    def test_the_margin_leaves_an_unconverged_pair_unresolved(self):
        check = oscrecord.convergence(self.default_sweep(), self.refined_sweep())
        first, second = check["pairs"]
        self.assertEqual(first["verdict"], "unresolved")
        self.assertEqual(second["solver_verdict"], "unresolved")
        self.assertFalse(check["comparisons"]["solver_converged_le_0.05pct"])
        self.assertFalse(check["comparisons"]["R3_pairs_pass"])
        self.assertTrue(check["comparisons"]["R3_direction_refined"])
        self.assertAlmostEqual(check["max_abs_period_change"], abs(20.50e6 / 20.5269e6 - 1), places=9)
        self.assertEqual(check["codes_missing_from_refined"], [])

    def test_a_step_that_reverses_only_at_the_default_setting_fails_there(self):
        refined = self.refined_sweep()
        default = {48: 20.55e6, 49: 20.56e6, 50: 20.45e6}
        check = oscrecord.convergence(default, refined)
        self.assertFalse(check["comparisons"]["R3_direction_default"])
        self.assertTrue(check["comparisons"]["R3_direction_refined"])
        self.assertFalse(check["comparisons"]["R3_step_le_80k_default"])

    def test_a_reversal_only_at_the_refined_setting_is_unresolved(self):
        refined = {48: 20.57e6, 49: 20.58e6, 50: 20.48e6}
        check = oscrecord.convergence(self.default_sweep(), refined)
        self.assertEqual(check["pairs"][0]["solver_verdict"], "unresolved")
        self.assertFalse(check["comparisons"]["R3_direction_refined"])

    def test_one_sided_pair_grades_only_the_setting_that_measured_it(self):
        check = oscrecord.convergence({48: 20.55e6}, {48: 20.57e6, 49: 20.5e6})
        self.assertEqual(check["codes_missing_from_default"], [49])
        self.assertFalse(check["comparisons"]["same_codes_both_settings"])
        self.assertEqual(check["pairs"], [])
        self.assertIsNone(check["comparisons"]["R3_pairs_pass"])
        self.assertIsNone(check["comparisons"]["R3_direction_default"])
        self.assertIs(check["comparisons"]["R3_direction_refined"], True)
        self.assertIs(check["comparisons"]["R3_step_le_80k_refined"], True)

    def test_pair_verdict_boundaries(self):
        self.assertEqual(oscrecord.pair_verdict(80e3, 0), "pass")
        self.assertEqual(oscrecord.pair_verdict(80e3, 1), "unresolved")
        self.assertEqual(oscrecord.pair_verdict(81e3, 0), "fail")
        self.assertEqual(oscrecord.pair_verdict(0, 0), "fail")
        self.assertEqual(oscrecord.pair_verdict(1, 1), "unresolved")

    def test_solver_verdict_requires_stable_points_converged_periods_and_the_entire_interval(self):
        examples = [
            ({0: 16e6, 1: 15.9205e6}, {0: 16e6, 1: 15.9195e6}, "unresolved"),
            ({0: 16e6, 1: 15.96e6}, {0: 16.01e6, 1: 15.97e6}, "unresolved"),
            ({0: 16e6, 1: 15.91e6}, {0: 16e6, 1: 15.91e6}, "fail"),
            ({0: 16e6, 1: 16.01e6}, {0: 16e6, 1: 16.01e6}, "fail"),
        ]
        for default, refined, expected in examples:
            with self.subTest(default=default, refined=refined):
                pair, = oscrecord.convergence(default, refined, default_counts={0: 256, 1: 255},
                                              refined_counts={0: 256, 1: 255})["pairs"]
                self.assertEqual(pair["solver_verdict"], expected)
                self.assertEqual(pair["verdict"], "unresolved")

    def test_a_changed_or_missing_edge_count_withholds_the_solver_verdict(self):
        values = {0: 16e6, 1: 15.96e6}
        for counts in (None, {0: 257, 1: 255}):
            pair, = oscrecord.convergence(values, values, default_counts={0: 256, 1: 255},
                                          refined_counts=counts)["pairs"]
            self.assertEqual(pair["solver_verdict"], "unresolved")

    def test_period_change_exactly_at_the_limit_is_unconverged(self):
        code, = oscrecord.convergence({0: 20.01e6}, {0: 20e6})["codes"]
        self.assertFalse(code["converged"])

    def staged(self, tmp, solver, experiment="oscillator-convergence", **request_options):
        sim = Path(__file__).resolve().parents[1]
        tb = testbench.load(sim / experiment)
        pdk = type("P", (), {"model_lib_rel": "libs.tech/combined/sky130.lib.spice", "variant": "sky130A",
                             "design_include_rel": None})()
        request = klt_sim.build_request(tb, pdk, [Corner("tt", ("tt",))], netlist=Path("n.spice"),
                                        solver=solver, **request_options)
        path = Path(tmp) / f"{solver}.request.json"
        path.write_text(json.dumps(request))
        return path

    def test_the_committed_convergence_bench_sits_on_the_section_7_1_window(self):
        sim = Path(__file__).resolve().parents[1]
        tb = testbench.load(sim / "oscillator-convergence")
        self.assertEqual(tb.analyses, ("tran 0.05n 21.015u 0 0.2n",))
        for form in tb.measure_forms:
            self.assertEqual((form["crossings"]["from"], form["crossings"]["to"]), ("5.015u", "21.015u"))
        self.assertEqual(sorted(tb.corners_names) if hasattr(tb, "corners_names") else sorted(tb.corners),
                         ["hh", "ll", "tt"])

    def test_the_refined_request_is_the_section_7_1_rerun_and_is_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            default = json.loads(self.staged(tmp, "default").read_text())
            refined = json.loads(self.staged(tmp, "refined").read_text())
            self.assertEqual(default["analysis"]["args"], "0.05n 21.015u 0 0.2n")
            self.assertEqual(default["options"]["ngspice_options"], {
                "reltol": 1e-4, "vntol": 1e-7, "chgtol": 1e-17})
            self.assertEqual(refined["analysis"]["args"], "0.05n 21.015u 0 0.1n")
            refined_options = refined["options"]["ngspice_options"]
            self.assertEqual(refined_options["reltol"], 1e-5)
            self.assertEqual(refined_options["abstol"], 1e-12)
            self.assertEqual(refined_options["vntol"], 1e-8)
            default_chgtol = default["options"]["ngspice_options"]["chgtol"]
            self.assertAlmostEqual(refined_options["chgtol"] / default_chgtol, 1e-3, delta=1e-15)
            settings = oscrecord.check_refinement(default, refined)
            self.assertEqual(settings["default"]["reltol"], 1e-4)
            self.assertEqual(settings["default"]["chgtol"], 1e-17)
            self.assertEqual(settings["refined"]["reltol"], 1e-5)
            self.assertAlmostEqual(settings["refined"]["tmax_s"], 1e-10)
            self.assertAlmostEqual(settings["default"]["tmax_s"], 2e-10)
            with self.assertRaises(ValueError):
                oscrecord.check_refinement(default, default)
            with self.assertRaises(ValueError):
                oscrecord.check_refinement(refined, default)
            with self.assertRaises(ValueError):
                klt_sim.build_request(testbench.load(Path(__file__).resolve().parents[1]
                                                     / "oscillator-convergence"),
                                      type("P", (), {"model_lib_rel": "libs.tech/combined/sky130.lib.spice", "variant": "sky130A",
                                                     "design_include_rel": None})(),
                                      [Corner("tt", ("tt",))], netlist=Path("n.spice"), solver="loose")

    def test_refinement_uses_the_comparator_manifest_tolerance(self):
        with tempfile.TemporaryDirectory() as tmp:
            requests = [json.loads(self.staged(tmp, solver, experiment="comparator-delay-rc").read_text())
                        for solver in ("default", "refined")]
        self.assertEqual([r["options"]["ngspice_options"]["reltol"] for r in requests], [1e-4, 1e-5])
        times = [klt_sim.parse_tran(r["analysis_steps"][0]["analysis"]["args"]).tmax for r in requests]
        self.assertEqual(times[1], times[0] / 2)

    def test_a_transient_without_a_maximum_step_gets_half_its_step(self):
        self.assertEqual(klt_sim.refined_analysis("tran", "0.05n 3u 0"), {"kind": "tran", "args": "0.05n 3u 0 0.025n"})
        self.assertEqual(klt_sim.refined_analysis("ac", "dec 10 1 1g"), {"kind": "ac", "args": "dec 10 1 1g"})

    def test_a_transient_without_a_maximum_step_gets_half_the_ngspice_default(self):
        """The third argument is tstart, so the ceiling goes in the fourth
        and is half of min(tstep, (tstop - tstart) / 50)."""
        for args, expected in (
                ("1n 20n", "1n 20n 0 2e-10"),          # (tstop - tstart) / 50 = 0.4n
                ("1n 20n 0", "1n 20n 0 2e-10"),
                ("1n 1u", "1n 1u 0 0.5n"),             # tstep is the smaller
                ("1n 1u 0 0", "1n 1u 0 0.5n"),
                ("1n 20n 10n uic", "1n 20n 10n 1e-10 uic"),
                ("1n 20n 0 2e-10", "1n 20n 0 1e-10")):
            with self.subTest(args=args):
                self.assertEqual(klt_sim.refined_analysis("tran", args)["args"], expected)

    def test_the_guard_reads_the_ceiling_the_default_run_really_has(self):
        def request(args, reltol=None):
            body = {"analysis": {"kind": "tran", "args": args}}
            if reltol:
                body["options"] = {"ngspice_options": {"reltol": reltol}}
            return body

        default = request("1n 20n 0")
        self.assertAlmostEqual(oscrecord.solver_settings(default)["tmax_s"] / 1e-9, 0.4)
        oscrecord.check_refinement(default, request("1n 20n 0 0.2n", 1e-4))
        for args in ("1n 20n 0 0.5n",      # looser than the default run's 0.4n
                     "1n 20n 0.5n",        # moves tstart, leaves the ceiling
                     "1n 20n 10n 0.1n"):   # another window
            with self.subTest(args=args), self.assertRaises(ValueError):
                oscrecord.check_refinement(default, request(args, 1e-4))
        with self.assertRaises(ValueError):
            oscrecord.check_refinement({"analysis_steps": []}, request("1n 20n 0 0.2n", 1e-4))
        self.assertEqual(klt_sim._scale_number("1n", 0.5), "0.5n")
        self.assertEqual(klt_sim._scale_number("0.05n", 0.5), "0.025n")
        self.assertEqual(klt_sim._scale_number("2n", 0.5), "1n")
        self.assertAlmostEqual(klt_sim.spice_number("0.2n"), 2e-10)
        for bad in ("abc", "2x"):
            with self.assertRaises(ValueError):
                klt_sim.spice_number(bad)

    def write_run(self, out, solver, body, **request_options):
        """Synthetic execution with a complete sequence of rising edges in the declared window."""
        out.mkdir()
        body = copy.deepcopy(body)
        codes = [oscrecord.code_of(u["corner_id"]) for u in body["corners"]]
        axis = request_options.setdefault("supply_v", self.code_supply(codes))
        request = json.loads(self.staged(out, solver, **request_options).read_text())
        for index, u in enumerate(body["corners"]):
            u.update(process="tt", temperature_c=request["corners"]["temperature_c"][0],
                     supply_v={source: values[index] for source, values in axis.items()})
        body["environment"].setdefault("netlist_sha256", self.bench.netlist_sha256)
        body["environment"].update(engine="ngspice", ngspice_options=request["options"].get("ngspice_options", {}),
                                   ngspice_init={"source": "request", "lines": request["options"]["ngspice_init"]})
        for u in body["corners"]:
            u["analysis_args"] = request["analysis"]["args"]
            hz = oscrecord.reading(u, "f_clk")
            count = int(16e-6 * hz + 0.5)
            times = [5.015e-6 + (i + 0.5) / hz for i in range(count)]
            series = {"truncated": False, "times": times, "edges": ["rise"] * count}
            f = next(m for m in u["measurements"] if m["name"] == "f_clk")
            f.update(status="pass", crossings={**series, "reductions": {"period": {"n": count - 1}}})
            u["measurements"].append({"name": "n_rise", "value": count, "status": "pass", "crossings": series})
        path = out / "report.json"
        path.write_text(json.dumps(body))
        return path

    def convergence_record(self, tmp, default_body, refined_body, *, full=False, **kwargs):
        scratch = Path(tempfile.mkdtemp(dir=tmp))
        paths = [self.write_run(scratch / solver, solver, body)
                 for solver, body in (("default", default_body), ("refined", refined_body))]
        return oscrecord.record_convergence(*paths, self.output_bench(Path(tmp) / "experiment"),
                                            full=full, point=POINT, **kwargs)

    def test_rejects_an_entire_default_report_beside_the_refined_request(self):
        inputs = report(unit(48, f_clk=20.55e6, voh=1.9, vol=-0.1), unit(49, f_clk=20.50e6, voh=1.9, vol=-0.1))
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            default = self.write_run(home / "default", "default", inputs)
            refined = self.write_run(home / "refined", "refined", inputs)
            real = json.loads(refined.read_text())

            def refused(expected):
                with self.assertRaisesRegex(ValueError, expected):
                    oscrecord.record_convergence(default, refined, self.output_bench(home / "exp"),
                                                 full=False, point=POINT)
                self.assertFalse((home / "exp" / "records").exists())

            refined.write_bytes(default.read_bytes())
            refused("ngspice options")
            for args in (None, "0.05n 21.015u 0 0.2n"):
                wrong = copy.deepcopy(real)
                wrong["corners"][1]["analysis_args"] = args
                refined.write_text(json.dumps(wrong))
                refused("executed transient")
            wrong = copy.deepcopy(real)
            wrong["environment"]["ngspice_init"]["lines"] = ["set numdgt=10"]
            refined.write_text(json.dumps(wrong))
            refused("measurement definitions")
            refined.write_text(json.dumps(real))
            request_path = refined.parent / "refined.request.json"
            request = json.loads(request_path.read_text())
            request["measurements"][0]["crossings"]["from"] = "6u"
            request_path.write_text(json.dumps(request))
            refused("grading window")

    def test_each_report_must_hold_its_own_request_s_rows(self):
        inputs = report(unit(48, f_clk=20.55e6, voh=1.9, vol=-0.1), unit(49, f_clk=20.50e6, voh=1.9, vol=-0.1))
        for setting in ("default", "refined"):
            with self.subTest(setting=setting), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                paths = [self.write_run(home / name, name, inputs) for name in ("default", "refined")]
                request = home / setting / f"{setting}.request.json"
                body = json.loads(request.read_text())
                body["corners"]["supply_v"] = self.code_supply((49, 48))
                request.write_text(json.dumps(body))
                with self.assertRaisesRegex(ValueError, f"{setting}: unit 0 is not row 0"):
                    oscrecord.record_convergence(*paths, self.output_bench(home / "exp"), full=False, point=POINT)
                self.assertFalse((home / "exp" / "records").exists())

    def test_paired_short_transients_cannot_grade_a_long_window(self):
        retained = SIM / "oscillator-convergence/runs/20261226-214227-976c3c"
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            for setting, name in (("default", "klt-report.json"), ("refined", "refined-klt-report.json")):
                req_name = setting + "-request.json"
                req = json.loads((retained / req_name).read_text())
                req["analysis"]["args"] = req["analysis"]["args"].replace("21.015u", "12.015u")
                req["analysis_overrides"][0]["args"] = req["analysis"]["args"]
                (home / req_name).write_text(json.dumps(req))
                body = json.loads((retained / name).read_text())
                for u in body["corners"]:
                    u["analysis_args"] = req["analysis"]["args"]
                    freq, count = u["measurements"][:2]
                    for m in (freq, count):
                        series = m["crossings"]
                        times = [t for t in series["times"] if t <= 12.015e-6]
                        series.update(times=times, edges=["rise"] * len(times))
                    intervals = [b - a for a, b in zip(times, times[1:])]
                    count["value"] = len(times)
                    freq["crossings"]["reductions"]["period"] = {
                        "n": len(intervals), "mean": statistics.mean(intervals),
                        "std": statistics.pstdev(intervals), "min": min(intervals), "max": max(intervals),
                    }
                    freq["value"] = len(intervals) / (times[-1] - times[0])
                (home / name).write_text(json.dumps(body))

            bench = self.retained_output_bench(home / "oscillator-convergence")
            point = PvtPoint(Corner("ll", ("ll",)), 25, 1.8)

            def record(tb):
                oscrecord.record_convergence(home / "klt-report.json", home / "refined-klt-report.json",
                                             tb, full=False, point=point)

            with self.assertRaisesRegex(ValueError, "default transient differs"):
                record(bench)
            # Even a manifest declaring this shorter horizon cannot cover its window.
            with self.assertRaisesRegex(ValueError, "full grading window"):
                record(replace(bench, analyses=("tran 0.05n 12.015u 0 0.2n",)))
            self.assertFalse((bench.experiment_dir / "records").exists())
            self.assertFalse((bench.experiment_dir / "runs").exists())

    def test_calibration_keeps_both_winners_and_withholds_dependent_grades(self):
        # All steps are 50 kHz. A small shift crosses the midpoint between codes 140 and 141.
        def sweep_report(offset):
            return report(*(unit(c, f_clk=f + offset, voh=1.8, vol=0.0) for c, f in sweep(range(256)).items()))

        default = sweep_report(24_000)
        for offset, winner, reason in ((26_000, 141, "different codes"), (24_000, 140, "enclosures")):
            with self.subTest(offset=offset), tempfile.TemporaryDirectory() as tmp:
                path, rec = self.convergence_record(tmp, default, sweep_report(offset), full=True)
                self.assertEqual([p["solver_verdict"] for p in rec["convergence"]["pairs"]], ["pass"] * 255)
                verdict = rec["judge"]
                estimates = verdict["point_estimates"]
                self.assertEqual((estimates["default"]["code_opt"], estimates["refined"]["code_opt"]), (140, winner))
                self.assertEqual(verdict["calibration_status"], "unresolved")
                self.assertIn(reason, verdict["calibration_reason"])
                self.assertNotIn("code_opt", verdict)
                for key in ("R2_15.92_to_16.08_MHz", "R4_interior_code", "R5_within_0.5pct"):
                    self.assertIsNone(verdict["comparisons"][key])
                self.assertIn(f"140 / {winner}", path.with_suffix(".md").read_text())

    def retained_fast_passive(self, home, edit, batch=False, refined_dir=None):
        """Copy the retained fast-passive pair into ``home``, pass each report
        through ``edit(setting, body)`` and record it. ``batch`` reshapes each
        report as a two-shard fleet run, one code per worker. ``refined_dir``
        stages the refined report and request in that directory instead, the
        layout a refined merge staged beside the default one has."""
        retained = SIM / "oscillator-convergence/runs/20261226-214227-976c3c"
        for setting, name in (("default", "klt-report.json"), ("refined", "refined-klt-report.json")):
            directory = refined_dir if setting == "refined" and refined_dir else home
            request = json.loads((retained / f"{setting}-request.json").read_text())
            (directory / f"{setting}-request.json").write_text(json.dumps(request))
            body = json.loads((retained / name).read_text())
            if batch:
                env = body["environment"]
                env["backend"] = {"resolved": "batch"}
                init = {"source": "request", "lines": request["options"]["ngspice_init"]}
                env["remote"] = {"fleet": [{"corner_ids": [u["corner_id"]], "worker_environment": {
                    "ngspice_init": init, "threads_per_worker": 1,
                    "simulator": {"binary_sha256": "a" * 64, "version_banner": "ngspice-47"},
                }} for u in body["corners"]]}
            edit(setting, body)
            (directory / name).write_text(json.dumps(body))
        refined_home = refined_dir or home
        path, rec = oscrecord.record_convergence(
            home / "klt-report.json", refined_home / "refined-klt-report.json",
            self.retained_output_bench(home / "oscillator-convergence"), full=False,
            point=PvtPoint(Corner("ll", ("ll",)), 25, 1.8))
        return path, rec

    @staticmethod
    def rewrite_edges(unit, change):
        """Change a unit's rising crossings and recompute both reductions."""
        freq, count = unit["measurements"][:2]
        times = change(list(freq["crossings"]["times"]))
        for m in (freq, count):
            m["crossings"].update(times=times, edges=["rise"] * len(times))
        intervals = [b - a for a, b in zip(times, times[1:])]
        count["value"] = len(times)
        freq["crossings"]["reductions"]["period"] = {"n": len(intervals)}
        freq["value"] = len(intervals) / (times[-1] - times[0])

    def test_a_stopped_or_irregular_clock_grades_no_pair(self):
        def stopped(times):
            return [t for t in times if t <= 12.015e-6]

        def late(times):
            return [t for t in times if t >= 6e-6]

        def shifted(times):  # one interior edge: the mean does not move
            times[100] += 0.26 * (times[101] - times[100])
            return times

        for change in (stopped, late, shifted):
            def edit(setting, body, change=change):
                for u in body["corners"]:
                    self.rewrite_edges(u, change)

            with self.subTest(change=change.__name__), tempfile.TemporaryDirectory() as tmp:
                path, rec = self.retained_fast_passive(Path(tmp), edit)
                self.assertEqual(rec["convergence"]["pairs"], [])
                self.assertNotEqual(rec["status"], "pass")
                self.assertIs(rec["judge"]["comparisons"]["running_clock_7_1"], False)
                self.assertTrue(any("running-clock" in line for line in rec["report_problems"]))
                for setting in ("default", "refined"):
                    self.assertFalse(any(c["running"] for c in rec["running_clock"][setting].values()))

    def test_the_retained_pair_records_its_gaps_and_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, rec = self.retained_fast_passive(Path(tmp), lambda setting, body: None)
            self.assertEqual(rec["report_problems"], [])
            self.assertEqual(rec["convergence"]["pairs"][0]["solver_verdict"], "pass")
            self.assertIs(rec["judge"]["comparisons"]["running_clock_7_1"], True)
            for check in rec["running_clock"]["refined"].values():
                self.assertLess(max(check["start_gap_s"], check["end_gap_s"]), check["t_max_s"])
            self.assertIn("Running clock, refined setting", path.with_suffix(".md").read_text())

    def test_an_unlaunched_shard_is_recorded_and_its_pair_left_ungraded(self):
        def edit(setting, body):
            if setting == "default":
                unit = body["corners"][1]
                unit.update(status="error", measurements=[],
                            diagnostics=[{"code": "lost_shard", "message": "shard lost"}])
                del unit["analysis_args"]
                remote = body["environment"]["remote"]
                remote["fleet"][1] = None
                remote.update(resumable=True, unrun_units=1, unlaunched_shards=1)

        with tempfile.TemporaryDirectory() as tmp:
            _, rec = self.retained_fast_passive(Path(tmp), edit, batch=True)
        self.assertEqual(rec["convergence"]["pairs"], [])
        self.assertEqual(rec["convergence"]["codes_missing_from_default"], [2])
        self.assertEqual(rec["fleet"]["default"]["unrun_units"], 1)
        self.assertNotEqual(rec["status"], "pass")

    def test_batch_evidence_must_come_from_the_worker_that_ran_each_code(self):
        def worker(change, setting_changed="refined"):
            def edit(setting, body):
                if setting == setting_changed:
                    change(body["environment"]["remote"]["fleet"][1])
            return edit

        cases = (
            (lambda j: j["worker_environment"]["simulator"].update(binary_sha256="b" * 64), "differ in simulator"),
            (lambda j: j["worker_environment"].update(threads_per_worker=8), "requested pin 1"),
            (lambda j: j["worker_environment"].pop("simulator"), "cannot be verified"),
            (lambda j: j["worker_environment"].pop("ngspice_init"), "cannot be verified"),
            (lambda j: j.update(corner_ids=[]), "which fleet job"),
        )
        for change, expected in cases:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as tmp:
                with self.assertRaisesRegex(ValueError, expected):
                    self.retained_fast_passive(Path(tmp), worker(change), batch=True)
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(klt_sim, "unit_jobs", wraps=klt_sim.unit_jobs) as lookup:
                _, rec = self.retained_fast_passive(Path(tmp), lambda setting, body: None, batch=True)
            self.assertEqual(rec["convergence"]["pairs"][0]["solver_verdict"], "pass")
            self.assertEqual(lookup.call_count, 2)
            self.assertIsNot(lookup.call_args_list[0].args[0], lookup.call_args_list[1].args[0])

    def test_committed_truncated_fast_passive_report_does_not_supply_pair_frequencies(self):
        bundle = Path(__file__).resolve().parents[1] / "oscillator-convergence/runs/20261226-204950-22ae8a"
        for prefix, reportfile in (("default", "klt-report.json"), ("refined", "refined-klt-report.json")):
            body = json.loads((bundle / reportfile).read_text())
            request = json.loads((bundle / (prefix + "-request.json")).read_text())
            for truncated in (True, False):
                # Even a false truncation flag cannot hide the 399-period reduction.
                for u in body["corners"]:
                    for m in u["measurements"][:2]:
                        m["crossings"]["truncated"] = truncated
                frequencies, _, problems = oscrecord.window_readings(body, request)
                self.assertEqual(frequencies, {})
                self.assertEqual(len(problems), 2)
                self.assertTrue(all("399 reduced periods" in p for p in problems))

    def test_the_convergence_record_keeps_both_runs_and_fails_closed(self):
        default = report(unit(48, f_clk=20.55e6, voh=1.9, vol=-0.1), unit(49, f_clk=20.50e6, voh=1.9, vol=-0.1))
        refined = report(unit(48, f_clk=20.57e6, voh=1.9, vol=-0.1), unit(49, f_clk=20.5269e6, voh=1.9, vol=-0.1))
        with tempfile.TemporaryDirectory() as tmp:
            path, rec = self.convergence_record(tmp, default, refined, judged_by={"harness_version": "1"})
            self.assertEqual(rec["status"], "fail")
            self.assertIn("R4_interior_code", rec["judge"]["ungraded"])
            self.assertEqual(rec["convergence"]["pair_verdicts"], ["unresolved"])
            self.assertEqual(rec["solver_settings"]["refined"]["reltol"], 1e-5)
            self.assertEqual(rec["solver_settings"]["default"]["reltol"], 1e-4)
            kept = sorted(p.name for p in (Path(tmp) / "experiment" / "runs" / rec["record_id"]).iterdir())
            self.assertEqual(kept, ["default-request.json", "klt-report.json", "refined-klt-report.json",
                                    "refined-request.json"])
            markdown = path.with_suffix(".md").read_text()
            self.assertIn("| 48 to 49 | 50.0 kHz | 43.1 kHz | 46.9 kHz | unresolved | unresolved |", markdown)
            self.assertIn("maximum timestep 0.1 ns", markdown)
            bundle = path.parent.parent / "runs" / rec["record_id"]
            reason = "Repeat the check from the retained evidence."
            with patch.object(oscrecord, "_stem", return_value="20270101-000000-abcdef"):
                _, replay = oscrecord.record_convergence(
                    bundle / "klt-report.json", bundle / "refined-klt-report.json", self.output_bench(path.parent.parent),
                    full=False, point=POINT, supersedes=(rec["record_id"], reason))
            self.assertEqual(replay["convergence"], rec["convergence"])
            self.assertEqual(replay["supersedes_reason"], reason)
        passing_default = report(unit(1, f_clk=27.6884e6, voh=1.9, vol=-0.1), unit(2, f_clk=27.6290e6, voh=1.9, vol=-0.1))
        passing_refined = report(unit(1, f_clk=27.6922e6, voh=1.9, vol=-0.1), unit(2, f_clk=27.6300e6, voh=1.9, vol=-0.1))
        with tempfile.TemporaryDirectory() as tmp:
            _, rec = self.convergence_record(tmp, passing_default, passing_refined)
            self.assertIsNone(rec["judge"]["comparisons"]["R3_pairs_pass"])
            self.assertEqual(rec["convergence"]["pairs"][0]["solver_verdict"], "pass")
            self.assertEqual(rec["convergence"]["pair_verdicts"], ["unresolved"])
            self.assertEqual([c["n_rise_default"] for c in rec["convergence"]["codes"]], [443, 442])

    def test_the_ngspice_default_records_replay_on_the_retained_bench_only(self):
        """The sweeps of 2026-12-27 ran at ngspice's own tolerances; the
        committed bench declares tighter ones, so they replay against the
        retained copy of that bench (``tests/fixtures/ngspice-default-bench``)."""
        sim = Path(__file__).resolve().parents[1]
        retained = testbench.load(sim / "tests/fixtures/ngspice-default-bench/sim/oscillator-convergence")
        self.assertEqual(retained.options, ())
        bundle = sim / "oscillator-convergence/runs/20261227-022610-e462b9"
        # The retained bench is the one the sweep ran, whatever the live DUT becomes.
        recorded = json.loads((bundle / "klt-report.json").read_text())["environment"]["netlist_sha256"]
        self.assertEqual(retained.netlist_sha256, recorded)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "default solver options differ"):
                oscrecord.record_convergence(bundle / "klt-report.json", bundle / "refined-klt-report.json",
                                             replace(retained, options=self.bench.options),
                                             full=False, point=POINT)
            _, replay = oscrecord.record_convergence(
                bundle / "klt-report.json", bundle / "refined-klt-report.json",
                replace(retained, directory=Path(tmp) / "experiment" / "testbench"),
                full=False, point=POINT)
        self.assertEqual(replay["status"], "fail")
        self.assertEqual(replay["solver_settings"]["default"]["reltol"], 1e-3)
        self.assertEqual(replay["solver_settings"]["default"]["chgtol"], 1e-14)
        self.assertEqual(replay["solver_settings"]["refined"]["chgtol"], 1e-17)
        self.assertEqual(replay["convergence"]["codes_measured"], 19)

    def test_a_run_that_is_not_the_refinement_is_refused(self):
        default = report(unit(48, f_clk=20.55e6, voh=1.9, vol=-0.1), unit(49, f_clk=20.50e6, voh=1.9, vol=-0.1))
        other = report(unit(48, f_clk=20.57e6, voh=1.9, vol=-0.1), unit(49, f_clk=20.5269e6, voh=1.9, vol=-0.1))
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                self.convergence_record(tmp, default, dict(other, environment={**other["environment"], "netlist_sha256": "zzz"}))
            with self.assertRaises(ValueError):
                self.convergence_record(tmp, default, dict(other, environment={**other["environment"], "backend": {"resolved": "batch"}}))
            with self.assertRaises((OSError, ValueError)):
                oscrecord.record_convergence(Path(tmp) / "nowhere.json", Path(tmp) / "nowhere2.json",
                                             self.output_bench(Path(tmp) / "experiment"), full=False, point=POINT)


    @staticmethod
    def code_supply(codes):
        """The supply axis of a request over ``codes``: one unit a code."""
        return {"vvdd": [1.8] * len(codes),
                **{f"vt{bit}": [1.8 if code >> bit & 1 else 0.0 for code in codes] for bit in range(8)}}

    def subset_pair(self, home, default_codes, refined_codes, **kwargs):
        """Write a default run over ``default_codes`` and a refined one over
        ``refined_codes`` from their own staged requests, and record them."""
        settings = (("default", default_codes), ("refined", refined_codes))
        paths = []
        for setting, codes in settings:
            body = report(*(unit(code, f_clk=f, voh=1.9, vol=-0.1) for code, f in codes.items()))
            paths.append(self.write_run(home / setting, setting, body, supply_v=self.code_supply(sorted(codes))))
        return oscrecord.record_convergence(*paths, self.output_bench(home / "experiment"), point=POINT, **kwargs)

    DEFAULT_ONLY = {48: 20.55e6, 49: 20.50e6, 50: 20.478e6, 51: 20.45e6}

    def test_a_default_sweep_pairs_with_a_refined_subset_of_its_codes(self):
        refined = {48: 20.57e6, 49: 20.5269e6}
        with tempfile.TemporaryDirectory() as tmp:
            path, rec = self.subset_pair(Path(tmp), self.DEFAULT_ONLY, refined, full=False)
            check = rec["convergence"]
            self.assertEqual([(p["codes"], p["solver_verdict"]) for p in check["pairs"]], [([48, 49], "unresolved")])
            self.assertEqual(check["codes_missing_from_refined"], [50, 51])
            self.assertEqual(check["codes_missing_from_default"], [])
            self.assertFalse(check["comparisons"]["same_codes_both_settings"])
            self.assertEqual(rec["status"], "fail")
            self.assertNotIn("sweep_complete", rec["judge"]["point_estimates"]["default"]["comparisons"])
            markdown = path.with_suffix(".md").read_text()
            self.assertIn("at the default setting only: 50-51", markdown)
            self.assertIn("at the refined setting only: none", markdown)

    def test_a_full_default_sweep_grades_itself_and_names_the_refined_subset(self):
        refined = {48: 20.57e6, 49: 20.5269e6}
        with tempfile.TemporaryDirectory() as tmp:
            path, rec = self.subset_pair(Path(tmp), self.DEFAULT_ONLY, refined, full=True)
            estimates = rec["judge"]["point_estimates"]
            # Neither setting holds every code: both say so, and neither names a full-sweep winner.
            for setting in ("default", "refined"):
                self.assertIs(estimates[setting]["comparisons"]["sweep_complete"], False)
                self.assertIn("spot_check", estimates[setting])
                self.assertNotIn("unused_codes_low_end", estimates[setting])
            self.assertIs(rec["judge"]["comparisons"]["sweep_complete"], False)
            self.assertEqual(rec["status"], "fail")
            self.assertIn("full sweep", path.with_suffix(".md").read_text())

    def test_a_setting_holding_every_code_is_a_full_sweep_whatever_subset_says(self):
        whole = sweep(range(256))
        bracket = (139, 140, 141)
        with tempfile.TemporaryDirectory() as tmp:
            _, rec = self.subset_pair(Path(tmp), whole, {c: whole[c] + 1e3 for c in bracket}, full=False)
            default, refined = (rec["judge"]["point_estimates"][s] for s in ("default", "refined"))
            self.assertTrue(default["comparisons"]["sweep_complete"])
            self.assertEqual(default["code_opt"], 140)
            self.assertEqual((default["unused_codes_low_end"], default["unused_codes_high_end"]), (140, 115))
            self.assertNotIn("sweep_complete", refined["comparisons"])
            self.assertEqual(refined["code_opt"], 140)
            self.assertEqual(rec["convergence"]["codes_missing_from_refined"],
                             [c for c in range(256) if c not in bracket])
            self.assertEqual([p["codes"] for p in rec["convergence"]["pairs"]], [[139, 140], [140, 141]])

    def test_settings_that_are_not_one_grid_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            # a refined code the default run never held: neither request's points lie in the other's
            with self.assertRaisesRegex(ValueError, "same corners and models"):
                self.subset_pair(home, {48: 20.5e6, 49: 20.5e6}, {48: 20.5e6, 50: 20.5e6}, full=False)
            self.assertFalse((home / "experiment" / "records").exists())
        tt = {"process": [{"name": "tt"}]}
        self.assertTrue(oscrecord.same_grid({**tt, "supply_v": {"vt0": [0, 1.8]}}, {**tt, "supply_v": {"vt0": [1.8]}}))
        self.assertFalse(oscrecord.same_grid({**tt, "supply_v": {"vt0": [0, 1.8]}},
                                             {"process": [{"name": "ll"}], "supply_v": {"vt0": [1.8]}}))
        self.assertFalse(oscrecord.same_grid({**tt, "temperature_c": [25]}, {**tt, "temperature_c": [-40]}))
        self.assertEqual(oscrecord._ranges([0, 1, 2, 5, 9, 10, 255]), "0-2, 5, 9-10, 255")
        self.assertEqual(oscrecord._ranges([]), "none")

    def test_unpaired_violations_grade_the_whole_sweep_and_leave_the_shared_pair_intact(self):
        whole = sweep(range(256))
        whole[5] = whole[4] + 10_000  # a reversal followed by a step over 80 kHz
        whole[140] += 25_000
        whole[141] += 25_000  # a tie for nearest measured code
        subset = {c: whole[c] for c in (140, 141)}
        with tempfile.TemporaryDirectory() as tmp:
            path, rec = self.subset_pair(Path(tmp), whole, subset, full=True)
            for comparisons in (rec["convergence"]["comparisons"], rec["judge"]["comparisons"]):
                for field in ("R3_direction", "R3_step_le_80k"):
                    self.assertIs(comparisons[field + "_default"], False)
                    self.assertIs(comparisons[field + "_refined"], True)
            pair, = rec["convergence"]["pairs"]
            self.assertEqual((pair["codes"], pair["solver_verdict"]), ([140, 141], "pass"))
            estimate = rec["judge"]["point_estimates"]["default"]
            self.assertEqual(estimate["nearest_measured_code"], 140)
            self.assertEqual(estimate["nearest_measured_hz"], 16.025e6)
            self.assertNotIn("code_opt", estimate)
            self.assertEqual(rec["judge"]["calibration_status"], "unresolved")
            self.assertIn("Nearest measured", path.with_suffix(".md").read_text())

    def test_r3_step_magnitude_is_independent_of_direction(self):
        values = {0: 16e6, 1: 16.01e6}
        comparisons = oscrecord.convergence(values, values)["comparisons"]
        self.assertIs(comparisons["R3_direction_default"], False)
        self.assertIs(comparisons["R3_step_le_80k_default"], True)

    def test_grid_containment_keeps_source_names_rows_and_other_corner_axes(self):
        grid = {"process": ["tt"], "temperature_c": [25], "params": {"load": [20e-15]},
                "supply_v": {"vvdd": [1.8, 1.8], "vt0": [0, 1.8]}}
        subset = {**grid, "supply_v": {"vt0": [1.8], "vvdd": [1.8]}}
        self.assertTrue(oscrecord.same_grid(grid, subset))
        for change in ({"supply_v": {"vt1": [1.8], "vvdd": [1.8]}},
                       {"supply_v": {"vt0": [1.7], "vvdd": [1.8]}},
                       {"supply_v": {"vt0": [1.8], "vvdd": [1.8, 1.7]}},
                       {"supply_v": {"vt0": [], "vvdd": []}},
                       {"params": {"load": [25e-15]}}):
            with self.subTest(change=change):
                self.assertFalse(oscrecord.same_grid(grid, {**subset, **change}))
        explicit = {"units": [{"process": "tt", "temperature_c": 25, "supply_v": {"vvdd": 1.8}}]}
        self.assertTrue(oscrecord.same_grid(explicit, copy.deepcopy(explicit)))
        self.assertFalse(oscrecord.same_grid(explicit, {**explicit, **subset}))
        self.assertFalse(oscrecord.same_grid({"units": []}, {"units": []}))

    def test_distinct_explicit_unit_stimuli_cannot_produce_a_solver_pass(self):
        codes = (48, 49)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            paths = []
            for setting, high in (("default", 1.8), ("refined", 1.7)):
                units = []
                body = report(*(unit(c, f_clk=hz, voh=1.8, vol=0) for c, hz in sweep(codes).items()))
                for code, row in zip(codes, body["corners"]):
                    rails = {name: values[0] for name, values in self.code_supply([code]).items()}
                    rails["vt4"] = high
                    units.append({"process": "tt", "temperature_c": 25, "supply_v": rails})
                    row.update(supply_v=rails, corner_id=row["corner_id"].replace("vt4=1.800", f"vt4={high:.3f}"))
                paths.append(self.write_run(home / setting, setting, body))
                req_path = home / setting / f"{setting}.request.json"
                req = json.loads(req_path.read_text())
                req["corners"] = {"units": units}
                req_path.write_text(json.dumps(req))
            def record_pair():
                return oscrecord.record_convergence(*paths, self.output_bench(home / "experiment"),
                                                    point=POINT, full=False)

            with self.assertRaisesRegex(ValueError, "same corners and models"):
                record_pair()
            # Even matching staged requests cannot vouch for different executed voltages.
            original = json.loads((home / "default/default.request.json").read_text())
            req["corners"] = original["corners"]
            req_path.write_text(json.dumps(req))
            with self.assertRaisesRegex(ValueError, "different executed stimuli"):
                record_pair()
            self.assertFalse((home / "experiment" / "records").exists())

    def merged_default(self, home, edit=None):
        """The retained fast-passive pair as a two-shard fleet run whose
        default report ``klt sim-merge`` wrote: ``remote`` a list with one job
        block a shard, one netlist digest a shard, a ``merge`` block, and the
        manifest beside the report."""
        def reshape(setting, body):
            if setting == "default":
                env = body["environment"]
                jobs = env["remote"]["fleet"]
                env["remote"] = [{**job, "job_id": f"klt-sim-{index:012d}"} for index, job in enumerate(jobs)]
                env["netlist_sha256"] = [env["netlist_sha256"]] * len(jobs)
                body["merge"] = {
                    "schema_version": 1, "shard_count": len(jobs),
                    "shards": [{"id": f"ll-{i}", "request": f"ll-{i}.request.json", "request_sha256": "a" * 64,
                                "corner_count": 1} for i in range(len(jobs))]}
                shards = [{**shard, "corners": job["corner_ids"]}
                          for shard, job in zip(body["merge"]["shards"], jobs)]
                (home / klt_sim.MERGE_MANIFEST).write_text(json.dumps({"schema_version": 1, "shards": shards}))
            if edit:
                edit(setting, body)
        return self.retained_fast_passive(home, reshape, batch=True)

    def test_replaying_a_mixed_pair_keeps_only_the_default_manifest(self):
        stem = "20261227-134224-fef058"
        bundle = SIM / "oscillator-convergence/runs" / stem
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            path, rec = oscrecord.record_convergence(
                bundle / "klt-report.json", bundle / "refined-klt-report.json",
                self.output_bench(home), point=POINT, full=True)
            replay = home / "runs" / path.stem
            self.assertTrue((replay / "merge-manifest.json").is_file())
            self.assertFalse((replay / "refined-merge-manifest.json").exists())
            self.assertNotIn("refined_merge", rec)

    def test_a_merged_report_reads_its_fleet_jobs_shard_by_shard(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            path, rec = self.merged_default(home)
            self.assertEqual(rec["merge"]["shard_count"], 2)
            bundle = path.parent.parent / "runs" / rec["record_id"]
            self.assertFalse((bundle / "refined-merge-manifest.json").exists())
            self.assertIsInstance(rec["environment"]["remote"], list)
            self.assertEqual([job["job_id"] for job in rec["environment"]["remote"]],
                             ["klt-sim-000000000000", "klt-sim-000000000001"])
            self.assertEqual(rec["convergence"]["pairs"][0]["solver_verdict"], "pass")
            self.assertNotIn("fleet", rec)
            markdown = path.with_suffix(".md").read_text()
            self.assertIn("the default setting is 2 fleet job(s) in 2 shard(s) merged by `klt sim-merge`", markdown)
            bundle = path.parent.parent / "runs" / rec["record_id"]
            self.assertTrue((bundle / klt_sim.MERGE_MANIFEST).is_file())
            self.assertEqual(json.loads((bundle / "default-request.json").read_text())["analysis"]["args"],
                             "0.05n 21.015u 0 0.2n")

    def nested_default(self, home, edit=None):
        """``merged_default`` with its two shards merged again as one shard: the
        report a later ``klt sim-merge`` writes when an earlier merged report
        stands as a shard, its job blocks and digests nested one list deep."""
        def nest(setting, body):
            if setting == "default":
                env = body["environment"]
                env["remote"], env["netlist_sha256"] = [env["remote"]], [env["netlist_sha256"]]
                body["merge"]["shard_count"] = 1
                shard = {**body["merge"]["shards"][0], "corner_count": 2}
                body["merge"]["shards"] = [shard]
                manifest = {"schema_version": 1,
                            "shards": [{**shard, "corners": [u["corner_id"] for u in body["corners"]]}]}
                (home / klt_sim.MERGE_MANIFEST).write_text(json.dumps(manifest))
            if edit:
                edit(setting, body)
        return self.merged_default(home, nest)

    def test_a_merged_report_standing_as_one_shard_of_a_merge_reads_its_fleet_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            path, rec = self.nested_default(home)
            self.assertEqual(rec["merge"]["shard_count"], 1)
            self.assertEqual([job["job_id"] for job in rec["environment"]["remote"][0]],
                             ["klt-sim-000000000000", "klt-sim-000000000001"])
            self.assertEqual(rec["convergence"]["pairs"][0]["solver_verdict"], "pass")
            self.assertNotIn("fleet", rec)
            self.assertIn("the default setting is 2 fleet job(s) in 1 shard(s) merged by `klt sim-merge`",
                          path.with_suffix(".md").read_text())

    def test_one_nested_shard_of_a_merged_report_on_another_netlist_is_refused(self):
        def other(setting, body):
            if setting == "default":
                body["environment"]["netlist_sha256"][0][1] = "0" * 64
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "netlist digest"):
                self.nested_default(Path(tmp), other)

    def test_an_unlaunched_job_of_a_nested_shard_is_recorded_under_its_shard(self):
        def lost(setting, body):
            if setting == "default":
                unit = body["corners"][1]
                unit.update(status="error", measurements=[], diagnostics=[{"code": "lost_shard"}])
                del unit["analysis_args"]
                body["environment"]["remote"][0][1].update(resumable=True, unrun_units=1, unlaunched_shards=1)
        with tempfile.TemporaryDirectory() as tmp:
            _, rec = self.nested_default(Path(tmp), lost)
        self.assertEqual(rec["convergence"]["pairs"], [])
        shards = rec["fleet"]["default"]["shards"]
        self.assertEqual(len(shards), 1)
        self.assertEqual((shards[0]["index"], shards[0]["nested"], shards[0]["unlaunched_shards"]),
                         (0, 1, 1))

    def test_a_merged_report_is_refused_without_its_manifest(self):
        def drop(setting, body):
            if setting == "default":
                (home / klt_sim.MERGE_MANIFEST).unlink()
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with self.assertRaisesRegex(ValueError, "merge-manifest.json"):
                self.merged_default(home, drop)
            self.assertFalse((home / "oscillator-convergence" / "records").exists())

    def test_one_shard_of_a_merged_report_on_another_netlist_is_refused(self):
        def other(setting, body):
            if setting == "default":
                body["environment"]["netlist_sha256"][1] = "0" * 64
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with self.assertRaisesRegex(ValueError, "netlist digest"):
                self.merged_default(home, other)

    def test_a_local_shard_cannot_have_supplied_a_passing_code_of_a_merged_fleet_report(self):
        def local(settings, body):
            if settings == "default":
                body["environment"]["remote"][1] = None
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with self.assertRaisesRegex(ValueError, "which fleet job"):
                self.merged_default(home, local)

    def test_an_unlaunched_member_of_a_merged_report_is_recorded_by_its_shard(self):
        def lost(setting, body):
            if setting == "default":
                unit = body["corners"][1]
                unit.update(status="error", measurements=[], diagnostics=[{"code": "lost_shard"}])
                del unit["analysis_args"]
                body["environment"]["remote"][1].update(resumable=True, unrun_units=1, unlaunched_shards=1)
        with tempfile.TemporaryDirectory() as tmp:
            _, rec = self.merged_default(Path(tmp), lost)
        self.assertEqual(rec["convergence"]["pairs"], [])
        shards = rec["fleet"]["default"]["shards"]
        self.assertEqual(len(shards), 1)
        self.assertEqual((shards[0]["index"], shards[0]["unlaunched_shards"], shards[0]["unrun_units"]), (1, 1, 1))
        self.assertEqual(rec["status"], "fail")

    def merged_refined(self, home, edit=None, manifest=True):
        """The retained pair as a batch run whose refined report ``klt
        sim-merge`` wrote over two single-code members: staged in its own
        directory, ``remote`` a list of job blocks, a ``merge`` block and the
        manifest beside it (``klt-merge-request --as refined``'s layout)."""
        staged = home / "refined"
        staged.mkdir()

        def reshape(setting, body):
            if setting == "refined":
                env = body["environment"]
                jobs = env["remote"]["fleet"]
                env["remote"] = [{**job, "job_id": f"klt-sim-{index:012d}"} for index, job in enumerate(jobs)]
                env["netlist_sha256"] = [env["netlist_sha256"]] * len(jobs)
                body["merge"] = {
                    "schema_version": 1, "shard_count": len(jobs),
                    "shards": [{"id": f"ll-{i}", "request": f"../ll-{i}/ll-{i}.request.json",
                                "request_sha256": "b" * 64, "corner_count": 1} for i in range(len(jobs))]}
                if manifest:
                    shards = [{**shard, "corners": job["corner_ids"]}
                              for shard, job in zip(body["merge"]["shards"], jobs)]
                    (staged / klt_sim.MERGE_MANIFEST).write_text(json.dumps({"schema_version": 1, "shards": shards}))
            if edit:
                edit(setting, body)
        return self.retained_fast_passive(home, reshape, batch=True, refined_dir=staged)

    def test_a_merged_refined_report_records_its_shards_with_its_own_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            path, rec = self.merged_refined(home)
            self.assertEqual(rec["refined_merge"]["shard_count"], 2)
            self.assertNotIn("merge", rec)
            self.assertEqual(rec["convergence"]["pairs"][0]["solver_verdict"], "pass")
            self.assertEqual(rec["report_problems"], [])
            self.assertIn("the refined setting is 2 fleet job(s) in 2 shard(s) merged by `klt sim-merge`",
                          path.with_suffix(".md").read_text())
            bundle = path.parent.parent / "runs" / rec["record_id"]
            self.assertEqual(sorted(p.name for p in bundle.iterdir()),
                             ["default-request.json", "klt-report.json", "refined-klt-report.json",
                              "refined-merge-manifest.json", "refined-request.json"])
            self.assertEqual([s["id"] for s in json.loads((bundle / "refined-merge-manifest.json").read_text())["shards"]],
                             ["ll-0", "ll-1"])
            # A replay from the bundle keeps each setting's own manifest.
            with patch.object(oscrecord, "_stem", return_value="20270101-000000-abcdef"):
                _, replay = oscrecord.record_convergence(
                    bundle / "klt-report.json", bundle / "refined-klt-report.json",
                    self.retained_output_bench(home / "again"), full=False,
                    point=PvtPoint(Corner("ll", ("ll",)), 25, 1.8))
            self.assertEqual(replay["refined_merge"], rec["refined_merge"])
            again = home / "again" / "runs" / "20270101-000000-abcdef"
            self.assertEqual(json.loads((again / "refined-merge-manifest.json").read_text())["shards"][0]["id"], "ll-0")
            self.assertEqual(oscrecord.merged_manifest(bundle / "refined-klt-report.json", "refined").name,
                             "refined-merge-manifest.json")

    def test_a_manifest_must_match_the_report_even_under_the_refined_name(self):
        for field, value in (("id", "other"), ("request_sha256", "0" * 64), ("corners", ["wrong"])):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)

                def edit(setting, body):
                    if setting == "refined":
                        path = home / "refined" / klt_sim.MERGE_MANIFEST
                        manifest = json.loads(path.read_text())
                        manifest["shards"][0][field] = value
                        (path.parent / "refined-merge-manifest.json").write_text(json.dumps(manifest))

                with self.assertRaisesRegex(ValueError, "manifest"):
                    self.merged_refined(home, edit)
                self.assertFalse((home / "oscillator-convergence").exists())

    def test_a_merged_refined_report_is_refused_without_its_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "merged refined report needs its merge-manifest.json"):
                self.merged_refined(Path(tmp), manifest=False)
            self.assertFalse((Path(tmp) / "oscillator-convergence" / "records").exists())

    def test_merged_default_and_refined_reports_cannot_share_one_manifest(self):
        def both(setting, body):
            if setting == "default":
                env = body["environment"]
                jobs = env["remote"]["fleet"]
                env["remote"] = [{**job, "job_id": f"klt-sim-{index:012d}"} for index, job in enumerate(jobs)]
                env["netlist_sha256"] = [env["netlist_sha256"]] * len(jobs)
                body["merge"] = {"schema_version": 1, "shard_count": len(jobs), "shards": []}
                (home / klt_sim.MERGE_MANIFEST).write_text(json.dumps({"schema_version": 1, "shards": []}))
            if setting == "refined":
                body["merge"] = {"schema_version": 1, "shard_count": 2, "shards": []}
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with self.assertRaisesRegex(ValueError, "separate directories"):
                self.retained_fast_passive(home, both, batch=True)
            self.assertFalse((home / "oscillator-convergence" / "records").exists())

    def test_a_request_or_manifest_replaced_after_its_read_is_kept_as_verified(self):
        """The retained requests and manifest are the ones the pair was
        verified against: each replaced on disk right after its read stays
        under ``runs/`` as it was read."""
        for name in ("default-request.json", "refined-request.json"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                with replaced_after_first_read(home / name, "{}") as first:
                    path, rec = self.retained_fast_passive(home, lambda setting, body: None)
                self.assertEqual(json.loads((home / name).read_text()), {})
                kept = (path.parent.parent / "runs" / rec["record_id"] / name).read_text()
                self.assertEqual(json.loads(kept), json.loads(first[0]))
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            replaced = json.dumps({"schema_version": 1, "shards": []})
            with replaced_after_first_read(home / klt_sim.MERGE_MANIFEST, replaced) as first:
                path, rec = self.merged_default(home)
            self.assertEqual((home / klt_sim.MERGE_MANIFEST).read_text(), replaced)
            self.assertEqual(rec["merge"]["shard_count"], 2)
            kept = (path.parent.parent / "runs" / rec["record_id"] / klt_sim.MERGE_MANIFEST).read_text()
            self.assertEqual(kept, first[0].decode())


class MergedMembersTest(unittest.TestCase):
    """Staging the ``klt sim-merge`` of one corner's single-job members."""

    PDK = type("P", (), {"model_lib_rel": "libs.tech/combined/sky130.lib.spice", "variant": "sky130A",
                         "design_include_rel": None})()

    def setUp(self):
        self.bench = testbench.load(SIM / "oscillator-convergence")

    @staticmethod
    def captured(*members):
        """Each ``(request, report)`` member read once, with its report."""
        return [klt_sim.read_member(request, report) for request, report in members]

    @staticmethod
    def request_only(*members):
        """The members read for their requests alone, to compare them
        without execution evidence."""
        return [klt_sim.read_member(request) for request, _ in members]

    @staticmethod
    def fleet_run(body, nested=False):
        """``body`` as a fleet job ran it: ``environment.remote`` names a
        worker with one thread on an identified simulator build (``nested``:
        as a prior merge's shard list)."""
        job = {"corner_ids": [u["corner_id"] for u in body["corners"]],
               "worker_environment": {"threads_per_worker": 1, "simulator": {
                   "binary_sha256": "a" * 64, "version_banner": "ngspice-47"}}}
        return {**body, "environment": {"backend": {"resolved": "batch"}, "remote": [[job]] if nested else job}}

    def member(self, home, name, codes, solver="default", **request_options):
        """A staged single-job request over ``codes`` and the report carrying exactly its units."""
        axis = ConvergenceTest.code_supply(codes)
        request = klt_sim.build_request(self.bench, self.PDK, [Corner("tt", ("tt",))], netlist=Path("n.spice"),
                                        solver=solver, supply_v=axis, **request_options)
        directory = home / name
        directory.mkdir()
        request_path = klt_sim.write_request(request, directory / f"{name}.request.json")
        units = [{"corner_id": corner_id(code), "process": "tt", "temperature_c": 25.0, "status": "pass",
                  "supply_v": {source: values[index] for source, values in axis.items()}, "measurements": [],
                  "diagnostics": []}
                 for index, code in enumerate(codes)]
        report_path = directory / "report.json"
        report_path.write_text(json.dumps(report(*units)))
        return request_path, report_path

    def test_the_manifest_names_each_member_by_its_request_and_its_report_corners(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            members = [self.member(home, "lo", (48, 49, 50)), self.member(home, "hi", (51, 52))]
            out = home / "merged"
            out.mkdir()
            manifest = klt_sim.merge_manifest(self.captured(*members), relative_to=out)
            self.assertEqual([s["id"] for s in manifest["shards"]], ["lo", "hi"])
            self.assertEqual([s["corners"] for s in manifest["shards"]],
                             [[corner_id(c) for c in (48, 49, 50)], [corner_id(c) for c in (51, 52)]])
            self.assertEqual([s["request"] for s in manifest["shards"]], ["../lo/lo.request.json", "../hi/hi.request.json"])
            for shard, (request_path, _) in zip(manifest["shards"], members):
                self.assertEqual(shard["request_sha256"], hashlib.sha256(request_path.read_bytes()).hexdigest())
            merged = klt_sim.merged_request(self.request_only(*members))
            self.assertEqual(merged["corners"]["supply_v"]["vt0"], [0.0, 1.8, 0.0, 1.8, 0.0])
            self.assertEqual(merged["corners"]["supply_v"]["vt5"], [1.8, 1.8, 1.8, 1.8, 1.8])
            self.assertEqual(merged["remote"], {"hosts": 2})
            first = json.loads(members[0][0].read_text())
            self.assertEqual({k: v for k, v in merged.items() if k not in ("corners", "remote")},
                             {k: v for k, v in first.items() if k not in ("corners", "remote")})

    def test_members_may_differ_in_the_fleet_s_capacity_retries_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            plain = self.member(home, "plain", (48, 49))
            retried = self.member(home, "retried", (50,), capacity_retries=3)
            merged = klt_sim.merged_request(self.request_only(plain, retried))
            self.assertNotIn("capacity_retries", merged.get("batch") or {})
            self.assertEqual(len(merged["corners"]["supply_v"]["vt0"]), 3)
            ceiling = self.member(home, "ceiling", (51,), job_timeout_s=3000)
            with self.assertRaisesRegex(ValueError, "differ in more than their supply rows"):
                klt_sim.merged_request(self.request_only(plain, ceiling))

    def test_members_may_differ_in_the_worker_pool_s_memory_sizing(self):
        """``mem_per_worker_mb`` narrows the fleet's worker pool and never
        reaches the deck, so a bracket staged before it (or with another
        assumption) merges with the members staged with it; the merged
        request keeps the first member's value."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            sized = self.member(home, "sized", (48,), mem_per_worker_mb=10000)
            other = self.member(home, "other", (49,), mem_per_worker_mb=8000)
            bare = self.member(home, "bare", (50,))
            merged = klt_sim.merged_request(self.request_only(sized, other, bare))
            self.assertEqual(merged["options"]["mem_per_worker_mb"], 10000)
            self.assertEqual(len(merged["corners"]["supply_v"]["vt0"]), 3)
            merged = klt_sim.merged_request(self.request_only(bare, sized))
            self.assertNotIn("mem_per_worker_mb", merged["options"])
            refined = self.member(home, "refined", (51,), solver="refined")
            with self.assertRaisesRegex(ValueError, "differ in more than their supply rows"):
                klt_sim.merged_request(self.request_only(bare, refined))

    def test_a_pinned_singleton_extends_a_sweep_only_with_matching_worker_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            sweep = self.member(home, "sweep", (137, 138), solver="refined")
            single = self.member(home, "single", (136,), solver="refined", threads_per_worker=1)
            reports = [sweep[1], single[1]]
            for path in reports:
                path.write_text(json.dumps(self.fleet_run(json.loads(path.read_text()), nested=path == sweep[1])))
            with self.assertRaisesRegex(ValueError, "differ in more"):
                klt_sim.merged_request(self.request_only(sweep, single))
            out = home / "merged"
            with redirect_stdout(io.StringIO()):
                rc = cli.main(["klt-merge-request", "oscillator-convergence", *map(str, reports),
                               "--as", "refined", "--out", str(out)])
            self.assertEqual(rc, 0)
            merged = json.loads((out / "refined-request.json").read_text())
            self.assertEqual(merged["options"]["threads_per_worker"], 1)
            self.assertEqual(len(merged["corners"]["supply_v"]["vt0"]), 3)
            self.assertNotIn("threads_per_worker", json.loads(sweep[0].read_text())["options"])
            for path in reports:
                body = json.loads(path.read_text())
                remote = body["environment"]["remote"]
                worker = (remote[0][0] if isinstance(remote, list) else remote)["worker_environment"]
                for count, message in ((None, "cannot be verified"), (2, "requested pin 1")):
                    worker["threads_per_worker"] = count
                    path.write_text(json.dumps(body))
                    with self.subTest(path=path, count=count), self.assertRaisesRegex(ValueError, message):
                        klt_sim.merged_request(self.captured(sweep, single))
                worker["threads_per_worker"] = 1
                path.write_text(json.dumps(body))

    def test_a_report_that_is_not_its_request_s_units_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            good = self.member(home, "lo", (48, 49))
            (home / "merged").mkdir()
            manifest = klt_sim.merge_manifest(self.captured(good), relative_to=home / "merged")
            self.assertEqual(len(manifest["shards"]), 1)
            with self.assertRaisesRegex(ValueError, "needs the member's report"):
                klt_sim.merge_manifest(self.request_only(good), relative_to=home / "merged")
            body = json.loads(good[1].read_text())
            cases = (
                ("supply", "unit 0 is not row 0", lambda b: b["corners"][0]["supply_v"].update(vt4=0.0)),
                ("count", "unit(s) for a request planning 2", lambda b: b["corners"].pop()),
                ("order", "unit 0 is not row 0", lambda b: b["corners"].reverse()),
            )
            for label, expected, change in cases:
                with self.subTest(label):
                    changed = copy.deepcopy(body)
                    change(changed)
                    good[1].write_text(json.dumps(changed))
                    with self.assertRaisesRegex(ValueError, re.escape(expected)):
                        klt_sim.merge_manifest(self.captured(good), relative_to=home / "merged")
            good[1].write_text(json.dumps(body))
            other = self.member(home, "hi", (49, 50))
            with self.assertRaisesRegex(ValueError, "held by two members"):
                klt_sim.merge_manifest(self.captured(good, other), relative_to=home / "merged")
            with self.assertRaisesRegex(ValueError, "differ in more than their supply rows"):
                klt_sim.merged_request(self.request_only(good, self.member(home, "opt", (60,), timeout_s=99)))
            two_corners = copy.deepcopy(json.loads(good[0].read_text()))
            two_corners["corners"]["process"] *= 2
            (home / "two.request.json").write_text(json.dumps(two_corners))
            with self.assertRaisesRegex(ValueError, "single-corner"):
                klt_sim.merged_request([klt_sim.read_member(Path(home / "two.request.json"))])
            with self.assertRaisesRegex(ValueError, "single-corner"):
                klt_sim.merge_manifest(self.captured((Path(home / "two.request.json"), good[1])), relative_to=home)

    def test_klt_merge_request_stages_the_manifest_and_prints_the_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            members = [self.member(home, "lo", (48, 49)), self.member(home, "hi", (50, 51))]
            out = home / "merged"
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = cli.main(["klt-merge-request", "oscillator-convergence", *[str(p) for _, p in members],
                               "--out", str(out)])
            self.assertEqual(rc, 0, stdout.getvalue())
            self.assertEqual(json.loads((out / klt_sim.MERGE_MANIFEST).read_text())["schema_version"], 1)
            self.assertEqual(len(json.loads((out / "default-request.json").read_text())["corners"]["supply_v"]["vt0"]), 4)
            line = next(l.strip() for l in stdout.getvalue().splitlines() if l.strip().startswith("klt sim-merge"))
            self.assertEqual(line, klt_sim.merge_command(out / klt_sim.MERGE_MANIFEST, [p for _, p in members],
                                                         out / klt_sim.MERGED_REPORT))
            self.assertIn(f"--format json > {out / klt_sim.MERGED_REPORT}", line)
            self.assertIn("osc-record oscillator-convergence", stdout.getvalue())
            error = io.StringIO()
            with redirect_stderr(error), redirect_stdout(io.StringIO()):
                rc = cli.main(["klt-merge-request", "oscillator-convergence", str(members[0][1]), str(home / "x.json"),
                               "--out", str(home / "again")])
            self.assertEqual(rc, 1)
            self.assertIn("no staged request beside", error.getvalue())
            self.assertFalse((home / "again").exists())

    def test_a_request_replaced_after_its_read_cannot_split_the_manifest_from_the_union(self):
        """Each member's request is read once, as the bytes the manifest
        pins: a request replaced on disk right after that read leaves the
        digest and the union's rows on the request the report was verified
        against, not on the replacement."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            lo, hi = self.member(home, "lo", (48, 49)), self.member(home, "hi", (50, 51))
            out = home / "merged"
            validated = lo[0].read_bytes()
            replaced = json.loads(validated)
            axis = replaced["corners"]["supply_v"]
            replaced["corners"]["supply_v"] = {name: values[::-1] for name, values in axis.items()}
            read_bytes = Path.read_bytes

            def read_then_replace(path):
                data = read_bytes(path)
                if path == lo[0]:
                    path.write_text(json.dumps(replaced))
                return data

            with patch.object(Path, "read_bytes", read_then_replace), redirect_stdout(io.StringIO()):
                rc = cli.main(["klt-merge-request", "oscillator-convergence", str(lo[1]), str(hi[1]),
                               "--out", str(out)])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(lo[0].read_text()), replaced)
            manifest = json.loads((out / klt_sim.MERGE_MANIFEST).read_text())
            self.assertEqual([s["request_sha256"] for s in manifest["shards"]],
                             [hashlib.sha256(validated).hexdigest(), hashlib.sha256(hi[0].read_bytes()).hexdigest()])
            self.assertEqual([s["corners"] for s in manifest["shards"]],
                             [[corner_id(c) for c in (48, 49)], [corner_id(c) for c in (50, 51)]])
            merged = json.loads((out / "default-request.json").read_text())
            self.assertEqual(merged["corners"]["supply_v"]["vt0"], [0.0, 1.8, 0.0, 1.8])

    def test_a_report_replaced_after_its_read_cannot_split_the_manifest_from_the_union(self):
        """A pinned merge reads each report once too: the union's pin is
        checked against the report the manifest verified, so worker evidence
        that lands on disk only after that read is not taken."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            lo = self.member(home, "lo", (48, 49), threads_per_worker=1)
            hi = self.member(home, "hi", (50,), threads_per_worker=1)
            fleet = [self.fleet_run(json.loads(path.read_text())) for _, path in (lo, hi)]
            hi[1].write_text(json.dumps(fleet[1]))  # lo's report on disk still names no worker
            out = home / "merged"
            error = io.StringIO()
            with replaced_after_first_read(lo[1], json.dumps(fleet[0])), redirect_stderr(error), \
                    redirect_stdout(io.StringIO()):
                rc = cli.main(["klt-merge-request", "oscillator-convergence", str(lo[1]), str(hi[1]),
                               "--out", str(out)])
            self.assertEqual(rc, 1)
            self.assertIn("requested pin 1", error.getvalue())
            self.assertFalse(out.exists())
            self.assertEqual(json.loads(lo[1].read_text()), fleet[0])

    def test_klt_merge_request_as_refined_names_the_merge_for_the_refined_setting(self):
        """The refined members of a corner merge into the report and request
        names ``osc-record --refined-report`` reads, and a refined member
        cannot be merged with a default one."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            members = [self.member(home, "lo", (48, 49), solver="refined"),
                       self.member(home, "hi", (50, 51), solver="refined")]
            out = home / "merged"
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = cli.main(["klt-merge-request", "oscillator-convergence", *[str(p) for _, p in members],
                               "--out", str(out), "--as", "refined"])
            self.assertEqual(rc, 0, stdout.getvalue())
            request, report_name = klt_sim.MERGE_NAMES["refined"]
            self.assertEqual((request, report_name), ("refined-request.json", "refined-klt-report.json"))
            merged = json.loads((out / request).read_text())
            self.assertEqual(merged["analysis"]["args"], "0.05n 21.015u 0 0.1n")
            self.assertEqual(merged["options"]["ngspice_options"]["reltol"], 1e-5)
            self.assertEqual(len(merged["corners"]["supply_v"]["vt0"]), 4)
            self.assertFalse((out / "default-request.json").exists())
            line = next(l.strip() for l in stdout.getvalue().splitlines() if l.strip().startswith("klt sim-merge"))
            self.assertEqual(line, klt_sim.merge_command(out / klt_sim.MERGE_MANIFEST, [p for _, p in members],
                                                         out / report_name))
            self.assertIn(f"--refined-report {out / report_name}", stdout.getvalue())
            mixed = io.StringIO()
            with redirect_stderr(mixed), redirect_stdout(io.StringIO()):
                rc = cli.main(["klt-merge-request", "oscillator-convergence", str(members[0][1]),
                               str(self.member(home, "opt", (52,))[1]), "--out", str(home / "mixed"),
                               "--as", "refined"])
            self.assertEqual(rc, 1)
            self.assertIn("differ in more than their supply rows", mixed.getvalue())
            self.assertFalse((home / "mixed").exists())

    def test_two_prior_merges_get_distinct_shard_ids_and_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)

            def merge(name, reports):
                out = home / name
                with redirect_stdout(io.StringIO()):
                    rc = cli.main(["klt-merge-request", "oscillator-convergence", *map(str, reports),
                                   "--out", str(out), "--as", "refined"])
                self.assertEqual(rc, 0)
                return out, out / klt_sim.MERGE_NAMES["refined"][1]

            def run(out, reports, merged):
                done = subprocess.run(["klt", "sim-merge", str(out / klt_sim.MERGE_MANIFEST), *map(str, reports),
                                       "--format", "json"], capture_output=True, text=True)
                # exit 4 is ``not_checked``: these synthetic units request no measurement
                self.assertIn(done.returncode, (0, 4), done.stdout + done.stderr)
                self.assertIn("merge", json.loads(done.stdout))
                merged.write_text(done.stdout)

            priors = []
            for name, codes in (("lo", ((48,), (49,))), ("hi", ((50,), (51,)))):
                members = [self.member(home, f"{name}{i}", c, solver="refined")[1] for i, c in enumerate(codes)]
                out, merged = merge(name, members)
                if shutil.which("klt"):
                    run(out, members, merged)
                else:
                    merged.write_text(json.dumps({"corners": [
                        unit for member in members for unit in json.loads(member.read_text())["corners"]]}))
                priors.append(merged)
            out, merged = merge("all", priors)
            manifest = json.loads((out / klt_sim.MERGE_MANIFEST).read_text())
            self.assertEqual([s["id"] for s in manifest["shards"]], ["refined-request", "refined-request-2"])
            if shutil.which("klt"):
                run(out, priors, merged)
                self.assertEqual(len(json.loads(merged.read_text())["corners"]), 4)

    def test_a_member_of_a_set_staged_corner_by_corner_is_found_beside_the_out_tree(self):
        """A set staged with a ``--member-units`` a corner (``klt-set-request``
        takes one) keeps each member's request under the set root's corner
        subdirectory while ``klt sim --batch-set`` writes every report under
        the one ``out/`` tree."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "set" / "ll").mkdir(parents=True)
            request, report = self.member(home / "set" / "ll", "ll-000-001", (48, 49))
            out = home / "set" / "out" / "ll-000-001"
            out.mkdir(parents=True)
            moved = out / "report.json"
            report.rename(moved)
            self.assertEqual(oscrecord.staged_request(moved), request)
            (home / "set" / "tt" / "ll-000-001").mkdir(parents=True)
            shutil.copy(request, home / "set" / "tt" / "ll-000-001" / request.name)
            with self.assertRaisesRegex(ValueError, "no staged request beside"):
                oscrecord.staged_request(moved)

    def test_members_staged_elsewhere_or_retained_compare_equal(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            axis = ConvergenceTest.code_supply((48,))

            def staged(directory, netlist):
                directory.mkdir()
                request = klt_sim.build_request(self.bench, self.PDK, [Corner("tt", ("tt",))],
                                                netlist=Path(netlist), solver="default", supply_v=axis)
                return klt_sim.write_request(request, directory / "m.request.json")

            fresh = staged(home / "a", home / "a/frozen/code_sweep.spice")
            retained = staged(home / "b", "$REQUEST_DIR/frozen/code_sweep.spice")
            merged = klt_sim.merged_request([klt_sim.read_member(fresh), klt_sim.read_member(retained)])
            self.assertEqual(merged["netlist"], "$REQUEST_DIR/frozen/code_sweep.spice")
            self.assertEqual(merged["corners"]["supply_v"]["vt0"], [0.0, 0.0])
            self.assertEqual(klt_sim.read_member(retained).body["netlist"], "$REQUEST_DIR/frozen/code_sweep.spice")
            other = staged(home / "c", home / "c/frozen/other.spice")
            with self.assertRaisesRegex(ValueError, "differ in more than their supply rows"):
                klt_sim.merged_request([klt_sim.read_member(fresh), klt_sim.read_member(other)])

    def test_merge_manifest_name_and_retained_report_are_git_ignored_scratch_mates(self):
        self.assertEqual(klt_sim.MERGE_MANIFEST, "merge-manifest.json")
        self.assertEqual(klt_sim.MERGED_REPORT, "klt-report.json")


class BatchSetCommandTest(unittest.TestCase):
    REQUESTS = [Path("/s/tt/tt.request.json"), Path("/s/ll/ll.request.json")]

    def test_set_command_waits_for_capacity_on_every_member(self):
        argv = klt_sim.set_command(self.REQUESTS, Path("/s/out"), Path("/s/set-report.json"), max_in_flight=2)
        self.assertEqual(argv[:2], ["klt", "sim"])
        self.assertEqual(argv[argv.index("--batch-set") + 1:argv.index("--max-in-flight")],
                         [str(p) for p in self.REQUESTS])
        self.assertEqual(argv[argv.index("--max-in-flight") + 1], "2")
        self.assertEqual(argv[argv.index("--wait-for-capacity") + 1], "600")
        self.assertEqual(argv[argv.index("-o") + 1], "/s/out")
        self.assertEqual(argv[argv.index("--report-out") + 1], "/s/set-report.json")
        with self.assertRaises(ValueError):
            klt_sim.set_command(self.REQUESTS, Path("/s/out"), Path("/s/r.json"), max_in_flight=0)

    def test_member_report_follows_the_request_stem(self):
        self.assertEqual(klt_sim.member_report(Path("/s/out"), self.REQUESTS[0]), Path("/s/out/tt/report.json"))
        self.assertEqual(klt_sim.member_report(Path("/s/out"), Path("/s/oscillator.request.json")),
                         Path("/s/out/oscillator/report.json"))
        self.assertEqual(klt_sim.member_report(Path("/s/out"), Path("/s/other.sim.json")),
                         Path("/s/out/other.sim/report.json"))


if __name__ == "__main__":
    unittest.main()
