"""BLOCK-SPECIFIC: branch-current diagnostic for the nominal L ramp (#90)."""

from __future__ import annotations

import argparse
import bisect
import json
import math
import sys
from dataclasses import replace
from pathlib import Path

from . import HARNESS_VERSION, klt_sim, oscrecord, phasetime as pt, toolchain
from .corners import PvtPoint, resolve_corners
from .pdk import find_pdk
from .report import git_provenance
from .runner import ngspice_version
from .testbench import load

SIM = Path(__file__).resolve().parents[1]
SOURCE = SIM / "comparator-delay/records/20261229-180849-e79ab7.json"
BRANCHES = ("high", "low", "on", "off", "fixed", "drive")
SENSE = tuple(f"i(v_{b})" for b in BRANCHES)
RAMPS = ("original", "tight", "fast")
PROBES = (*RAMPS, "held")
HOLDS = tuple((1760 + 20 * i, (1300 - 50 * i) / 1000) for i in range(16))
FINE_GRID = tuple(mv / 1000 for mv in range(250, 1551))
FAST = ((2e-6, 2023.333333333e-9, 0.2, 1.6),
        (2028.333333333e-9, 2051.666666667e-9, 1.6, 0.2))
POINT = PvtPoint(resolve_corners(["tt"])[0], 25, 1.8)


def instrument(deck: str) -> str:
    """Split only the staged CAP connections. Positive ammeter current enters CAP."""
    nodes = {"XM_cmp_h_in_l": "high", "XM_cmp_l_in_r": "low",
             "XC_tim0": "fixed", "XR_tim": "drive"}
    # Code 125 selects the fine bank except bit 1. Range and doubling are off.
    selected = {f"f{i}" for i in range(7) if pt.CODE & (1 << i)}
    gates = [f"{bank}{i}" for bank in "fd" for i in range(7)] + ["rng"]
    for gate in gates:
        for mos in "np":
            nodes[f"XM_tg_{gate}_{mos}"] = "on" if gate in selected else "off"
    lines = []
    for line in deck.splitlines():
        if line.startswith("X") and "CAP" in line.split():
            name = line.split()[0]
            if name not in nodes:
                raise ValueError(f"unexpected CAP connection on {name}")
            line = line.replace(" CAP ", f" cap_{nodes.pop(name)} ")
        lines.append(line)
    if nodes:
        raise ValueError(f"missing CAP connections: {sorted(nodes)}")
    return "\n".join(lines + [f"V_{b} cap_{b} CAP 0" for b in BRANCHES]) + "\n"


def bench(name):
    forced = name in PROBES
    tb = load(SIM / ("comparator-delay-rc" if forced else "comparator-delay"))
    deck = instrument(tb.captured_netlist().decode())
    if name == "fast":
        # 1.4 V / 23.333333... ns instead of 35 ns, retaining the 5 ns hold.
        times = " 1.6 ".join(f"{t * 1e9:.9f}n" for t in (FAST[0][1], FAST[1][0], FAST[1][1]))
        deck = deck.replace("2.035u 1.6 2.04u 1.6 2.075u", times).replace("40 mV/ns", "60 mV/ns")
    elif name == "held":
        # Same low drive and tolerances as tight. Step down over the L range.
        steps = " ".join(f"{ns + 1}n {v:g} {ns + 20}n {v:g}" for ns, v in HOLDS)
        body = deck[deck.index("Vvdd VDD"):]
        before, after = body.split("Vcap CAP 0 ")
        deck = ("* Low drive, CAP staircase for the trim-current control.\n" + before
                + f"Vcap CAP 0 PWL(0 1.3 {steps})\n" + after.split("\n", 1)[1])
    return replace(tb, netlist_bytes=deck.encode())


def options(name):
    if name in PROBES:
        solver = "default" if name == "original" else "refined"
        capture, drive = pt.PROBE_CAPTURE, [0.]
    else:
        solver, capture, drive = name, pt.CAPTURE, None
    return dict(capture=capture + SENSE, supply_v=pt.bench_supply(POINT.vdd, drive),
                timeout_s=3500, threads_per_worker=1, solver=solver)


def stage(out: Path, backend: str):
    pdk = find_pdk(SIM)
    drifts = toolchain.check(pdk.version, ngspice_version(), sys.version.split()[0], toolchain.load_pins(SIM))
    if drifts:
        raise ValueError(toolchain.format_drifts(drifts))
    for name in (*pt.SETTINGS, *PROBES):
        klt_sim.prepare(bench(name), pdk, [POINT.corner], out / name, pdk_revision=pdk.version,
                        backend=backend, **options(name))


