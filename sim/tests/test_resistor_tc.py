"""The timing resistor's temperature-coefficient study (issue #74): the survey
deck against its device table, the composite sizing, the drift arithmetic and
the two record writers, without a simulator or the real PDK."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli, resistor_tc as rtc
from harness.corners import resolve_corners
from harness.klt_sim import prepare, read_json
from harness.pdk import SIM_DIR
from harness.testbench import load
from tests.pdkfixture import PdkTestCase, VERSION

REPO_ROOT = Path(__file__).resolve().parents[2]
SURVEY = SIM_DIR / "resistor-tc" / "testbench"
GENERATOR = REPO_ROOT / "design" / "gen_rcosc.py"


def load_generator():
    spec = importlib.util.spec_from_file_location("gen_rcosc", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def survey_report(*, control_gap: bool = True, drop=None, deck_digest="deck", pdk_version=VERSION):
    """A ``klt sim`` report of the survey: every (corner, temperature) unit
    passing with a reading a device, from the model's own numbers."""
    corners = []
    for corner in rtc.RESISTOR_CORNERS:
        for temp in rtc.SURVEY_TEMPERATURES_C:
            if drop == (corner, temp):
                continue
            values = {}
            for key, ohm in (("xhp", 7630.28), ("xhb", 3226.22), ("xh015", 160.27), ("uhb", 3556.21),
                             ("uh015", 73.94), ("gp", 486.59), ("nd", 1192.54), ("pd", 1963.49),
                             ("pw", 3734.21), ("l1", 1207.98), ("m1", 12.82), *((f"m{n}", 1.0) for n in range(2, 6)), ("seg16", 7616.32),
                             ("seg38", 7623.40), ("xhuh", 7632.75), ("carduh", 3503.5)):
                factor = 1.0
                if key in ("xhp", "xhb", "xhb"):
                    factor = rtc.card_factor(temp, rtc.XH_CARD_TNOM, rtc.XH_CARD_TC1, rtc.XH_CARD_TC2) / \
                        rtc.card_factor(25.0, rtc.XH_CARD_TNOM, rtc.XH_CARD_TC1, rtc.XH_CARD_TC2)
                elif key == "carduh":
                    factor = rtc.card_factor(temp, rtc.UH_CARD_TNOM, rtc.UH_CARD_TC1, rtc.UH_CARD_TC2) / \
                        rtc.card_factor(25.0, rtc.UH_CARD_TNOM, rtc.UH_CARD_TC1, rtc.UH_CARD_TC2)
                elif key == "uhb" and not control_gap:
                    factor = rtc.card_factor(temp, rtc.UH_CARD_TNOM, rtc.UH_CARD_TC1, rtc.UH_CARD_TC2)
                elif key in ("seg16", "seg38", "xhuh"):
                    share = {"seg16": 0.76, "seg38": 0.29, "xhuh": 0.40}[key]
                    factor = 1.0 + share * (rtc.card_factor(temp, rtc.XH_CARD_TNOM, rtc.XH_CARD_TC1, rtc.XH_CARD_TC2) /
                                            rtc.card_factor(25.0, rtc.XH_CARD_TNOM, rtc.XH_CARD_TC1, rtc.XH_CARD_TC2) - 1.0)
                values[f"op.r_{key}"] = ohm * factor
            corners.append({
                "corner_id": f"{corner}/novdd/{temp:g}C",
                "process": corner,
                "supply_v": {},
                "temperature_c": temp,
                "status": "pass",
                "measurements": [{"name": name, "value": value, "unit": "", "status": "pass", "margin": None}
                                 for name, value in values.items()],
                "steps": [{"name": "op", "kind": "op", "status": "ok"}],
                "artifacts": {"deck": None, "log": None},
                "diagnostics": [],
            })
    return {
        "schema_version": 4, "status": "pass", "corner_count": len(corners), "passed": len(corners),
        "corners": corners,
        "environment": {
            "backend": {"resolved": "batch", "source": "flag", "requested": "batch"},
            "engine": "ngspice", "engine_version": "47",
            "engine_build": {"version_banner": "**\n** ngspice-47 : Circuit level simulation program\n**\n"},
            "netlist_sha256": deck_digest,
            "staged_model_inputs": [],
        },
        "provenance": {"klt_version": "0.10.16.dev1", "pdk": {"name": "sky130A", "version": pdk_version}},
    }


