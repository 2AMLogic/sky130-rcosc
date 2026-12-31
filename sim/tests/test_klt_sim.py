"""``klt sim`` wiring for the corner probes: the request built from a
testbench, the report read back, the probe record, and the committed
configuration everything stands on."""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli, cornerprobe, joint_corners as jc, klt_sim, pdk, toolchain
from harness.corners import resolve_corners
from harness.joint_corners import library_sections
from harness.pdk import PdkConfigError, PdkNotFound
from harness.testbench import load
from tests.pdkfixture import (
    MODEL_LIB_REL,
    PdkTestCase,
    REVISION_TOKEN,
    VERSION,
    clean_env,
    includes_of,
    klt_report,
    pdk_env,
    staged_digests,
    synthetic_readings,
)
from tests.readonce import replaced_after_first_read

SIM = Path(pdk.__file__).resolve().parent.parent
REPO_ROOT = SIM.parent
EXPERIMENT = SIM / "pdk-corner-probes"
PINS = {
    "pdk_version": VERSION,
    "ngspice_min_major": 47,
    "python_min": "3.9",
}


class AnalysisStepsTests(unittest.TestCase):
    def test_the_committed_probe_manifest_becomes_an_op_step_and_an_ac_step(self):
        tb = load(EXPERIMENT)
        steps = klt_sim.analysis_steps(tb.analyses, tb.measure)
        self.assertEqual(
            [(s.name, s.kind, s.args) for s in steps],
            [("op", "op", ""), ("ac", "ac", "dec 10 1e6 1.1e6")],
        )
        self.assertEqual(
            steps[0].measurements,
            (
                ("rx", "0.5/abs(vm#branch)"),
                ("ru", "0.5/abs(vu#branch)"),
                ("idn", "abs(vdn#branch)"),
                ("idp", "abs(vdp#branch)"),
            ),
        )
        self.assertEqual(
            steps[1].measurements,
            (
                ("cx1", "real(-imag(vc#branch)[0]/(2*pi*frequency[0]))"),
                ("cx2", "real(-imag(vd2#branch)[0]/(2*pi*frequency[0]))"),
            ),
        )

    def test_a_measurement_is_assigned_by_the_plot_it_reads_and_may_read_a_later_number(self):
        steps = klt_sim.analysis_steps(
            ["op", "tran 1n 100n"], {"v": "tran2.v(out)", "i": "op1.i(v1)"}
        )
        self.assertEqual([dict(s.measurements) for s in steps], [{"i": "i(v1)"}, {"v": "v(out)"}])
        self.assertEqual(steps[1].measurements, (("v", "v(out)"),))

    def test_the_qualifier_must_not_match_inside_a_longer_name(self):
        with self.assertRaisesRegex(ValueError, "must read exactly one analysis plot"):
            klt_sim.analysis_steps(["op"], {"v": "xop1.v(out)"})
        with self.assertRaisesRegex(ValueError, "must read exactly one analysis plot"):
            klt_sim.analysis_steps(["op"], {"v": "a.op1.v(out)"})

    def test_ambiguous_or_missing_plots_and_repeated_kinds_are_refused(self):
        with self.assertRaisesRegex(ValueError, "it reads \\['ac', 'op'\\]"):
            klt_sim.analysis_steps(["op", "ac dec 10 1e6 1.1e6"], {"v": "op1.v(out) + ac1.v(out)"})
        with self.assertRaisesRegex(ValueError, "it reads none"):
            klt_sim.analysis_steps(["op"], {"v": "v(out)"})
        with self.assertRaisesRegex(ValueError, "declared twice"):
            klt_sim.analysis_steps(["op", "op"], {"v": "op1.v(out)"})
        with self.assertRaisesRegex(ValueError, "expected '<kind> \\[args\\]'"):
            klt_sim.analysis_steps(["1n"], {"v": "op1.v(out)"})