def forced_probes(name, time, waves):
    """Use the same pair of sweeps for every branch and the independent Vcap total."""
    def read(vector, grid=FINE_GRID):
        return pt.probe_from_waves(time, waves["v(cap)"], waves[vector], waves["v(drv)"],
                                   0., POINT.vdd, grid, ramps=FAST if name == "fast" else None)

    probes = {"total": read("i(vcap)")}
    if name == "original":
        probes["coarse"] = read("i(vcap)", pt.PROBE_GRID)
    for branch, vector in zip(BRANCHES, SENSE):
        probes[branch] = read(vector)
    return probes


def held_currents(time, waves):
    """Mean trim current in the last 5 ns of each 19 ns plateau, low to high."""
    rows = []
    for ns, v in reversed(HOLDS):
        samples = [(ns + 15 + (k + .5) * .025) * 1e-9 for k in range(200)]
        if any(abs(pt.interpolate(time, waves["v(cap)"], t) - v) > 1e-5
               or abs(pt.interpolate(time, waves["v(drv)"], t)) > pt.DRIVE_TOLERANCE * POINT.vdd
               for t in samples):
            raise pt.PhaseError("wrong CAP or DRV on trim-current plateau")
        row = {"v": v}
        for b in ("on", "off"):
            row[b] = math.fsum(pt.interpolate(time, waves[f"i(v_{b})"], t) for t in samples) / len(samples)
        rows.append(row)
    return rows


def omit_held(probe, rows, start, trip):
    """Sensitivity if the entire held trim current were missing, at mean endpoints."""
    volts = [row["v"] for row in rows]
    current = [row["on"] + row["off"] for row in rows]
    if not volts[0] <= trip < start <= volts[-1]:
        raise pt.PhaseError("held voltages do not bracket the L ramp")
    section = slice(bisect.bisect_left(probe.volts, volts[0]), bisect.bisect_right(probe.volts, volts[-1]))
    grid = probe.volts[section]
    reduced = tuple(i - pt.interpolate(volts, current, v) for v, i in zip(grid, probe.current_a[section]))
    without = pt.RampProbe(grid, reduced, probe.cap_f[section])
    return without.quadrature(start, trip, 4096) - probe.quadrature(start, trip, 4096)


def branch_times(time, waves, start, end, probes):
    """Integrate each branch's deviation from its forced I_j - C_j dV/dt.

    For positive currents into CAP, sum(i_j) = 0 on the running oscillator.
    Thus sum ((i_j - I_j) dt + C_j dV) / I = (C/I) dV - dt. Use signed
    voltage increments, even at reversals. Interpolate within each simulator
    step, clipping at interval ends and using midpoints <=1 mV apart.
    """
    if end <= start:
        raise pt.PhaseError("empty branch measurement interval")
    total = probes["total"]
    seconds = dict.fromkeys(BRANCHES, 0.)
    t0 = start
    v0 = pt.interpolate(time, waves["v(cap)"], start)
    before = [pt.interpolate(time, waves[vec], start) for vec in SENSE]
    lo, hi = bisect.bisect_right(time, start), bisect.bisect_left(time, end)
    for t in (*time[lo:hi], end):
        v = pt.interpolate(time, waves["v(cap)"], t)
        after = [pt.interpolate(time, waves[vec], t) for vec in SENSE]
        dt, dv = t - t0, v - v0
        steps = max(1, math.ceil(abs(dv) / 0.001))
        for k in range(steps):
            fraction = (k + 0.5) / steps
            vm = v0 + dv * fraction
            current = pt.interpolate(total.volts, total.current_a, vm)
            for branch, a, b in zip(BRANCHES, before, after):
                p = probes[branch]
                measured = a + (b - a) * fraction
                model = pt.interpolate(p.volts, p.current_a, vm)
                cap = pt.interpolate(p.volts, p.cap_f, vm)
                seconds[branch] += ((measured - model) * dt + cap * dv) / (steps * current)
        t0, v0, before = t, v, after
    return seconds


def cap_peak(time, voltage, start):
    """Largest recorded CAP sample within 0.5 ns either side of the DRV fall."""
    lo, hi = (bisect.bisect_left(time, start + d) for d in (-0.5e-9, 0.5e-9))
    index = max(range(lo, hi), key=voltage.__getitem__)
    if index in (lo, hi - 1):
        raise pt.PhaseError("CAP peak not resolved at the falling edge")
    return time[index], voltage[index]


