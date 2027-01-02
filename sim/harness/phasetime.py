"""Core phase times of the relaxation oscillator (spec Sections 5 and 6.3 step 3).

BLOCK-SPECIFIC (sky130-rcosc). One core period runs from one rising edge of the
timing-resistor drive ``DRV`` to the next and holds two phases, in order:

    phase H:  start (DRV rises) -> trip (CAP rises through REFP)
              -> decision (CMPH rises) -> latch (RN falls) -> switch (DRV falls)
    phase L:  start (DRV falls) -> trip (CAP falls through REFN)
              -> decision (CMPL rises) -> latch (SN falls) -> switch (DRV rises)

``ramp`` is start to trip, ``delay`` (the comparator propagation delay) is trip
to decision and ``switch`` (latch and driver) is decision to switch. The
measured intervals add up to the period by construction, so the timing check
replaces each measured ramp by the one the ramp law predicts from the measured
start and trip voltages.

The ramp law is ``t = R*C*ln((V_inf - V_start) / (V_inf - V_trip))``. ``R``,
``V_inf`` and ``C`` come from a separate probe of the timing node
(:class:`RampProbe`), with the drive forced and ``CAP`` ramped by a source:
no oscillation period enters them.

Nothing here launches a simulator.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from . import klt_sim, oscrecord
from .testbench import Testbench
from .waveform import Trace, crossings

#: Spec Section 6.3 step 3: the predicted total agrees with the measured mean
#: core period within this fraction. Section 7.1: and the mean period moves by
#: less than this between the two solver settings.
TIMING_LIMIT = 0.0005
CONVERGENCE_LIMIT = 0.0005
#: Grading window after the EN 50 % crossing: [5 us, H = 21 us] of spec Section
#: 7.1. The 64-period minimum and the per-cycle frequency band are Section 7.1's.
WINDOW_S = (5e-6, 21e-6)
MIN_CYCLES = 64
BAND = 0.05
#: A window end this close past the last sample is the stop time itself: the EN
#: crossing that sets the window origin is interpolated.
END_SLACK_S = 1e-12
#: design/design-notes.md: estimated comparator delay share.
ESTIMATE_D = (0.14, 0.23)

#: The TRIM code of this check.
CODE = 125
#: The two solver settings, those of the oscillator benches
#: (``oscillator-convergence``): ``label -> (analysis, tolerances)``. ``default``
#: is the ``comparator-delay`` manifest's (:func:`check_manifest`); ``refined``
#: is what ``--solver refined`` makes of it (spec Section 7.1; ``abstol`` keeps
#: ngspice's default, which that rewrite states).
SETTINGS = {
    "default": ("tran 0.05n 21.015u 0 0.2n", {"reltol": 1e-4, "vntol": 1e-7, "chgtol": 1e-17}),
    "refined": ("tran 0.05n 21.015u 0 0.1n",
                {"reltol": 1e-5, "vntol": 1e-8, "chgtol": 1e-20, "abstol": 1e-12}),
}
MAX_STEP_S = {"default": 0.2e-9, "refined": 0.1e-9}
#: Times after the drive switches from which the ramp law is also evaluated
#: (diagnostic only, never graded): an error that vanishes with the offset
#: belongs to the switching edge, one that stays belongs to the ramp itself.
OFFSETS_S = (0.5e-9, 1e-9, 2e-9, 4e-9)
CAPTURE = ("v(cap)", "v(refp)", "v(refn)", "v(cmph)", "v(cmpl)", "v(rn)", "v(sn)",
           "v(drv)", "v(clk_out)", "v(en)")
PROBE_CAPTURE = ("v(cap)", "v(drv)", "i(vcap)")
#: CAP ramp of ``comparator-delay-rc/testbench/ramp.spice``: up and down sweeps
#: as ``(t0, t1, v0, v1)``.
PROBE_UP = (2e-6, 2.035e-6, 0.2, 1.6)
PROBE_DOWN = (2.04e-6, 2.075e-6, 1.6, 0.2)
PROBE_GRID = tuple(round(0.25 + 0.05 * i, 2) for i in range(27))  # 0.25 .. 1.55 V
#: How far the forced ``DRV`` may sit from its rail during the probe ramps, as a
#: fraction of VDD. The driver's own drop under the ramp current is part of the
#: network: a DC sweep of the probe deck (tt, 25 C, 1.80 V) gives up to 0.194 V
#: (high state, CAP at 0.2 V) and 0.096 V (low state, CAP at 1.6 V). The wrong
#: state is at least 1.6 V off.
DRIVE_TOLERANCE = 0.2

#: The nodes each phase reads; the decision node is the comparator output.
PHASES = {
    "H": {"ref": "v(refp)", "trip": "rising", "decision": "v(cmph)", "latch": "v(rn)"},
    "L": {"ref": "v(refn)", "trip": "falling", "decision": "v(cmpl)", "latch": "v(sn)"},
}


class PhaseError(ValueError):
    """Waveforms whose events do not form the oscillator's phase sequence."""


