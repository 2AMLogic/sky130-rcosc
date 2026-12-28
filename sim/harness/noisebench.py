"""BLOCK-SPECIFIC: derive and qualify the R11 noise stimulus (issue #31).

``python3 -m harness.noisebench`` (from ``sim/``, numpy required) reads
``noise-stimulus/plan.json`` and then:

1. runs the noise-free oscillator once and takes each included device's
   terminal voltages over whole output periods;
2. runs ngspice ``.noise`` on each device alone at every distinct bias of that
   cycle, and takes the per-mechanism maxima as the stationary bound;
3. fits the generator stages to each bound;
4. checks in ngspice that all sources, injected together into linear loads,
   reproduce the generator's samples;
5. grades density and pairwise coherency, runs the two controls, and writes
   one record.

All ngspice runs are single local units. This does not run the oscillator
with noise and does not grade R11.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from . import noisestim as ns
from . import report, toolchain
from .pdk import REPO_ROOT, SIM_DIR, find_pdk
from .runner import ngspice_version

EXPERIMENT = SIM_DIR / "noise-stimulus"
PERIPHERY = "set ngbehavior=hsa\nset skywaterpdk\nset num_threads=1\n"
NOISE_FIT_HZ = (1.0, 10.0)


# ---- netlist ---------------------------------------------------------------

def parse_devices(text: str) -> dict[str, dict]:
    """``name -> {nodes, rest}`` for every M, R and C subcircuit instance."""
    joined: list[str] = []
    for line in text.splitlines():
        if line.startswith("+") and joined:
            joined[-1] += " " + line[1:].strip()
        else:
            joined.append(line.strip())
    out = {}
    for line in joined:
        if not line.startswith(("XM", "XR", "XC")):
            continue
        fields = line.split()
        count = {"M": 4, "R": 3, "C": 2}[fields[0][1]]
        out[fields[0]] = {"kind": fields[0][1], "nodes": fields[1:1 + count],
                          "rest": fields[1 + count:]}
    return out


def netlist_body(text: str) -> str:
    return "\n".join(l for l in text.splitlines()
                     if l.strip().lower() not in (".end", ".ends"))


def inventory(devices: dict, included: dict, trim_code: int = 125) -> tuple[list[str], dict[str, list[str]]]:
    """The included device names, and every other device by reason."""
    names = [n for group in included.values() for n in group]
    gates = [group for group in included if group.startswith("conducting trim gates")]
    for group in gates:
        declared = re.search(r"code (\d+)$", group)
        if declared and int(declared.group(1)) != trim_code:
            raise ValueError(f"plan inventory: {group!r} against trim code {trim_code}")
    missing = [n for n in names if n not in devices]
    if missing or len(set(names)) != len(names):
        raise ValueError(f"plan inventory: missing {missing} or duplicated names")
    left: dict[str, list[str]] = {}
    for name, dev in devices.items():
        if name in names:
            continue
        if dev["kind"] == "C":
            reason = "capacitor: the model has no noise source"
        elif dev["kind"] == "R":
            reason = "resistor"
        elif "keep" in name or name.endswith("_off"):
            reason = "keeper or disable clamp, off while EN is high"
        elif name.startswith("XM_enb"):
            reason = "EN inverter, static; drives the header switch gates"
        elif name.startswith("XM_tg"):
            reason = f"trim transmission gate that is off at code {trim_code}"
        elif name.startswith("XM_t"):
            reason = "trim select logic, static at a held code"
        else:
            reason = "other"
        left.setdefault(reason, []).append(name)
    return names, left


def terminals(dev: dict) -> tuple[str, str]:
    """Injection terminals: drain -> source, or resistor end to end."""
    return (dev["nodes"][0], dev["nodes"][2 if dev["kind"] == "M" else 1])


# ---- ngspice ---------------------------------------------------------------

def run_ngspice(deck: str, work: Path, name: str, timeout: float = 1800) -> str:
    (work / ".spiceinit").write_text(PERIPHERY)
    path = work / f"{name}.cir"
    path.write_text(deck)
    proc = subprocess.run(["ngspice", "-b", path.name], cwd=work, capture_output=True,
                          text=True, timeout=timeout)
    if proc.returncode:
        raise RuntimeError(f"ngspice {name} exit {proc.returncode}: {proc.stdout[-2000:]}"
                           f"{proc.stderr[-2000:]}")
    return proc.stdout


def header(pdk, temp: float, corner: str) -> str:
    return f'* noise stimulus\n.lib "{pdk.model_lib}" {corner}\n.temp {temp}\n'


def bias_cycle(plan: dict, netlist: str, nodes: list[str], pdk, work: Path):
    """Node voltages over whole output periods of the noise-free oscillator."""
    p, b = plan["point"], plan["bias"]
    stop = b["settle_s"] + 0.2e-6
    trims = "".join(f"Vt{i} TRIM{i} 0 {p['vdd'] if p['trim_code'] >> i & 1 else 0}\n"
                    for i in range(8))
    wanted = sorted({n.lower() for n in nodes if n != "0"} | {"clk_out"})
    deck = (header(pdk, p["temp_c"], p["corner"])
            + f"Vvdd VDD 0 {p['vdd']}\nVvss VSS 0 0\n"
            + f"Ven EN 0 PULSE(0 {p['vdd']} 10n 10n 10n 100u 200u)\n" + trims
            + f"Cload CLK_OUT 0 {p['load_f']}\n" + netlist_body(netlist) + "\n"
            + ".control\nset numdgt=10\nset wr_singlescale\n"
            + "save " + " ".join(f"v({n})" for n in wanted) + "\n"
            + f"tran {b['tran_step_s']} {stop} 0 {b['tran_step_s']}\n"
            + "wrdata cycle.dat " + " ".join(f"v({n})" for n in wanted) + "\n.endc\n.end\n")
    run_ngspice(deck, work, "cycle")
    rows = [[float(x) for x in line.split()] for line in (work / "cycle.dat").open()]
    clk = wanted.index("clk_out") + 1
    half = p["vdd"] / 2
    rises = [i for i in range(1, len(rows))
             if rows[i - 1][clk] < half <= rows[i][clk] and rows[i][0] >= b["settle_s"]]
    if len(rises) <= b["output_periods"]:
        raise RuntimeError("the oscillator did not complete the cycle window")
    window = rows[rises[0] - 1:rises[b["output_periods"]] + 1]
    period = (rows[rises[b["output_periods"]]][0] - rows[rises[0]][0]) / b["output_periods"]
    volts = {n: [r[i + 1] for r in window] for i, n in enumerate(wanted)}
    volts["0"] = [0.0] * len(window)
    return [r[0] for r in window], volts, period


def bias_cells(dev: dict, times: list, volts: dict, grid: float) -> dict[tuple, float]:
    """Distinct quantised biases along the trajectory, with the time spent at each.

    MOSFETs are reduced to (vd, vg, vb) relative to the source. The trajectory
    is linearly densified so no terminal moves more than ``grid`` per step.
    """
    traces = [volts[n.lower()] for n in dev["nodes"]]
    if dev["kind"] == "M":
        d, g, s, b = traces
        traces = [[x - y for x, y in zip(t, s)] for t in (d, g, b)]
    cells: dict[tuple, float] = {}
    for i in range(len(times) - 1):
        a = [t[i] for t in traces]
        z = [t[i + 1] for t in traces]
        steps = max(1, math.ceil(max(abs(y - x) for x, y in zip(a, z)) / grid))
        dt = (times[i + 1] - times[i]) / steps
        for k in range(steps + 1):  # both solver points, so extremes are kept
            f = k / steps
            key = tuple(round((x + f * (y - x)) / grid) for x, y in zip(a, z))
            cells[key] = cells.get(key, 0.0) + (dt / 2 if k in (0, steps) else dt)
    return {tuple(c * grid for c in k): t for k, t in cells.items()}


def noise_deck(dev: dict, points: list[tuple], plan: dict, pdk) -> str:
    """One device between voltage sources; its current noise at each bias."""
    p = plan["point"]
    rest = " ".join(dev["rest"])
    if dev["kind"] == "M":
        model = next(f for f in dev["rest"] if f.startswith("sky130_fd_pr__"))
        flicker = [f"onoise.m.xdut.m{model}.1overf"]
        circuit = (f"Vd d 0 0\nVg g 0 0 AC 1\nVs s 0 0\nVb b 0 0\nXDUT d g s b {rest}\n")
        names = ("vd", "vg", "vb")
    else:
        flicker = ["onoise_r.xdut.rbody_1overf", "onoise_r.xdut.rhead_1overf"]
        circuit = (f"Vd d 0 0\nVg g 0 0 AC 1\nVb b 0 0\nXDUT d g b {rest}\n")
        names = ("vd", "vg", "vb")
    lo, hi = NOISE_FIT_HZ
    lines = [header(pdk, p["temp_c"], p["corner"]) + circuit + "H1 out 0 Vd 1",
             ".control", "set numdgt=12", "set sqrnoise"]
    for point in points:
        lines += [f"alter {n} dc = {v:.6g}" for n, v in zip(names, point)]
        lines += [f"noise v(out) Vg dec 1 {lo:g} {hi:g} 1", "setplot previous",
                  "let fl = " + " + ".join(flicker),
                  # subtract inside ngspice: echo prints six digits, and the
                  # thermal part can be 1e-6 of the total at 1 Hz
                  "let w = onoise_spectrum[0] - fl[0]", "let c = fl[0]", "let e = fl[1]",
                  "echo NOISE $&w $&c $&e",
                  "destroy all"]
    lines += [".endc", ".end", ""]
    return "\n".join(lines)


def characterize(dev: dict, cells: dict, plan: dict, pdk, work: Path, name: str) -> dict:
    """Thermal and flicker bounds (and time means) over the bias cells."""
    points = sorted(cells)
    out = run_ngspice(noise_deck(dev, points, plan, pdk), work, name)
    rows = [[float(x) for x in l.split()[1:]] for l in out.splitlines()
            if l.startswith("NOISE ")]
    if len(rows) != len(points) or any(len(r) != 3 for r in rows):
        raise RuntimeError(f"{name}: {len(rows)} noise results for {len(points)} biases")
    white = [max(0.0, r[0]) for r in rows]
    flick = [r[1] for r in rows]
    top = max(range(len(rows)), key=lambda i: flick[i])
    lo, hi = NOISE_FIT_HZ
    exps = [math.log(r[1] / r[2]) / math.log(hi / lo) for r in rows
            if r[2] > 0 and r[1] > 1e-6 * flick[top]]
    ef = max(exps) if exps else 1.0
    if exps and ef - min(exps) > 0.01:
        raise RuntimeError(f"{name}: flicker exponent varies with bias {min(exps)}..{ef}")
    total_time = sum(cells.values())
    return {
        "white": max(white),
        "flicker": flick[top],
        "ef": ef,
        "white_mean": sum(w * cells[p] for w, p in zip(white, points)) / total_time,
        "flicker_mean": sum(f * cells[p] for f, p in zip(flick, points)) / total_time,
        "bias_points": len(points),
        "bias_at_white_max": list(points[max(range(len(rows)), key=lambda i: white[i])]),
        "bias_at_flicker_max": list(points[top]),
    }


def injection_line(name: str, n_from: str, n_to: str, samples, interval: float) -> str:
    """The source element, ``samples[0]`` at t = 0. Positive current
    flows from ``n_from`` through the source to ``n_to``."""
    pairs = [f"{k * interval:.12g} {v:.12e}" for k, v in enumerate(samples)]
    body = "\n".join("+ " + " ".join(pairs[i:i + 4]) for i in range(0, len(pairs), 4))
    return f"I_{name} {n_from} {n_to} PWL(\n{body})"


def linear_load_deck(sources: list, plan: dict, start: int, count: int):
    """Every source at once, each into its own 1 ohm load."""
    g = plan["generator"]
    expected, lines, nodes = [], ["* linear load"], []
    for i, s in enumerate(sources):
        x = ns.composite_samples(g["seed"], s.stream, s.variances, g["ratio"], start, count)
        expected.append(x * s.gain)
        lines.append(injection_line(s.name, "0", f"n{i}", x * s.gain, g["interval_s"]))
        lines.append(f"R{i} n{i} 0 1")
        nodes.append(f"v(n{i})")
    step, stop = g["interval_s"], g["interval_s"] * (count - 1)
    lines += [".control", "set numdgt=12", "set wr_singlescale",
              f"tran {step} {stop:.12g} 0 {step}",
              "wrdata load.dat " + " ".join(nodes), ".endc", ".end", ""]
    return "\n".join(lines), expected


def injection_check(sources: list, plan: dict, start: int, work: Path) -> dict:
    """Largest load-voltage error against the generator, relative to each
    source's RMS, at the generator grid times; and a digest of the output."""
    import numpy as np

    count = plan["injection_check"]["samples"]
    step = plan["generator"]["interval_s"]
    deck, expected = linear_load_deck(sources, plan, start, count)
    run_ngspice(deck, work, f"load{start}")
    raw = (work / "load.dat").read_bytes()
    data = np.loadtxt(work / "load.dat")
    time = data[:, 0]
    grid = step * np.arange(1, count - 1)
    error = 0.0
    for i, x in enumerate(expected):
        got = np.interp(grid, time, data[:, i + 1])
        error = max(error, float(np.abs(got - x[1:-1]).max() / np.sqrt(np.mean(x**2))))
    return {"start_sample": start, "samples": count, "sources": len(sources),
            "max_relative_error": error, "output_sha256": hashlib.sha256(raw).hexdigest(),
            "pass": error <= plan["injection_check"]["relative_tolerance"]}


