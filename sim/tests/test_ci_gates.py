"""The CI gates that are not harness modules: the reuse lock checker and the workflow wiring."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECKER = REPO_ROOT / "scripts" / "reuse-check.py"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def run_checker(repo_dir):
    return subprocess.run(
        [sys.executable, str(CHECKER), str(repo_dir)], capture_output=True, text=True
    )


def vendored_lock(root: Path, local: str, content: bytes, **override) -> None:
    entry = {
        "from": "example/upstream",
        "commit": "0" * 40,
        "mode": "vendored",
        "files": [
            {"upstream": "a.txt", "local": local, "sha256": hashlib.sha256(content).hexdigest()}
        ],
    }
    entry.update(override)
    (root / local).write_bytes(content)
    (root / "reuse.lock.json").write_text(json.dumps({"schema": 1, "imports": [entry]}))


def workflow_triggers(text: str) -> list[str]:
    lines = text.splitlines()
    keys = []
    for line in lines[lines.index("on:") + 1 :]:
        if line and not line.startswith(" "):
            break
        match = re.match(r"  ([A-Za-z_]+):", line)
        if match:
            keys.append(match.group(1))
    return keys


class ReuseLockTests(unittest.TestCase):
    def test_committed_lock_passes(self):
        completed = run_checker(REPO_ROOT)
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_an_edited_vendored_file_fails_its_stamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vendored_lock(root, "copy.txt", b"original\n")
            self.assertEqual(run_checker(root).returncode, 0)
            (root / "copy.txt").write_bytes(b"edited\n")
            completed = run_checker(root)
            self.assertEqual(completed.returncode, 1)
            self.assertIn("no longer matches its stamp", completed.stderr)

    def test_an_import_that_pins_no_bytes_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vendored_lock(root, "copy.txt", b"original\n", files=[])
            completed = run_checker(root)
            self.assertEqual(completed.returncode, 1)
            self.assertIn("pins nothing", completed.stderr)

    def test_a_missing_lock_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            completed = run_checker(tmp)
            self.assertEqual(completed.returncode, 1)
            self.assertIn("reuse.lock.json not found", completed.stderr)

    def test_a_lone_copy_of_the_checker_has_no_fleet_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            lone = Path(tmp) / CHECKER.name
            shutil.copy(CHECKER, lone)
            helped = subprocess.run(
                [sys.executable, str(lone), "--help"],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(helped.returncode, 0, helped.stderr)
            for option in ("--fleet", "--manifest", "--root", "--require-pins"):
                self.assertNotIn(option, helped.stdout)
            for args in (["--fleet"], ["--fleet", "--manifest", "/dev/null"]):
                with self.subTest(args=args):
                    rejected = subprocess.run(
                        [sys.executable, str(lone), *args],
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(rejected.returncode, 2, rejected.stderr)
                    self.assertNotIn("Traceback", rejected.stderr)


class CiWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text()
        self.scripts = json.loads((REPO_ROOT / "package.json").read_text())["scripts"]

    def test_workflow_runs_on_pull_requests_merge_groups_and_pushes_to_main(self):
        self.assertEqual(workflow_triggers(self.text), ["pull_request", "merge_group", "push"])
        self.assertRegex(self.text, r"(?m)^    branches: \[main\]$")

    def test_workflow_runs_the_check_ci_entry_point(self):
        self.assertIn("npm run check:ci", self.text)
        self.assertNotIn("unittest", self.text)

    def test_check_ci_runs_the_tests_reuse_lock_and_layout_pin(self):
        self.assertEqual(
            self.scripts["check:ci"],
            "npm run test && npm run check:reuse && npm run check:layout-pin",
        )
        self.assertIn("sim/tests", self.scripts["test"])
        self.assertIn("scripts/reuse-check.py", self.scripts["check:reuse"])
        self.assertIn("layout/toolchain_pin.py", self.scripts["check:layout-pin"])
