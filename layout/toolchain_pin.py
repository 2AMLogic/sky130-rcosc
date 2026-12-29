"""Static validation of ``layout/toolchain.json`` -- the klt / klayout pin.

Reads the committed pin and checks, without running DRC or ``klt`` and
without the network, that it is complete and self-consistent: every
documented field is present and well-typed, the required-command list is
nonempty, the install URL is a VCS URL pinned to a full commit SHA rather
than a floating branch, and that SHA equals the recorded last-verified
commit. This is the one shared implementation the ``layout/`` runners
import (``load_pin`` / ``validate_pin``) so their checks cannot drift apart.

    python3 layout/toolchain_pin.py [PATH]

Exit 0 when the pin is valid, 1 otherwise, naming every problem.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

PIN_PATH = Path(__file__).resolve().parent / "toolchain.json"
REQUIRED_FIELDS = (
    "klt_install",
    "klt_required_commands",
    "klt_last_verified_commit",
    "klayout_package_min",
)
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
VCS_PIN_RE = re.compile(r"@[0-9a-f]{40}$")


class PinError(ValueError):
    """The pin file cannot be read as a JSON object."""


def load_pin(path: Path | str = PIN_PATH) -> dict:
    """The pin file as a dictionary; :class:`PinError` if unreadable or not an object."""
    path = Path(path)
    try:
        text = path.read_text()
    except OSError as exc:
        raise PinError(f"{path}: cannot be read: {exc}") from exc
    try:
        pin = json.loads(text)
    except ValueError as exc:
        raise PinError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(pin, dict):
        raise PinError(f"{path} must contain a JSON object")
    return pin


def install_commit(url: str) -> str | None:
    """The commit SHA ``url`` is pinned to, or ``None`` when it is not."""
    match = VCS_PIN_RE.search(url)
    return match.group(0)[1:] if match else None


def _text(pin: dict, field: str, problems: list[str], source: str) -> str | None:
    value = pin.get(field)
    if not isinstance(value, str) or not value.strip():
        problems.append(
            f"{source}: field '{field}' is required and must be a nonblank string, got {value!r}"
        )
        return None
    return value


def validate_pin(pin: dict, source: str = "layout/toolchain.json") -> list[str]:
    """Every problem with ``pin``; empty when it is complete and self-consistent."""
    problems: list[str] = []
    install = _text(pin, "klt_install", problems, source)
    sha = install_commit(install) if install is not None else None
    if install is not None and sha is None:
        problems.append(
            f"{source}: field 'klt_install' must be a VCS URL pinned with @<40-hex commit sha>, "
            f"never a floating branch reference, got {install!r}"
        )
    commands = pin.get("klt_required_commands")
    if (
        not isinstance(commands, list)
        or not commands
        or not all(isinstance(c, str) and c.strip() for c in commands)
    ):
        problems.append(
            f"{source}: field 'klt_required_commands' must be a nonempty list of nonblank "
            f"strings, got {commands!r}"
        )
    recorded = _text(pin, "klt_last_verified_commit", problems, source)
    if recorded is not None and not COMMIT_RE.match(recorded):
        problems.append(
            f"{source}: field 'klt_last_verified_commit' must be a full 40-hex "
            f"commit sha, got {recorded!r}"
        )
        recorded = None
    if sha is not None and recorded is not None and sha != recorded:
        problems.append(
            f"{source}: klt_install pins {sha} but klt_last_verified_commit records {recorded}; "
            f"update both together and re-verify"
        )
    _text(pin, "klayout_package_min", problems, source)
    return problems


def check_file(path: Path | str = PIN_PATH) -> list[str]:
    """Every problem with the pin file at ``path``, read errors included."""
    path = Path(path)
    try:
        pin = load_pin(path)
    except PinError as exc:
        return [str(exc)]
    return validate_pin(pin, str(path))


def check_installed() -> None:
    """Require the pinned commands on PATH before a layout runner writes anything."""
    pin = load_pin()
    problems = validate_pin(pin)
    if problems:
        raise PinError("\n".join(problems))
    install = f"uv tool install '{pin['klt_install']}'"
    try:
        help_text = subprocess.check_output(["klt", "--help"], text=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise PinError(f"Cannot read klt --help. Install with {install}") from exc
    available = set(re.findall(r"^    ([a-z][a-z0-9-]*)[ \n]", help_text, re.MULTILINE))
    missing = sorted(set(pin["klt_required_commands"]) - available)
    if missing:
        raise PinError(f"klt lacks {', '.join(missing)}. Install with {install}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Statically validate layout/toolchain.json.")
    parser.add_argument("path", nargs="?", default=str(PIN_PATH), help="pin file to check")
    args = parser.parse_args(argv)
    problems = check_file(args.path)
    for problem in problems:
        print(f"ERROR: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"OK: {args.path} is a complete, self-consistent klt / klayout pin")
    return 0


if __name__ == "__main__":
    sys.exit(main())