def realization_digest(spec: list, generator: dict, count: int = 4096) -> str:
    """Digest of every source's composite samples, for the replay check."""
    h = hashlib.sha256()
    for stream, variances in spec:
        h.update(ns.composite_samples(generator["seed"], stream, variances,
                                      generator["ratio"], 0, count).astype("<f8").tobytes())
    return h.hexdigest()


def digest_in_new_process(sources: list, generator: dict) -> str:
    payload = json.dumps([[(s.stream, s.variances) for s in sources], generator])
    code = ("import json,sys; from harness.noisebench import realization_digest as d; "
            "a=json.load(sys.stdin); print(d(*a))")
    return subprocess.run([sys.executable, "-c", code], input=payload, cwd=SIM_DIR,
                          capture_output=True, text=True, check=True).stdout.strip()


# ---- campaign --------------------------------------------------------------

def derive(plan: dict, pdk, work: Path, log=print):
    netlist_path = REPO_ROOT / plan["dut"]["path"]
    netlist = netlist_path.read_text()
    digest = hashlib.sha256(netlist_path.read_bytes()).hexdigest()
    if digest != plan["dut"]["sha256"]:
        raise RuntimeError(f"netlist is {digest}, the plan declares {plan['dut']['sha256']}")
    devices = parse_devices(netlist)
    names, left = inventory(devices, plan["included"], plan["point"]["trim_code"])
    nodes = [n for name in names for n in devices[name]["nodes"]]
    times, volts, period = bias_cycle(plan, netlist, nodes, pdk, work)
    log(f"cycle: output period {period * 1e9:.3f} ns, {len(times)} solver points")

    g = plan["generator"]
    intervals = ns.stage_intervals(g["interval_s"], g["ratio"], g["stages"])
    freqs = ns.log_frequencies(*plan["band_hz"], plan["analysis_frequencies_per_octave"])
    dense = ns.log_frequencies(*plan["band_hz"], 4 * plan["analysis_frequencies_per_octave"] + 1)
    refine = set(plan["controls"]["duplicate_pair"]) | {"XM_cmp_h_tail", "XM_cmp_l_in_l",
                                                        "XM_drv_i2_p", "XM_lat_q_nb"}
    sources, table = [], []
    for name in names:
        dev = devices[name]
        bound = characterize(dev, bias_cells(dev, times, volts, plan["bias"]["grid_v"]),
                             plan, pdk, work, name)
        row = {"device": name, "terminals": list(terminals(dev)), "stream": name,
               "seed": g["seed"], **bound}
        if name in refine:
            fine = characterize(dev, bias_cells(dev, times, volts, plan["bias"]["refine_grid_v"]),
                                plan, pdk, work, name + "_fine")
            row["refined"] = {k: fine[k] for k in ("white", "flicker", "bias_points")}
        variances = ns.fit_variances(bound["white"], bound["flicker"], bound["ef"],
                                     intervals, freqs)
        row["variances_a2"] = variances
        row["fit_error"] = ns.fit_error(variances, intervals, bound["white"],
                                        bound["flicker"], bound["ef"], dense)
        table.append(row)
        sources.append(ns.Source(name, name, variances, bound["white"], bound["flicker"],
                                 bound["ef"]))
        log(f"{name}: white {bound['white']:.3g} flicker {bound['flicker']:.3g} "
            f"ef {bound['ef']:.3f} ({bound['bias_points']} biases, fit {row['fit_error']:.3f})")
    return {"period_s": period, "solver_points": len(times), "sources": sources,
            "table": table, "left_out": left, "intervals": intervals, "freqs": freqs}


