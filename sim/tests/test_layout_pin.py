"""Static validation of the committed layout toolchain pin."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO_ROOT / "layout" / "toolchain_pin.py"
PIN_PATH = REPO_ROOT / "layout" / "toolchain.json"
PINNED_SHA = "c3e630d28f19e0f309e8fe6709daf90b8f1cb6c2"
INSTALL = f"git+https://github.com/2AMLogic/klayout-tools@{PINNED_SHA}"
MISSING = object()


def load_module():
    spec = importlib.util.spec_from_file_location("toolchain_pin", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


toolchain_pin = load_module()


def pin(**changes) -> dict:
    doc = {k: v for k, v in json.loads(PIN_PATH.read_text()).items() if k != "_comment"}
    for key, value in changes.items():
        if value is MISSING:
            doc.pop(key, None)
        else:
            doc[key] = value
    return doc


class PinValidationTests(unittest.TestCase):
    def test_committed_pin_passes_static_validation(self):
        self.assertEqual(toolchain_pin.check_file(PIN_PATH), [])

    def test_runner_checks_subcommands_in_the_help_listing(self):
        listing = "    draw     write a cell\n    drc      run rules\n"
        required = pin(klt_required_commands=["draw", "drc", "lvs"])
        with mock.patch.object(toolchain_pin, "load_pin", return_value=required), mock.patch.object(
            toolchain_pin.subprocess, "check_output"
        ) as help_command:
            help_command.return_value = listing + "Use lvs for comparison.\n"
            with self.assertRaises(toolchain_pin.PinError) as caught:
                toolchain_pin.check_installed()
            self.assertIn("lacks lvs", str(caught.exception))
            self.assertIn(INSTALL, str(caught.exception))
            help_command.return_value = listing + "    lvs      compare netlists\n"
            toolchain_pin.check_installed()

    def test_every_documented_field_is_required(self):
        documented = tuple(sorted(k for k in pin()))
        self.assertEqual(tuple(sorted(toolchain_pin.REQUIRED_FIELDS)), documented)
        for field in toolchain_pin.REQUIRED_FIELDS:
            with self.subTest(field=field):
                problems = toolchain_pin.validate_pin(pin(**{field: MISSING}), "pin")
                self.assertEqual(len(problems), 1, problems)
                self.assertIn("pin: ", problems[0])
                self.assertIn(field, problems[0])

    def test_command_list_must_be_nonempty_and_blank_free(self):
        for commands in ([], ["drc", "  "], "drc", ["drc", 3]):
            with self.subTest(commands=commands):
                problems = toolchain_pin.validate_pin(pin(klt_required_commands=commands), "pin")
                self.assertEqual(len(problems), 1, problems)
                self.assertIn("klt_required_commands", problems[0])

    def test_install_sha_must_agree_with_the_recorded_sha(self):
        problems = toolchain_pin.validate_pin(pin(klt_last_verified_commit="0" * 40), "pin")
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(PINNED_SHA, problems[0])
        self.assertIn("0" * 40, problems[0])
        moved = "a" * 40
        consistent = pin(
            klt_install=f"git+https://github.com/2AMLogic/klayout-tools@{moved}",
            klt_last_verified_commit=moved,
        )
        self.assertEqual(toolchain_pin.validate_pin(consistent, "pin"), [])

    def test_install_must_pin_a_full_commit_sha(self):
        for install in (
            "git+https://github.com/2AMLogic/klayout-tools@main",
            "git+https://github.com/2AMLogic/klayout-tools",
            f"git+https://github.com/2AMLogic/klayout-tools@{PINNED_SHA[:39]}",
            "",
            None,
        ):
            with self.subTest(install=install):
                problems = toolchain_pin.validate_pin(pin(klt_install=install), "pin")
                self.assertEqual(len(problems), 1, problems)
                self.assertIn("klt_install", problems[0])

    def test_recorded_sha_and_package_floor_are_type_checked(self):
        for field, value in (
            ("klt_last_verified_commit", "not-a-sha"),
            ("klt_last_verified_commit", 42),
            ("klayout_package_min", " "),
            ("klayout_package_min", ["klayout"]),
        ):
            with self.subTest(field=field, value=value):
                problems = toolchain_pin.validate_pin(pin(**{field: value}), "pin")
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(field, problems[0])

    def test_a_file_that_is_not_a_json_object_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            for text in ("[]", "{not json", ""):
                path = Path(tmp) / "toolchain.json"
                path.write_text(text)
                with self.subTest(text=text), self.assertRaises(toolchain_pin.PinError):
                    toolchain_pin.load_pin(path)


class PinCliTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(MODULE_PATH), *args], capture_output=True, text=True
        )

    def test_cli_accepts_the_committed_pin(self):
        completed = self.run_cli(str(PIN_PATH))
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("layout/toolchain.json", completed.stdout)

    def test_cli_fails_and_names_the_offending_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "toolchain.json"
            path.write_text(json.dumps(pin(klt_required_commands=[])))
            completed = self.run_cli(str(path))
            self.assertEqual(completed.returncode, 1)
            self.assertIn("klt_required_commands", completed.stderr)

    def test_cli_refuses_a_missing_pin_file(self):
        completed = self.run_cli("/nonexistent/layout/toolchain.json")
        self.assertEqual(completed.returncode, 1)
        self.assertIn("/nonexistent/layout/toolchain.json", completed.stderr)
