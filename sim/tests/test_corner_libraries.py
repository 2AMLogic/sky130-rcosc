"""A corner that names its own library: ``corners.Corner.libraries`` through
``runner.compose_deck`` and the record."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

from harness import corners, report, runner
from harness.corners import Corner, CornerLibrary, PvtPoint, register_corner
from harness.pdk import Pdk
from harness.testbench import Testbench, load
from tests.pdkfixture import PdkTestCase

MODEL_LIB_REL = "libs.tech/combined/sky130.lib.spice"


def plain(text: str) -> Callable[[Pdk], str]:
    return lambda pdk: text


class RecordingLibrary:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, pdk: Pdk) -> str:
        self.calls += 1
        return f"* composed for {pdk.variant}\n.lib xc\n.include {pdk.path / 'models.spice'}\n.endl xc\n"


def testbench(tmp: Path) -> Testbench:
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "frag.spice").write_text("V1 in 0 1\nR1 in 0 1k\n")
    (tmp / "tb.json").write_text(
        json.dumps(
            {
                "name": "t",
                "netlist": "frag.spice",
                "temperatures_c": [25],
                "analyses": ["op"],
                "measure": {"v": "v(in)"},
                "evidence": {"record_kind": "characterization", "data_provenance": "simulated"},
            }
        )
    )
    return load(tmp)


class CornerLibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.pdk = Pdk(
            name="x",
            path=self.tmp / "variant",
            variant="variant",
            source="test",
            model_lib_rel=MODEL_LIB_REL,
        )
        self.model_lib = self.pdk.path / MODEL_LIB_REL
        self.model_lib.parent.mkdir(parents=True)
        self.model_lib.write_text(".lib tt\n.endl tt\n")
        (self.pdk.path / "libs.tech/other.lib.spice").write_text(".lib fast\n.endl fast\n")

    def test_a_corner_without_libraries_reads_the_pdk_model_library(self):
        corner = corners.CORNERS["tt"]
        self.assertEqual(corner.libraries, ())
        self.assertEqual(corner.composed_libraries, ())
        self.assertEqual(corner.library_paths(self.pdk), [self.model_lib])

    def test_libraries_must_name_one_library_per_section(self):
        with self.assertRaisesRegex(ValueError, r"2 librar\(ies\) for 1 section"):
            Corner("c", ("s",), libraries=(None, None))
        with self.assertRaisesRegex(ValueError, "one per section"):
            register_corner("bad", ("s",), libraries=(None, None))

    def test_a_variant_relative_library_resolves_under_the_variant(self):
        corner = Corner("c", ("fast",), libraries=("libs.tech/other.lib.spice",))
        self.assertEqual(
            corner.library_paths(self.pdk), [self.pdk.path / "libs.tech/other.lib.spice"]
        )

    def test_a_composed_library_needs_lib_dir_and_an_existing_file(self):
        library = CornerLibrary("x.lib.spice", plain("x"))
        corner = Corner("c", ("xc",), libraries=(library,))
        self.assertEqual(corner.composed_libraries, (library,))
        two = Corner("c", ("a", "b"), libraries=(library, library))
        self.assertEqual(two.composed_libraries, (library,))
        with self.assertRaisesRegex(ValueError, "pass lib_dir"):
            corner.library_paths(self.pdk)
        with self.assertRaisesRegex(ValueError, "does not exist"):
            corner.library_paths(self.pdk, self.tmp)
        self.assertEqual(len({(corner.sections, corner.libraries)}), 1)

    def test_write_corner_libraries_writes_only_what_the_corner_composes(self):
        compose = RecordingLibrary()
        library = CornerLibrary("x.lib.spice", compose)
        corner = Corner("c", ("xc",), libraries=(library,))
        self.assertEqual(
            runner.write_corner_libraries(corners.CORNERS["tt"], self.pdk, self.tmp / "a"), []
        )
        self.assertFalse((self.tmp / "a").exists())
        first = runner.write_corner_libraries(corner, self.pdk, self.tmp / "lib")
        second = runner.write_corner_libraries(corner, self.pdk, self.tmp / "lib")
        self.assertEqual(first, second)
        self.assertEqual(first, [self.tmp / "lib" / "x.lib.spice"])
        self.assertEqual(compose.calls, 2)
        self.assertIn(f".include {self.pdk.path / 'models.spice'}", first[0].read_text())
        self.assertEqual(first[0].stat().st_mode & 0o777, 0o644)
        self.assertEqual([p.name for p in (self.tmp / "lib").iterdir()], ["x.lib.spice"])

    def test_library_ref_never_leaks_a_host_path(self):
        library = CornerLibrary("x.lib.spice", plain("x"))
        self.assertIsNone(corners.library_ref(None))
        self.assertEqual(corners.library_ref(None, self.pdk), MODEL_LIB_REL)
        self.assertEqual(
            corners.library_ref("libs.tech/other.lib.spice", self.pdk), "libs.tech/other.lib.spice"
        )
        self.assertEqual(corners.library_ref(library, self.pdk), "x.lib.spice")


class _DeckBase(PdkTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pdk = self.find_pdk()
        self.lib_dir = self.tmp / "work"
        self.lib_dir.mkdir()
        self.tb = testbench(self.tmp / "tb")

    def point(self, name: str) -> PvtPoint:
        return PvtPoint(corners.CORNERS[name], 25.0, 1.8)


class ComposedDeckTests(_DeckBase):
    def test_a_named_corner_emits_the_pdk_library(self):
        deck = runner.compose_deck(self.tb, self.pdk, self.point("sf_ll"))
        self.assertIn(f'.lib "{self.pdk.model_lib}" sf_ll\n', deck)
        self.assertEqual(
            runner.write_corner_libraries(self.point("sf_ll").corner, self.pdk, self.lib_dir), []
        )

    def test_a_composed_corner_reads_the_library_written_beside_the_deck(self):
        point = self.point("sf_min_max")
        written = runner.write_corner_libraries(point.corner, self.pdk, self.lib_dir)
        self.assertEqual([p.name for p in written], ["sky130_joint.lib.spice"])
        deck = runner.compose_deck(self.tb, self.pdk, point, lib_dir=self.lib_dir)
        self.assertIn(f'.lib "{self.lib_dir / "sky130_joint.lib.spice"}" sf_min_max\n', deck)
        self.assertIn(f"corner=sf_min_max ({point.corner.description})", deck)

    def test_composing_a_composed_corner_without_its_library_is_refused(self):
        with self.assertRaisesRegex(ValueError, "pass lib_dir"):
            runner.compose_deck(self.tb, self.pdk, self.point("sf_min_max"))
        with self.assertRaisesRegex(ValueError, "does not exist"):
            runner.compose_deck(self.tb, self.pdk, self.point("sf_min_max"), lib_dir=self.lib_dir)

    def test_run_point_writes_the_library_and_retains_it_with_the_deck(self):
        deck_text = []

        def fake_ngspice(argv, **kwargs):
            deck_text.append(Path(argv[2]).read_text())
            return subprocess.CompletedProcess(argv, 0, "m_v = 1.0\n", "")

        evidence = self.tmp / "evidence"
        with (
            patch.object(runner, "NGSPICE", "fake-ngspice"),
            patch.object(runner.subprocess, "run", side_effect=fake_ngspice),
        ):
            result = runner.run_point(
                self.tb, self.pdk, self.point("sf_min_max"), self.tmp / "work", log_dir=evidence
            )
        self.assertEqual(result.status, "ok", result.message)
        self.assertEqual(
            deck_text,
            [
                runner.compose_deck(
                    self.tb, self.pdk, self.point("sf_min_max"), lib_dir=self.tmp / "work"
                )
            ],
        )
        self.assertIn(".lib sf_min_max", (self.tmp / "work" / "sky130_joint.lib.spice").read_text())
        self.assertEqual(
            sorted(p.name for p in evidence.iterdir()),
            ["sf_min_max_25c_1.80v.log", "sf_min_max_25c_1.80v.spice", "sky130_joint.lib.spice"],
        )
        self.assertEqual(
            result.as_dict(pdk=self.pdk)["corner_libraries"], ["sky130_joint.lib.spice"]
        )
        self.assertEqual(result.as_dict()["corner_libraries"], ["sky130_joint.lib.spice"])


class RecordTests(_DeckBase):
    def test_the_record_names_each_corner_s_library(self):
        points = [self.point(name) for name in ("tt", "sf_min_max")]
        results = [
            runner.PointResult(point=p, status="ok", measurements={"v": 1.0}) for p in points
        ]
        record = report.build_record(
            self.tb, self.pdk, points, results, "ngspice-47", self.tmp, "id", "t", 0.0
        )
        self.assertEqual(
            [(c["name"], c["libraries"]) for c in record["grid"]["corners"]],
            [("tt", [MODEL_LIB_REL]), ("sf_min_max", ["sky130_joint.lib.spice"])],
        )
        self.assertEqual(
            [p["corner_libraries"] for p in record["points"]],
            [[MODEL_LIB_REL], ["sky130_joint.lib.spice"]],
        )
        self.assertEqual(
            self.point("tt").as_dict(pdk=self.pdk)["corner_libraries"], [MODEL_LIB_REL]
        )


class RegistrationTests(unittest.TestCase):
    def test_register_corner_with_a_composed_library_and_sabotage(self):
        library = CornerLibrary("x.lib.spice", plain("x"))
        name = "test-composed-x"
        try:
            register_corner(name, (name,), "d", sets=("test-set",), libraries=(library,))
            corner = corners.resolve_corners(["test-set"])[0]
            self.assertEqual(corner.libraries, (library,))
            self.assertEqual(corners.CORNER_SETS["test-set"], (name,))
            sabotaged = corners.sabotage([corner])[0]
            self.assertEqual(sabotaged.name, name)
            self.assertEqual(sabotaged.sections, ("tt",))
            self.assertEqual(sabotaged.libraries, ())
            self.assertEqual(
                sabotaged.library_paths(Pdk("x", Path("/p"), "v", "t", "m.spice")),
                [Path("/p/m.spice")],
            )
        finally:
            corners.CORNERS.pop(name, None)
            corners.CORNER_SETS.pop("test-set", None)
