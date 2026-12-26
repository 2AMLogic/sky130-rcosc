"""Oscillator record writer, DUT embedding and measure-form requests."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from harness import klt_sim, oscrecord, targets, testbench
from harness.corners import Corner, PvtPoint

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
            pdk = type("P", (), {"model_lib_rel": "lib", "variant": "sky130A",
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
        pdk = type("P", (), {"model_lib_rel": "lib", "variant": "sky130A",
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

    def default_sweep(self):
        return {48: 20.55e6, 49: 20.50e6, 50: 20.478e6}

    def refined_sweep(self):
        return {48: 20.57e6, 49: 20.5269e6, 50: 20.48e6}

    def test_a_converged_pair_passes_at_both_settings(self):
        default = {1: 27.6884e6, 2: 27.6290e6}
        refined = {1: 27.6922e6, 2: 27.6300e6}
        check = oscrecord.convergence(default, refined)
        pair, = check["pairs"]
        self.assertEqual(pair["codes"], [1, 2])
        self.assertAlmostEqual(pair["step_default_hz"] / 1e3, 59.4, places=2)
        self.assertAlmostEqual(pair["step_refined_hz"] / 1e3, 62.2, places=2)
        self.assertAlmostEqual(pair["u_hz"] / 1e3, 4.8, places=2)
        self.assertEqual(pair["verdict"], "pass")
        self.assertTrue(check["comparisons"]["R3_pairs_pass"])
        self.assertTrue(check["comparisons"]["solver_converged_le_0.05pct"])
        self.assertEqual(check["pair_verdicts"], ["pass"])

    def test_the_margin_leaves_an_unconverged_pair_unresolved(self):
        check = oscrecord.convergence(self.default_sweep(), self.refined_sweep())
        first, second = check["pairs"]
        self.assertEqual(first["verdict"], "unresolved")
        self.assertEqual(second["verdict"], "pass")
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

    def test_a_reversal_at_the_refined_setting_fails_the_pair(self):
        refined = {48: 20.57e6, 49: 20.58e6, 50: 20.48e6}
        check = oscrecord.convergence(self.default_sweep(), refined)
        self.assertEqual(check["pairs"][0]["verdict"], "fail")
        self.assertFalse(check["comparisons"]["R3_direction_refined"])

    def test_codes_missing_from_one_setting_are_named_and_grade_nothing(self):
        check = oscrecord.convergence({48: 20.55e6}, {48: 20.57e6, 49: 20.5e6})
        self.assertEqual(check["codes_missing_from_default"], [49])
        self.assertFalse(check["comparisons"]["same_codes_both_settings"])
        self.assertEqual(check["pairs"], [])
        self.assertIsNone(check["comparisons"]["R3_pairs_pass"])
        self.assertIsNone(check["comparisons"]["R3_direction_refined"])

    def test_pair_verdict_boundaries(self):
        self.assertEqual(oscrecord.pair_verdict(80e3, 0), "pass")
        self.assertEqual(oscrecord.pair_verdict(80e3, 1), "unresolved")
        self.assertEqual(oscrecord.pair_verdict(81e3, 0), "fail")
        self.assertEqual(oscrecord.pair_verdict(0, 0), "fail")
        self.assertEqual(oscrecord.pair_verdict(1, 1), "unresolved")

    def staged(self, tmp, solver, **request_options):
        sim = Path(__file__).resolve().parents[1]
        tb = testbench.load(sim / "oscillator-convergence")
        pdk = type("P", (), {"model_lib_rel": "lib", "variant": "sky130A",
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
            self.assertNotIn("ngspice_options", default["options"])
            self.assertEqual(refined["analysis"]["args"], "0.05n 21.015u 0 0.1n")
            self.assertEqual(refined["options"]["ngspice_options"], {
                "reltol": 1e-4, "abstol": 1e-12, "vntol": 1e-7, "chgtol": 1e-17})
            settings = oscrecord.check_refinement(default, refined)
            self.assertEqual(settings["default"]["reltol"], 1e-3)
            self.assertAlmostEqual(settings["refined"]["tmax_s"], 1e-10)
            self.assertAlmostEqual(settings["default"]["tmax_s"], 2e-10)
            with self.assertRaises(ValueError):
                oscrecord.check_refinement(default, default)
            with self.assertRaises(ValueError):
                oscrecord.check_refinement(refined, default)
            with self.assertRaises(ValueError):
                klt_sim.build_request(testbench.load(Path(__file__).resolve().parents[1]
                                                     / "oscillator-convergence"),
                                      type("P", (), {"model_lib_rel": "lib", "variant": "sky130A",
                                                     "design_include_rel": None})(),
                                      [Corner("tt", ("tt",))], netlist=Path("n.spice"), solver="loose")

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

    def convergence_record(self, tmp, default_body, refined_body, **kwargs):
        scratch = Path(tempfile.mkdtemp(dir=tmp))
        home = Path(tmp)
        for solver, body in (("default", default_body), ("refined", refined_body)):
            out = scratch / solver
            (out / "out").mkdir(parents=True)
            (out / "report.json").write_text(json.dumps(body))
            self.staged(home, solver).rename(out / "oscillator-convergence.request.json")
        return oscrecord.record_convergence(
            scratch / "default" / "report.json", scratch / "refined" / "report.json", home / "experiment",
            full=False, point=POINT, claim="c", **kwargs)

    def test_the_convergence_record_keeps_both_runs_and_fails_closed(self):
        default = report(unit(48, f_clk=20.55e6, voh=1.9, vol=-0.1), unit(49, f_clk=20.50e6, voh=1.9, vol=-0.1))
        refined = report(unit(48, f_clk=20.57e6, voh=1.9, vol=-0.1), unit(49, f_clk=20.5269e6, voh=1.9, vol=-0.1))
        for body in (default, refined):
            body["environment"]["netlist_sha256"] = "abc"
        with tempfile.TemporaryDirectory() as tmp:
            path, rec = self.convergence_record(tmp, default, refined, judged_by={"harness_version": "1"})
            self.assertEqual(rec["status"], "fail")
            self.assertIn("R4_interior_code", rec["judge"]["ungraded"])
            self.assertEqual(rec["convergence"]["pair_verdicts"], ["unresolved"])
            self.assertEqual(rec["solver_settings"]["refined"]["reltol"], 1e-4)
            kept = sorted(p.name for p in (Path(tmp) / "experiment" / "runs" / rec["record_id"]).iterdir())
            self.assertEqual(kept, ["default-request.json", "klt-report.json", "refined-klt-report.json",
                                    "refined-request.json"])
            markdown = path.with_suffix(".md").read_text()
            self.assertIn("| 48 to 49 | 50.0 kHz | 43.1 kHz | 46.9 kHz | unresolved |", markdown)
            self.assertIn("maximum timestep 0.1 ns", markdown)
        passing_default = report(unit(1, f_clk=27.6884e6, voh=1.9, vol=-0.1), unit(2, f_clk=27.6290e6, voh=1.9, vol=-0.1))
        passing_refined = report(unit(1, f_clk=27.6922e6, voh=1.9, vol=-0.1), unit(2, f_clk=27.6300e6, voh=1.9, vol=-0.1))
        for body in (passing_default, passing_refined):
            body["environment"]["netlist_sha256"] = "abc"
        with tempfile.TemporaryDirectory() as tmp:
            _, rec = self.convergence_record(tmp, passing_default, passing_refined)
            self.assertTrue(rec["judge"]["comparisons"]["R3_pairs_pass"])
            self.assertEqual(rec["convergence"]["pair_verdicts"], ["pass"])

    def test_a_run_that_is_not_the_refinement_is_refused(self):
        default = report(unit(48, f_clk=20.55e6, voh=1.9, vol=-0.1), unit(49, f_clk=20.50e6, voh=1.9, vol=-0.1))
        other = report(unit(48, f_clk=20.57e6, voh=1.9, vol=-0.1), unit(49, f_clk=20.5269e6, voh=1.9, vol=-0.1))
        for body in (default, other):
            body["environment"]["netlist_sha256"] = "abc"
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                self.convergence_record(tmp, default, dict(other, environment={**other["environment"], "netlist_sha256": "zzz"}))
            with self.assertRaises(ValueError):
                self.convergence_record(tmp, default, dict(other, environment={**other["environment"], "backend": {"resolved": "batch"}}))
            with self.assertRaises((OSError, ValueError)):
                oscrecord.record_convergence(Path(tmp) / "nowhere.json", Path(tmp) / "nowhere2.json",
                                             Path(tmp) / "experiment", full=False, point=POINT, claim="c")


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
