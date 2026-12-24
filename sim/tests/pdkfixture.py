"""A sky130A-shaped PDK tree built at run time from the committed library fixture,
and the synthetic readings and reports the corner-probe tests judge."""

from __future__ import annotations

import re
import shutil
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from pathlib import Path
from unittest.mock import patch

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "sky130.lib.spice"
MODEL_LIB_REL = "libs.tech/combined/sky130.lib.spice"
VERSION = "open_pdks f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7"
REVISION_TOKEN = "f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7"
_INCLUDE = re.compile(r"(?im)^\.(?:inc|include)\s+(\S+)")


def write_pdk(root: Path) -> Path:
    """``<root>/sky130A`` holding the fixture library, an empty file for every
    include any of its sections names, and the pinned ``SOURCES`` line."""
    variant = Path(root) / "sky130A"
    combined = variant / Path(MODEL_LIB_REL).parent
    combined.mkdir(parents=True, exist_ok=True)
    text = FIXTURE.read_text()
    (variant / MODEL_LIB_REL).write_text(text)
    for target in _INCLUDE.findall(text):
        (combined / target).parent.mkdir(parents=True, exist_ok=True)
        (combined / target).touch()
    (variant / "SOURCES").write_text(VERSION + "\n")
    return variant


def pdk_env(variant: Path) -> dict:
    return {"SKY130_PDK_PATH": str(variant)}


def clean_env() -> dict:
    """Environment settings that leave the harness's PDK discovery nothing to
    find on its own: no direct path, no ``PDK_ROOT``/``PDK``."""
    return {"PDK_ROOT": "", "PDK": "", "SKY130_PDK_PATH": ""}


class PdkTestCase(unittest.TestCase):
    """Resolves the fixture PDK through the committed ``sim/pdk.json``."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.variant = write_pdk(self.tmp / "pdk")

    def find_pdk(self):
        from harness.pdk import SIM_DIR, find_pdk

        with patch.dict("os.environ", {**clean_env(), **pdk_env(self.variant)}):
            return find_pdk(SIM_DIR)


def includes_of(section_body: Sequence[str]) -> list:
    from harness.joint_corners import _include_fields, _target

    return [
        _target(fields[1]) for fields in map(_include_fields, section_body) if fields is not None
    ]


def synthetic_readings() -> dict:
    """Deck A readings for all 45 joint corners that a perfect PDK would give:
    every reading a function of the logical axis it follows, so a composed
    corner reads exactly what its named references read."""
    from harness.joint_corners import (
        CAPACITANCE_READINGS,
        CURRENT_READINGS,
        JOINT,
        RESISTANCE_READINGS,
    )

    base = {
        ("rx", "min"): 2751.064,
        ("rx", "nom"): 3226.218,
        ("rx", "max"): 3672.13,
        ("ru", "min"): 3023.319,
        ("ru", "nom"): 3555.283,
        ("ru", "max"): 4087.25,
        ("cx1", "min"): 17.82e-12,
        ("cx1", "nom"): 20.06e-12,
        ("cx1", "max"): 22.4094e-12,
        ("cx2", "min"): 17.82e-12,
        ("cx2", "nom"): 20.06e-12,
        ("cx2", "max"): 22.4094e-12,
        ("idn", "tt"): 32.744e-6,
        ("idn", "ss"): 21.0e-6,
        ("idn", "ff"): 48.0e-6,
        ("idn", "sf"): 52.399e-6,
        ("idn", "fs"): 26.0e-6,
        ("idp", "tt"): 11.342e-6,
        ("idp", "ss"): 7.0e-6,
        ("idp", "ff"): 16.0e-6,
        ("idp", "sf"): 5.217e-6,
        ("idp", "fs"): 14.0e-6,
    }
    out: dict = {}
    for corner in JOINT.values():
        mos, r, c = corner.logical
        out[corner.name] = {
            reading: base[(reading, axis)]
            for reading, axis in [
                *((name, r) for name in RESISTANCE_READINGS),
                *((name, c) for name in CAPACITANCE_READINGS),
                *((name, mos) for name in CURRENT_READINGS),
            ]
        }
    return out


def klt_report(readings: Mapping, staged_inputs: Sequence = (), **corner_fields) -> dict:
    """A ``klt sim`` report shaped like the batch run of the probe request:
    one passing corner per name in ``readings``, each reading reported as
    ``<step>.<reading>`` (``ac`` for the capacitances, ``op`` for the rest),
    and ``staged_inputs`` as ``environment.staged_model_inputs``."""
    corners = []
    for name, values in readings.items():
        measurements = [
            {
                "name": f"{'ac' if reading.startswith('cx') else 'op'}.{reading}",
                "value": value,
                "unit": "",
                "status": "pass",
                "margin": None,
            }
            for reading, value in values.items()
        ]
        corners.append(
            {
                "corner_id": f"{name}/novdd/25C",
                "process": name,
                "supply_v": {},
                "temperature_c": 25,
                "status": "pass",
                "measurements": measurements,
                "steps": [{"name": step, "kind": step, "status": "ok"} for step in ("op", "ac")],
                "artifacts": {"deck": None, "log": None, "raw": None, "waveform": None},
                "diagnostics": [],
                **corner_fields,
            }
        )
    environment = {
        "backend": {"resolved": "batch", "source": "flag", "requested": "batch"},
        "engine": "ngspice",
        "engine_version": "47",
        "engine_build": {
            "version_banner": "**\n** ngspice-47 : Circuit level simulation program\n**\n"
        },
        "remote": {"job_id": "job-1", "region": "us-east-1", "bucket": "secret-bucket"},
    }
    if list(staged_inputs):
        environment["staged_model_inputs"] = list(staged_inputs)
    return {
        "schema_version": 4,
        "status": "pass",
        "corner_count": len(corners),
        "passed": len(corners),
        "failed": 0,
        "errored": 0,
        "inconclusive": 0,
        "corners": corners,
        "environment": environment,
        "provenance": {
            "klt_version": "0.10.11.dev996+gb83f9a0a2bd5",
            "pdk": {"name": "sky130A", "version": VERSION},
        },
    }


def staged_digests(pdk, bench_library_text: str) -> list:
    """``staged_model_inputs`` entries for a batch run that executed ``pdk``'s
    model library and this repository's composed library."""
    import hashlib

    return [
        {
            "name": pdk.model_lib.name,
            "field": "models.lib",
            "kind": "library",
            "sha256": "0" * 64,
            "source_sha256": hashlib.sha256(pdk.model_lib.read_bytes()).hexdigest(),
            "rewritten": True,
        },
        {
            "name": "sky130_joint.lib.spice",
            "field": "corners.process[8].sections[0].lib",
            "kind": "library",
            "sha256": "1" * 64,
            "source_sha256": hashlib.sha256(bench_library_text.encode("utf-8")).hexdigest(),
            "rewritten": True,
        },
    ]
