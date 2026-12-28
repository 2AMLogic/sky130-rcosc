"""BLOCK-SPECIFIC: the R11 noise-on oscillator bench (issue #56).

``python3 -m harness.jitterbench run <unit> --out DIR`` (from ``sim/``, numpy
required) runs one unit of the bench locally -- one ngspice process, one
corner, one code -- and keeps its ``CLK_OUT`` trace under ``DIR``:

- ``noise-on``: the oscillator with every qualified source injected as a
  ``PWL`` current between the device terminals of the stimulus record, at the
  plan's grading solver settings;
- ``noise-off``: the same deck without the sources (NC-5, and the floor);
- ``noise-on-half``: ``noise-on`` with the maximum step halved, same
  stimulus and seed (the Section 7.4 refinement);
- ``noise-off-half``: ``noise-off`` with the maximum step halved; with
  ``noise-off`` it gives the plan's solver term.

``python3 -m harness.jitterbench record DIR`` judges the units under ``DIR``
with :mod:`harness.jitter` and writes the append-only record. The window
reached is whatever the units ran to; the plan's grading window is
``[5, 261]`` us after ``EN``, so a shorter run is recorded as an incomplete
window and R11 stays ``unresolved``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
import time
from pathlib import Path

from . import jitter, noisebench as nb, noisestim as ns, report, toolchain
from .pdk import REPO_ROOT, SIM_DIR, find_pdk
from .runner import ngspice_version

EXPERIMENT = SIM_DIR / "oscillator-jitter"
STIMULUS = SIM_DIR / "noise-stimulus"
UNITS = ("noise-on", "noise-off", "noise-on-half", "noise-off-half")
# added to the plan after qualification: they point at the run, not at the stimulus
RUN_POINTERS = ("stimulus_record", "reached_stop_s", "_reached")
TRACE_FILE = "clk_out.npy"
META_FILE = "unit.json"


# ---- units -------------------------------------------------------------------

def load_stimulus(record_path: Path) -> dict:
    rec = json.loads(record_path.read_text())
    if rec["status"] != ns.PASS:
        raise RuntimeError(f"stimulus record {rec['record_id']} is {rec['status']}")
    return rec


def check_declaration(plan: dict, stimulus: dict) -> None:
    """The live plan must be the one the stimulus record hashed, apart from
    the run pointers."""
    live = {**plan, "jitter": {k: v for k, v in plan["jitter"].items() if k not in RUN_POINTERS}}
    then = {**stimulus["plan"], "jitter": {k: v for k, v in stimulus["plan"]["jitter"].items()
                                           if k not in RUN_POINTERS}}
    if live != then:
        raise RuntimeError(f"plan.json no longer matches the declaration of stimulus record "
                           f"{stimulus['record_id']}")


def sources_from_record(rec: dict, netlist_text: str) -> list[dict]:
    devices = nb.parse_devices(netlist_text)
    out = []
    for row in rec["sources"]:
        dev = devices[row["device"]]
        n_from, n_to = nb.terminals(dev)
        if [n_from, n_to] != row["terminals"]:
            raise RuntimeError(f"{row['device']}: terminals moved since the stimulus record")
        out.append({"name": row["device"], "from": n_from, "to": n_to, "stream": row["stream"],
                    "variances": row["variances_a2"]})
    return out


def trim_sources(code: int, vdd: float) -> str:
    return "".join(f"Vt{i} TRIM{i} 0 {vdd if code >> i & 1 else 0}\n" for i in range(8))


def deck(plan: dict, rec: dict, sources: list[dict], netlist_text: str, pdk, *,
         noise: bool, tmax_s: float, stop_s: float) -> str:
    """The bench deck. The noise-free body is the timing bench's; the sources
    are injected from ``t = 0`` at the generator's sample grid."""
    point, g, solver = plan["point"], plan["generator"], plan["jitter"]["solver"]
    settings = solver["grading"] if math.isclose(tmax_s, solver["grading"]["tmax_s"]) else solver["half_step"]
    lines = [nb.header(pdk, point["temp_c"], point["corner"]),
             f"Vvdd VDD 0 {point['vdd']}\nVvss VSS 0 0\n",
             f"Ven EN 0 PULSE(0 {point['vdd']} 10n 10n 10n 100u 200u)\n",
             trim_sources(point["trim_code"], point["vdd"]),
             f"Cload CLK_OUT 0 {point['load_f']}\n", nb.netlist_body(netlist_text)]
    if noise:
        count = math.ceil(stop_s / g["interval_s"]) + 1
        for s in sources:
            x = ns.composite_samples(g["seed"], s["stream"], s["variances"], g["ratio"], 0, count)
            lines.append(nb.injection_line(s["name"], s["from"], s["to"], x, g["interval_s"]))
    lines += [f".options reltol={settings['reltol']:g} vntol={settings['vntol']:g} chgtol={settings['chgtol']:g}",
              ".control", f"set numdgt={12}", "set wr_singlescale", "save v(clk_out)",
              f"tran 0.05n {stop_s:.12g} 0 {tmax_s:.12g}",
              f"wrdata {TRACE_FILE.replace('.npy', '.dat')} v(clk_out)", ".endc", ".end", ""]
    return "\n".join(lines)