def cycle_terms(time, waves, phase, probes):
    """Two decompositions of the same observed error, with a shared numerical part."""
    start, trip = phase["t_start"], phase["t_trip"]
    v0, v1 = phase["v_start"], phase["v_trip"]
    peak, vmax = cap_peak(time, waves["v(cap)"], start)
    coarse = probes["original"]["coarse"]
    original = coarse.quadrature(v0, v1)
    finer = coarse.quadrature(v0, v1, 4096)
    dense, tight, fast = (probes[key]["total"].quadrature(v0, v1, 4096) for key in RAMPS)
    result = {
        "rerun": original - (trip - start),
        "midpoints": original - finer,
        "grid": finer - dense,
        "solver": dense - tight,
        "tight_rate": 0., "fast_rate": tight - fast,
        "peak_minus_start_v": vmax - v0,
        "start_time": start - peak,
        "v_start": v0, "v_trip": v1, "ramp_s": trip - start,
    }
    # Keep the whole switching interval together in the sum, so the time
    # origin test and the large cancelling early currents are not added again.
    edge = start + pt.OFFSETS_S[0]
    ve = pt.interpolate(time, waves["v(cap)"], edge)
    for key in ("tight", "fast"):
        probe = probes[key]
        result[f"{key}_edge"] = probe["total"].quadrature(v0, ve, 512) - (edge - start)
        result[f"{key}_start_voltage"] = probe["total"].quadrature(v0, vmax)
        early = branch_times(time, waves, start, edge, probe)
        result[f"{key}_edge_drive"] = early["drive"]
        result[f"{key}_edge_on"] = early["on"]
        cuts = (edge, start + 4e-9, start + 8e-9, trip - 2e-9, trip)
        parts = [branch_times(time, waves, a, b, probe) for a, b in zip(cuts, cuts[1:])]
        result[f"{key}_middle_on"] = parts[1]["on"]
        result[f"{key}_trip_low"] = parts[-1]["low"]
        for branch in BRANCHES:
            result[f"{key}_{branch}"] = math.fsum(part[branch] for part in parts)
    return result


NUMERICAL = ("midpoints", "grid", "solver")
TERMS = (*NUMERICAL, "rate", "edge", *BRANCHES)


def breakdown(means, observed, key):
    terms = {k: means[k if k in NUMERICAL else f"{key}_{k}"] for k in TERMS}
    total = math.fsum(terms.values())
    return {"terms_s": terms, "sum_s": total, "unexplained_s": observed - total}


def analyse(time, waves, probes, source):
    enable = pt._edges(time, waves["v(en)"], "rising", POINT.vdd / 2)[0]
    window = tuple(enable + dt for dt in pt.WINDOW_S)
    cycles = pt.extract(time, waves, POINT.vdd, window)
    rows = [cycle_terms(time, waves, c["L"], probes) for c in cycles]
    means = {k: math.fsum(row[k] for row in rows) / len(rows) for k in rows[0]}
    observed = source["ramp_diagnostics"]["L"][0]["quadrature_error_s"]
    checks = ("rerun", "peak_minus_start_v", "start_time", "v_start", "v_trip", "ramp_s")
    return {
        "cycles": len(rows), "window_s": window, "observed_s": observed,
        "measurements": {k: means[k] for k in checks},
        "omit_held_s": omit_held(probes["tight"]["total"], probes["held"], means["v_start"], means["v_trip"]),
        **{key: {**breakdown(means, observed, key),
                 "controls_s": {k: means[f"{key}_{k}"] for k in
                                ("start_voltage", "edge_drive", "edge_on", "middle_on", "trip_low")}}
           for key in ("tight", "fast")},
    }


def check_currents(waves, forced):
    """All six sensed currents must account for CAP on both decks."""
    total = waves["i(vcap)"] if forced else None
    worst = 0.
    for k, row in enumerate(zip(*(waves[v] for v in SENSE))):
        residual = abs(sum(row) - (total[k] if forced else 0.))
        if not math.isfinite(residual) or residual > 1e-12:
            raise ValueError(f"CAP current imbalance {residual:g} A")
        worst = max(worst, residual)
    return worst