def check_manifest(tb: Testbench) -> None:
    """Raise unless the manifest states the ``default`` solver setting."""
    analysis, tolerances = SETTINGS["default"]
    options = klt_sim.ngspice_options(tb.options)
    if (tuple(tb.analyses) != (analysis,) or set(options) != set(tolerances)
            or any(klt_sim.spice_number(options[k]) != v for k, v in tolerances.items())):
        raise ValueError(f"{tb.name}: manifest analyses {list(tb.analyses)} / options {list(tb.options)} "
                         f"differ from the default setting {analysis!r}, {tolerances}")


def check_request(label: str, request: Mapping) -> None:
    """Raise unless ``request`` asks for the transient and tolerances of
    setting ``label``."""
    analysis, tolerances = SETTINGS[label]
    asked = request.get("analysis") or {}
    options = (request.get("options") or {}).get("ngspice_options") or {}
    got = f"{asked.get('kind')} {asked.get('args')}"
    if (got != analysis or set(options) != set(tolerances)
            or any(not math.isclose(klt_sim.spice_number(options[k]), v, rel_tol=1e-9)
                   for k, v in tolerances.items())):
        raise ValueError(f"the {label} request asks for {got!r} with {options}, not {analysis!r} "
                         f"with {tolerances}")


def bench_supply(vdd: float, drive: Sequence[float] | None = None) -> dict[str, list[float]]:
    """The sources a phase-time request sets, so that every unit's corner id
    states its supply and TRIM code (and, for the probe, the forced drive
    ``vchg``, one unit per value)."""
    units = 1 if drive is None else len(drive)
    out = {"vvdd": [vdd] * units}
    out.update({f"vt{i}": [vdd if CODE >> i & 1 else 0.0] * units for i in range(8)})
    if drive is not None:
        out["vchg"] = list(drive)
    return out


def interpolate(x: Sequence[float], y: Sequence[float], at: float) -> float:
    """``y`` at ``at`` by linear interpolation; ``x`` is increasing."""
    if not x[0] <= at <= x[-1]:
        raise PhaseError(f"{at:.6g} lies outside the sampled range {x[0]:.6g} .. {x[-1]:.6g}")
    i = min(max(bisect.bisect_left(x, at), 1), len(x) - 1)
    return y[i - 1] + (y[i] - y[i - 1]) * (at - x[i - 1]) / (x[i] - x[i - 1])


def _edges(time: Sequence[float], values: Sequence[float], direction: str, level: float) -> list[float]:
    return crossings(Trace(tuple(time), tuple(values), 1.0), direction, level)


def _inside(events: list[float], lo: float, hi: float) -> list[float]:
    return events[bisect.bisect_right(events, lo):bisect.bisect_left(events, hi)]


def _only(events: list[float], what: str, phase: str, at: float) -> float:
    if len(events) != 1:
        raise PhaseError(f"phase {phase} starting at {at:.6e} s: expected one {what}, "
                         f"found {len(events)}")
    return events[0]


def extract(time: Sequence[float], waves: Mapping[str, Sequence[float]], vdd: float,
            window: tuple[float, float], phases: Mapping[str, Mapping[str, str]] = PHASES) -> list[dict]:
    """Every core period lying wholly inside ``window`` as
    ``{"start", "period", "H": {...}, "L": {...}}``; :class:`PhaseError` when
    any phase does not show its events once each and in order."""
    if time[-1] < window[1] - END_SLACK_S:
        raise PhaseError(f"trace ends at {time[-1]:.6e} s, before the window end {window[1]:.6e} s")
    half = vdd / 2.0
    drive_up = _edges(time, waves["v(drv)"], "rising", half)
    drive_down = _edges(time, waves["v(drv)"], "falling", half)
    events = {}
    for name, nodes in phases.items():
        gap = [c - r for c, r in zip(waves["v(cap)"], waves[nodes["ref"]])]
        events[name] = {
            "trip": _edges(time, gap, nodes["trip"], 0.0),
            "decision": _edges(time, waves[nodes["decision"]], "rising", half),
            "latch": _edges(time, waves[nodes["latch"]], "falling", half),
        }

    def phase(name: str, start: float, end: float) -> dict:
        found = events[name]
        trip = _only(_inside(found["trip"], start, end), "trip crossing", name, start)
        if _inside(found["decision"], start, trip):
            raise PhaseError(f"phase {name} starting at {start:.6e} s: decision before the trip crossing")
        decision = _only(_inside(found["decision"], trip, end), "comparator decision after the trip "
                         "crossing", name, start)
        latch = _only(_inside(found["latch"], decision, end), "latch event after the decision", name, start)
        return {
            "v_start": interpolate(time, waves["v(cap)"], start),
            "v_trip": interpolate(time, waves["v(cap)"], trip),
            "t_start": start, "t_trip": trip, "t_decision": decision, "t_latch": latch, "t_switch": end,
            "ramp_s": trip - start, "delay_s": decision - trip, "switch_s": end - decision,
        }

    rises = [t for t in drive_up if window[0] <= t <= window[1]]
    out = []
    for s0, s2 in zip(rises, rises[1:]):
        s1 = _only(_inside(drive_down, s0, s2), "drive fall", "H", s0)
        out.append({"start": s0, "period": s2 - s0, "H": phase("H", s0, s1), "L": phase("L", s1, s2)})
    if not out:
        raise PhaseError("no complete core period inside the window")
    return out


