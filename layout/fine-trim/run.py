"""Generate the fine-trim cell, verify it and measure its switched capacitance."""

from __future__ import annotations

import argparse
import json
import math
import platform
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from string import Template

from geometry import cell

HERE = Path(__file__).resolve().parent
LAYOUT = HERE.parent
SIM = LAYOUT.parent / "sim"
sys.path[:0] = [str(LAYOUT), str(SIM)]
from toolchain_pin import PinError, check_installed
from harness import toolchain
from harness.noisebench import run_ngspice
from harness.pdk import find_pdk
from harness.runner import ngspice_version

BENCH = SIM / "fine-trim"
REFERENCE = HERE / "reference.spice"
PINS = ["CAP", "T0B", "TRIM0", "VDD", "VSS"]


def draw(path: Path, width: float) -> None:
    subprocess.run(
        ["klt", "draw", "--params", json.dumps(cell(width)), "--cell-name", "fine_trim", "-o", path],
        check=True,
    )


def report(work: Path, name: str, *args) -> dict:
    path = work / (name + ".json")
    with path.open("w") as output:
        proc = subprocess.run(["klt", *args, "--format", "json"], cwd=work, stdout=output)
    if proc.returncode:
        raise RuntimeError(f"klt {args[0]} exited {proc.returncode}. See {path}")
    return json.loads(path.read_text())


def verify_and_extract(work: Path, pdk) -> Path:
    gds = work / "fine_trim.gds"
    control = work / "undersized.gds"
    draw(gds, 1.00)
    draw(control, 0.89)
    report(work, "reproduction", "diff", HERE / gds.name, gds)
    # Both decks have to detect the original width on an otherwise identical cell.
    control_args = ["--negative-control", control, "--negative-control-categories"]
    pdk_args = ["--pdk", pdk.variant, "--pdk-root", pdk.path.parent]
    report(work, "curated", "drc", gds, "--deck", "sky130", *pdk_args, *control_args, "capm.width.1")
    native = pdk.path / "libs.tech/klayout/drc/sky130A_mr.drc"
    # Count of distinct .output categories in the pinned native source with these
    # branches enabled (Al stack, no seal ring, no SRAM exclusion).
    drc = report(
        work,
        "native",
        "drc",
        gds,
        "--engine",
        "klayout",
        "--deck-file",
        native,
        "--deck-var",
        "feol=true",
        "--deck-var",
        "beol=true",
        "--deck-var",
        "offgrid=true",
        "--deck-var",
        "floating_met=true",
        "--deck-var",
        "seal=false",
        "--expect-rule-categories",
        "249",
        *control_args,
        "capm.1",
    )
    native_mim = {
        "capm.1",
        "capm.2a",
        "capm.2b",
        "capm.2b_a",
        "capm.3",
        "capm.4",
        "capm.5",
        "capm.11",
    }
    missing = native_mim.difference(drc["coverage"]["rule_categories"])
    if missing:
        raise RuntimeError(f"Native deck omitted MIM categories {sorted(missing)}")
    report(
        work,
        "capm",
        "drc",
        gds,
        "--engine",
        "klayout",
        "--deck-file",
        HERE / "capm.drc",
        "--expect-rule-categories",
        "4",
    )

    lvs = {
        "layout": {"file": gds.name, "deck": "sky130", "declared_pins": PINS},
        "reference": {"netlist": str(REFERENCE), "form": "subckt-call", "deck": "sky130"},
        "options": {
            "anchor_top_level_pins": True,
            "strict_top_level_pin_count": True,
            "compare_parameters": {"sky130_fd_pr__model__cap_mim": ["A", "P"]},
        },
    }
    report(work, "lvs", "lvs", json.dumps(lvs))
    extracted = work / "extracted.spice"
    ext = report(
        work,
        "extraction",
        "extract",
        gds,
        "--deck",
        "sky130",
        *pdk_args,
        "--pins",
        ",".join(PINS),
        "--parasitics",
        "--critical-net-all",
        "--substrate-tie-ohms",
        "0",
        "-o",
        extracted,
    )
    rc = ext["parasitics"]
    if (
        rc["c_count"] < 1
        or rc["r_count"] < 1
        or rc["cc_count"] < 1
        or rc["integrity"]["nets_with_findings"]
    ):
        raise RuntimeError("Expected a connected RC extraction with coupling. See extraction.json")
    # ngspice binds positionally. klt can reorder declared pins when writing SPICE.
    header = re.search(r"^\.subckt\s+fine_trim\s+(.+)$", extracted.read_text(), re.I | re.M)
    if not header or header[1].upper().split() != PINS:
        raise RuntimeError(f"Extracted pin order differs from the bench's {PINS}")
    return extracted