def drift_report(variant_tb, corner, *, deck_digest=None, code=None):
    """A drift bench report: the bench's temperatures at ``corner``, one
    ``f_clk`` a temperature falling 6 % from 25 C to 125 C."""
    code = rtc.HELD_CODES[corner] if code is None else code
    row = rtc.trim_row(code)
    corners = []
    for temp in variant_tb.temperatures_c:
        corners.append({
            "corner_id": f"{corner}/vvdd=1.800V/{temp:g}C",
            "process": corner,
            "supply_v": {name: values[0] for name, values in row.items()},
            "temperature_c": temp,
            "status": "pass",
            "measurements": [
                {"name": "voh", "value": 1.846, "unit": "", "status": "pass", "margin": None},
                {"name": "vol", "value": -0.02, "unit": "", "status": "pass", "margin": None},
                {"name": "f_clk", "value": 16e6 * (1.0 - 0.06 * (temp - 25.0) / 100.0), "unit": "Hz",
                 "status": "pass", "margin": None},
            ],
            "artifacts": {"deck": None, "log": None},
            "diagnostics": [],
        })
    return {
        "schema_version": 4, "status": "pass", "corner_count": len(corners), "passed": len(corners),
        "corners": corners,
        "environment": {
            "backend": {"resolved": "batch", "source": "flag", "requested": "batch"},
            "engine": "ngspice", "engine_version": "47",
            "engine_build": {"version_banner": "**\n** ngspice-47 : Circuit level simulation program\n**\n"},
            "netlist_sha256": deck_digest or variant_tb.netlist_sha256,
            "staged_model_inputs": [],
        },
        "provenance": {"klt_version": "0.10.16.dev1", "pdk": {"name": "sky130A", "version": VERSION}},
    }


class SurveyDeckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tb = load(SURVEY)

    def test_the_committed_deck_is_the_device_table_s_output(self):
        self.assertEqual((SURVEY / "resistor_tc.spice").read_text(), rtc.survey_fragment())

    def test_the_manifest_measures_every_probed_device_once(self):
        self.assertEqual(set(self.tb.measure), set(rtc.survey_measurements()))
        self.assertEqual(tuple(self.tb.temperatures_c), tuple(rtc.SURVEY_TEMPERATURES_C))
        self.assertEqual(list(self.tb.corners), list(rtc.RESISTOR_CORNERS))
        keys = rtc.DEVICE_KEYS + tuple(rtc.COMPOSITE_SEGMENTS) + (rtc.CARD_KEY,)
        for key in keys:
            self.assertIn(f"V{key}0 ", rtc.survey_fragment())
            self.assertEqual(self.tb.measure[f"r_{key}"], f"0.5/abs(op1.v{key}0#branch)")

    def test_every_segment_of_a_composite_has_its_own_name(self):
        names = [line.split()[0] for line in rtc.survey_fragment().splitlines()
                 if line.split()[0][:1] == "X" and line.split()[0][1:2].isdigit() is False
                 and any(line.split()[0].startswith(f"X{key}") and line.split()[0][len(key) + 1:].isdigit()
                         for key in rtc.COMPOSITE_SEGMENTS)]
        self.assertEqual(len(names), len(set(names)), "segment names collide")
        self.assertEqual(len(names), sum(len(v) for v in rtc.COMPOSITE_SEGMENTS.values()))

    def test_the_reference_resistor_is_the_design_s_timing_resistor(self):
        text = (REPO_ROOT / "design" / "rcosc.spice").read_text()
        self.assertIn("XR_tim CAP DRV VSS sky130_fd_pr__res_high_po W=2.85 L=65.8", text)