@dataclass(frozen=True)
class RampProbe:
    """Static current into ``CAP`` and its capacitance against voltage, for one
    drive state."""

    volts: tuple[float, ...]
    current_a: tuple[float, ...]
    cap_f: tuple[float, ...]

    def law(self, v_start: float, v_trip: float) -> dict:
        """``R``, ``V_inf``, ``C`` and the ramp time from ``v_start`` to
        ``v_trip``: ``R`` and ``V_inf`` are the chord of the current between the
        two voltages, ``C`` the mean capacitance between them."""
        i0 = interpolate(self.volts, self.current_a, v_start)
        i1 = interpolate(self.volts, self.current_a, v_trip)
        if i0 == i1 or v_start == v_trip:
            raise PhaseError("the probe gives no resistance between these voltages")
        r = (v_trip - v_start) / (i0 - i1)
        v_inf = v_start + i0 * r
        lo, hi = sorted((v_start, v_trip))
        steps = 64
        c = math.fsum(interpolate(self.volts, self.cap_f, lo + (hi - lo) * (k + 0.5) / steps)
                      for k in range(steps)) / steps
        ratio = (v_inf - v_start) / (v_inf - v_trip)
        if not (r > 0 and c > 0 and ratio > 1):
            raise PhaseError(f"no RC ramp from {v_start:.3f} V to {v_trip:.3f} V: R={r:.4g}, "
                             f"C={c:.4g}, V_inf={v_inf:.4g}")
        return {"r_ohm": r, "v_inf": v_inf, "c_f": c, "ramp_s": r * c * math.log(ratio)}

    def quadrature(self, v_start: float, v_trip: float, steps: int = 64) -> float:
        """The quasi-static ramp time ``integral C(v)/I(v) dv`` over the probed
        points, with no single-``R``, single-``C`` approximation (diagnostic)."""
        dv = (v_trip - v_start) / steps
        return math.fsum(interpolate(self.volts, self.cap_f, v) * dv
                         / interpolate(self.volts, self.current_a, v)
                         for v in (v_start + dv * (k + 0.5) for k in range(steps)))

    def as_dict(self) -> dict:
        return {"volts": list(self.volts), "current_a": list(self.current_a), "cap_f": list(self.cap_f)}


def probe_from_waves(time: Sequence[float], cap: Sequence[float], source_current: Sequence[float],
                     drive: Sequence[float], rail: float, vdd: float,
                     grid: Sequence[float] = PROBE_GRID, *, ramps=None) -> RampProbe:
    """A :class:`RampProbe` from the up and down ramps of the probe bench. The
    source takes ``I(V) - C(V) dV/dt``, so the two sweeps give both.
    ``drive`` is ``v(drv)``, which must stay at ``rail`` (0 or ``vdd``)
    throughout the ramps. The L diagnostic also measures a faster PWL pair
    with its own (start time, end time, start V, end V) for each sweep."""
    up_ramp, down_ramp = ramps if ramps is not None else (PROBE_UP, PROBE_DOWN)
    start, stop = up_ramp[0], down_ramp[1]
    during = [interpolate(time, drive, start), interpolate(time, drive, stop),
              *(v for t, v in zip(time, drive) if start < t < stop)]
    worst = max(during, key=lambda v: abs(v - rail))
    if abs(worst - rail) > DRIVE_TOLERANCE * vdd:
        raise PhaseError(f"v(drv) reaches {worst:.3f} V during the probe ramps; the forced state "
                         f"is {rail:.3f} V")
    up_slope, down_slope = ((v1 - v0) / (t1 - t0) for t0, t1, v0, v1 in (up_ramp, down_ramp))
    span = up_slope - down_slope
    current, capacitance = [], []
    for volts in grid:
        sample = []
        for t0, t1, v0, v1 in (up_ramp, down_ramp):
            t = t0 + (t1 - t0) * (volts - v0) / (v1 - v0)
            if abs(interpolate(time, cap, t) - volts) > 0.01:
                raise PhaseError(f"v(cap) does not follow the probe ramp at {volts} V")
            sample.append(interpolate(time, source_current, t))
        up, down = sample
        current.append((down * up_slope - up * down_slope) / span)
        capacitance.append((down - up) / span)
    return RampProbe(tuple(grid), tuple(current), tuple(capacitance))