def measure(work: Path, pdk, extracted: Path) -> dict:
    template = Template((BENCH / "capacitance.cir.in").read_text())
    results = {}
    for name, netlist, size in [
        ("schematic_089", REFERENCE, " plate=0.89"),
        ("schematic_drawn", REFERENCE, ""),
        ("extracted", extracted, ""),
    ]:
        caps = {}
        for state, trim, trim_b in [("on", 1.8, 0), ("off", 0, 1.8)]:
            deck = template.substitute(
                LIB=pdk.model_lib, DUT=netlist, SIZE=size, TRIM=trim, TRIM_B=trim_b
            )
            stem = f"{name}_{state}"
            output = run_ngspice(deck, work, stem)
            (work / f"{stem}.log").write_text(output)
            reading = re.search(r"^cap_ff[ \t]*=[ \t]*([0-9.eE+-]+)$", output, re.M)
            if not reading:
                raise ValueError(f"Missing CAP reading in {stem}.log")
            value = float(reading[1])
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"Invalid CAP reading in {stem}.log")
            caps[state] = value
        caps["step"] = caps["on"] - caps["off"]
        results[name] = caps
    return results


def bank_estimates(readings: dict) -> dict:
    """Single-cell scaling at TT. Periods in ns, capacitances in pF, frequencies in MHz."""
    k = 11.9  # ns/pF, design/design-notes.md, Step budget
    weights = 382
    # Existing schematic, all switches off, 20261228-224502-b3d4b9 at default settings.
    original_period = 1000 / 21.3960
    original_off = readings["schematic_089"]["off"]
    estimates = {}
    for name, caps in readings.items():
        unit_pf = caps["step"] / 1000
        delta_period = 2 * k * unit_pf
        bank_period = weights * delta_period
        off_shift_pf = weights * (caps["off"] - original_off) / 1000
        fast_period = original_period + 2 * k * off_shift_pf
        estimates[name] = {
            "one_unit_step_at_16_MHz_kHz": delta_period * 16**2,
            "two_unit_step_at_16_MHz_kHz": 2 * delta_period * 16**2,
            "bank_swing_pF": weights * unit_pf,
            "bank_period_swing_ns": bank_period,
            "projected_code_0_MHz": 1000 / fast_period,
            "projected_code_255_MHz": 1000 / (fast_period + bank_period),
        }
    return estimates


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--draw", type=Path, metavar="GDS", help="only generate the legal cell")
    mode.add_argument("--check", action="store_true", help="only check the klt capability pin")
    args = parser.parse_args()
    check_installed()
    if args.check:
        print("All pinned klt commands are available.")
        return
    if args.draw:
        draw(args.draw, 1.00)
        return

    pdk = find_pdk()
    drifts = toolchain.check(pdk.version, ngspice_version(), platform.python_version())
    if drifts:
        raise RuntimeError(toolchain.format_drifts(drifts))
    build = BENCH / "_build"
    build.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(dir=build, prefix="probe-"))
    print(f"Reports and SPICE decks in {work}", flush=True)
    extracted = verify_and_extract(work, pdk)
    readings = measure(work, pdk, extracted)
    coverage = json.loads((work / "curated.json").read_text())["coverage"]
    results = {
        "capacitance_ff": readings,
        "single_cell_bank_estimates": bank_estimates(readings),
        "curated_rules_skipped": coverage["rules_skipped"],
        "curated_unmodeled_rules": coverage["unmodeled_rules"],
    }
    (work / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    print(f"Capacitance in fF\n{json.dumps(readings, indent=2)}")


if __name__ == "__main__":
    try:
        main()
    except (PinError, RuntimeError, ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