def measure(out):
    """Bind the measurements to the archived DUT, corner, decks and solver settings."""
    source = json.loads(SOURCE.read_text())
    if source["corner"] != POINT.corner_id or source["code"] != pt.CODE:
        raise ValueError("the source record is for a different operating point")
    pdk = find_pdk(SIM)
    captures, waveforms, settings, probes = {}, {}, {}, {}
    identities = set()
    for name in (*PROBES, *pt.SETTINGS):
        tb = bench(name)
        request = klt_sim.read_json(out / name / f"{tb.experiment}.request.json")
        report = klt_sim.read_report(out / name / "report.json")
        expected = klt_sim.build_request(tb, pdk, [POINT.corner], netlist=request.body["netlist"],
                                         pdk_revision=pdk.version, keep_artifacts=True, **options(name))
        if request.body != expected or tb.dut != source["extra"]["dut"]:
            raise ValueError(f"{name}: unexpected request or DUT")
        if name in pt.SETTINGS:
            pt.check_request(name, request.body)
        klt_sim.verify_supply_rows(request.body, report.body, name=name)
        identities.update(oscrecord.verify_execution(report.body, request.body, verified=True))
        evidence = oscrecord.provenance_of(report.body, POINT, None,
                                          extra={"netlist_sha256": tb.netlist_sha256, "dut": tb.dut})
        before, after = source["provenance"], evidence["provenance"]
        if (before["pdk"]["version"] != after["pdk"]["version"]
                or before["executed_model_digests"] != after["executed_model_digests"]):
            raise ValueError(f"{name}: models differ from the phase-time record")
        if len(identities) != 1:
            raise ValueError("inconsistent simulator or thread count")
        captures[f"{name}-request.json"] = request
        captures[f"{name}-report.json"] = report
        time, waves, identity = pt.load_waves(report.body, report.path)
        waveforms[name] = {**identity, "netlist_sha256": tb.netlist_sha256,
                           "max_kcl_error_a": check_currents(waves, name in PROBES)}
        if name == "held":
            probes[name] = held_currents(time, waves)
        elif name in RAMPS:
            probes[name] = forced_probes(name, time, waves)
        else:
            settings[name] = analyse(time, waves, probes, source["settings"][name])
        del time, waves
    rec = {
        **evidence, "status": "diagnostic", "source_record": SOURCE.stem,
        "corner": POINT.corner_id, "code": pt.CODE, "stage": "schematic", "signoff": "none",
        "settings": settings, "held_currents_a": probes["held"], "waveforms_not_retained": waveforms,
        "judged_by": {"harness_version": HARNESS_VERSION, **git_provenance(SIM.parent)},
    }
    return rec, captures


LABELS = {
    "midpoints": "Integration, 64 vs 4096 midpoints",
    "grid": "Forced voltage grid, 50 vs 1 mV",
    "solver": "Probe solver, original vs tight",
    "rate": "Probe rate, tight vs fast (40 vs 60 mV/ns)",
    "edge": "First 0.5 ns from DRV fall (all branches)",
    "high": "High comparator gate (V_high)",
    "low": "Low comparator gate (V_low)",
    "on": "Selected trim gates and capacitors (V_on)",
    "off": "Unselected trim branches (V_off)",
    "fixed": "Fixed MIM (V_fixed)",
    "drive": "Timing resistor and drive (V_drive)",
}