def _mean(values) -> float:
    values = list(values)
    return math.fsum(values) / len(values)


def summarize(cycles: list[dict], probes: Mapping[str, RampProbe]) -> dict:
    """Mean component times, both totals, the residual and the delay share of
    ``cycles``; ``probes`` holds the ramp probe of each phase's drive state."""
    phases: dict = {}
    totals = [0.0] * len(cycles)
    for name in PHASES:
        laws = [probes[name].law(c[name]["v_start"], c[name]["v_trip"]) for c in cycles]
        for i, (cycle, law) in enumerate(zip(cycles, laws)):
            totals[i] += law["ramp_s"] + cycle[name]["delay_s"] + cycle[name]["switch_s"]
        phases[name] = {
            **{key: _mean(c[name][key] for c in cycles)
               for key in ("v_start", "v_trip", "ramp_s", "delay_s", "switch_s")},
            "delay_min_s": min(c[name]["delay_s"] for c in cycles),
            "delay_max_s": max(c[name]["delay_s"] for c in cycles),
            "latch_after_decision_s": _mean(c[name]["t_latch"] - c[name]["t_decision"] for c in cycles),
            "v_trip_first": cycles[0][name]["v_trip"],
            "v_trip_last": cycles[-1][name]["v_trip"],
            "predicted_ramp_s": _mean(law["ramp_s"] for law in laws),
            **{key: _mean(law[key] for law in laws) for key in ("r_ohm", "v_inf", "c_f")},
        }
    period = _mean(c["period"] for c in cycles)
    predicted = _mean(totals)
    residual = predicted - period
    d = (phases["H"]["delay_s"] + phases["L"]["delay_s"]) / period
    return {
        "cycles": len(cycles),
        "core_period_s": period,
        "predicted_total_s": predicted,
        "residual_s": residual,
        "residual_fraction": residual / period,
        "max_cycle_residual_fraction": max(abs(t - c["period"]) for t, c in zip(totals, cycles)) / period,
        "timing_check": abs(residual) <= TIMING_LIMIT * period,
        "delay_share": d,
        "phases": phases,
    }


def ramp_diagnostics(time: Sequence[float], cap: Sequence[float], cycles: list[dict],
                     probes: Mapping[str, RampProbe], offsets: Sequence[float] = OFFSETS_S) -> dict:
    """Mean predicted-minus-measured ramp time of each phase, by the ramp law
    and by :meth:`RampProbe.quadrature`, from the drive switch (offset 0) and
    from each later offset. Diagnostic only: no check reads it."""
    out: dict = {}
    for name in PHASES:
        rows = []
        for offset in (0.0, *offsets):
            law, quad = [], []
            for cycle in cycles:
                t0 = cycle[name]["t_start"] + offset
                v0 = interpolate(time, cap, t0)
                v1 = cycle[name]["v_trip"]
                measured = cycle[name]["t_trip"] - t0
                law.append(probes[name].law(v0, v1)["ramp_s"] - measured)
                quad.append(probes[name].quadrature(v0, v1) - measured)
            rows.append({"offset_s": offset, "ramp_law_error_s": _mean(law),
                         "quadrature_error_s": _mean(quad)})
        out[name] = rows
    return out


def clock_check(time: Sequence[float], clk: Sequence[float], vdd: float,
                window: tuple[float, float]) -> dict:
    """``CLK_OUT`` mean period over ``window`` and the Section 7.1 steadiness
    check (every cycle within the band, both edge gaps within ``T_max``)."""
    rises = [t for t in _edges(time, clk, "rising", vdd / 2.0) if window[0] <= t <= window[1]]
    if len(rises) < 2:
        raise PhaseError("CLK_OUT has no complete period inside the window")
    periods = [b - a for a, b in zip(rises, rises[1:])]
    mean = (rises[-1] - rises[0]) / len(periods)
    limit = mean / (1.0 - BAND)
    steady = (all((1 - BAND) / mean <= 1 / p <= (1 + BAND) / mean for p in periods)
              and rises[0] - window[0] <= limit and window[1] - rises[-1] <= limit)
    return {"periods": len(periods), "mean_period_s": mean, "start_gap_s": rises[0] - window[0],
            "end_gap_s": window[1] - rises[-1], "deadline_s": limit, "steady": steady}


def analyse(time, waves, vdd: float, probes: Mapping[str, RampProbe]) -> dict:
    """One solver setting: phase summary, clock check and divide ratio."""
    enable = _edges(time, waves["v(en)"], "rising", vdd / 2.0)
    if not enable:
        raise PhaseError("EN never rises")
    window = (enable[0] + WINDOW_S[0], enable[0] + WINDOW_S[1])
    cycles = extract(time, waves, vdd, window)
    out = summarize(cycles, probes)
    out["ramp_diagnostics"] = ramp_diagnostics(time, waves["v(cap)"], cycles, probes,
                                               [o for o in OFFSETS_S if all(
                                                   c[p]["ramp_s"] > o for c in cycles for p in PHASES)])
    out["window_s"] = list(window)
    out["reference_at_window_v"] = {
        node: [interpolate(time, waves[node], window[0]), interpolate(time, waves[node], window[1])]
        for node in ("v(refp)", "v(refn)")}
    out["clk_out"] = clock_check(time, waves["v(clk_out)"], vdd, window)
    out["divide_ratio"] = out["clk_out"]["mean_period_s"] / out["core_period_s"]
    return out


