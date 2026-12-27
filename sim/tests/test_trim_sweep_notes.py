"""Check the documented trim sweep results against the committed records."""

import json
import re
import unittest
from pathlib import Path
from statistics import median

from harness.oscrecord import R3_MAX_STEP_HZ
from harness.targets import TARGET_FREQUENCY_HZ

ROOT = Path(__file__).resolve().parents[2]
TT_RECORD = "20261226-183400-7bc71a"
LL_RECORD = "20261226-192942-2639b1"
SWEEP_RECORDS = (
    TT_RECORD,
    LL_RECORD,
    "20261226-190029-a829f5",
    "20261226-182410-b4c2a1",
)


def read_record(experiment, record_id):
    return json.loads((ROOT / "sim" / experiment / "records" / f"{record_id}.json").read_text())


def frequencies(record):
    return {int(code): hz for code, hz in record["codes"].items()}


class TrimSweepNotesTest(unittest.TestCase):
    def test_local_tolerance_probe_summary_matches_reported_simulator(self):
        bundle = ROOT / "sim/oscillator-convergence/runs/20261227-050800-local-probe-tt138-tolerances"
        summary = json.loads((bundle / "summary.json").read_text())
        reports = {path.parent.name: path for path in bundle.glob("*/report.json")}
        self.assertEqual(summary["units"].keys(), reports.keys())
        for name, path in reports.items():
            with self.subTest(unit=name):
                report = json.loads(path.read_text())
                self.assertEqual(summary["units"][name]["binary_sha256"],
                                 report["environment"]["engine_build"]["binary_sha256"])

    def test_table_counts_measured_adjacent_steps(self):
        design_notes = (ROOT / "design/design-notes.md").read_text()
        for record_id in SWEEP_RECORDS:
            with self.subTest(record=record_id):
                by_code = frequencies(read_record("oscillator", record_id))
                steps = [abs(by_code[code + 1] - hz) for code, hz in by_code.items()
                         if code + 1 in by_code]
                above_limit = sum(step > R3_MAX_STEP_HZ for step in steps)
                row = next(line for line in design_notes.splitlines()
                           if line.startswith("|") and f"`{record_id}`" in line)
                self.assertIn(f"| {max(steps) / 1e3:.1f} kHz | {above_limit} of {len(steps)} |", row)

    def test_fine_band_exceedances_match_the_records(self):
        design_notes = " ".join((ROOT / "design/design-notes.md").read_text().split())
        expected = (
            (TT_RECORD, "At `tt`, {n} of the 127 steps within codes 0–127 exceed 80 kHz "
                        "(starting at codes {codes}; up to {top} kHz)"),
            (LL_RECORD, "At `ll`, {n} of those 127 steps exceed it "
                        "(starting at codes {first} to {last}; up to {top} kHz)"),
        )
        for record_id, sentence in expected:
            with self.subTest(record=record_id):
                by_code = frequencies(read_record("oscillator", record_id))
                steps = {code: abs(by_code[code + 1] - by_code[code]) for code in range(0, 127)}
                above = [code for code, step in steps.items() if step > R3_MAX_STEP_HZ]
                self.assertIn(
                    sentence.format(
                        n=len(above),
                        codes=f"{', '.join(map(str, above[:-1]))} and {above[-1]}",
                        first=above[0],
                        last=above[-1],
                        top=f"{max(steps.values()) / 1e3:.1f}",
                    ),
                    design_notes,
                )

    def test_nominal_step_medians_exclude_the_segment_boundary(self):
        by_code = frequencies(read_record("oscillator", TT_RECORD))
        fine = median(abs(by_code[code + 1] - by_code[code]) for code in range(0, 127))
        coarse = median(abs(by_code[code + 1] - by_code[code]) for code in range(128, 255))
        design_notes = " ".join((ROOT / "design/design-notes.md").read_text().split())
        self.assertIn(
            f"{fine / 1e3:.1f} kHz within codes 0–127 and "
            f"{coarse / 1e3:.1f} kHz within codes 128–255 ({coarse / fine:.2f}×)",
            design_notes,
        )

    def test_timing_example_uses_the_nearest_measured_code(self):
        sweep = read_record("oscillator", TT_RECORD)
        timing = read_record("oscillator-timing", "20261226-183517-573d4d")
        by_code = frequencies(sweep)
        nearest = min(sorted(by_code), key=lambda code: abs(by_code[code] - TARGET_FREQUENCY_HZ))
        self.assertIsNone(sweep["judge"].get("code_opt"))
        self.assertEqual(timing["units"][0]["code"], nearest)

        # the Section 7.1 sweep at tt names the same code at both solver settings
        convergence = read_record("oscillator-convergence", "20261227-094755-bbc908")
        estimates = convergence["judge"]["point_estimates"]
        self.assertEqual({estimates[s]["nearest_measured_code"] for s in ("default", "refined")}, {139})

        readme = (ROOT / "sim/README.md").read_text()
        self.assertIn("code 139, the Section 7.1 sweep's code nearest 16 MHz at tt", readme)
        self.assertIn("The reference sweep produced no `code_opt`", readme)
        codes = re.search(r"klt-request oscillator-timing[^\n]*\n[^\n]*--codes (\d+)", readme)
        self.assertIsNotNone(codes)
        self.assertEqual(int(codes[1]), 139)
        self.assertIn("--supply \"$(cat oscillator/testbench/supply_codes.txt)\"", readme)