def grade(plan: dict, derived: dict, log=print) -> dict:
    e, c = plan["estimator"], plan["controls"]
    sources, freqs, intervals = derived["sources"], derived["freqs"], derived["intervals"]
    m = len(freqs)
    by_name = {s.name: s for s in sources}
    a, b = (by_name[n] for n in c["duplicate_pair"])
    g = by_name[c["gain_source"]]
    count = (ns.interval_count(len(sources), m) + 2 * ns.interval_count(2, m)
             + ns.interval_count(1, m))
    alpha = plan["sampling"]["alpha_total"] / count

    def run(group):
        return ns.qualify(group, intervals, freqs, plan["generator"]["seed"], e["records"], e["segment"], alpha)

    dup = ns.Source(b.name, a.stream, b.variances, b.white, b.flicker, b.ef)
    hot = ns.Source(g.name, g.stream, g.variances, g.white, g.flicker, g.ef, gain=c["gain"])
    controls = {"nc13_duplicate": run([a, dup]), "nc13_independent": run([a, b]),
                "amplitude": run([hot])}
    log("controls: " + ", ".join(f"{k}={v['verdict']}" for k, v in controls.items()))
    return {"main": run(sources), "controls": controls, "intervals_split": count,
            "alpha_each": alpha}


def controls_behaved(controls: dict) -> bool:
    d, i, hot = (controls[k] for k in ("nc13_duplicate", "nc13_independent", "amplitude"))
    return (all(s["verdict"] == ns.PASS for s in d["sources"]) and d["pair_verdict"] == ns.FAIL
            and i["verdict"] == ns.PASS and hot["sources"][0]["verdict"] == ns.FAIL)


