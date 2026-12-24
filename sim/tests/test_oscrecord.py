"""Oscillator record writer, DUT embedding and measure-form requests."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from harness import klt_sim, oscrecord, testbench
from harness.corners import Corner, PvtPoint

POINT = PvtPoint(Corner("tt", ("tt",)), 25, 1.8)


def corner_id(code: int) -> str:
    bits = "_".join(f"vt{i}={1.8 if code >> i & 1 else 0:.3f}" for i in range(8))
    return f"tt/{bits}_vvdd=1.800V/25C"


def report(*units, backend="local"):
    return {"corners": list(units), "environment": {"backend": {"resolved": backend}},
            "provenance": {"klt_version": "1", "pdk": {"version": "r"}}}


def unit(code, **values):
    return {"corner_id": corner_id(code), "status": "pass",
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


if __name__ == "__main__":
    unittest.main()