def verdict(settings: Mapping[str, dict]) -> dict:
    """The record's checks over both solver settings."""
    base, refined = settings["default"], settings["refined"]
    change = refined["core_period_s"] / base["core_period_s"] - 1.0
    checks = {
        "timing_within_0.05pct": all(s["timing_check"] for s in settings.values()),
        "period_change_below_0.05pct": abs(change) < CONVERGENCE_LIMIT,
        "at_least_64_core_periods": all(s["cycles"] >= MIN_CYCLES for s in settings.values()),
        "clock_steady": all(s["clk_out"]["steady"] for s in settings.values()),
    }
    low, high = ESTIMATE_D
    d = refined["delay_share"]
    return {"checks": checks, "status": "pass" if all(checks.values()) else "fail",
            "period_change_fraction": change,
            "delay_share_vs_estimate": "below" if d < low else "above" if d > high else "within",
            "delay_sensitivity": delay_sensitivity(d)}


#: Fractional comparator-delay changes ``dB/B`` the record's Section 5
#: sensitivity line quotes.
DELAY_CHANGES = (-0.5, 0.1, 1.0)


def delay_sensitivity(d: float, changes: Sequence[float] = DELAY_CHANGES) -> dict:
    """Spec Section 5 at delay share ``d``: for each fractional delay change
    ``dB/B`` in ``changes``, the first-order frequency change ``-d * dB/B``
    (``A`` held fixed) and the exact finite change ``1 / (1 + d * dB/B) - 1``."""
    return {f"{change:+g}": {"first_order_df_f": -d * change,
                             "finite_df_f": 1.0 / (1.0 + d * change) - 1.0} for change in changes}