class BuildRequestTests(PdkTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pdk = self.find_pdk()
        self.tb = load(EXPERIMENT)
        self.netlist = self.tb.netlist

    def build(self, names, **options):
        return klt_sim.build_request(
            self.tb, self.pdk, resolve_corners(names), netlist=self.netlist, **options
        )

    def test_the_joint_set_becomes_45_bundles_naming_their_libraries(self):
        request = self.build(["joint"], library_dir=self.tmp / "stage", pdk_revision=VERSION)
        process = request["corners"]["process"]
        self.assertEqual([entry["name"] for entry in process], list(jc.JOINT))
        by_name = {entry["name"]: entry["sections"] for entry in process}
        self.assertEqual(by_name["tt"], [{"lib": MODEL_LIB_REL, "section": "tt"}])
        self.assertEqual(by_name["sf_ll"], [{"lib": MODEL_LIB_REL, "section": "sf_ll"}])
        self.assertEqual(
            by_name["sf_min_max"],
            [{"lib": str(self.tmp / "stage" / jc.LIBRARY_FILENAME), "section": "sf_min_max"}],
        )
        self.assertEqual(
            request["models"],
            {"pdk": "sky130A", "lib": MODEL_LIB_REL},
        )
        self.assertEqual(request["corners"]["temperature_c"], [25.0])
        self.assertNotIn("supply_v", request["corners"])
        self.assertEqual(request["netlist"], str(self.netlist))
        self.assertEqual([s["name"] for s in request["analysis_steps"]], ["op", "ac"])
        self.assertEqual(len(request["analysis_steps"][0]["measurements"]), 4)
        self.assertEqual(
            request["options"],
            {
                "stage_model_inputs": True,
                "ngspice_init": ["set numdgt=10"],
                "keep_artifacts": False,
                "portable_artifacts": False,
                "pdk_revision": REVISION_TOKEN,
            },
        )
        self.assertEqual(klt_sim.request_corner_names(request), list(jc.JOINT))

    def test_the_asserted_revision_is_what_klt_sim_compares_with_a_worker_stamp(self):
        worker_stamp = {
            "variant": "sky130A",
            "stamp_scheme": "sources-sha256",
            "stamp_sha256": "4ca10280ae9f293aa1ff69f0060a52e0026929111bda881503717469b429ce67",
            "revision_token": REVISION_TOKEN,
        }
        asserted = self.build(["tt"], pdk_revision=VERSION)["options"]["pdk_revision"]
        self.assertIn(
            asserted.lower(),
            {worker_stamp["stamp_sha256"].lower(), worker_stamp["revision_token"].lower()},
        )
        stamp_sha256 = worker_stamp["stamp_sha256"]
        self.assertEqual(klt_sim.asserted_revision(stamp_sha256), stamp_sha256)
        self.assertEqual(klt_sim.asserted_revision("gf180mcuC 20251230"), "gf180mcuC 20251230")
        for bad in ("", "   ", 42):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "pdk_revision"):
                self.build(["tt"], pdk_revision=bad)
        self.assertNotIn("pdk_revision", self.build(["tt"], pdk_revision=None)["options"])

    def test_model_inputs_are_staged_only_when_a_composed_corner_is_selected(self):
        self.assertFalse(self.build(["mos"])["options"]["stage_model_inputs"])
        self.assertTrue(
            self.build(["sf_min_max"], library_dir=self.tmp)["options"]["stage_model_inputs"]
        )
        self.assertTrue(
            self.build(["mos"], stage_model_inputs=True)["options"]["stage_model_inputs"]
        )
        self.assertFalse(
            self.build(["sf_min_max"], library_dir=self.tmp, stage_model_inputs=False)["options"][
                "stage_model_inputs"
            ]
        )

    def test_a_fragment_that_reads_the_harness_pvt_parameters_is_refused(self):
        for text in ("Vdd vdd 0 {vdd_val}\n", "R1 a 0 {2*vdd_nom}\n", ".param t={temp_c}\n"):
            with self.subTest(text=text):
                tb = load(EXPERIMENT)
                with patch.object(tb, "netlist_bytes", text.encode("utf-8")):
                    with self.assertRaisesRegex(ValueError, "harness-owned parameter"):
                        klt_sim.build_request(
                            tb, self.pdk, resolve_corners(["tt"]), netlist=self.netlist
                        )
        tb = load(EXPERIMENT)
        with patch.object(
            tb, "netlist_bytes", b"* vdd_vals is not the parameter\nVx vdd_vals 0 1\n"
        ):
            klt_sim.build_request(tb, self.pdk, resolve_corners(["tt"]), netlist=self.netlist)

    def test_a_composed_corner_needs_its_library_directory(self):
        with self.assertRaisesRegex(ValueError, "give library_dir"):
            self.build(["sf_min_max"])

    def test_manifest_params_are_refused_rather_than_dropped(self):
        with patch.object(self.tb, "params", {"gain": 2}):
            with self.assertRaisesRegex(ValueError, "no klt sim equivalent"):
                self.build(["tt"])

    def test_supply_and_solver_options_are_passed_through(self):
        tb = load(EXPERIMENT)
        request = klt_sim.build_request(
            tb,
            self.pdk,
            resolve_corners(["tt"]),
            netlist=self.netlist,
            supply_v={"vdd": [1.62, 1.8, 1.98]},
            keep_artifacts=True,
        )
        self.assertEqual(request["corners"]["supply_v"], {"vdd": [1.62, 1.8, 1.98]})
        self.assertTrue(request["options"]["keep_artifacts"])
        self.assertTrue(request["options"]["portable_artifacts"])
        with patch.object(tb, "options", ("reltol=1e-4", "method=gmin itl4=50")):
            request = klt_sim.build_request(
                tb, self.pdk, resolve_corners(["tt"]), netlist=self.netlist
            )
        self.assertEqual(
            request["options"]["ngspice_options"], {"reltol": 1e-4, "method": "gmin", "itl4": 50.0}
        )
        with patch.object(tb, "options", ("method",)):
            with self.assertRaisesRegex(ValueError, "name=value"):
                klt_sim.build_request(tb, self.pdk, resolve_corners(["tt"]), netlist=self.netlist)

    def test_the_per_corner_timeout_is_the_caller_s_and_sizes_the_job(self):
        self.assertNotIn("timeout_s", self.build(["tt"])["options"])
        self.assertEqual(self.build(["tt"], timeout_s=60)["options"]["timeout_s"], 60)
        for bad in (0, -1, "60", True, float("nan")):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "timeout_s"):
                self.build(["tt"], timeout_s=bad)

    def test_a_stated_whole_job_bound_replaces_the_serial_bound(self):
        self.assertNotIn("batch", self.build(["tt"]))
        request = self.build(["tt"], timeout_s=60, job_timeout_s=3000)
        self.assertEqual(request["batch"], {"job_timeout_s": 3000})
        self.assertEqual(request["options"]["timeout_s"], 60)
        request = self.build(["tt"], job_timeout_s=3000, hosts=2, capacity_retries=0)
        self.assertEqual(request["batch"], {"capacity_retries": 0, "job_timeout_s": 3000})
        self.assertEqual(request["remote"], {"hosts": 2})
        for bad in (0, -1, "3000", True, float("inf")):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "job_timeout_s"):
                self.build(["tt"], job_timeout_s=bad)

    def test_a_declared_unit_footprint_narrows_the_worker_pool(self):
        self.assertNotIn("mem_per_worker_mb", self.build(["tt"])["options"])
        request = self.build(["tt"], timeout_s=60, mem_per_worker_mb=6000)
        self.assertEqual(request["options"]["mem_per_worker_mb"], 6000)
        self.assertEqual(request["options"]["timeout_s"], 60)
        for bad in (0, -1, "6000", True, float("nan")):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "mem_per_worker_mb"):
                self.build(["tt"], mem_per_worker_mb=bad)

    def test_a_pinned_thread_count_reaches_every_unit(self):
        self.assertNotIn("threads_per_worker", self.build(["tt"])["options"])
        request = self.build(["tt"], timeout_s=60, threads_per_worker=1)
        self.assertEqual(request["options"]["threads_per_worker"], 1)
        self.assertEqual(request["options"]["timeout_s"], 60)
        for bad in (0, -1, "1", True, 1.0):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "threads_per_worker"):
                self.build(["tt"], threads_per_worker=bad)

    def test_a_design_include_becomes_the_model_parameter_file(self):
        pdk_with_include = dataclasses.replace(
            self.pdk, design_include_rel="libs.tech/ngspice/design.spice"
        )
        request = klt_sim.build_request(
            self.tb, pdk_with_include, resolve_corners(["tt"]), netlist=self.netlist
        )
        self.assertEqual(request["models"]["param_file"], "libs.tech/ngspice/design.spice")


