"""The committed trim bank's code-to-capacitance map, read from the netlist.

R3 needs every adjacent step in one direction and at most 80 kHz. The step
in hertz is `f^2` times the period the step adds, so the bank is checked
here for the structure that bounds it: one unit a step to code 128, one
unit across the boundary and two units above it, with every switched branch
the same unit.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NETLIST = ROOT / "design/rcosc.spice"
CODES = 256
UNIT_AREA_UM2 = 0.89 * 0.89
MIM_AREA_TOL_UM2 = 1e-6


def branch_area(name):
    """MIM area in um^2 of capacitor `name` (W x L x MF), or None."""
    match = re.search(
        rf"^XC_{name} \S+ VSS sky130_fd_pr__cap_mim_m3_1 W=(\S+) L=(\S+) MF=(\d+)",
        NETLIST.read_text(), re.M)
    if not match:
        return None
    return float(match[1]) * float(match[2]) * int(match[3])


def gate_mult(name):
    """Transmission gate `name`'s device multiplicity on CAP, or None."""
    text = NETLIST.read_text()
    match = re.search(
        rf"^XM_{name}_n CAP \S+ \S+ VSS sky130_fd_pr__nfet_01v8[^\n]*\n(?:\+[^\n]*\n)?", text, re.M)
    if not match:
        return None
    mult = re.search(r"mult=(\d+)", match.group(0))
    return int(mult[1]) if mult else 1


def units(code):
    """Switched units on CAP at `code`, from the netlist's own branches."""
    total = 0
    for bit in range(7):
        if code >> bit & 1:
            total += gate_mult(f"tg_f{bit}") * branch_area(f"f{bit}") / (2 ** bit * UNIT_AREA_UM2)
            if code >> 7 & 1:
                total += gate_mult(f"tg_d{bit}") * branch_area(f"d{bit}") / (2 ** bit * UNIT_AREA_UM2)
    if code >> 7 & 1:
        total += gate_mult("tg_rng") * (branch_area("rng_f") + branch_area("rng_c")) / (128 * UNIT_AREA_UM2)
    return total


class TrimBankNetlistTest(unittest.TestCase):
    def test_every_switched_branch_is_one_unit_per_gate_multiplicity(self):
        for bit in range(7):
            with self.subTest(bit=bit):
                self.assertEqual(gate_mult(f"tg_f{bit}"), 2 ** bit)
                self.assertEqual(gate_mult(f"tg_d{bit}"), 2 ** bit)
                for branch in (f"f{bit}", f"d{bit}"):
                    self.assertAlmostEqual(branch_area(branch), 2 ** bit * UNIT_AREA_UM2, delta=MIM_AREA_TOL_UM2)
        self.assertEqual(gate_mult("tg_rng"), 128)
        self.assertAlmostEqual(branch_area("rng_f") + branch_area("rng_c"), 128 * UNIT_AREA_UM2, delta=MIM_AREA_TOL_UM2)

    def test_the_step_is_one_unit_to_128_and_two_above(self):
        swept = [units(code) for code in range(CODES)]
        steps = [b - a for a, b in zip(swept, swept[1:])]
        self.assertEqual(swept[0], 0)
        self.assertEqual(swept[127], 127)
        self.assertEqual(swept[128], 128)
        self.assertEqual(swept[255], 382)
        self.assertEqual(set(steps[:128]), {1})
        self.assertEqual(set(steps[128:]), {2})


if __name__ == "__main__":
    unittest.main()
