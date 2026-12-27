"""The generated schematic stays netlistable record by record."""

import importlib.util
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GENERATOR = ROOT / "design" / "gen_rcosc.py"
SCHEMATIC = ROOT / "design" / "rcosc.sch"

# xschem reads a text record's numbers past the closing brace of its string
# and, finding none, on into the next line's record; `klt netlist` then
# refuses the schematic. The record carries them all on its own line.
TEXT_RECORD = re.compile(r"^T \{.*\} (?:-?\S+ ){6,}\{.*\}$")


def load_generator():
    spec = importlib.util.spec_from_file_location("gen_rcosc", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class SchematicRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gen = load_generator()
        cls.built = cls.gen.build(cls.gen.SIZING)

    def test_the_committed_schematic_is_the_generator_s_output(self):
        self.assertEqual(SCHEMATIC.read_text(), self.built)

    def test_every_text_record_carries_its_numbers_on_its_own_line(self):
        records = [line for line in self.built.splitlines() if line.startswith("T ")]
        self.assertTrue(records)
        for record in records:
            with self.subTest(record=record[:60]):
                self.assertRegex(record, TEXT_RECORD)


if __name__ == "__main__":
    unittest.main()