class CommandAndPrepareTests(PdkTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pdk = self.find_pdk()
        self.tb = load(EXPERIMENT)

    def test_the_command_waits_for_capacity_only_on_batch(self):
        batch = klt_sim.command(Path("r.json"), Path("out"), Path("report.json"))
        self.assertEqual(
            batch,
            [
                "klt",
                "sim",
                "r.json",
                "--backend",
                "batch",
                "--format",
                "json",
                "--portable-paths",
                "--wait-for-capacity",
                "600",
                "-o",
                "out",
                "--report-out",
                "report.json",
            ],
        )
        self.assertEqual(klt_sim.CAPACITY_WAIT_S, 600)
        local = klt_sim.command(Path("r.json"), Path("out"), Path("report.json"), backend="local")
        self.assertNotIn("--wait-for-capacity", local)
        self.assertEqual(local[local.index("--backend") + 1], "local")

    def test_prepare_stages_a_new_directory_and_refuses_an_existing_one(self):
        out = self.tmp / "stage"
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            request_path, report_path, artifacts = klt_sim.prepare(
                self.tb,
                self.pdk,
                resolve_corners(["sf_min_max", "tt"]),
                out,
                pdk_revision=VERSION,
                backend="local",
            )
        self.assertEqual(
            printed.getvalue().splitlines()[1],
            "  " + " ".join(klt_sim.command(request_path, artifacts, report_path, backend="local")),
        )
        self.assertEqual(
            sorted(p.name for p in out.iterdir()),
            ["frozen", "pdk-corner-probes.request.json", "sky130_joint.lib.spice"],
        )
        request = json.loads(request_path.read_text())
        self.assertEqual(request_path, out / "pdk-corner-probes.request.json")
        self.assertEqual(report_path, out / "report.json")
        self.assertEqual(artifacts, out / "out")
        self.assertEqual(Path(request["netlist"]), out / "frozen" / "deck_a.spice")
        self.assertEqual(
            (out / "frozen" / "deck_a.spice").read_bytes(),
            (EXPERIMENT / "testbench" / "deck_a.spice").read_bytes(),
        )
        self.assertEqual(
            request["corners"]["process"][0]["sections"][0]["lib"], str(out / jc.LIBRARY_FILENAME)
        )
        self.assertEqual(request["corners"]["process"][1]["sections"][0]["lib"], MODEL_LIB_REL)
        self.assertEqual((out / jc.LIBRARY_FILENAME).read_text(), jc.bench_library_text(self.pdk))
        staged = library_sections((out / jc.LIBRARY_FILENAME).read_text())
        self.assertEqual(len(staged), 21)
        self.assertTrue(all(Path(t).is_absolute() for t in includes_of(staged["sf_min_max"])))
        with self.assertRaises(FileExistsError), contextlib.redirect_stdout(io.StringIO()):
            klt_sim.prepare(self.tb, self.pdk, resolve_corners(["tt"]), out)

    def test_write_request_never_overwrites(self):
        path = self.tmp / "r.json"
        klt_sim.write_request({"a": 1}, path)
        self.assertEqual(json.loads(path.read_text()), {"a": 1})
        with self.assertRaises(FileExistsError):
            klt_sim.write_request({"a": 2}, path)
        self.assertEqual(json.loads(path.read_text()), {"a": 1})


class ReportTests(unittest.TestCase):
    def readings(self):
        return {"tt": {"rx": 1.0, "ru": 2.0, "idn": 3e-6, "idp": 4e-6, "cx1": 5e-12, "cx2": 6e-12}}

    def test_readings_are_keyed_by_corner_and_bare_measurement_name(self):
        report = klt_report(self.readings())
        self.assertEqual(klt_sim.report_readings(report), self.readings())

    def test_a_complete_passing_report_has_no_problems(self):
        report = klt_report(self.readings())
        self.assertEqual(klt_sim.report_problems(report, {"tt": ("rx", "cx1")}), [])

    def test_every_way_a_report_falls_short_is_named(self):
        expected = {"tt": ("rx", "cx1"), "ss": ("rx",)}
        report = klt_report({"tt": self.readings()["tt"]})
        self.assertEqual(klt_sim.report_problems(report, expected), ["corner 'ss' is missing"])
        report = klt_report({**self.readings(), "ff": self.readings()["tt"]}, status="fail")
        self.assertIn(
            "corner 'ff' is not part of the expected matrix",
            klt_sim.report_problems(report, expected),
        )
        self.assertIn("corner 'tt' has status 'fail'", klt_sim.report_problems(report, expected))
        report = klt_report(self.readings())
        report["corners"][0]["measurements"][0]["value"] = None
        report["corners"][0]["steps"][1]["status"] = "error"
        self.assertEqual(
            klt_sim.report_problems(report, expected),
            [
                "corner 'tt': step 'ac' is 'error'",
                "corner 'tt': no 'rx' reading",
                "corner 'ss' is missing",
            ],
        )
        report = klt_report(self.readings())
        report["corners"].append(dict(report["corners"][0]))
        self.assertEqual(
            klt_sim.report_problems(report, expected),
            ["corner 'tt' appears 2 times", "corner 'ss' is missing"],
        )

    def test_executed_model_digests_follow_the_backend(self):
        staged = {
            "environment": {
                "staged_model_inputs": [
                    {
                        "field": "models.lib",
                        "kind": "library",
                        "source_sha256": "m",
                        "sha256": "m2",
                    },
                    {
                        "field": "corners.process[3].sections[0].lib",
                        "kind": "library",
                        "source_sha256": "b",
                        "sha256": "b2",
                    },
                    {
                        "field": "models.lib",
                        "kind": "dependency",
                        "source_sha256": "d",
                        "sha256": "d2",
                    },
                ]
            }
        }
        self.assertEqual(
            klt_sim.executed_model_digests(staged),
            {"models.lib": ["m"], "corners.process[3].sections[0].lib": ["b"]},
        )
        local = {"environment": {"corner_section_libs": [{"name": "x", "sha256": "abc"}]}}
        self.assertEqual(klt_sim.executed_model_digests(local), {"corner_section_libs": ["abc"]})
        self.assertEqual(klt_sim.executed_model_digests({"environment": {}}), {})

    def test_a_file_that_is_not_a_corner_report_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.json"
            for text in (
                "not json",
                "[]",
                '{"status": "pass"}',
                '{"error": {"code": "batch_no_capacity"}}',
            ):
                path.write_text(text)
                with self.subTest(text=text), self.assertRaisesRegex(ValueError, "not a klt sim"):
                    klt_sim.read_report(path)
            path.write_text(json.dumps(klt_report(self.readings())))
            self.assertEqual(klt_sim.read_report(path).body["corner_count"], 1)

    def test_report_diagnostics_are_kept_in_full_and_redacted_or_empty(self):
        home = str(Path.home())
        entry = {
            "code": "batch_ngspice_init_unverified",
            "severity": "warning",
            "jobs": [{"job_id": "job-1", "fleet_index": None}],
            "message": f"the init file is {home}/.spiceinit",
        }
        self.assertEqual(
            cornerprobe.report_diagnostics({"diagnostics": [entry]}),
            [{**entry, "message": "the init file is $HOME/.spiceinit"}],
        )
        self.assertEqual(entry["message"], f"the init file is {home}/.spiceinit")
        for report in ({}, {"diagnostics": None}, {"diagnostics": []}, {"diagnostics": "x"}):
            with self.subTest(report=report):
                self.assertEqual(cornerprobe.report_diagnostics(report), [])


class ProvenanceTests(PdkTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pdk = self.find_pdk()
        self.bench = jc.bench_library_text(self.pdk)

    def test_a_staged_batch_run_of_this_repository_s_pinned_files_has_no_problems(self):
        report = klt_report(synthetic_readings(), staged_digests(self.pdk, self.bench))
        problems, summary = cornerprobe.provenance_problems(report, self.pdk, self.bench)
        self.assertEqual(problems, [])
        self.assertEqual(summary["reported_pdk_version"], VERSION)
        self.assertEqual(summary["engine_banner"], "ngspice-47 : Circuit level simulation program")
        self.assertEqual(summary["remote"], {"job_id": "job-1", "region": "us-east-1"})
        self.assertNotIn("bucket", json.dumps(summary))
        self.assertEqual(
            set(summary["executed_model_digests"]),
            {"models.lib", "corners.process[8].sections[0].lib"},
        )

    def test_another_pdk_or_another_composition_is_rejected(self):
        report = klt_report(synthetic_readings(), staged_digests(self.pdk, self.bench))
        report["provenance"]["pdk"]["version"] = "open_pdks 0000"
        self.assertEqual(
            cornerprobe.provenance_problems(report, self.pdk, self.bench)[0],
            [
                "report ran PDK 'open_pdks 0000'; the pinned install is " + repr(VERSION),
            ],
        )
        report = klt_report(synthetic_readings(), staged_digests(self.pdk, self.bench))
        self.assertEqual(
            cornerprobe.provenance_problems(report, self.pdk, self.bench + "\n")[0],
            [
                "the report did not execute this repository's composed library (sky130_joint.lib.spice)",
            ],
        )
        report = klt_report(synthetic_readings())
        problems, _ = cornerprobe.provenance_problems(report, self.pdk, self.bench)
        self.assertEqual(
            problems,
            [
                "the report did not execute the pinned PDK model library",
                "the report did not execute this repository's composed library (sky130_joint.lib.spice)",
            ],
        )

    def test_a_worker_stamp_disagreeing_with_the_asserted_revision_is_a_problem(self):
        report = klt_report(synthetic_readings(), staged_digests(self.pdk, self.bench))
        report["environment"]["pdk_revision_comparison"] = {
            "status": "not_comparable",
            "reason": "models_staged",
        }
        self.assertEqual(cornerprobe.provenance_problems(report, self.pdk, self.bench)[0], [])
        report["environment"]["pdk_revision_comparison"] = {
            "status": "mismatch",
            "worker_stamp": "x",
        }
        self.assertTrue(
            cornerprobe.provenance_problems(report, self.pdk, self.bench)[0][0].startswith(
                "worker PDK stamp differs"
            )
        )

    def test_all_45_corners_resolve_on_the_pinned_pdk(self):
        bench = self.tmp / jc.LIBRARY_FILENAME
        bench.write_text(self.bench)
        resolution = cornerprobe.resolve_corners(self.pdk, bench)
        self.assertEqual([c["corner"] for c in resolution], list(jc.JOINT))
        self.assertTrue(all(c["section_found"] and not c["missing_includes"] for c in resolution))
        self.assertTrue(all(len(c["includes"]) == 13 for c in resolution))
        by_name = {c["corner"]: c for c in resolution}
        self.assertEqual(by_name["tt"]["library"], MODEL_LIB_REL)
        self.assertEqual(by_name["sf_min_max"]["library"], jc.LIBRARY_FILENAME)
        self.assertEqual(
            by_name["lh"]["includes"][0],
            f"{jc.combined_rel(self.pdk)}/continuous/parameters_fet_tt.spice",
        )
        self.assertEqual(
            by_name["sf_min_max"]["includes"][0],
            f"{jc.combined_rel(self.pdk)}/continuous/parameters_fet_sf.spice",
        )


def _sha(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


class CheckTests(PdkTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pdk = self.find_pdk()
        self.experiment = self.tmp / "pdk-corner-probes"
        shutil.copytree(
            EXPERIMENT, self.experiment, ignore=shutil.ignore_patterns("_*", "records", "corners")
        )
        self.tb = load(self.experiment)
        self.bench = jc.bench_library_text(self.pdk)

    def check(self, report: dict, selection=None) -> tuple:
        path = self.tmp / "report.json"
        path.write_text(json.dumps(report))
        out = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()):
            rc, message = cornerprobe.check(
                self.tb, self.pdk, path, repo_root=self.tmp, out=out, selection=selection
            )
        return rc, message, out.getvalue()

    def records(self) -> list:
        return sorted((self.experiment / "records").glob("*.md"))

    def test_a_perfect_batch_report_is_a_pass_record_with_its_evidence_bundle(self):
        rc, message, diagnostics = self.check(
            klt_report(synthetic_readings(), staged_digests(self.pdk, self.bench))
        )
        self.assertEqual((rc, diagnostics), (0, ""))
        self.assertIn("PASS: record", message)
        self.assertIn("NC-21 rejected", message)
        (record_md,) = self.records()
        record_id = record_md.stem
        text = record_md.read_text()
        self.assertIn("**Status**: pass", text)
        self.assertIn("NC-21 is rejected as specified", text)
        self.assertIn("backend batch", text)
        self.assertEqual(text.count("| pass |"), 21)
        self.assertIn("four passive readings agree with the references: yes", text)
        self.assertIn("include[0]: expected", text)
        record = json.loads((self.experiment / "records" / f"{record_id}.json").read_text())
        self.assertEqual(record["status"], "pass")
        self.assertTrue(record["passed"])
        self.assertEqual(len(record["readings"]), 45)
        self.assertEqual(len(record["corners"]), 45)
        self.assertEqual(record["environment"]["pdk"]["version"], VERSION)
        self.assertNotIn("path", record["environment"]["pdk"])
        self.assertNotIn(str(self.pdk.path), json.dumps(record))
        bundle = self.experiment / "corners" / record_id
        self.assertEqual(
            sorted(p.name for p in bundle.iterdir()),
            ["composed-library.pdk-relative.spice", "klt-report.json"],
        )
        self.assertFalse((bundle / "INCOMPLETE").exists())
        self.assertEqual(json.loads((bundle / "klt-report.json").read_text())["status"], "pass")
        self.assertIn(
            ".include continuous/parameters_res_low.spice",
            (bundle / "composed-library.pdk-relative.spice").read_text(),
        )

    def test_the_report_s_diagnostics_are_carried_as_advisories_without_changing_the_verdict(self):
        home = str(Path.home())
        warning = {
            "code": "batch_ngspice_init_unverified",
            "severity": "warning",
            "feature": "options.ngspice_init",
            "simulator_application": "unverified",
            "jobs": [
                {"job_id": "job-1", "fleet_index": None, "request_identity": "digest_reported"}
            ],
            "message": "Worker reports do not confirm that ngspice applied options.ngspice_init; "
            f"the init file is {home}/.spiceinit",
        }
        report = klt_report(synthetic_readings(), staged_digests(self.pdk, self.bench))
        report["diagnostics"] = [
            warning,
            {"code": "note", "severity": "info", "message": "for the record"},
        ]
        rc, message, diagnostics = self.check(report)
        self.assertEqual((rc, diagnostics), (0, ""))
        self.assertIn("PASS: record", message)
        (record_md,) = self.records()
        text = record_md.read_text()
        self.assertIn("**Status**: pass", text)
        self.assertNotIn("## Problems", text)
        self.assertEqual(text.count("## Advisories"), 1)
        self.assertLess(text.index("## Advisories"), text.index("## Corner resolution"))
        self.assertIn(
            "- `warning` `batch_ngspice_init_unverified`: Worker reports do not confirm that "
            "ngspice applied options.ngspice_init; the init file is $HOME/.spiceinit",
            text,
        )
        self.assertNotIn("`note`", text)
        self.assertNotIn(home, text)
        record = json.loads((self.experiment / "records" / f"{record_md.stem}.json").read_text())
        self.assertEqual(
            (record["status"], record["problems"], record["passed"]), ("pass", [], True)
        )
        self.assertEqual([d["severity"] for d in record["diagnostics"]], ["warning", "info"])
        self.assertEqual(record["diagnostics"][0]["feature"], "options.ngspice_init")
        self.assertEqual(record["diagnostics"][0]["jobs"], warning["jobs"])
        self.assertNotIn(home, json.dumps(record))
        retained = json.loads(
            (self.experiment / "corners" / record_md.stem / "klt-report.json").read_text()
        )
        self.assertEqual(record["diagnostics"], retained["diagnostics"])

    def test_a_report_without_diagnostics_gives_an_empty_list_and_no_advisories_section(self):
        report = klt_report(synthetic_readings(), staged_digests(self.pdk, self.bench))
        self.assertNotIn("diagnostics", report)
        self.assertEqual(self.check(report)[0], 0)
        (record_md,) = self.records()
        self.assertNotIn("## Advisories", record_md.read_text())
        record = json.loads((self.experiment / "records" / f"{record_md.stem}.json").read_text())
        self.assertEqual(record["diagnostics"], [])

    def test_kept_decks_and_logs_are_copied_into_the_bundle(self):
        report = klt_report(synthetic_readings(), staged_digests(self.pdk, self.bench))
        for name in ("tt", "sf_min_max"):
            deck = self.tmp / f"{name}.cir"
            deck.write_text("* deck\n")
            report["corners"][list(synthetic_readings()).index(name)]["artifacts"] = {
                "deck": str(deck),
                "log": str(self.tmp / "missing.log"),
            }
        rc, _, _ = self.check(report)
        self.assertEqual(rc, 0)
        (bundle,) = (self.experiment / "corners").iterdir()
        self.assertEqual(
            sorted(p.name for p in bundle.iterdir()),
            [
                "composed-library.pdk-relative.spice",
                "klt-report.json",
                "sf_min_max.cir",
                "tt.cir",
            ],
        )

    def test_a_reading_outside_the_tolerance_is_a_fail_record(self):
        readings = synthetic_readings()
        readings["ff_min_nom"]["ru"] *= 1.002
        rc, message, diagnostics = self.check(
            klt_report(readings, staged_digests(self.pdk, self.bench))
        )
        self.assertEqual(rc, 1)
        self.assertIn("FAIL: record", message)
        self.assertIn("20 of 21 composed corners pass", message)
        (record_md,) = self.records()
        self.assertIn("**Status**: fail", record_md.read_text())
        self.assertEqual(record_md.read_text().count("| **FAIL** |"), 1)

    def test_an_incomplete_or_foreign_report_is_an_error_record(self):
        readings = synthetic_readings()
        del readings["fs_max_nom"]
        rc, message, diagnostics = self.check(
            klt_report(readings, staged_digests(self.pdk, self.bench))
        )
        self.assertEqual(rc, 1)
        self.assertIn("ERROR: record", message)
        self.assertIn("corner 'fs_max_nom' is missing", diagnostics)
        self.assertIn("**Status**: error", self.records()[0].read_text())
        self.assertNotIn("| pass |", self.records()[0].read_text())

        report = klt_report(synthetic_readings(), staged_digests(self.pdk, self.bench))
        report["environment"]["engine_build"]["version_banner"] = (
            "**\n** ngspice-46 : Circuit level simulation program\n"
        )
        rc, message, diagnostics = self.check(report)
        self.assertIn("older than the validated engine", diagnostics)
        self.assertIn("ERROR: record", message)

        report = klt_report(synthetic_readings())
        rc, message, diagnostics = self.check(report)
        self.assertIn("did not execute the pinned PDK model library", diagnostics)
        self.assertIn("did not execute this repository's composed library", diagnostics)

    def test_probe_matrix_adds_the_references_a_selection_needs(self):
        self.assertEqual(cornerprobe.probe_matrix(None), (list(jc.JOINT), list(jc.JOINT)))
        self.assertEqual(
            cornerprobe.probe_matrix(["sf_min_max"]),
            (["sf_min_max"], ["lh", "sf_ll", "sf_min_max", "sf", "sf_hh"]),
        )
        self.assertEqual(
            cornerprobe.probe_matrix(["tt_max_nom"]),
            (["tt_max_nom"], ["lh", "tt", "tt_max_nom", "hh", "sf_ll", "sf", "sf_hh"]),
        )
        self.assertEqual(
            cornerprobe.probe_matrix(["tt", "ss_ll", "tt"]), (["tt", "ss_ll"], ["tt", "ss_ll"])
        )
        with self.assertRaisesRegex(ValueError, "unknown joint corner"):
            cornerprobe.probe_matrix(["tt", "sf_lh"])

    def test_the_retained_report_names_no_home_directory_and_says_so(self):
        report = self.tmp / "leaky.json"
        home = Path.home()
        text = json.dumps(klt_report(synthetic_readings())).replace(
            '"engine": "ngspice"',
            f'"engine": "ngspice", "ngspice_binary": "{home}/.local/bin/ngspice"',
        )
        report.write_text(text)
        target = self.tmp / "retained.json"
        self.assertTrue(cornerprobe.retain_bytes(report.read_bytes(), target))
        self.assertIn('"ngspice_binary": "$HOME/.local/bin/ngspice"', target.read_text())
        self.assertNotIn(str(home), target.read_text())
        self.assertEqual(json.loads(target.read_text())["corner_count"], 45)
        clean = self.tmp / "clean.json"
        clean.write_text(json.dumps(klt_report(synthetic_readings())))
        self.assertFalse(cornerprobe.retain_bytes(clean.read_bytes(), self.tmp / "retained-clean.json"))
        self.assertEqual((self.tmp / "retained-clean.json").read_text(), clean.read_text())

    def test_a_local_selection_record_says_its_report_was_redacted(self):
        names = ["sf_min_max", "sf_ll", "sf_hh", "sf", "lh"]
        report = klt_report({name: synthetic_readings()[name] for name in names})
        report["environment"]["models_lib_sha256"] = _sha(self.pdk.model_lib.read_bytes())
        report["environment"]["corner_section_libs"] = [
            {"name": jc.LIBRARY_FILENAME, "sha256": _sha(self.bench.encode())}
        ]
        report["environment"]["ngspice_binary"] = str(Path.home() / ".local/bin/ngspice")
        rc, message, diagnostics = self.check(report, selection=["sf_min_max"])
        self.assertEqual((rc, diagnostics), (0, ""))
        (record_md,) = self.records()
        self.assertIn("with home-directory paths replaced by `$HOME`", record_md.read_text())
        record = json.loads((self.experiment / "records" / f"{record_md.stem}.json").read_text())
        self.assertTrue(record["report_redacted"])
        self.assertNotIn(
            str(Path.home()),
            (self.experiment / "corners" / record_md.stem / "klt-report.json").read_text(),
        )

    def test_a_partial_selection_is_judged_and_recorded_as_partial(self):
        names = ["sf_min_max", "sf_ll", "sf_hh", "sf", "lh"]
        readings = {name: synthetic_readings()[name] for name in names}
        rc, message, diagnostics = self.check(
            klt_report(readings, staged_digests(self.pdk, self.bench)), selection=["sf_min_max"]
        )
        self.assertEqual((rc, diagnostics), (0, ""))
        self.assertIn("PASS (partial: 1 of 45 corners selected): record", message)
        (record_md,) = self.records()
        text = record_md.read_text()
        self.assertIn("**Status**: pass", text)
        self.assertIn(
            "**Partial selection** (`sf_min_max`): 1 of 21 composed corners judged. "
            "This is not the Section 6.1 campaign",
            text,
        )
        self.assertEqual(text.count("| pass |"), 1)
        self.assertIn("**PASS (partial)** — the 1 judged composed corner(s) pass", text)
        self.assertIn("20 composed corner(s) are not judged by this record", text)
        self.assertNotIn("**PASS** — all", text)
        record = json.loads((self.experiment / "records" / f"{record_md.stem}.json").read_text())
        self.assertEqual((record["selection"], record["complete"]), (["sf_min_max"], False))
        self.assertEqual([c["corner"] for c in record["composed"]], ["sf_min_max"])
        self.assertTrue(record["nc21"]["control_passed"])
        self.assertEqual(len(record["corners"]), 45)

    def test_a_partial_selection_still_requires_the_references(self):
        readings = {name: synthetic_readings()[name] for name in ("sf_min_max", "sf_ll", "lh")}
        rc, message, diagnostics = self.check(klt_report(readings), selection=["sf_min_max"])
        self.assertEqual(rc, 1)
        self.assertIn("corner 'sf_hh' is missing", diagnostics)
        self.assertIn("corner 'sf' is missing", diagnostics)
        self.assertTrue(
            message.startswith("ERROR (partial: 1 of 45 corners selected): record"), message
        )

    def test_a_local_run_that_executed_both_libraries_is_accepted(self):
        names = ["sf_min_max", "sf_ll", "sf_hh", "sf", "lh"]
        report = klt_report({name: synthetic_readings()[name] for name in names})
        report["environment"]["backend"] = {
            "resolved": "local",
            "source": "flag",
            "requested": "local",
        }
        report["environment"]["models_lib_sha256"] = _sha(self.pdk.model_lib.read_bytes())
        report["environment"]["corner_section_libs"] = [
            {
                "name": jc.LIBRARY_FILENAME,
                "path": None,
                "scope": "external",
                "sha256": _sha(self.bench.encode()),
            }
        ]
        rc, message, diagnostics = self.check(report, selection=["sf_min_max"])
        self.assertEqual((rc, diagnostics), (0, ""))
        self.assertIn("backend local", self.records()[0].read_text())

    def test_records_are_append_only(self):
        report = klt_report(synthetic_readings(), staged_digests(self.pdk, self.bench))
        self.assertEqual(self.check(report)[0], 0)
        readings = synthetic_readings()
        readings["tt_min_nom"]["rx"] *= 1.01
        self.assertEqual(
            self.check(klt_report(readings, staged_digests(self.pdk, self.bench)))[0], 1
        )
        first, second = self.records()
        self.assertNotEqual(first.stem, second.stem)
        self.assertEqual(
            (first.read_text().splitlines()[0], second.read_text().splitlines()[0]),
            (f"# {first.stem}", f"# {second.stem}"),
        )

    def test_the_markdown_lists_the_unresolved_corners_it_found(self):
        record = {
            "record_id": "x",
            "status": "error",
            "experiment": "e",
            "written_utc": "t",
            "claim": "",
            "environment": {"ngspice": "n", "pdk": {}, "git": {}, "toolchain": {}},
            "klt": {"backend": {}, "models_lib_sha256": "", "composed_library_sha256": ""},
            "problems": [],
            "corners": [
                {
                    "corner": "a",
                    "logical": ["tt", "min", "min"],
                    "composed": False,
                    "section_found": True,
                    "missing_includes": [],
                },
                {
                    "corner": "b",
                    "logical": ["sf", "min", "max"],
                    "composed": True,
                    "section_found": False,
                    "missing_includes": ["x"],
                },
            ],
            "composed": [],
            "nc21": {},
            "tolerance_pct": 0.1,
            "pdk_model_lib": "l",
        }
        text = cornerprobe.render_markdown(record)
        self.assertIn("**1 of 2 corners do not resolve**: b", text)
        self.assertIn("**ERROR**", text)


class CliTests(PdkTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.experiment = self.tmp / "pdk-corner-probes"
        shutil.copytree(
            EXPERIMENT, self.experiment, ignore=shutil.ignore_patterns("_*", "records", "corners")
        )
        self.out = self.tmp / "stage"

    def variant_pdk(self):
        with patch.dict("os.environ", {**clean_env(), **pdk_env(self.variant)}):
            return pdk.find_pdk(SIM)

    def run_cli(self, *argv: str) -> tuple:
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch.dict("os.environ", {**clean_env(), **pdk_env(self.variant)}),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            rc = cli.main(list(argv))
        return rc, stdout.getvalue(), stderr.getvalue()

    def test_klt_request_stages_the_grid_and_prints_the_command(self):
        rc, stdout, stderr = self.run_cli(
            "klt-request",
            str(self.experiment),
            "--corners",
            "sf_min_max",
            "--out",
            str(self.out),
            "--backend",
            "local",
        )
        self.assertEqual((rc, stderr), (0, ""))
        self.assertIn(
            f"klt sim {self.out / 'pdk-corner-probes.request.json'} --backend local --format json "
            "--portable-paths -o",
            stdout,
        )
        self.assertNotIn("--wait-for-capacity", stdout)
        self.assertTrue((self.out / jc.LIBRARY_FILENAME).is_file())
        self.assertFalse((self.out / "report.json").exists())
        self.assertFalse((self.experiment / "_klt").exists())

    def test_klt_request_for_batch_prints_the_capacity_wait(self):
        rc, stdout, _ = self.run_cli("klt-request", str(self.experiment), "--out", str(self.out))
        self.assertEqual(rc, 0)
        self.assertIn(
            "--backend batch --format json --portable-paths --wait-for-capacity 600", stdout
        )
        request = json.loads((self.out / "pdk-corner-probes.request.json").read_text())
        self.assertEqual(len(request["corners"]["process"]), 45)
        self.assertNotIn("timeout_s", request["options"])

    def test_klt_request_asserts_the_pin_s_open_pdks_token_as_klt_sim_compares_it(self):
        rc, _, stderr = self.run_cli("klt-request", str(self.experiment), "--out", str(self.out))
        self.assertEqual((rc, stderr), (0, ""))
        request = json.loads((self.out / "pdk-corner-probes.request.json").read_text())
        sources = (self.variant / "SOURCES").read_text()
        token = re.search(r"^open_pdks[ \t]+(\S{4,64})[ \t]*$", sources, re.MULTILINE).group(1)
        self.assertEqual(toolchain.load_pins()["pdk_version"], sources.strip().splitlines()[0])
        self.assertEqual(request["options"]["pdk_revision"], token)

    def test_klt_request_staging_applies_only_the_pdk_pin_after_validating_them_all(self):
        pins_file = self.tmp / "pins.json"

        def stage(name, pins, *extra):
            pins_file.write_text(json.dumps(pins))
            with patch.object(toolchain, "PINS_FILENAME", str(pins_file)):
                return self.run_cli(
                    "klt-request", str(self.experiment), "--out", str(self.tmp / name), *extra
                )

        rc, _, stderr = stage("floors", {**PINS, "python_min": "99", "ngspice_min_major": 999})
        self.assertEqual((rc, stderr), (0, ""))

        other = {**PINS, "pdk_version": "open_pdks " + "0" * 40}
        rc, _, stderr = stage("refused", other)
        self.assertEqual(rc, 3)
        self.assertIn("toolchain drift", stderr)
        self.assertNotIn("ngspice:", stderr)
        self.assertFalse((self.tmp / "refused").exists())
        rc, _, stderr = stage("allowed", other, "--allow-toolchain-drift")
        self.assertEqual((rc, stderr), (0, ""))

        rc, _, stderr = stage("malformed", {**PINS, "python_min": "new"})
        self.assertEqual(rc, 1)
        self.assertIn("invalid toolchain pins", stderr)
        self.assertFalse((self.tmp / "malformed").exists())

    def test_klt_request_never_accepts_an_unidentified_pdk_as_pinned(self):
        pins = {**PINS, "pdk_version": "unknown"}
        pins_file = self.tmp / "pins.json"
        pins_file.write_text(json.dumps(pins))
        sources = self.variant / "SOURCES"

        def stage(name, *extra):
            with patch.object(toolchain, "PINS_FILENAME", str(pins_file)):
                return self.run_cli(
                    "klt-request", str(self.experiment), "--out", str(self.tmp / name), *extra
                )

        for case in ("empty", "missing"):
            with self.subTest(case):
                if case == "empty":
                    sources.write_text("")
                else:
                    sources.unlink()
                version = self.variant_pdk().version
                self.assertEqual(version, "unknown")
                drifts = toolchain.check(version, "ngspice-999", "999", pins)
                self.assertEqual([d.tool for d in drifts], ["pdk"])
                rc, _, stderr = stage(case)
                self.assertEqual(rc, 3)
                self.assertIn("records no version marker", stderr)
                self.assertFalse((self.tmp / case).exists())
                rc, _, stderr = stage(f"{case}-allowed", "--allow-toolchain-drift")
                self.assertEqual((rc, stderr), (0, ""))

    def test_klt_request_takes_a_per_corner_timeout(self):
        out = self.tmp / "timed"
        rc, _, stderr = self.run_cli(
            "klt-request", str(self.experiment), "--out", str(out), "--timeout-s", "60"
        )
        self.assertEqual((rc, stderr), (0, ""))
        request = json.loads((out / "pdk-corner-probes.request.json").read_text())
        self.assertEqual(request["options"]["timeout_s"], 60.0)
        self.assertLess(
            request["options"]["timeout_s"] * len(request["corners"]["process"]) + 120, 3600
        )
        rc, _, stderr = self.run_cli(
            "klt-request", str(self.experiment), "--out", str(self.tmp / "bad"), "--timeout-s", "0"
        )
        self.assertEqual(rc, 1)
        self.assertIn("timeout_s", stderr)

    def test_klt_request_takes_a_stated_whole_job_bound(self):
        out = self.tmp / "bounded"
        rc, _, stderr = self.run_cli(
            "klt-request", str(self.experiment), "--out", str(out), "--hosts", "2",
            "--timeout-s", "60", "--job-timeout-s", "3000",
        )
        self.assertEqual((rc, stderr), (0, ""))
        request = json.loads((out / "pdk-corner-probes.request.json").read_text())
        self.assertEqual(request["batch"], {"job_timeout_s": 3000.0})
        self.assertEqual(request["remote"], {"hosts": 2})
        rc, _, stderr = self.run_cli(
            "klt-request", str(self.experiment), "--out", str(self.tmp / "bad"), "--job-timeout-s", "0"
        )
        self.assertEqual(rc, 1)
        self.assertIn("job_timeout_s", stderr)

    def test_klt_request_declares_a_unit_footprint_for_the_worker_pool(self):
        out = self.tmp / "footprint"
        rc, _, stderr = self.run_cli(
            "klt-request", str(self.experiment), "--out", str(out), "--timeout-s", "60",
            "--mem-per-worker-mb", "6000",
        )
        self.assertEqual((rc, stderr), (0, ""))
        request = json.loads((out / "pdk-corner-probes.request.json").read_text())
        self.assertEqual(request["options"]["mem_per_worker_mb"], 6000.0)
        self.assertNotIn("batch", request)
        rc, _, stderr = self.run_cli(
            "klt-request", str(self.experiment), "--out", str(self.tmp / "bad"), "--mem-per-worker-mb", "0"
        )
        self.assertEqual(rc, 1)
        self.assertIn("mem_per_worker_mb", stderr)

    def test_klt_request_pins_the_thread_count(self):
        out = self.tmp / "threads"
        rc, _, stderr = self.run_cli(
            "klt-request", str(self.experiment), "--out", str(out), "--threads-per-worker", "1",
        )
        self.assertEqual((rc, stderr), (0, ""))
        request = json.loads((out / "pdk-corner-probes.request.json").read_text())
        self.assertEqual(request["options"]["threads_per_worker"], 1)
        bad = self.tmp / "bad"
        with self.assertRaises(SystemExit) as stop, contextlib.redirect_stderr(io.StringIO()):
            self.run_cli(
                "klt-request", str(self.experiment), "--out", str(bad), "--threads-per-worker", "0"
            )
        self.assertEqual(stop.exception.code, 2)
        self.assertFalse(bad.exists())
        rc, _, stderr = self.run_cli(
            "klt-set-request", str(self.experiment), "--out", str(self.tmp / "set"),
            "--threads-per-worker", "2",
        )
        self.assertEqual((rc, stderr), (0, ""))
        for directory in (self.tmp / "set").iterdir():
            request = json.loads((directory / f"{directory.name}.request.json").read_text())
            self.assertEqual(request["options"]["threads_per_worker"], 2)

    def staged_members(self, out: Path, *selection: str) -> dict:
        """``{member directory: corner names its request holds}`` of one
        ``klt-set-request``, each request file named for its directory."""
        rc, stdout, stderr = self.run_cli(
            "klt-set-request", str(self.experiment), *selection, "--out", str(out)
        )
        self.assertEqual((rc, stderr), (0, ""))
        members = {}
        for directory in out.iterdir():
            request_path = directory / f"{directory.name}.request.json"
            self.assertIn(str(request_path), stdout)
            request = json.loads(request_path.read_text())
            members[directory.name] = klt_sim.request_corner_names(request)
        return members

    def assert_one_member_per_corner(self, members: dict, *selection: str) -> None:
        self.assertEqual(members, {c.name: [c.name] for c in resolve_corners(list(selection))})

    def test_klt_set_request_stages_every_corner_of_a_set_name(self):
        members = self.staged_members(self.out, "--corners", "joint")
        self.assertEqual(len(members), 45)
        self.assert_one_member_per_corner(members, "joint")

    def test_klt_set_request_expands_the_manifest_s_set_name(self):
        self.assert_one_member_per_corner(self.staged_members(self.out), "joint")

    def test_klt_set_request_stages_overlapping_selections_once(self):
        members = self.staged_members(self.out, "--corners", "tt,mos")
        self.assertEqual(len(members), 5)
        self.assert_one_member_per_corner(members, "mos")

    def test_klt_set_request_takes_an_explicit_corner_list(self):
        members = self.staged_members(self.out, "--corners", "tt,ll,hh")
        self.assertEqual(members, {name: [name] for name in ("tt", "ll", "hh")})

    def test_klt_set_request_refuses_a_bad_selection(self):
        for selection in ("nope", "tt,,ll"):
            with self.subTest(selection=selection):
                rc, _, stderr = self.run_cli(
                    "klt-set-request", str(self.experiment),
                    "--corners", selection, "--out", str(self.out),
                )
                self.assertEqual(rc, 2)
                self.assertIn("error:", stderr)
                self.assertFalse(self.out.exists())

    def test_klt_set_request_stages_a_supply_sweep_as_single_job_members(self):
        axis = {"vvdd": ["1.8"] * 5, "vt0": ["0", "1.8", "0", "1.8", "0"], "vt1": ["0", "0", "1.8", "1.8", "0"]}
        supply = ",".join(f"{name}={','.join(values)}" for name, values in axis.items())
        out = self.tmp / "members"
        rc, stdout, stderr = self.run_cli(
            "klt-set-request", str(SIM / "oscillator-convergence"), "--corners", "tt", "--supply", supply,
            "--member-units", "2", "--job-timeout-s", "3600", "--out", str(out),
        )
        self.assertEqual((rc, stderr), (0, ""))
        members = sorted(path for path in out.iterdir() if path.is_dir())
        self.assertEqual([path.name for path in members], ["tt-000-001", "tt-002-003", "tt-004-004"])
        requests = []
        for path in members:
            request_path = path / f"{path.name}.request.json"
            self.assertIn(str(request_path), stdout)
            request = json.loads(request_path.read_text())
            self.assertEqual(klt_sim.request_corner_names(request), ["tt"])
            self.assertEqual(request["remote"], {"hosts": 1})
            self.assertEqual(request["batch"], {"job_timeout_s": 3600.0})
            requests.append(request)
        self.assertEqual([r["corners"]["supply_v"]["vt0"] for r in requests], [[0.0, 1.8], [0.0, 1.8], [0.0]])
        self.assertEqual(requests[1]["corners"]["supply_v"]["vt1"], [1.8, 1.8])
        self.assertEqual(requests[2]["corners"]["supply_v"]["vvdd"], [1.8])
        self.assertEqual(stdout.count(".request.json"), 6)
        for extra, expected in ((["--hosts", "2"], "single-job members"), ([], "needs a supply sweep")):
            with self.subTest(extra=extra):
                rc, _, stderr = self.run_cli(
                    "klt-set-request", str(SIM / "oscillator-convergence"), "--corners", "tt",
                    *(["--supply", supply] if extra else []), "--member-units", "2", *extra,
                    "--out", str(self.tmp / "refused"),
                )
                self.assertEqual((rc, stderr.strip()[:6]), (1, "error:"))
                self.assertIn(expected, stderr)
                self.assertFalse((self.tmp / "refused").exists())

    def test_klt_set_request_codes_name_members_by_the_codes_they_hold(self):
        axis = {"vvdd": ["1.8"] * 5, "vt0": ["0", "1.8", "0", "1.8", "0"], "vt1": ["0", "0", "1.8", "1.8", "0"]}
        supply = ",".join(f"{name}={','.join(values)}" for name, values in axis.items())
        out = self.tmp / "stretch"
        rc, stdout, stderr = self.run_cli(
            "klt-set-request", str(SIM / "oscillator-convergence"), "--corners", "tt", "--supply", supply,
            "--codes", "1,3-4", "--member-units", "2", "--job-timeout-s", "3600", "--out", str(out),
        )
        self.assertEqual((rc, stderr), (0, ""))
        members = sorted(path for path in out.iterdir() if path.is_dir())
        self.assertEqual([path.name for path in members], ["tt-001-003", "tt-004-004"])
        requests = [json.loads((path / f"{path.name}.request.json").read_text()) for path in members]
        self.assertEqual([r["corners"]["supply_v"]["vt0"] for r in requests], [[1.8, 1.8], [0.0]])
        self.assertEqual([r["corners"]["supply_v"]["vt1"] for r in requests], [[0.0, 1.8], [0.0]])
        self.assertEqual(requests[0]["corners"]["supply_v"]["vvdd"], [1.8, 1.8])

    def test_klt_request_codes_keep_only_those_rows(self):
        axis = {"vvdd": ["1.8"] * 5, "vt0": ["0", "1.8", "0", "1.8", "0"], "vt1": ["0", "0", "1.8", "1.8", "0"]}
        supply = ",".join(f"{name}={','.join(values)}" for name, values in axis.items())
        out = self.tmp / "rows"
        rc, _, stderr = self.run_cli(
            "klt-request", str(SIM / "oscillator-convergence"), "--corners", "tt", "--supply", supply,
            "--codes", "2-4", "--out", str(out),
        )
        self.assertEqual((rc, stderr), (0, ""))
        request_path = next(out.glob("*.request.json"))
        request = json.loads(request_path.read_text())
        self.assertEqual(request["corners"]["supply_v"]["vt0"], [0.0, 1.8, 0.0])
        self.assertEqual(request["corners"]["supply_v"]["vt1"], [1.8, 1.8, 0.0])
        self.assertEqual(request["corners"]["supply_v"]["vvdd"], [1.8, 1.8, 1.8])

    def test_klt_codes_refusals(self):
        supply = "vvdd=1.8,1.8,1.8,vt0=0,1.8,0"
        sweep, probe = str(SIM / "oscillator-convergence"), str(self.experiment)
        for command, experiment, extra, codes, expected in (
            ("klt-set-request", sweep, ["--supply", supply], "3-4", "code range '3-4' is outside the sweep's 0..2"),
            ("klt-set-request", sweep, ["--supply", supply], "1-x",
             "expected <first>[-<last>] code ranges, got '1-x'"),
            ("klt-set-request", sweep, ["--supply", supply], "2-1", "code range '2-1' is outside the sweep's 0..2"),
            ("klt-set-request", probe, [], "0-1", "needs a supply sweep: pass --supply <source>=v1,v2,..."),
            ("klt-request", sweep, ["--supply", supply], "7", "code range '7' is outside the sweep's 0..2"),
            ("klt-request", probe, [], "0", "needs a supply sweep: pass --supply <source>=v1,v2,..."),
        ):
            with self.subTest(command=command, codes=codes, extra=extra):
                out = self.tmp / f"refused-{command}-{codes}"
                rc, _, stderr = self.run_cli(
                    command, experiment, "--corners", "tt" if experiment == sweep else "sf_min_max",
                    *extra, "--codes", codes, "--out", str(out),
                )
                self.assertEqual(rc, 2)
                self.assertEqual(stderr.strip().splitlines(),
                                 [f"error: --codes {codes!r}: {expected}"])
                self.assertFalse(out.exists())

    def test_probe_check_takes_a_selection_through_the_cli(self):
        names = ["sf_min_max", "sf_ll", "sf_hh", "sf", "lh"]
        p = self.variant_pdk()
        report = self.tmp / "partial.json"
        report.write_text(
            json.dumps(
                klt_report(
                    {name: synthetic_readings()[name] for name in names},
                    staged_digests(p, jc.bench_library_text(p)),
                )
            )
        )
        rc, stdout, stderr = self.run_cli(
            "probe-check", str(self.experiment), str(report), "--corners", "sf_min_max"
        )
        self.assertEqual((rc, stderr), (0, ""))
        self.assertIn("PASS (partial: 1 of 45 corners selected)", stdout)
        rc, _, stderr = self.run_cli(
            "probe-check", str(self.experiment), str(report), "--corners", "joint"
        )
        self.assertEqual(rc, 1)
        self.assertIn("corner 'tt' is missing", stderr)

    def test_klt_request_refusals(self):
        rc, _, stderr = self.run_cli(
            "klt-request", str(self.experiment), "--corners", "nope", "--out", str(self.out)
        )
        self.assertEqual(rc, 2)
        self.assertIn("unknown corner 'nope'", stderr)
        rc, _, stderr = self.run_cli("klt-request", str(self.experiment), "--out", str(self.out))
        self.assertEqual(rc, 0)
        rc, _, stderr = self.run_cli("klt-request", str(self.experiment), "--out", str(self.out))
        self.assertEqual(rc, 1)
        rc, _, stderr = self.run_cli(
            "probe-check", str(self.experiment), str(self.tmp / "nope.json")
        )
        self.assertEqual(rc, 1)
        self.assertIn("No such file", stderr)

    def test_probe_check_through_the_cli(self):
        p = self.variant_pdk()
        report = self.tmp / "report.json"
        report.write_text(
            json.dumps(
                klt_report(synthetic_readings(), staged_digests(p, jc.bench_library_text(p)))
            )
        )
        rc, stdout, stderr = self.run_cli("probe-check", str(self.experiment), str(report))
        self.assertEqual((rc, stderr), (0, ""))
        self.assertIn("PASS: record", stdout)

    def test_probe_check_archives_the_report_it_judged(self):
        p = self.variant_pdk()
        body = klt_report(synthetic_readings(), staged_digests(p, jc.bench_library_text(p)))
        body["environment"]["ngspice_binary"] = str(Path.home() / ".local/bin/ngspice")
        report = self.tmp / "report.json"
        report.write_text(json.dumps(body))
        replacement = json.dumps({"status": "error", "corner_count": 0, "corners": []})
        with replaced_after_first_read(report, replacement):
            rc, stdout, stderr = self.run_cli("probe-check", str(self.experiment), str(report))
        self.assertEqual((rc, stderr), (0, ""))
        self.assertIn("PASS: record", stdout)
        self.assertEqual(report.read_text(), replacement)
        [record_path] = (self.experiment / "records").glob("*.json")
        record = json.loads(record_path.read_text())
        self.assertEqual((record["status"], record["report_redacted"]), ("pass", True))
        [archived] = self.experiment.glob(f"*/{record['record_id']}/{cornerprobe.REPORT_COPY}")
        archive = json.loads(archived.read_text())
        self.assertEqual(len(archive["corners"]), 45)
        self.assertEqual(archive["environment"]["ngspice_binary"], "$HOME/.local/bin/ngspice")


class CommittedConfigurationTests(unittest.TestCase):
    def test_the_toolchain_pins_are_the_spec_section_2_pin(self):
        self.assertEqual(toolchain.load_pins(), PINS)
        self.assertEqual(
            toolchain.check(VERSION, "ngspice-47 : Circuit level simulation program", "3.12.3"), []
        )
        self.assertEqual(
            [d.tool for d in toolchain.check("open_pdks 0" * 40, "ngspice-47", "3.12.3")], ["pdk"]
        )
        self.assertEqual(
            [d.tool for d in toolchain.check(VERSION, "ngspice-46", "3.12.3")], ["ngspice"]
        )
        self.assertEqual(
            [d.tool for d in toolchain.check(VERSION, "ngspice-47.1", "3.8.0")], ["python"]
        )

    def test_the_pdk_configuration_names_the_pinned_variant_and_library(self):
        config = pdk._load_config(SIM)
        self.assertEqual(
            {
                key: config.get(key)
                for key in ("name", "default_variant", "model_lib", "design_include")
            },
            {
                "name": "sky130",
                "default_variant": "sky130A",
                "model_lib": MODEL_LIB_REL,
                "design_include": None,
            },
        )
        self.assertEqual(f"{config['name'].upper()}_PDK_PATH", "SKY130_PDK_PATH")
        self.assertEqual(config.get("search_roots"), ["~/.ciel"])

    def test_without_an_install_the_harness_says_so_instead_of_failing_later(self):
        # An empty HOME: the committed ``search_roots`` are under it too.
        with tempfile.TemporaryDirectory() as home, patch.dict(
            "os.environ", {**clean_env(), "HOME": home}, clear=True
        ), patch.object(pdk, "BUILTIN_SEARCH_ROOTS", ()):
            with self.assertRaises(PdkNotFound):
                pdk.find_pdk(SIM)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(PdkConfigError, "missing required key 'name'"):
                pdk.find_pdk(Path(tmp))

    def test_the_probe_manifest_loads_as_a_characterization_over_the_joint_set(self):
        tb = load(EXPERIMENT)
        self.assertEqual(tb.experiment, "pdk-corner-probes")
        self.assertEqual(tb.corners, ("joint",))
        self.assertEqual(tb.temperatures_c, (25.0,))
        self.assertEqual(tb.supply_tolerance, 0)
        self.assertEqual(tb.nominal_supply_v, 1.8)
        self.assertTrue(tb.evidence.is_characterization)
        self.assertEqual(tb.checks, {})
        self.assertEqual(len(resolve_corners(tb.corners)), 45)
        self.assertEqual(tb.netlist.name, "deck_a.spice")
        self.assertNotIn(".lib", tb.captured_netlist().decode())
        self.assertTrue((EXPERIMENT / "testbench" / "tb.json").is_file())

    def test_the_klt_scratch_directory_is_git_ignored(self):
        self.assertIn("sim/*/_klt/", (REPO_ROOT / ".gitignore").read_text().splitlines())
        self.assertIn("sim/pdk.local.json", (REPO_ROOT / ".gitignore").read_text().splitlines())


if __name__ == "__main__":
    unittest.main()
