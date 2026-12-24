"""The 45 joint (MOS, R, C) corners of spec Section 6.1: the corner table, the
bench-local library composed from the PDK's own sections, the include
comparison against the MOS template, and the deck A probe judgements."""

from __future__ import annotations

import unittest
from pathlib import Path

from harness import corners, joint_corners as jc
from harness.joint_corners import (
    COMPARISON_TOLERANCE_PCT,
    JOINT,
    JOINT_LIBRARY,
    MOS_SECTIONS,
    PASSIVE_AXES,
    PROBE_READINGS,
    compare_probes,
    compose_library,
    expected_includes,
    include_problems,
    library_sections,
    named_section,
    probe_references,
    section_paths,
    substitute,
)
from harness.pdk import Pdk
from tests.pdkfixture import FIXTURE, MODEL_LIB_REL, PdkTestCase, includes_of, synthetic_readings

NAMED = {
    "tt",
    "ss",
    "ff",
    "sf",
    "fs",
    "ll",
    "lh",
    "hl",
    "hh",
    "ss_ll",
    "ss_hl",
    "ss_lh",
    "ss_hh",
    "sf_ll",
    "sf_hl",
    "sf_hh",
    "fs_ll",
    "fs_hl",
    "fs_lh",
    "fs_hh",
    "ff_ll",
    "ff_hl",
    "ff_lh",
    "ff_hh",
}
COMBINED = Path(MODEL_LIB_REL).parent.as_posix()