def run_unit(unit: str, out: Path, *, stop_s: float | None = None, timeout_s: float = 7200) -> dict:
    import numpy as np

    if unit not in UNITS:
        raise ValueError(f"unit must be one of {', '.join(UNITS)}, got {unit!r}")
    plan = json.loads((STIMULUS / "plan.json").read_text())
    rec_path = Path(plan["jitter"].get("stimulus_record", ""))
    if not rec_path.is_absolute():
        rec_path = REPO_ROOT / rec_path
    rec = load_stimulus(rec_path)
    netlist_path = REPO_ROOT / plan["dut"]["path"]
    netlist_text = netlist_path.read_text()
    digest = hashlib.sha256(netlist_path.read_bytes()).hexdigest()
    if digest != plan["dut"]["sha256"]:
        raise RuntimeError(f"netlist is {digest}, the plan declares {plan['dut']['sha256']}")
    solver = plan["jitter"]["solver"]
    tmax_s = solver["half_step"]["tmax_s"] if unit.endswith("-half") else solver["grading"]["tmax_s"]
    stop_s = plan["jitter"]["reached_stop_s"] if stop_s is None else stop_s
    sources = sources_from_record(rec, netlist_text)
    pdk = find_pdk()
    spice = ngspice_version()
    drifts = toolchain.check(pdk.version, spice, sys.version.split()[0])
    if drifts:
        raise SystemExit(toolchain.format_drifts(drifts))
    text = deck(plan, rec, sources, netlist_text, pdk, noise=unit.startswith("noise-on"),
                tmax_s=tmax_s, stop_s=stop_s)
    out.mkdir(parents=True, exist_ok=True)
    (out / ".spiceinit").write_text(nb.PERIPHERY)
    (out / "deck.cir").write_text(text)
    deck_sha = hashlib.sha256(text.encode()).hexdigest()
    start = time.monotonic()
    proc = subprocess.run(["ngspice", "-b", "deck.cir"], cwd=out, capture_output=True, text=True,
                          timeout=timeout_s)
    elapsed = time.monotonic() - start
    if proc.returncode:
        raise RuntimeError(f"ngspice {unit} exit {proc.returncode}: {proc.stdout[-2000:]}{proc.stderr[-2000:]}")
    data = np.loadtxt(out / TRACE_FILE.replace(".npy", ".dat"))
    np.save(out / TRACE_FILE, data)
    (out / TRACE_FILE.replace(".npy", ".dat")).unlink()
    meta = {"unit": unit, "noise": unit.startswith("noise-on"), "stop_s": stop_s, "tmax_s": tmax_s,
            "solver": solver["half_step"] if unit.endswith("-half") else solver["grading"],
            "netlist_sha256": digest, "stimulus_record": rec["record_id"],
            "generator_seed": plan["generator"]["seed"], "sources": len(sources),
            "deck_sha256": deck_sha, "deck_bytes": len(text), "samples": int(data.shape[0]),
            "trace_end_s": float(data[-1, 0]), "runtime_s": elapsed, "ngspice": spice,
            "trim_code": plan["point"]["trim_code"]}
    (out / META_FILE).write_text(json.dumps(meta, indent=1) + "\n")
    return meta


# ---- record ------------------------------------------------------------------

def load_unit(path: Path) -> tuple[list[float], list[float], dict]:
    import numpy as np

    data = np.load(path / TRACE_FILE)
    return data[:, 0].tolist(), data[:, 1].tolist(), json.loads((path / META_FILE).read_text())


def cmd_run(args: argparse.Namespace) -> int:
    meta = run_unit(args.unit, args.out, stop_s=args.stop_s, timeout_s=args.timeout_s)
    print(json.dumps({k: meta[k] for k in ("unit", "runtime_s", "samples", "trace_end_s", "deck_bytes")}))
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    units = {}
    for unit in UNITS:
        path = args.directory / unit
        if (path / META_FILE).exists():
            t, v, meta = load_unit(path)
            units[unit] = {"time": t, "value": v, **meta}
    missing = [u for u in UNITS if u not in units]
    plan = json.loads((STIMULUS / "plan.json").read_text())
    stimulus = load_stimulus(args.stimulus_record)
    check_declaration(plan, stimulus)
    rec = jitter.record(plan, stimulus, units, missing=missing)
    rec["stimulus_plan_sha256"] = stimulus["plan_sha256"]
    git = report.git_provenance(REPO_ROOT)
    pdk = find_pdk()
    spice = ngspice_version()
    rec["environment"] = report.environment(pdk, spice, REPO_ROOT, git=git)
    for private in ("user", "host"):
        rec["environment"].pop(private, None)
    rec["record_id"], bundle = report.reserve_record_id(REPO_ROOT, EXPERIMENT, git=git)
    records = EXPERIMENT / "records"
    records.mkdir(parents=True, exist_ok=True)
    body = json.dumps(rec, indent=1, allow_nan=False) + "\n"
    with (records / f"{rec['record_id']}.json").open("x") as fh:
        fh.write(body)
    with (records / f"{rec['record_id']}.md").open("x") as fh:
        fh.write(jitter.render(rec))
    report.finalize_bundle(bundle)
    if bundle.exists() and not any(bundle.iterdir()):
        bundle.rmdir()
    print(f"record {rec['record_id']}: {rec['status']} (R11 {rec['r11_verdict']})")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("unit", choices=UNITS)
    run.add_argument("--out", required=True, type=Path)
    run.add_argument("--stop-s", type=float, default=None)
    run.add_argument("--timeout-s", type=float, default=7200)
    rec = sub.add_parser("record")
    rec.add_argument("directory", type=Path)
    rec.add_argument("--stimulus-record", required=True, type=Path)
    args = ap.parse_args(argv)
    return cmd_run(args) if args.command == "run" else cmd_record(args)


if __name__ == "__main__":
    sys.exit(main())