class SizingTests(unittest.TestCase):
    def test_the_head_and_body_arithmetic_reproduce_the_model_s_parts(self):
        head, body = rtc.xhrpoly_parts(2.85, 65.8)
        self.assertAlmostEqual(head, 115.09, places=2)
        self.assertAlmostEqual(body, 7534.3, delta=0.1)

    def test_each_dut_variant_matches_the_generator_s_table(self):
        gen = load_generator()
        self.assertEqual(set(gen.TIMING_RESISTORS), set(rtc.DUT_VARIANTS))
        for variant in rtc.DUT_VARIANTS:
            table = [("res_high_po" if s.model.endswith("res_high_po") else "res_xhigh_po", s.w, s.l)
                     for s in rtc.COMPOSITE_SEGMENTS[variant]]
            self.assertEqual([tuple(x) for x in gen.TIMING_RESISTORS[variant]], table)
            rebuilt = gen.build(gen.SIZING, variant)
            self.assertEqual(rebuilt, (REPO_ROOT / "design" / f"rcosc_{variant}.sch").read_text())
            for segment in rtc.COMPOSITE_SEGMENTS[variant]:
                self.assertIn(f"W={segment.w:g} L={segment.l:g}", rebuilt)

    def test_the_composites_are_sized_to_the_reference(self):
        for variant, segments in rtc.COMPOSITE_SEGMENTS.items():
            heads = bodies = 0.0
            for segment in segments:
                head, body = rtc.xhrpoly_parts(segment.w, segment.l)
                heads += head
                bodies += body
            if variant == "xhuh":
                continue  # its uhrpoly segments are sized from a simulated value
            self.assertAlmostEqual(heads + bodies, rtc.REFERENCE_R25_OHM, delta=0.05 * rtc.REFERENCE_R25_OHM)
            if variant in rtc.DUT_VARIANTS:
                self.assertGreaterEqual(min(s.l for s in segments), rtc.DRAWABLE_MIN_L_UM)

    def test_the_generator_draws_no_segment_below_the_drawable_minimum(self):
        for name, chain in load_generator().TIMING_RESISTORS.items():
            self.assertGreaterEqual(min(l for _, _, l in chain), rtc.DRAWABLE_MIN_L_UM, name)

    def test_every_resistor_counts_both_terminal_capacitors(self):
        self.assertAlmostEqual(rtc.reference_costs()["parasitic_fF"], 20.50, places=2)
        self.assertAlmostEqual(rtc.composite_costs(rtc.COMPOSITE_SEGMENTS["seg16"])["parasitic_fF"], 24.18, places=2)

    def test_head_share_and_ratio_sensitivity(self):
        share = rtc.head_share(rtc.COMPOSITE_SEGMENTS["seg38"])
        self.assertGreater(share, 0.55)
        self.assertLess(share, 0.60)
        self.assertAlmostEqual(rtc.ratio_sensitivity(6.16, share, 0.01), 6.16 * 0.01 * share)

    def test_the_body_cards_give_the_spec_s_sizing(self):
        card = rtc.card_composite(rtc.REFERENCE_R25_OHM)
        self.assertAlmostEqual(card["uhrpoly_to_xhrpoly_ratio"], 0.204, places=3)
        self.assertAlmostEqual(card["drift_pct"]["125"], 1.46, places=2)
        self.assertAlmostEqual(card["drift_pct"]["-40"], 0.63, places=2)
        self.assertAlmostEqual(card["xhrpoly_ohm"] + card["uhrpoly_ohm"], rtc.REFERENCE_R25_OHM)
        self.assertFalse(card["applied_by_simulator"])

    def test_the_commented_out_head_card_erases_the_gain(self):
        alt = rtc.alternative_head_card(rtc.COMPOSITE_SEGMENTS["seg38"])
        self.assertGreater(alt["drift_pct"]["125"], 6.0)
        self.assertGreater(alt["drift_pct"]["-40"], 3.0)