def load_waves(report: Mapping, report_path: Path, drive: float | None = None) -> tuple[list, dict, dict]:
    """``(time, {vector: samples}, file identity)`` of the one unit of
    ``report`` (the unit whose corner id names ``vchg`` at ``drive`` volts, when
    given)."""
    def forced(corner_id: str) -> bool:
        found = re.search(r"[/_]vchg=([\d.]+)", corner_id)
        return bool(found) and abs(float(found.group(1)) - drive) < 1e-6

    units = [u for u in report["corners"] if drive is None or forced(u["corner_id"])]
    if len(units) != 1 or units[0].get("status") != "pass":
        raise ValueError(f"{report_path}: expected one passing unit, got "
                         f"{[(u['corner_id'], u.get('status')) for u in units]}")
    path = Path(units[0]["artifacts"]["waveform"])
    if not path.is_absolute():
        # relative to ``klt sim``'s ``-o`` directory: ``out/`` beside the report
        # (:func:`harness.klt_sim.prepare`), or the report's own directory
        beside = Path(report_path).parent
        path = beside / "out" / path if (beside / "out" / path).is_file() else beside / path
    data = path.read_bytes()
    doc = json.loads(data)
    columns = list(zip(*doc["points"]))
    names = [v["name"].lower() for v in doc["variables"]]
    waves = dict(zip(names[1:], columns[1:]))
    return list(columns[0]), waves, {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def record(run_dir: Path, experiment_dir: Path, *, point, claim: str,
           extra: dict, judged_by: dict, supersedes: str | None = None) -> tuple[Path, dict]:
    """Judge the three reports under ``run_dir/{default,refined,rc}`` and write the
    append-only record; the waveforms themselves are too large to keep and are
    named by hash. The corner and the TRIM code are read from the unit ids of
    all three reports. Each report is read once (:func:`harness.klt_sim.read_json`):
    what is judged, what the record ID's digest suffix names and what is kept
    under ``runs/`` are the bytes of that read."""
    run_dir = Path(run_dir)
    paths = {label: run_dir / label / "report.json" for label in (*SETTINGS, "rc")}
    captured = {label: klt_sim.read_json(path) for label, path in paths.items()}
    if supersedes and not (Path(experiment_dir) / "records" / f"{supersedes}.json").is_file():
        raise ValueError(f"no record {supersedes!r} to supersede")
    requests = {}
    for label in paths:
        request = next((run_dir / label).glob("*.request.json"), None)
        if request is None:
            raise ValueError(f"{run_dir / label}: no *.request.json")
        requests[label] = klt_sim.read_json(request)
        if label in SETTINGS:
            check_request(label, requests[label].body)
    reports = {label: read.body for label, read in captured.items()}
    sources = {label: oscrecord.provenance_of(report, point, None) for label, report in reports.items()}
    codes = {oscrecord.code_of(str(u.get("corner_id")))
             for report in reports.values() for u in report["corners"]}
    if codes != {CODE}:
        raise ValueError(f"expected every unit at TRIM code {CODE}, the reports hold {sorted(codes)}")
    waveforms: dict = {}
    probes = {}
    for name, rail in (("H", point.vdd), ("L", 0.0)):
        time, waves, waveforms[f"probe_{name}"] = load_waves(reports["rc"], paths["rc"], rail)
        probes[name] = probe_from_waves(time, waves["v(cap)"], waves["i(vcap)"], waves["v(drv)"],
                                        rail, point.vdd)
    settings = {}
    for label, (analysis, tolerances) in SETTINGS.items():
        time, waves, waveforms[label] = load_waves(reports[label], paths[label])
        settings[label] = {"analysis": analysis, **tolerances, "max_timestep_s": MAX_STEP_S[label],
                           **analyse(time, waves, point.vdd, probes)}
    judged = verdict(settings)
    stem = oscrecord._stem(captured["default"])
    rec = {
        "record_id": stem,
        **({"supersedes": supersedes} if supersedes else {}),
        "stage": "schematic",
        "signoff": "none (spec/target-spec.md is Status: proposed; characterization only)",
        "claim": claim,
        **judged,
        **sources["default"],
        "corner": point.corner_id,
        "code": codes.pop(),
        "limits": {"timing_fraction": TIMING_LIMIT, "period_change_fraction": CONVERGENCE_LIMIT},
        "settings": settings,
        "ramp_law": {
            "formula": "t = R*C*ln((V_inf - V_start)/(V_inf - V_trip))",
            "source": "timing-node ramp probe (sim/comparator-delay-rc) of the same design netlist and "
                      "code: drive forced, CAP ramped by a source; R and V_inf from the static current "
                      "at the two measured voltages, C from the up/down current difference. No "
                      "oscillation period enters.",
            "probes": {name: p.as_dict() for name, p in probes.items()},
        },
        "waveforms_not_retained": waveforms,
        "extra": extra,
        "judged_by": judged_by,
    }
    companions = {f"{label}-report.json": captured[label] for label in ("refined", "rc")}
    companions.update({f"{label}-request.json": read for label, read in requests.items()})
    records = oscrecord._store(captured["default"], Path(experiment_dir), rec, companions)
    (records / f"{stem}.md").write_text(render(rec))
    return records / f"{stem}.json", rec


def render_sensitivity(rec: Mapping) -> str:
    """The Section 5 delay-sensitivity paragraph: ``-d * dB/B`` at the measured
    share, with its fixed-``A`` assumption and what one nominal point cannot show."""
    d = rec["settings"]["refined"]["delay_share"]
    lines = "".join(
        f"- `dB/B = {change}`: `df/f` = {entry['first_order_df_f'] * 100:+.2f} % (first order), "
        f"{entry['finite_df_f'] * 100:+.2f} % (finite)\n"
        for change, entry in rec["delay_sensitivity"].items())
    return (
        "\n## Delay sensitivity (spec Section 5)\n\n"
        f"With `T_core = A + B`, `A` the time outside comparator propagation and `B = delay_H + "
        f"delay_L`, the first-order frequency change for a small fractional delay change at fixed `A` "
        f"is `df/f = -d * dB/B`. At the refined setting's d = {d * 100:.2f} %:\n\n" + lines +
        "\nThe finite form is `1 / (1 + d * dB/B) - 1`. Both hold `A` fixed: a delay change also "
        "moves the switch instant, and with it the next ramp's start voltage, so `A` may itself "
        "depend on `B`. A single point measures neither `dB/B` over temperature nor the "
        "ramp contribution to a frequency change; this section states a sensitivity, it records no "
        "measurement.\n"
    )


def _mv(volts: float, digits: int = 2) -> str:
    return f"{round(volts * 1e3, digits) + 0.0:+.{digits}f} mV"


#: A reference or trip voltage moving less than this over the window counts as
#: settled in the record's limitations.
SETTLED_MV = 1.0


def render_limitations(settings: Mapping, labels: Sequence[str]) -> str:
    """What the grading window and cycle count of this record cannot show."""
    first = settings[labels[0]]
    window = first["window_s"]
    refs = first["reference_at_window_v"]
    ref_text = "; ".join(
        f"`{node}` reads {levels[0]:.4f} V at the window start and {levels[1]:.4f} V at its end "
        f"({_mv(levels[1] - levels[0])})" for node, levels in refs.items())
    trip = {p: first["phases"][p]["v_trip_last"] - first["phases"][p]["v_trip_first"] for p in PHASES}
    drift = ", ".join(f"{_mv(trip[p])} ({p})" for p in PHASES)
    settled = max(abs(v) for v in trip.values()) * 1e3 <= SETTLED_MV
    cycles = ", ".join(f"{s['cycles']} ({label})" for label, s in settings.items())
    return (
        "\n## Limitations of this window\n\n"
        f"- The window is [{window[0] * 1e6:.3f}, {window[1] * 1e6:.3f}] us of simulated time "
        f"({WINDOW_S[0] * 1e6:g} to {WINDOW_S[1] * 1e6:g} us after EN), Section 7.1's grading window.\n"
        f"- The references at the window boundaries: {ref_text}. These are samples at whatever phase "
        "of the cycle the boundary falls, ripple included; the trip voltage, read at the same phase each "
        f"cycle, moves {drift} from the first to the last graded cycle"
        + (", so these are not steady-state cycles and the mean core period is not a settled period.\n"
           if not settled else f", within {SETTLED_MV:g} mV: settled to the resolution of this record.\n")
        + f"- {cycles} core periods are graded, against Section 7.1's minimum of {MIN_CYCLES}: the "
        "mean is over the whole window.\n"
        "- TRIM code 125 is held; it is not the calibrated `code_opt` of this corner, so the record "
        "is no G_cal or G_vt point.\n"
    )


def render_diagnostics(settings: Mapping) -> str:
    """The ramp-error breakdown of :func:`ramp_diagnostics` as a table."""
    labels = list(settings)
    text = ("\n## Where the ramp error arises (diagnostic, not graded)\n\n"
            "Mean predicted minus measured ramp time in ps, from the drive switch (offset 0) and from "
            "later offsets into the same ramp. `law` is the graded `R*C*ln` form; `quad` is the "
            "integral of `C(v)/I(v)` over the same probe, which removes the single-`R`, single-`C` "
            "approximation.\n\n| Phase, offset (ns) | "
            + " | ".join(f"{k} law | {k} quad" for k in labels) + " |\n|---|" + "---|" * 2 * len(labels) + "\n")
    for phase in PHASES:
        for i, row in enumerate(settings[labels[0]]["ramp_diagnostics"][phase]):
            cells = []
            for k in labels:
                entry = settings[k]["ramp_diagnostics"][phase][i]
                cells += [f"{entry['ramp_law_error_s'] * 1e12:+.1f}", f"{entry['quadrature_error_s'] * 1e12:+.1f}"]
            text += f"| {phase}, {row['offset_s'] * 1e9:g} | " + " | ".join(cells) + " |\n"
    return text


def render_failing_term(settings: Mapping) -> str:
    """Which part of the ramp-law residual is which, at each setting: the two
    ramps' shares, and what is left when the same probe is integrated."""
    text = "\nWhich term: the residual is the sum of the two ramp predictions' errors (predicted - measured).\n\n"
    for label, setting in settings.items():
        first = {p: setting["ramp_diagnostics"][p][0] for p in PHASES}
        law = {p: first[p]["ramp_law_error_s"] for p in PHASES}
        quad = {p: first[p]["quadrature_error_s"] for p in PHASES}
        total = sum(quad.values())
        text += (f"- {label}: "
                 + ", ".join(f"{p} ramp {law[p] * 1e12:+.1f} ps" for p in PHASES)
                 + f" (limit on the sum: {TIMING_LIMIT * setting['core_period_s'] * 1e12:.1f} ps). "
                 "Integrating `C(v)/I(v)` over the same probe gives "
                 + ", ".join(f"{p} {quad[p] * 1e12:+.1f} ps" for p in PHASES)
                 + f", sum {total * 1e12:+.1f} ps ({total / setting['core_period_s'] * 100:+.3f} %).\n")
    return text + ("\nThe graded quantity stays the `R*C*ln` form; the integral is a diagnostic, and changing "
                   "the graded law is not done by this record.\n")


def render(rec: Mapping) -> str:
    """The record as Markdown."""
    settings = rec["settings"]
    labels = list(settings)
    ns = lambda s: f"{s * 1e9:.4f}"

    def row(name, get):
        return f"| {name} | " + " | ".join(get(settings[k]) for k in labels) + " |\n"

    text = (
        f"# Core phase-time record {rec['record_id']}\n\n"
        f"Schematic-stage characterization of design/rcosc.spice; it claims no spec-row signoff.\n\n"
        + (f"Supersedes `{rec['supersedes']}`, which is kept: it was taken at looser solver settings "
           "on an earlier, shorter window where the references were still settling.\n\n"
           if rec.get("supersedes") else "") +
        f""
        f"- Status: **{rec['status']}** ({rec['backend']})\n"
        f"- Corner: `{rec['corner']}`, TRIM code {rec['code']}\n"
        f"- Netlist: `design/rcosc.spice` sha256 `{rec['extra']['dut']['sha256']}`\n"
        f"- Window: [{settings[labels[0]]['window_s'][0] * 1e6:.3f}, "
        f"{settings[labels[0]]['window_s'][1] * 1e6:.3f}] us of simulated time ({WINDOW_S[0] * 1e6:g} to "
        f"{WINDOW_S[1] * 1e6:g} us after EN), the grading window of spec Section 7.1.\n\n"
        "| Quantity | " + " | ".join(labels) + " |\n|---|" + "---|" * len(labels) + "\n"
    )
    for key in ("reltol", "vntol", "chgtol"):
        text += row(key, lambda s: f"{s[key]:g}")
    text += row("max timestep (ns)", lambda s: ns(s["max_timestep_s"]))
    text += row("core periods graded", lambda s: str(s["cycles"]))
    text += row("mean core period T_core (ns)", lambda s: ns(s["core_period_s"]))
    text += row("divide ratio (CLK_OUT / core)", lambda s: f"{s['divide_ratio']:.4f}")
    for phase in PHASES:
        for key, title in (("v_start", "ramp start voltage (V)"), ("v_trip", "trip voltage (V)")):
            text += row(f"{phase}: {title}", lambda s: f"{s['phases'][phase][key]:.4f}")
        for key, title in (("ramp_s", "ramp, measured"), ("predicted_ramp_s", "ramp, ramp law"),
                           ("delay_s", "comparator delay"), ("switch_s", "latch + driver")):
            text += row(f"{phase}: {title} (ns)", lambda s: ns(s["phases"][phase][key]))
        text += row(f"{phase}: comparator delay min / max (ns)", lambda s: (
            f"{ns(s['phases'][phase]['delay_min_s'])} / {ns(s['phases'][phase]['delay_max_s'])}"))
        text += row(f"{phase}: latch after decision (ns)",
                    lambda s: ns(s["phases"][phase]["latch_after_decision_s"]))
        text += row(f"{phase}: driver after latch (ns)", lambda s: ns(
            s["phases"][phase]["switch_s"] - s["phases"][phase]["latch_after_decision_s"]))
        text += row(f"{phase}: trip voltage drift, first to last cycle", lambda s: _mv(
            s["phases"][phase]["v_trip_last"] - s["phases"][phase]["v_trip_first"], 3))
        text += row(f"{phase}: R (kohm) / C (pF) / V_inf (V)", lambda s: (
            f"{s['phases'][phase]['r_ohm'] / 1e3:.4f} / {s['phases'][phase]['c_f'] * 1e12:.4f} / "
            f"{s['phases'][phase]['v_inf']:.4f}"))
    text += row("predicted total (ns)", lambda s: ns(s["predicted_total_s"]))
    text += row("residual, predicted - measured (ns)", lambda s: ns(s["residual_s"]))
    text += row("residual / T_core", lambda s: f"{s['residual_fraction'] * 100:+.3f} %")
    text += row("within 0.05 %", lambda s: "yes" if s["timing_check"] else "**no**")
    text += row("delay share d", lambda s: f"{s['delay_share'] * 100:.2f} %")
    text += row("B = delay_H + delay_L (ns)", lambda s: ns(
        s["phases"]["H"]["delay_s"] + s["phases"]["L"]["delay_s"]))
    text += row("A = T_core - B (ns)", lambda s: ns(
        s["core_period_s"] - s["phases"]["H"]["delay_s"] - s["phases"]["L"]["delay_s"]))
    text += (
        f"\nMean core period change, default to refined: {rec['period_change_fraction'] * 100:+.4f} % "
        "(limit 0.05 %).\n"
        f"Measured d is **{rec['delay_share_vs_estimate']}** the 14 to 23 % estimate of "
        "design/design-notes.md.\n\n"
        "## Checks\n\n" + "".join(f"- {k}: {'holds' if v else '**fails**'}\n" for k, v in rec["checks"].items())
    )
    if not rec["checks"]["timing_within_0.05pct"]:
        text += ("\nThe timing check failed: per spec Section 6.3 step 3 this point's R6 evidence is "
                 "incomplete. The limit is unchanged.\n")
        text += render_failing_term(settings)
    if not rec["checks"]["period_change_below_0.05pct"]:
        closer = min(settings, key=lambda k: abs(settings[k]["residual_fraction"]))
        text += ("\nThe solver-convergence check failed: the mean core period moved by more than 0.05 % "
                 "between the two settings (spec Section 7.1), so neither setting's timings are shown "
                 f"converged; `{closer}` carries the smaller residual.\n")
    text += render_diagnostics(settings) + render_sensitivity(rec) + render_limitations(settings, labels)
    text += (
        "\n## Ramp law\n\n"
        f"`{rec['ramp_law']['formula']}`. {rec['ramp_law']['source']}\n\n"
        "The measured intervals sum to the period by construction, so the residual is the error of "
        "the two predicted ramp times. Waveforms are not retained (size); the JSON record names them "
        "by sha256, and runs/ keeps the requests and reports. No crossing-time uncertainty "
        "enclosure (spec Section 7.1) is derived.\n"
    )
    return text