def render(rec: dict) -> str:
    g, main = rec["plan"]["generator"], rec["grade"]["main"]
    env, point = rec["environment"], rec["plan"]["point"]
    lines = [
        f"# R11 noise stimulus qualification {rec['record_id']}", "",
        f"**Status: {rec['status']}.** This record qualifies a stimulus; it does not "
        "grade R11. The noise-on oscillator run taken with it is recorded under "
        "`sim/oscillator-jitter/` (issue #56).", "",
        f"- Point: {point['corner']}, {point['temp_c']} C, {point['vdd']} V, "
        f"{point['load_f'] * 1e15:g} fF, trim code {point['trim_code']}; schematic level.",
        f"- Netlist: `{rec['plan']['dut']['path']}` sha256 `{rec['plan']['dut']['sha256']}`.",
        f"- ngspice: {env['ngspice']}; PDK: {env['pdk'].get('variant')} "
        f"{env['pdk'].get('version')}; commit `{env['git'].get('commit')}`"
        f"{' (dirty)' if env['git'].get('dirty') else ''}.",
        f"- Plan: `sim/noise-stimulus/plan.json`, sha256 `{rec['plan_sha256']}`.",
        f"- Band: {rec['plan']['band_hz'][0]} Hz to {rec['plan']['band_hz'][1]:g} Hz. "
        f"Generator: {g['stages']} stages, T0 = {g['interval_s']:g} s, ratio {g['ratio']}, "
        f"slowest {rec['slowest_interval_s']:g} s; seed {g['seed']}; duration unbounded "
        "(counter-based), stationary from sample 0.",
        "", "## Method", "",
        "- Form: not literally `TRNOISE`. Each source is a `PWL` current through the sum of "
        "linearly interpolated white Gaussian sequences (the `TRNOISE` construction), with "
        "samples from a Philox counter keyed by (seed, stream) so they replay.",
        "- Bias: **not modulated**. Each source is stationary at the largest thermal and "
        "largest flicker density found over the noise-free cycle "
        f"({rec['solver_points']} solver points, {rec['period_s'] * 1e9:.3f} ns output period, "
        f"densified to a {rec['plan']['bias']['grid_v'] * 1e3:g} mV bias grid), from ngspice "
        "`.noise` on the device alone. It is a quasi-static bound, to within the grid; the "
        "`refined` column of the JSON repeats selected devices on a finer grid. It can "
        "overstate jitter by up to the max/mean ratios below.",
        "- Streams are independent; the modeled complex coherency of every pair is zero "
        "(the models give no correlation between devices).",
        f"- Estimator: {main['records']} records of {main['segment']} samples per stage; a "
        "record at frequency f sums each stage's normalised DTFT at f*T_j (resolution "
        f"1/({main['segment']} T_j)), weighted by the interpolator's density. Spectra are "
        "averaged over records before normalising. This estimates the composite from the "
        "generator's sequences stage by stage; it is **not** one contiguous ngspice "
        "transient over the band, which at T0 would need millions of steps per record. The "
        "ngspice check below ties the sequences to the injected waveform.",
        f"- Uncertainty: fixed plan, one look. alpha = {rec['plan']['sampling']['alpha_total']} "
        f"split over {rec['grade']['intervals_split']} intervals. Density: chi-square "
        "(Wilson-Hilferty). Coherency: half-width from P(|g|^2 > x) = (1-x)^(K-1).",
        "", "## Results", "",
        f"- Analysis frequencies: {rec['frequencies']}. Sources: {len(main['sources'])}. "
        f"Pairs: {main['pair_count']}.",
        f"- Density: {sum(s['verdict'] == 'pass' for s in main['sources'])} of "
        f"{len(main['sources'])} sources pass the {rec['plan']['limits']['density']:.0%} limit.",
        f"- Coherency: worst pair {main['worst_pair'][0]} / {main['worst_pair'][1]} at "
        f"{main['worst_pair_freq_hz']:.4g} Hz, difference {main['worst_pair_difference']:.4f} "
        f"+/- {main['coherency_halfwidth']:.4f} against {rec['plan']['limits']['coherency']}; "
        f"{main['pairs_passing']} pairs pass, {main['pairs_failing']} fail: "
        f"**{main['pair_verdict']}**.",
        f"- Largest model-to-target fit error: {max(r['fit_error'] for r in rec['sources']):.4f}.",
    ]
    for chk in rec["injection"]:
        lines.append(f"- ngspice linear load, all {chk['sources']} sources together, "
                     f"{chk['samples']} samples from sample {chk['start_sample']}: largest "
                     f"error {chk['max_relative_error']:.2g} of source RMS "
                     f"({'pass' if chk['pass'] else 'fail'}).")
    r = rec["replay"]
    lines += [
        f"- Replay: generator digest in two processes {'matches' if r['generator_match'] else 'DIFFERS'} "
        f"(`{r['generator_sha256'][:16]}`); two ngspice runs of the load give "
        f"{'identical' if r['ngspice_match'] else 'DIFFERENT'} output.",
        "", "## Controls", "",
        "| Control | Density verdicts | Pair difference | Pair verdict |", "|---|---|---|---|",
    ]
    for name, c in rec["grade"]["controls"].items():
        dens = ", ".join(f"{s['verdict']} ({s['worst_ratio']:.3f})" for s in c["sources"])
        pair = f"{c['worst_pair_difference']:.4f}" if c["pair_count"] else "-"
        lines.append(f"| {name} | {dens} | {pair} | "
                     f"{c['pair_verdict'] if c['pair_count'] else '-'} |")
    lines += [
        "", "## Sources", "",
        "Densities in A^2/Hz; target(f) = white + flicker / f^ef. Current flows from the "
        "first terminal through the source to the second. Stream name = device name. Stage "
        "variances are in the JSON.", "",
        "| Device | Terminals | White (max) | max/mean | Flicker at 1 Hz (max) | max/mean | ef "
        "| Worst measured/target (Hz) | Interval | Verdict |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    graded = {s["name"]: s for s in main["sources"]}
    for row in rec["sources"]:
        s = graded[row["device"]]
        ratio = lambda a, b: f"{a / b:.1f}" if b > 0 else "-"
        lines.append(
            f"| {row['device']} | {row['terminals'][0]} -> {row['terminals'][1]} "
            f"| {row['white']:.3g} | {ratio(row['white'], row['white_mean'])} "
            f"| {row['flicker']:.3g} | {ratio(row['flicker'], row['flicker_mean'])} "
            f"| {row['ef']:.3f} | {s['worst_ratio']:.3f} ({s['worst_freq_hz']:.3g}) "
            f"| {s['interval'][0]:.3f}..{s['interval'][1]:.3f} | {s['verdict']} |")
    lines += [
        "", "## Left out", "",
        "**No bound exists** on the jitter contribution of any device below: that needs the "
        "circuit's timing sensitivity, which has not been measured. Induced gate noise is "
        "also not modeled.", "",
    ]
    for reason, names in sorted(rec["left_out"].items()):
        lines.append(f"- {reason} ({len(names)}): {', '.join(names)}")
    lines += [
        "", "## Open", "",
        "- R11 verdict: the noise-on oscillator run, crossing-error enclosures and band "
        "extension (issue #56, `sim/oscillator-jitter/`).",
        "- Band extension needs the same realization in the common band. Dropping a stage "
        "leaves the other sequences unchanged, but refitted variances change amplitudes; "
        "that equivalence is not demonstrated here.",
        "- A 261 us oscillator run needs about a million points per source; the inline "
        "`PWL` form used for the shorter runs under `sim/oscillator-jitter/` is not "
        "practical at that length.",
        "- Any change under `design/` requires re-deriving the stimulus.", "",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--derive-only", action="store_true",
                    help="stop after the bias bounds and the injection check; grade nothing")
    args = ap.parse_args(argv)

    plan_path = EXPERIMENT / "plan.json"
    plan = json.loads(plan_path.read_text())
    pdk = find_pdk()
    spice = ngspice_version()
    drifts = toolchain.check(pdk.version, spice, sys.version.split()[0])
    if drifts:
        raise SystemExit(toolchain.format_drifts(drifts))
    git = report.git_provenance(REPO_ROOT)
    environment = report.environment(pdk, spice, REPO_ROOT, git=git)
    for private in ("user", "host"):
        environment.pop(private)

    def log(msg):
        print(msg, flush=True)

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        derived = derive(plan, pdk, work, log)
        sources = derived["sources"]
        starts = plan["injection_check"]["window_starts"]
        checks = [injection_check(sources, plan, s, work) for s in starts]
        again = injection_check(sources, plan, starts[0], work)
        log(f"injection: {[c['max_relative_error'] for c in checks]}")
        if args.derive_only:
            return 0
        first = digest_in_new_process(sources, plan["generator"])
        second = digest_in_new_process(sources, plan["generator"])
    replay = {"generator_sha256": first, "generator_match": first == second,
              "ngspice_match": again["output_sha256"] == checks[0]["output_sha256"]}
    graded = grade(plan, derived, log)

    ok = (controls_behaved(graded["controls"]) and all(c["pass"] for c in checks)
          and replay["generator_match"] and replay["ngspice_match"])
    status = graded["main"]["verdict"] if ok else ns.FAIL
    record_id, bundle = report.reserve_record_id(REPO_ROOT, EXPERIMENT, git=git)
    rec = {
        "record_id": record_id, "status": status, "plan": plan,
        "plan_sha256": hashlib.sha256(plan_path.read_bytes()).hexdigest(),
        "environment": environment, "period_s": derived["period_s"],
        "solver_points": derived["solver_points"], "frequencies": len(derived["freqs"]),
        "slowest_interval_s": derived["intervals"][-1], "sources": derived["table"],
        "left_out": derived["left_out"], "injection": checks, "replay": replay,
        "grade": graded,
    }
    records = EXPERIMENT / "records"
    records.mkdir(exist_ok=True)
    with (records / f"{record_id}.json").open("x") as fh:
        json.dump(rec, fh, indent=1)
    with (records / f"{record_id}.md").open("x") as fh:
        fh.write(render(rec))
    report.finalize_bundle(bundle)
    if bundle.exists() and not any(bundle.iterdir()):
        bundle.rmdir()
    log(f"record {record_id}: {status}")
    return 0 if status == ns.PASS else 1


if __name__ == "__main__":
    sys.exit(main())