class DriftArithmeticTests(unittest.TestCase):
    def test_drift_is_taken_against_the_reference_temperature(self):
        readings = {25.0: {"r_a": 100.0, "r_b": 50.0}, 125.0: {"r_a": 106.0}, -40.0: {"r_a": 97.3, "r_b": 99.0}}
        out = rtc.drift(readings, ("a", "b", "c"))
        self.assertEqual(set(out), {"a", "b"})
        self.assertAlmostEqual(out["a"]["125"], 6.0)
        self.assertAlmostEqual(out["a"]["-40"], -2.7)
        self.assertEqual(out["b"], {"-40": 98.0, "25": 0.0})

    def test_first_order_ppm_is_the_secant_to_the_hot_end(self):
        self.assertAlmostEqual(rtc.first_order_ppm({"25": 0.0, "125": 6.16}), 616.0, places=3)
        self.assertIsNone(rtc.first_order_ppm({"25": 0.0}))

    def test_unit_readings_drop_non_finite_and_prefix_step_names(self):
        report = {"corners": [{"process": "tt", "temperature_c": 25, "measurements": [
            {"name": "op.r_a", "value": 1.5}, {"name": "op.r_b", "value": float("nan")}, {"name": "op.r_c"}]}]}
        self.assertEqual(rtc.unit_readings(report), {("tt", 25.0): {"r_a": 1.5}})

    def test_unit_problems_name_a_missing_failed_or_unread_unit(self):
        expected = {("tt", 25.0): ["r_a"], ("tt", -40.0): ["r_a"]}
        good = {"corners": [
            {"corner_id": "a", "process": "tt", "temperature_c": 25, "status": "pass",
             "measurements": [{"name": "op.r_a", "value": 1.0}]},
            {"corner_id": "b", "process": "tt", "temperature_c": -40, "status": "pass",
             "measurements": [{"name": "op.r_a", "value": 1.0}]}]}
        self.assertEqual(rtc.unit_problems(good, expected), [])
        bad = {"corners": [
            {"corner_id": "a", "process": "tt", "temperature_c": 25, "status": "fail",
             "measurements": [{"name": "op.r_a", "value": 1.0}]},
            {"corner_id": "c", "process": "ll", "temperature_c": 25, "status": "pass",
             "measurements": [{"name": "op.r_a", "value": 1.0}]}]}
        problems = rtc.unit_problems(bad, expected)
        self.assertTrue(any("status 'fail'" in p for p in problems))
        self.assertTrue(any("is missing" in p and "-40" in p for p in problems))
        self.assertTrue(any("not part of the expected matrix" in p for p in problems))

    def test_the_held_code_row_is_the_trim_word(self):
        row = rtc.trim_row(139)
        self.assertEqual([row[f"vt{i}"][0] for i in range(8)], [1.8, 1.8, 0.0, 1.8, 0.0, 0.0, 0.0, 1.8])
        self.assertEqual(row["vvdd"], [1.8])
        self.assertEqual(rtc.HELD_CODES, {"tt": 139, "ll": 218, "hh": 48})

    def test_held_code_drift_is_a_ratio_against_25_c(self):
        readings = {25.0: {"f_clk": 16e6}, 125.0: {"f_clk": 15.0e6}, -40.0: {"f_clk": 16.5e6}}
        self.assertEqual(rtc.held_code_drift(readings), {"125": -6.25, "-40": 3.125, "25": 0.0})
        self.assertEqual(rtc.held_code_drift({125.0: {"f_clk": 1.0}}), {})


class DriftBenchTests(unittest.TestCase):
    def test_archived_drift_records_keep_their_client_and_job_provenance(self):
        records = SIM_DIR / "oscillator-drift/records"
        partial = json.loads((records / "20261230-025147-d49558b.json").read_text())
        version = partial["klt"]["klt_version"]
        markdown = rtc.render_drift_markdown(partial)
        self.assertIn(f"(klt {version}, backend batch)", markdown)
        self.assertIn(f"| reference/tt | n/a | {version} |", markdown)

        complete = json.loads((records / "20261230-053511-8ec4833.json").read_text())
        run = complete["variants"]["seg38"]["corners"]["tt"]
        self.assertIn(f"| seg38/tt | {run['job_id']} | {run['klt_version']} |",
                      rtc.render_drift_markdown(complete))

    def test_every_variant_bench_embeds_its_committed_netlist(self):
        for variant in rtc.DRIFT_VARIANTS:
            slug = rtc.drift_experiment(variant)
            tb = load(SIM_DIR / slug)
            dut = (SIM_DIR / slug / "testbench" / tb.dut["path"]).resolve()
            self.assertEqual(dut.parent, REPO_ROOT / "design")
            self.assertEqual(tb.dut["sha256"], hashlib.sha256(dut.read_bytes()).hexdigest())
            self.assertEqual(tuple(tb.temperatures_c), tuple(rtc.SURVEY_TEMPERATURES_C))
            self.assertEqual(tb.options, ("reltol=1e-4 vntol=1e-7 chgtol=1e-17",))
            self.assertIn("f_clk", [form["name"] for form in tb.measure_forms])

    def test_stage_drift_names_a_member_a_variant_and_corner(self):
        tbs = {v: load(SIM_DIR / rtc.drift_experiment(v)) for v in rtc.DRIFT_VARIANTS}
        case = PdkTestCase("setUp")
        try:
            case.setUp()
            pdk = case.find_pdk()
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "root"
                requests, out, report = rtc.stage_drift(tbs, pdk, root, pdk_revision=None)
                names = [f"{v}-{c}" for v in rtc.DRIFT_VARIANTS for c in rtc.RESISTOR_CORNERS]
                self.assertEqual(requests, [root / name / f"{name}.request.json" for name in names])
                body = read_json(requests[-1]).body
                self.assertEqual(body["corners"]["supply_v"]["vt0"], rtc.trim_row(rtc.HELD_CODES["hh"])["vt0"])
                self.assertEqual(report.name, "set-report.json")
        finally:
            case.doCleanups()