def render(rec):
    default, refined = (rec["settings"][k] for k in pt.SETTINGS)
    source = rec["source_record"]

    def row(label, get):
        values = [get(s, s[k]) for k in ("tight", "fast") for s in (default, refined)]
        return f"| {label} | " + " | ".join(f"{v * 1e12:+.3f}" for v in values) + " |"

    header = "| Term (ps) | default 40 | refined 40 | default 60 | refined 60 |"
    rule = "|---|---:|---:|---:|---:|"

    lines = [
        f"# Low-ramp diagnostic {rec['record_id']}", "",
        f"Status **diagnostic** ({rec['backend']}, schematic). Supersedes nothing. "
        f"The graded `R*C*ln` check in [{source}]({source}.md) still fails the 0.05 % bound. "
        "The integral remains ungraded.", "",
        f"Netlist `design/rcosc.spice` sha256 `{rec['extra']['dut']['sha256']}`. "
        f"At `{rec['corner']}`, TRIM {rec['code']}, the two runs contain "
        f"{default['cycles']} and {refined['cycles']} complete cycles in [5, 21] µs after EN.", "",
        "## Contributions to predicted minus measured L time", "",
        "The observed row is the earlier record’s offset-zero integral error. The first pair "
        "of columns keeps the 40 mV/ns probe. The second pair accounts for the change to 60 mV/ns "
        "before comparing branch currents. Read down one column at a time. Each sum uses unrounded "
        "means. Negative contributions shorten the prediction.", "",
        "The first four terms change one probe or integration setting at a time. "
        "The next covers the entire first 0.5 ns. Each ammeter row covers only the rest of "
        "the ramp, from 0.5 ns after the DRV fall to the REFN crossing.", "",
        header, rule, row("Observed", lambda s, p: s["observed_s"]),
    ]
    for key in TERMS:
        lines.append(row(LABELS[key], lambda s, p: p["terms_s"][key]))
    lines.extend([
        row("Sum of terms", lambda s, p: p["sum_s"]),
        row("**Unexplained (observed minus sum)**", lambda s, p: p["unexplained_s"]), "",
        "At 40 mV/ns the selected trim branches contribute "
        f"{default['tight']['terms_s']['on'] * 1e12:+.2f} / {refined['tight']['terms_s']['on'] * 1e12:+.2f} ps "
        "after the edge. At 60 mV/ns the same comparison gives "
        f"{default['fast']['terms_s']['on'] * 1e12:+.2f} / {refined['fast']['terms_s']['on'] * 1e12:+.2f} ps. "
        "The comparator contributions also move with the forced slew. "
        "The split measures departures from each probe model, without isolating mechanisms inside a branch.", "",
        "## Checks on the attribution", "",
        "These checks overlap the terms above. The peak is the highest CAP sample within "
        "0.5 ns either side of the falling DRV midpoint. It is "
        f"{default['measurements']['peak_minus_start_v'] * 1e3:.4f} / "
        f"{refined['measurements']['peak_minus_start_v'] * 1e3:.4f} mV above the interpolated start. "
        "Changing the origin moves both the predicted and the measured interval.", "",
        header, rule,
        row("Instrumented rerun at original settings", lambda s, p: s["measurements"]["rerun"]),
        row("Start voltage alone, DRV vs peak", lambda s, p: p["controls_s"]["start_voltage"]),
        row("Time origin, DRV vs peak", lambda s, p: s["measurements"]["start_time"]),
        row("V_drive, first 0.5 ns", lambda s, p: p["controls_s"]["edge_drive"]),
        row("V_on, first 0.5 ns", lambda s, p: p["controls_s"]["edge_on"]),
        row("V_on, 4 to 8 ns after DRV", lambda s, p: p["controls_s"]["middle_on"]),
        row("V_low, last 2 ns before trip", lambda s, p: p["controls_s"]["trip_low"]),
        "",
        "The held CAP staircase checks the scale of steady trim current separately. "
        "Removing the sum of V_on and V_off plateau currents from the 40 mV/ns model at "
        "the mean endpoints changes its prediction by "
        f"{default['omit_held_s'] * 1e12:+.4f} / {refined['omit_held_s'] * 1e12:+.4f} ps. "
        "This sensitivity is excluded from the sum. The plateaus can include slow charge transfer.", "",
        "## Reproduction", "",
        "Run [the low-ramp commands](../../README.md#low-ramp-diagnostic) from `sim/`. "
        "`harness.low_ramp` instruments `comparator-delay/testbench/phases.spice` "
        "(running) and `comparator-delay-rc/testbench/ramp.spice` (forced low). "
        "Both use the six 0 V ammeters named above. The forced probes read total current at Vcap. "
        "The [requests and reports](../runs/" + rec["record_id"] + "/) identify the individual "
        "decks and solver settings. Waveform hashes and current balance are in "
        f"[the JSON record]({rec['record_id']}.json).", "",
    ])
    return "\n".join(lines)


def record(out):
    rec, captures = measure(out)
    base = captures.pop("default-report.json")
    rec["record_id"] = oscrecord._stem(base)
    text = render(rec)
    records = oscrecord._store(base, SOURCE.parents[1], rec, captures, portable_paths=True)
    path = records / f"{rec['record_id']}.md"
    with path.open("x") as f:
        f.write(text)
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["stage", "record"])
    parser.add_argument("out", type=Path)
    parser.add_argument("--backend", choices=["local", "batch"], default="batch")
    args = parser.parse_args()
    if args.action == "stage":
        stage(args.out.resolve(), args.backend)
    else:
        print(record(args.out.resolve()))