class CornerTableTests(unittest.TestCase):
    def test_forty_five_corners_of_which_twenty_four_are_the_pdk_s_own(self):
        self.assertEqual(len(JOINT), 45)
        self.assertEqual(
            {c.logical for c in JOINT.values()},
            {(mos, r, c) for mos in MOS_SECTIONS for r in PASSIVE_AXES for c in PASSIVE_AXES},
        )
        named = {name for name, c in JOINT.items() if not c.composed}
        composed = {name for name, c in JOINT.items() if c.composed}
        self.assertEqual(named, NAMED)
        self.assertEqual(len(composed), 21)
        self.assertIn("sf_min_max", composed)
        self.assertNotIn("sf_lh", composed)

    def test_the_named_sections_are_exactly_the_fixture_library_s_sections(self):
        self.assertEqual(set(library_sections(FIXTURE.read_text())), NAMED)

    def test_named_section_follows_section_6_1(self):
        self.assertEqual(named_section("tt", "nom", "nom"), "tt")
        self.assertEqual(named_section("sf", "nom", "nom"), "sf")
        self.assertEqual(named_section("tt", "min", "max"), "lh")
        self.assertEqual(named_section("ss", "max", "min"), "ss_hl")
        self.assertEqual(named_section("ff", "max", "max"), "ff_hh")
        self.assertIsNone(named_section("sf", "min", "max"))
        self.assertIsNone(named_section("tt", "min", "nom"))
        self.assertIsNone(named_section("fs", "nom", "max"))
        for bad in (("xy", "nom", "nom"), ("tt", "typ", "nom"), ("tt", "nom", "high")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                named_section(*bad)

    def test_composed_corners_are_named_by_their_logical_corner(self):
        self.assertEqual(JOINT["sf_min_max"].logical, ("sf", "min", "max"))
        self.assertEqual(JOINT["tt_nom_min"].name, "tt_nom_min")
        self.assertEqual(JOINT["lh"].logical, ("tt", "min", "max"))
        self.assertFalse(JOINT["ss_lh"].composed)
        self.assertEqual(JOINT["ss_nom_max"].template, "ss")
        self.assertEqual(JOINT["tt_min_nom"].description, "(tt, min, nom), composed")
        self.assertEqual(JOINT["lh"].description, "(tt, min, max)")

    def test_the_joint_set_is_registered_once_and_resolves_to_all_45(self):
        self.assertEqual(tuple(corners.CORNER_SETS["joint"]), tuple(JOINT))
        jc.register_joint_corners()
        jc.register_joint_corners()
        self.assertEqual(tuple(corners.CORNER_SETS["joint"]), tuple(JOINT))
        resolved = corners.resolve_corners(["joint"])
        self.assertEqual([c.name for c in resolved], list(JOINT))
        self.assertEqual(len({c.sections for c in resolved}), 45)
        self.assertEqual(len({(c.sections, c.libraries) for c in resolved}), 45)
        self.assertEqual(corners.CORNERS["tt"].description, "typical NMOS / typical PMOS")
        self.assertEqual(corners.CORNERS["ll"].description, "(tt, min, min)")

    def test_the_five_mos_only_corners_keep_their_generic_entries(self):
        for name in MOS_SECTIONS:
            self.assertEqual(corners.CORNERS[name].sections, (name,))
            self.assertEqual(corners.CORNERS[name].libraries, ())
        self.assertEqual(corners.CORNER_SETS["mos"], ("tt", "ff", "ss", "fs", "sf"))
        self.assertEqual(corners.DEFAULT_CORNER_SET, "mos")

    def test_composed_corners_read_the_bench_library_and_named_ones_the_pdk(self):
        for name, corner in JOINT.items():
            registered = corners.CORNERS[name]
            self.assertEqual(registered.sections, (name,), name)
            if corner.composed:
                self.assertEqual(registered.libraries, (JOINT_LIBRARY,), name)
                self.assertEqual(registered.composed_libraries, (JOINT_LIBRARY,), name)
            else:
                self.assertEqual(registered.libraries, (), name)
        self.assertEqual(JOINT_LIBRARY.filename, jc.LIBRARY_FILENAME)
        self.assertEqual(JOINT_LIBRARY.filename, "sky130_joint.lib.spice")


class LibraryParsingTests(unittest.TestCase):
    def test_the_fixture_parses_into_24_sections_of_13_includes(self):
        sections = library_sections(FIXTURE.read_text())
        self.assertEqual(len(sections), 24)
        self.assertEqual(sorted(len(includes_of(body)) for body in sections.values()), [13] * 24)
        self.assertIn(".param MC_MM_SWITCH=0", sections["tt"])
        self.assertIn("* Include the model files", sections["tt"])
        self.assertEqual(
            includes_of(sections["sf_hh"])[-2:],
            [
                "rescap/res_high__cap_high.spice",
                "rescap/res_high__cap_high__lin.spice",
            ],
        )

    def test_malformed_libraries_are_refused_by_name(self):
        with self.assertRaisesRegex(ValueError, "defined twice"):
            library_sections(".lib tt\n.endl tt\n.lib tt\n.endl tt\n")
        with self.assertRaisesRegex(ValueError, "not closed"):
            library_sections(".lib tt\n.param a=1\n")
        with self.assertRaisesRegex(ValueError, "line 3: .endl ff closes section 'tt'"):
            library_sections(".lib tt\n.param a=1\n.endl ff\n")
        with self.assertRaisesRegex(ValueError, "line 1: .include names no file"):
            section_paths(*pdk_with(".lib tt\n.include\n.endl tt\n"), "tt")
        self.assertEqual(library_sections("* only comments\n\n"), {})

    def test_include_like_directives_are_recognized_the_way_ngspice_reads_them(self):
        body = [
            ".include continuous/a.spice",
            ".INC continuous/b.spice",
            '.Include "continuous/c.spice"',
            ".library extra/d.lib.spice sub",
            ".lib section_name",
            ".param x=1",
        ]
        self.assertEqual(
            includes_of(body),
            [
                "continuous/a.spice",
                "continuous/b.spice",
                "continuous/c.spice",
                "extra/d.lib.spice",
            ],
        )

    def test_includes_are_reported_relative_to_the_variant(self):
        pdk, library = pdk_with(
            ".lib tt\n.include continuous/a.spice\n.include /elsewhere/b.spice\n.endl tt\n"
        )
        self.assertEqual(
            section_paths(pdk, library, "tt"),
            ["libs.tech/combined/continuous/a.spice", "/elsewhere/b.spice"],
        )


class _CompositionBase(PdkTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pdk = self.find_pdk()
        self.bench = self.tmp / jc.LIBRARY_FILENAME
        self.bench.write_text(jc.bench_library_text(self.pdk))
        self.sections = library_sections(self.bench.read_text())
        self.pdk_sections = library_sections(self.pdk.model_lib.read_text())

    def template(self, mos: str) -> list:
        return section_paths(self.pdk, self.pdk.model_lib, mos)


class CompositionTests(_CompositionBase):
    def test_the_library_holds_the_21_composed_sections_and_nothing_else(self):
        self.assertEqual(set(self.sections), {n for n, c in JOINT.items() if c.composed})
        self.assertIn(
            f"* Composed from {MODEL_LIB_REL} of sky130 sky130A ({self.pdk.version})",
            self.bench.read_text().splitlines(),
        )

    def test_every_include_is_absolute_under_the_pinned_combined_directory(self):
        combined = str(self.pdk.path / COMBINED) + "/"
        for name, body in self.sections.items():
            self.assertEqual(len(includes_of(body)), 13, name)
            for target in includes_of(body):
                self.assertTrue(target.startswith(combined), (name, target))
                self.assertTrue(Path(target).is_file(), (name, target))

    def test_switches_and_mos_lines_are_copied_verbatim_from_the_template(self):
        for name, body in self.sections.items():
            template = self.pdk_sections[JOINT[name].template]
            self.assertEqual(
                [line for line in body if not line.startswith(".include")],
                [line for line in template if not line.startswith(".include")],
                name,
            )
            actual = [Path(t).relative_to(self.pdk.path).as_posix() for t in includes_of(body)]
            self.assertEqual(
                actual,
                expected_includes(
                    self.template(JOINT[name].template), *JOINT[name].logical[1:], COMBINED
                ),
                name,
            )

    def test_sf_min_max_uses_the_three_section_6_1_files(self):
        targets = [Path(t).name for t in includes_of(self.sections["sf_min_max"])]
        self.assertEqual(
            targets[:3],
            ["parameters_fet_sf.spice", "parameters_res_low.spice", "parameters_cap_high.spice"],
        )
        self.assertEqual(targets[9:11], ["sf.spice", "specialized_cells.spice"])
        self.assertEqual(targets[-2:], ["res_low__cap_high.spice", "res_low__cap_high__lin.spice"])
        targets = [Path(t).name for t in includes_of(self.sections["ss_nom_max"])]
        self.assertEqual(
            targets[:3],
            ["parameters_fet_ss.spice", "parameters_res_nom.spice", "parameters_cap_high.spice"],
        )
        self.assertEqual(
            targets[-2:], ["res_typical__cap_typical.spice", "res_typical__cap_typical__lin.spice"]
        )

    def test_the_record_form_keeps_includes_relative_to_the_combined_directory(self):
        text = compose_library(self.pdk)
        sections = library_sections(text)
        body = sections["tt_max_nom"]
        self.assertEqual(
            includes_of(body)[1:3],
            ["continuous/parameters_res_high.spice", "continuous/parameters_cap_nom.spice"],
        )
        self.assertFalse(
            any(Path(t).is_absolute() for b in sections.values() for t in includes_of(b))
        )
        self.assertNotIn(str(self.pdk.path), text)

    def test_substitute_applies_the_section_6_1_rules_only(self):
        suffix = jc._SUFFIX
        for r in PASSIVE_AXES:
            for c in PASSIVE_AXES:
                if (r, c) == ("nom", "nom"):
                    continue
                self.assertEqual(
                    substitute("continuous/parameters_res_nom.spice", r, c),
                    f"continuous/parameters_res_{suffix[r]}.spice",
                )
                self.assertEqual(
                    substitute("continuous/parameters_cap_nom.spice", r, c),
                    f"continuous/parameters_cap_{suffix[c]}.spice",
                )
                both = r != "nom" and c != "nom"
                self.assertEqual(
                    substitute("rescap/res_typical__cap_typical__lin.spice", r, c),
                    f"rescap/res_{suffix[r]}__cap_{suffix[c]}__lin.spice"
                    if both
                    else "rescap/res_typical__cap_typical__lin.spice",
                )
        self.assertEqual(
            substitute("continuous/models_fet.spice", "min", "max"), "continuous/models_fet.spice"
        )
        self.assertEqual(substitute("corners/tt.spice", "max", "min"), "corners/tt.spice")
        with self.assertRaises(ValueError):
            substitute("continuous/parameters_res_nom.spice", "nom", "nom")

    def test_expected_includes_only_touches_entries_under_the_combined_directory(self):
        template = self.template("tt")
        self.assertEqual(
            expected_includes(template, "min", "max", COMBINED),
            [
                template[0],
                f"{COMBINED}/continuous/parameters_res_low.spice",
                f"{COMBINED}/continuous/parameters_cap_high.spice",
                *template[3:11],
                f"{COMBINED}/rescap/res_low__cap_high.spice",
                f"{COMBINED}/rescap/res_low__cap_high__lin.spice",
            ],
        )
        self.assertEqual(
            expected_includes(
                ["/elsewhere/continuous/parameters_res_nom.spice"], "max", "max", COMBINED
            ),
            ["/elsewhere/continuous/parameters_res_nom.spice"],
        )

    def test_a_template_missing_from_the_pdk_is_refused(self):
        pdk = broken_pdk(self.tmp / "broken", library_text_without("fs"))
        with self.assertRaisesRegex(ValueError, "no .lib section 'fs' to compose fs_min_nom from"):
            compose_library(pdk)

    def test_a_template_that_is_not_nominal_passive_is_refused(self):
        text = FIXTURE.read_text().replace(
            ".include continuous/parameters_res_nom.spice",
            ".include continuous/parameters_res_low.spice",
        )
        pdk = broken_pdk(self.tmp / "notnominal", text)
        with self.assertRaisesRegex(ValueError, "not a nominal-passive MOS section"):
            compose_library(pdk)


class IncludeComparisonTests(_CompositionBase):
    def test_every_composed_section_passes_the_include_comparison(self):
        for name, corner in JOINT.items():
            if corner.composed:
                self.assertEqual(
                    include_problems(self.pdk, self.bench, name, *corner.logical), [], name
                )

    def test_the_substitutions_reported_against_the_template_are_the_specified_ones(self):
        subs = jc.substitutions(self.pdk, "sf", "min", "max")
        self.assertEqual(
            [(s["index"], s["kind"]) for s in subs],
            [
                (1, "resistor parameters"),
                (2, "capacitor parameters"),
                (11, "rescap"),
                (12, "rescap"),
            ],
        )
        self.assertEqual(subs[0]["from"], f"{COMBINED}/continuous/parameters_res_nom.spice")
        self.assertEqual(subs[0]["to"], f"{COMBINED}/continuous/parameters_res_low.spice")
        self.assertEqual(
            [s["kind"] for s in jc.substitutions(self.pdk, "tt", "nom", "max")],
            ["capacitor parameters"],
        )
        self.assertEqual([s["index"] for s in jc.substitutions(self.pdk, "ff", "max", "nom")], [1])

    def test_nc21_the_tt_paths_of_lh_are_rejected_as_an_sf_composition(self):
        problems = include_problems(self.pdk, self.pdk.model_lib, "lh", "sf", "min", "max")
        self.assertEqual(
            problems,
            [
                f"include[0]: expected '{COMBINED}/continuous/parameters_fet_sf.spice', found '{COMBINED}/continuous/parameters_fet_tt.spice'",
                f"include[9]: expected '{COMBINED}/corners/sf.spice', found '{COMBINED}/corners/tt.spice'",
                f"include[10]: expected '{COMBINED}/corners/sf/specialized_cells.spice', found '{COMBINED}/corners/tt/specialized_cells.spice'",
            ],
        )

    def test_the_pdk_s_own_both_extreme_sections_are_correct_compositions(self):
        for name in ("ll", "ss_hh", "sf_hh"):
            corner = JOINT[name]
            with self.subTest(name=name):
                self.assertEqual(
                    include_problems(self.pdk, self.pdk.model_lib, name, *corner.logical), []
                )
        with self.assertRaisesRegex(ValueError, "nothing to compose"):
            include_problems(self.pdk, self.pdk.model_lib, "tt", "tt", "nom", "nom")

    def test_a_missing_an_extra_and_a_wrong_include_are_each_named(self):
        template = self.template("tt")
        expected = expected_includes(template, "min", "nom", COMBINED)
        self.assertEqual(jc.include_differences(expected, expected), [])
        self.assertEqual(
            jc.include_differences(expected[:3], expected[:2]), [(2, expected[2], None)]
        )
        self.assertEqual(
            jc.include_differences(expected[:2], expected[:3]), [(2, None, expected[2])]
        )
        swapped = list(expected)
        swapped[0], swapped[1] = swapped[1], swapped[0]
        self.assertEqual([i for i, _, _ in jc.include_differences(expected, swapped)], [0, 1])


class ProbeTests(_CompositionBase):
    def test_references_follow_the_section_6_1_pairing(self):
        self.assertEqual(
            probe_references(JOINT["sf_min_max"]),
            {
                "rx": "sf_ll",
                "ru": "sf_ll",
                "cx1": "sf_hh",
                "cx2": "sf_hh",
                "idn": "sf",
                "idp": "sf",
            },
        )
        self.assertEqual(probe_references(JOINT["tt_nom_min"])["cx1"], "ll")
        self.assertEqual(probe_references(JOINT["ff_max_nom"])["ru"], "ff_hh")
        self.assertEqual(probe_references(JOINT["fs_min_nom"])["idp"], "fs")
        self.assertEqual(PROBE_READINGS, ("rx", "ru", "cx1", "cx2", "idn", "idp"))

    def test_readings_of_a_perfect_pdk_agree_exactly(self):
        readings = synthetic_readings()
        comparisons = compare_probes("sf_min_max", JOINT["sf_min_max"], readings)
        self.assertEqual(
            [(c.reading, c.reference) for c in comparisons],
            [
                ("rx", "sf_ll"),
                ("ru", "sf_ll"),
                ("cx1", "sf_hh"),
                ("cx2", "sf_hh"),
                ("idn", "sf"),
                ("idp", "sf"),
            ],
        )
        self.assertTrue(all(c.difference_pct == 0 and c.within_tolerance for c in comparisons))
        with self.assertRaisesRegex(KeyError, "sf_ll: no 'rx' reading"):
            compare_probes(
                "sf_min_max", JOINT["sf_min_max"], {"sf_min_max": readings["sf_min_max"]}
            )

    def test_the_tolerance_is_a_symmetric_bound_on_the_signed_difference(self):
        nominal = synthetic_readings()["sf_min_max"]["cx1"]
        for factor, within in (
            (1.00099, True),
            (1.00101, False),
            (0.99901, True),
            (0.99899, False),
        ):
            readings = synthetic_readings()
            readings["sf_min_max"]["cx1"] = nominal * factor
            comparisons = compare_probes("sf_min_max", JOINT["sf_min_max"], readings)
            self.assertEqual(
                {c.reading for c in comparisons if not c.within_tolerance},
                set() if within else {"cx1"},
                factor,
            )

    def test_evaluate_passes_on_a_perfect_pdk(self):
        verdict = jc.evaluate_probes(synthetic_readings(), self.pdk, self.bench)
        self.assertTrue(verdict["passed"])
        self.assertEqual(len(verdict["composed"]), 21)
        corner = next(c for c in verdict["composed"] if c["corner"] == "sf_min_max")
        self.assertEqual(corner["logical"], ["sf", "min", "max"])
        self.assertEqual(corner["template"], "sf")
        self.assertEqual(len(corner["includes"]), 13)
        self.assertEqual(corner["include_problems"], [])
        self.assertEqual([s["index"] for s in corner["substitutions"]], [1, 2, 11, 12])
        self.assertEqual([c["corner"] for c in verdict["composed"]][-1], "fs_max_nom")
        nc21 = verdict["nc21"]
        self.assertTrue(
            nc21["passives_agree"]
            and nc21["include_check_rejects"]
            and nc21["current_pair_rejects"]
        )
        self.assertTrue(nc21["rejected"] and nc21["control_passed"])
        self.assertEqual(len(nc21["include_problems"]), 3)
        currents = {c["reading"]: c["difference_pct"] for c in nc21["comparisons"]}
        self.assertLess(currents["idn"], -30)
        self.assertGreater(currents["idp"], 100)

    def test_a_selection_judges_only_its_composed_corners_but_always_the_control(self):
        verdict = jc.evaluate_probes(
            synthetic_readings(), self.pdk, self.bench, ["sf_min_max", "tt_max_nom"]
        )
        self.assertEqual([c["corner"] for c in verdict["composed"]], ["tt_max_nom", "sf_min_max"])
        self.assertTrue(verdict["passed"])
        self.assertTrue(verdict["nc21"]["control_passed"])
        self.assertEqual(
            jc.evaluate_probes(synthetic_readings(), self.pdk, self.bench, [])["composed"], []
        )
        with self.assertRaisesRegex(ValueError, "not composed corners: lh, tt"):
            jc.evaluate_probes(
                synthetic_readings(), self.pdk, self.bench, ["lh", "tt", "sf_min_max"]
            )

    def test_a_wrong_mos_in_a_composition_is_caught_by_the_currents(self):
        readings = synthetic_readings()
        readings["sf_min_max"] = dict(readings["lh"])
        verdict = jc.evaluate_probes(readings, self.pdk, self.bench)
        corner = next(c for c in verdict["composed"] if c["corner"] == "sf_min_max")
        self.assertFalse(corner["passed"])
        self.assertEqual(corner["include_problems"], [])
        self.assertFalse(corner["within_tolerance"])
        self.assertEqual(
            [
                c["reading"]
                for c in corner["comparisons"]
                if abs(c["difference_pct"]) > COMPARISON_TOLERANCE_PCT
            ],
            ["idn", "idp"],
        )
        self.assertFalse(verdict["passed"])

    def test_a_composition_with_an_extra_include_fails_the_include_check(self):
        broken = self.tmp / "broken.lib.spice"
        broken.write_text(
            self.bench.read_text().replace(
                ".lib sf_min_max\n", ".lib sf_min_max\n.include extra.spice\n", 1
            )
        )
        verdict = jc.evaluate_probes(synthetic_readings(), self.pdk, broken)
        corner = next(c for c in verdict["composed"] if c["corner"] == "sf_min_max")
        self.assertFalse(corner["passed"])
        self.assertEqual(len(corner["include_problems"]), 14)
        self.assertIn("include[0]: expected", corner["include_problems"][0])
        self.assertIn("expected None", corner["include_problems"][-1])
        self.assertTrue(corner["within_tolerance"])
        self.assertFalse(verdict["passed"])

    def test_nc21_fails_its_control_when_the_substitution_would_pass(self):
        readings = synthetic_readings()
        for reading in ("idn", "idp"):
            readings["lh"][reading] = readings["sf"][reading]
        verdict = jc.evaluate_probes(readings, self.pdk, self.bench)
        self.assertTrue(verdict["nc21"]["rejected"])
        self.assertFalse(verdict["nc21"]["current_pair_rejects"])
        self.assertFalse(verdict["nc21"]["control_passed"])
        self.assertFalse(verdict["passed"])


def pdk_with(library_text: str, name: str = "sky130.lib.spice"):
    import tempfile

    root = Path(tempfile.mkdtemp())
    (root / COMBINED).mkdir(parents=True)
    (root / MODEL_LIB_REL).write_text(library_text)
    return Pdk(
        name="sky130", path=root, variant="sky130A", source="test", model_lib_rel=MODEL_LIB_REL
    ), root / MODEL_LIB_REL


def broken_pdk(root: Path, library_text: str) -> Pdk:
    (root / COMBINED).mkdir(parents=True)
    (root / MODEL_LIB_REL).write_text(library_text)
    return Pdk(
        name="sky130", path=root, variant="sky130A", source="test", model_lib_rel=MODEL_LIB_REL
    )


def library_text_without(section: str) -> str:
    sections = library_sections(FIXTURE.read_text())
    sections.pop(section)
    return "".join(
        f".lib {name}\n" + "\n".join(body) + f"\n.endl {name}\n" for name, body in sections.items()
    )


if __name__ == "__main__":
    unittest.main()