def pinned(report, pdk):
    """Mark ``report`` as having executed ``pdk``'s model library."""
    report["environment"]["staged_model_inputs"] = [{
        "name": pdk.model_lib.name, "field": "models.lib", "kind": "library", "sha256": "0" * 64,
        "source_sha256": hashlib.sha256(pdk.model_lib.read_bytes()).hexdigest(), "rewritten": True}]
    return report


def executed(report, request):
    """Stamp ``report`` with the execution evidence of ``request``."""
    if "analysis" in request:
        env = report["environment"]
        env["backend"]["resolved"] = "local"
        env["ngspice_options"] = request["options"].get("ngspice_options", {})
        env["ngspice_init"] = {"source": "request", "lines": request["options"]["ngspice_init"]}
        for unit in report["corners"]:
            unit["analysis_args"] = request["analysis"]["args"]


class RecordTests(PdkTestCase):
    """``check_survey`` and ``check_drift`` on synthetic reports, written into
    a scratch copy of the five testbenches (not the 480 MB evidence tree)."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "repo"
        (self.root / "design").mkdir(parents=True)
        for netlist in ("rcosc.spice", "rcosc_seg16.spice", "rcosc_seg38.spice"):
            shutil.copyfile(REPO_ROOT / "design" / netlist, self.root / "design" / netlist)
        for slug in ("resistor-tc", *(rtc.drift_experiment(v) for v in rtc.DRIFT_VARIANTS)):
            target = self.root / "sim" / slug / "testbench"
            target.mkdir(parents=True)
            for name in ("tb.json", "resistor_tc.spice", "drift.spice"):
                if (SIM_DIR / slug / "testbench" / name).is_file():
                    shutil.copyfile(SIM_DIR / slug / "testbench" / name, target / name)
        self.pdk = self.find_pdk()

    def _tb(self, slug):
        return load(self.root / "sim" / slug)

    def _stage(self, slug, corners, directory):
        """Stage ``slug``'s request in ``directory``, as the CLI does."""
        request, _, _ = prepare(self._tb(slug), self.pdk, resolve_corners(list(corners)), directory,
                                solver="default", announce=False)
        return read_json(request).body

    def _write(self, report, name, slug="resistor-tc", corners=rtc.RESISTOR_CORNERS, directory=None):
        """``report`` as ``report.json`` beside a staged request of ``slug``,
        stamped with what running that request reports."""
        directory = directory or self.tmp / Path(name).stem
        request = self._stage(slug, corners, directory)
        executed(report, request)
        path = directory / "report.json"
        path.write_text(json.dumps(report))
        return path

    def _drift(self, variant, corner, report=None, name=None):
        slug = rtc.drift_experiment(variant)
        report = report or pinned(drift_report(self._tb(slug), corner), self.pdk)
        return self._write(report, name or f"{variant}-{corner}", slug, [corner])

    def _problems(self, message, slug="oscillator-drift"):
        return self._record(slug, message.split("record ")[1].split(";")[0])["problems"]

    def _record(self, slug, record_id):
        return json.loads((self.root / "sim" / slug / "records" / f"{record_id}.json").read_text())

    def test_a_survey_report_becomes_a_pass_record_with_the_control_gap(self):
        tb = self._tb("resistor-tc")
        report = pinned(survey_report(deck_digest=tb.netlist_sha256), self.pdk)
        rc, message = rtc.check_survey(tb, self.pdk, self._write(report, "survey.json"), repo_root=self.root, out=None)
        self.assertEqual(rc, 0, message)
        record_id = message.split("record ")[1].split(";")[0]
        record = self._record("resistor-tc", record_id)
        self.assertEqual(record["status"], "pass")
        self.assertTrue(record["exclusion_control"]["shows_gap"])
        self.assertEqual(record["negative_drift_devices_tt"], [])
        self.assertEqual(record["best_composite_tt"], "seg38")
        self.assertAlmostEqual(record["drift_pct"]["tt"]["xhp"]["125"], 6.25, places=2)
        self.assertEqual(record["composites"]["seg38"]["costs"]["segments"], 38)
        self.assertFalse((self.root / "sim" / "resistor-tc" / "corners" / record_id / "INCOMPLETE").exists())

    def test_a_control_that_shows_no_gap_fails_the_record(self):
        tb = self._tb("resistor-tc")
        report = pinned(survey_report(control_gap=False, deck_digest=tb.netlist_sha256), self.pdk)
        rc, message = rtc.check_survey(tb, self.pdk, self._write(report, "survey.json"), repo_root=self.root, out=None)
        self.assertEqual(rc, 1)
        self.assertTrue(message.startswith("FAIL"), message)
        record_id = message.split("record ")[1].split(";")[0]
        record = self._record("resistor-tc", record_id)
        self.assertEqual(record["status"], "fail")
        self.assertIsNone(record["best_composite_tt"])

    def test_a_foreign_deck_or_a_missing_unit_is_an_error(self):
        tb = self._tb("resistor-tc")
        report = pinned(survey_report(deck_digest="0" * 64), self.pdk)
        rc, message = rtc.check_survey(tb, self.pdk, self._write(report, "survey.json"), repo_root=self.root, out=None)
        self.assertEqual(rc, 1)
        self.assertTrue(message.startswith("ERROR"), message)
        record_id = message.split("record ")[1].split(";")[0]
        problems = self._record("resistor-tc", record_id)["problems"]
        self.assertTrue(any("netlist digest" in p for p in problems), problems)
        self.assertFalse(any("pinned PDK model library" in p for p in problems), problems)
        foreign = pinned(survey_report(deck_digest=tb.netlist_sha256), self.pdk)
        del foreign["environment"]["staged_model_inputs"]
        rc, message = rtc.check_survey(tb, self.pdk, self._write(foreign, "foreign.json"), repo_root=self.root, out=None)
        record_id = message.split("record ")[1].split(";")[0]
        self.assertTrue(any("pinned PDK model library" in p for p in self._record("resistor-tc", record_id)["problems"]))

    def test_drift_record_collects_every_batch_set_member(self):
        set_out = self.tmp / "out"
        for variant in rtc.DRIFT_VARIANTS:
            tb = self._tb(rtc.drift_experiment(variant))
            for corner in rtc.RESISTOR_CORNERS:
                name = f"{variant}-{corner}"
                request = self._stage(rtc.drift_experiment(variant), [corner], self.tmp / name)
                report = pinned(drift_report(tb, corner), self.pdk)
                executed(report, request)
                env = report["environment"]
                env["backend"]["resolved"] = "batch"
                units = [unit["corner_id"] for unit in report["corners"]]
                job = {
                    "job_id": f"job-{name}",
                    "corner_ids": units,
                    "worker_environment": {
                        "ngspice_init": env["ngspice_init"], "threads_per_worker": 1,
                        "simulator": {"binary_sha256": "a" * 64, "version_banner": "ngspice-47"},
                    },
                }
                version = "klt-b" if variant == "seg38" else "klt-a"
                report["provenance"]["klt_version"] = version
                first = {**job, "corner_ids": units[:2]}
                second = {**job, "job_id": f"{name}-2", "corner_ids": units[2:]}
                if corner == "tt":  # klt sim-merge with a merge as its second input
                    env["remote"] = [first, [second]]
                    report["provenance"]["klt_version"] = [version, ["klt-a"]]
                elif corner == "ll":
                    env["remote"] = {"fleet": [first, None, second]}
                else:
                    env["remote"] = job
                (set_out / name).mkdir(parents=True)
                (set_out / name / "report.json").write_text(json.dumps(report))

        sim_dir = self.root / "sim"
        with patch.object(cli, "SIM_DIR", sim_dir), patch.object(cli, "_resolve_pdk", return_value=self.pdk):
            rc = cli.main(["drift-record", "--set-out", str(set_out)])
        self.assertEqual(rc, 0)
        record_path, = (sim_dir / "oscillator-drift" / "records").glob("*.json")
        record = json.loads(record_path.read_text())
        corners = record["variants"]["seg38"]["corners"]
        run = corners["tt"]
        self.assertAlmostEqual(run["drift_pct"]["125"], -6.0)
        self.assertEqual(run["held_code"], 139)
        self.assertEqual(run["status"], "pass")
        self.assertEqual(run["job_ids"], ["job-seg38-tt", "seg38-tt-2"])
        self.assertEqual(run["klt_version"], ["klt-b", ["klt-a"]])
        self.assertIsNone(corners["ll"]["job_id"])
        self.assertEqual(corners["ll"]["job_ids"], ["job-seg38-ll", "seg38-ll-2"])
        self.assertEqual(corners["hh"]["job_id"], "job-seg38-hh")
        markdown = record_path.with_suffix(".md").read_text()
        self.assertIn("(klt klt-a, klt-b, backend", markdown)
        self.assertIn("| seg38/tt | job-seg38-tt, seg38-tt-2 | klt-a, klt-b |", markdown)
        self.assertIn("| seg38/ll | job-seg38-ll, seg38-ll-2 | klt-b |", markdown)
        self.assertIsNone(record["klt"]["klt_version"])
        self.assertEqual(record["klt"]["klt_versions"], ["klt-a", "klt-b"])

    def test_an_unstamped_run_keeps_its_unknown_client_version(self):
        report = pinned(drift_report(self._tb("oscillator-drift"), "tt"), self.pdk)
        del report["provenance"]["klt_version"]
        rc, message = self._check_reference(self._drift("reference", "tt", report))
        self.assertEqual(rc, 0, message)
        record = self._record("oscillator-drift", message.split("record ")[1].split(";")[0])
        self.assertIsNone(record["variants"]["reference"]["corners"]["tt"]["klt_version"])
        self.assertIsNone(record["klt"]["klt_version"])
        self.assertEqual(record["klt"]["klt_versions"], ["0.10.16.dev1", None])

        # Earlier writers could assign a record-wide version despite an unstamped run.
        record["klt"]["klt_version"] = "0.10.16.dev1"
        markdown = rtc.render_drift_markdown(record)
        self.assertIn("(klt 0.10.16.dev1, n/a, backend", markdown)
        self.assertIn("| reference/tt | n/a | n/a |", markdown)
        self.assertIn("| reference/ll | n/a | 0.10.16.dev1 |", markdown)

    def test_a_variant_corner_without_a_report_stays_visible(self):
        tbs = {v: self._tb(rtc.drift_experiment(v)) for v in rtc.DRIFT_VARIANTS}
        reports = {v: {c: self._drift(v, c) for c in rtc.RESISTOR_CORNERS} for v in tbs}
        del reports["seg38"]["hh"]
        rc, message = rtc.check_drift(tbs, self.pdk, reports, repo_root=self.root, out=None)
        self.assertEqual(rc, 1)
        record_id = message.split("record ")[1].split(";")[0]
        record = self._record("oscillator-drift", record_id)
        self.assertEqual(record["status"], "error")
        self.assertEqual(record["variants"]["seg38"]["corners"]["hh"], {"status": "not run"})
        self.assertIn("seg38/hh: no report", record["problems"])

    def test_a_run_at_another_code_or_with_another_deck_is_refused(self):
        tbs = {v: self._tb(rtc.drift_experiment(v)) for v in rtc.DRIFT_VARIANTS}
        reports = {v: {c: self._drift(v, c) for c in rtc.RESISTOR_CORNERS} for v in tbs}
        reports["reference"]["ll"] = self._drift(
            "reference", "ll", pinned(drift_report(tbs["reference"], "ll", code=0), self.pdk), "wrong-code")
        reports["reference"]["hh"] = self._drift(
            "reference", "hh", pinned(drift_report(tbs["reference"], "hh", deck_digest="f" * 64), self.pdk),
            "wrong-deck")
        rc, message = rtc.check_drift(tbs, self.pdk, reports, repo_root=self.root, out=None)
        self.assertEqual(rc, 1)
        record_id = message.split("record ")[1].split(";")[0]
        problems = self._record("oscillator-drift", record_id)["problems"]
        self.assertTrue(any("not at the held code 218" in p for p in problems), problems)
        self.assertTrue(any("netlist digest" in p for p in problems), problems)

    def _check_reference(self, path):
        tbs = {"reference": self._tb("oscillator-drift")}
        reports = {"reference": {c: self._drift("reference", c) for c in ("ll", "hh")}}
        reports["reference"]["tt"] = path
        return rtc.check_drift(tbs, self.pdk, reports, repo_root=self.root, out=None)

    def test_a_run_of_another_window_is_refused(self):
        path = self._drift("reference", "tt", name="narrow")
        request_path, = path.parent.glob("*.request.json")
        request = json.loads(request_path.read_text())
        next(m for m in request["measurements"] if m["name"] == "f_clk")["crossings"]["from"] = "0.1u"
        request_path.write_text(json.dumps(request))
        rc, message = self._check_reference(path)
        self.assertEqual(rc, 1)
        problems = self._problems(message)
        self.assertTrue(any("measurements differ" in p for p in problems), problems)

    def test_a_run_that_did_not_execute_its_request_is_refused(self):
        path = self._drift("reference", "tt", name="other")
        report = json.loads(path.read_text())
        report["environment"]["ngspice_init"]["lines"] = ["set numdgt=10"]
        path.write_text(json.dumps(report))
        rc, message = self._check_reference(path)
        self.assertEqual(rc, 1)
        problems = self._problems(message)
        self.assertTrue(any("grading window cannot be verified" in p for p in problems), problems)

    def test_a_report_without_its_staged_request_is_refused(self):
        path = self._drift("reference", "tt", name="bare")
        next(path.parent.glob("*.request.json")).unlink()
        rc, message = self._check_reference(path)
        self.assertEqual(rc, 1)
        problems = self._problems(message)
        self.assertTrue(any("no staged request" in p for p in problems), problems)

    def test_an_artifact_outside_the_run_directory_is_not_copied(self):
        secret = self.tmp / "secret.txt"
        secret.write_text("host file")
        tb = self._tb("resistor-tc")
        report = pinned(survey_report(deck_digest=tb.netlist_sha256), self.pdk)
        report["corners"][0]["artifacts"] = {"deck": str(secret), "log": "tt/link.log"}
        path = self._write(report, "escape")
        (path.parent / "out" / "tt").mkdir(parents=True)
        (path.parent / "out" / "tt" / "link.log").symlink_to(secret)
        rc, message = rtc.check_survey(tb, self.pdk, path, repo_root=self.root, out=None)
        self.assertEqual(rc, 1)
        record_id = message.split("record ")[1].split(";")[0]
        record = self._record("resistor-tc", record_id)
        self.assertEqual(record["status"], "error")
        self.assertEqual(record["artifacts_copied"], [])
        self.assertEqual(sum("outside the run directory" in p for p in record["problems"]), 2)
        bundle = self.root / "sim" / "resistor-tc" / "corners" / record_id
        self.assertFalse(any(f.read_text() == "host file" for f in bundle.iterdir()))
        self.assertTrue((bundle / rtc.REQUEST_COPY).is_file())

    def test_a_missing_reference_temperature_still_writes_the_error_record(self):
        tb = self._tb("resistor-tc")
        report = pinned(survey_report(drop=("tt", 25.0), deck_digest=tb.netlist_sha256), self.pdk)
        rc, message = rtc.check_survey(tb, self.pdk, self._write(report, "partial"), repo_root=self.root, out=None)
        self.assertEqual(rc, 1)
        record_id = message.split("record ")[1].split(";")[0]
        sim = self.root / "sim" / "resistor-tc"
        self.assertIn("n/a", (sim / "records" / f"{record_id}.md").read_text())
        self.assertFalse((sim / "corners" / record_id / "INCOMPLETE").exists())


if __name__ == "__main__":
    unittest.main()
