"""The ``klt-request --supply`` syntax."""

import unittest

from harness.cli import _supply_axis


class SupplyAxisTest(unittest.TestCase):
    def test_documented_list_form(self):
        self.assertEqual(_supply_axis("vdd=1.62,1.8,1.98"), {"vdd": [1.62, 1.8, 1.98]})

    def test_repeated_name_form(self):
        self.assertEqual(
            _supply_axis("vdd=1.62,vdd=1.8,vdd=1.98"), {"vdd": [1.62, 1.8, 1.98]}
        )

    def test_several_sources(self):
        self.assertEqual(
            _supply_axis("vdd=1.62,1.98, vsrc=0.5,0.7"),
            {"vdd": [1.62, 1.98], "vsrc": [0.5, 0.7]},
        )

    def test_malformed(self):
        for text in ("1.8", "=1.8", "vdd=", "vdd=1.8,", "vdd=1.8,,1.9", "vdd=high"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                _supply_axis(text)


if __name__ == "__main__":
    unittest.main()
