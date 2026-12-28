"""BLOCK-SPECIFIC: fixed-window period jitter with crossing enclosures (issue #56).

Spec Section 7.4 on one ``CLK_OUT`` trace. Every rising half-supply crossing
is enclosed by its linear-interpolation crossing plus or minus an
interpolation half-width (the trace's curvature over the enclosing solver
interval) and a solver term (as the plan declares it: the largest rising or
falling crossing shift between the noise-off grading and half-step runs). The periods, their mean interval, the per-period
deviations and the RMS interval ``[J_lo, J_hi]`` follow the Section 7.4
arithmetic, so the interval also covers adjacent periods that share a
crossing. The grade composes that numerical interval with the in-band
stimulus uncertainty and the omitted-band contribution; a term that is not
bounded is named and the verdict is ``unresolved``.

Standard library only; the traces come from :mod:`harness.jitterbench`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from statistics import fmean, pstdev

PASS, FAIL, UNRESOLVED = "pass", "fail", "unresolved"


# ---- crossings ----------------------------------------------------------------

@dataclass(frozen=True)
class Crossing:
    """A like-direction crossing of ``level`` between trace points ``k`` and ``k + 1``."""

    k: int
    t: float
    t0: float
    t1: float
    v0: float
    v1: float
    half_width: float
    solver_s: float | None = None

    @property
    def a(self) -> float:
        return self.t - self.half_width - (self.solver_s or 0.0)

    @property
    def b(self) -> float:
        return self.t + self.half_width + (self.solver_s or 0.0)


def second_difference(time: list[float], value: list[float], k: int) -> float | None:
    """``f''`` over ``time[k-1] .. time[k+1]``, or ``None`` at a trace end."""
    if k < 1 or k + 1 >= len(time):
        return None
    h0, h1 = time[k] - time[k - 1], time[k + 1] - time[k]
    if h0 <= 0 or h1 <= 0:
        return None
    return 2.0 * ((value[k + 1] - value[k]) / h1 - (value[k] - value[k - 1]) / h0) / (h0 + h1)


def find_crossings(time: list[float], value: list[float], level: float, direction: str,
                   solver_s: float | None = None) -> list[Crossing]:
    """Like-direction crossings of ``level`` with their interpolation half-widths.

    The half-width is the time error of linear interpolation on the bracketing
    interval: ``h^3 |f''| / (8 |dv|)``, the voltage error ``h^2 |f''| / 8`` of a
    curve with the largest second difference of this interval or its
    neighbours, divided by the interval's own slope.
    """
    if direction not in ("rising", "falling"):
        raise ValueError(f"direction must be rising or falling, got {direction!r}")
    out: list[Crossing] = []
    for k in range(1, len(time)):
        t0, t1, v0, v1 = time[k - 1], time[k], value[k - 1], value[k]
        if t1 <= t0 or v1 == v0:
            continue
        if direction == "rising" and not v0 < level <= v1:
            continue
        if direction == "falling" and not v0 > level >= v1:
            continue
        curvature = [abs(d) for d in (second_difference(time, value, k - 1),
                                      second_difference(time, value, k))
                     if d is not None]
        f2 = max(curvature, default=0.0)
        h = t1 - t0
        out.append(Crossing(k, t0 + (level - v0) * h / (v1 - v0), t0, t1, v0, v1,
                            h ** 3 * f2 / (8.0 * abs(v1 - v0)), solver_s))
    return out


def paired_shift(rises: list[Crossing], halves: list[Crossing]) -> float:
    """The largest crossing shift between two settings of one realization."""
    if len(rises) != len(halves) or not rises:
        raise ValueError("the two settings hold different crossing counts")
    return max(abs(a.t - b.t) for a, b in zip(rises, halves))


def solver_term_from(units: dict, level: float, end_s: float) -> tuple[float | None, str]:
    """The declared solver term and, when it is unbounded (``None``), why.

    It comes from the noise-off pair, which must cover ``end_s`` (the end of
    the noise-on window reached) and hold the same crossings in both traces.
    """
    absent = [n for n in ("noise-off", "noise-off-half") if n not in units]
    if absent:
        return None, f"not run: {', '.join(absent)}"
    off, half = units["noise-off"], units["noise-off-half"]
    if min(off["time"][-1], half["time"][-1]) < end_s - 1e-12:
        return None, "the noise-off pair stops before the noise-on window reached"
    shifts = []
    for direction in ("rising", "falling"):
        a = find_crossings(off["time"], off["value"], level, direction)
        b = find_crossings(half["time"], half["value"], level, direction)
        if len(a) != len(b) or not a:
            return None, f"the noise-off pair holds different {direction} crossing counts"
        shifts.append(paired_shift(a, b))
    return max(shifts), "noise-off pair"


# ---- one setting ---------------------------------------------------------------

@dataclass
class Setting:
    """The Section 7.4 statistics of one trace over one window."""

    window_s: tuple[float, float]
    nominal_period_s: float
    min_periods: int
    level_fraction: float
    vdd: float
    n: int = 0
    periods: list[float] = field(default_factory=list)
    period_bounds: list[tuple[float, float]] = field(default_factory=list)
    period_edges: list[tuple[int, int, int]] = field(default_factory=list)
    mean_s: float = 0.0
    mean_bounds: tuple[float, float] = (0.0, 0.0)
    rms_s: float = 0.0
    rms_bounds: tuple[float, float] | None = None
    cycle_to_cycle_s: float = 0.0
    max_half_width_s: float = 0.0
    max_solver_term_s: float | None = None
    window_complete: bool = False
    trace_end_s: float = 0.0
    boundary_straddle: bool = False
    first_gap_bounds: tuple[float, float] | None = None
    last_gap_bounds: tuple[float, float] | None = None
    max_gap_bounds: tuple[float, float] | None = None
    gap_ok: bool | None = None
    level_failures: list[int] = field(default_factory=list)
    falling_count_ok: bool | None = None
    clock_verdict: str = UNRESOLVED
    clock_reason: str = ""

    @property
    def rms_fraction(self) -> float:
        return self.rms_s / self.mean_s if self.mean_s > 0 else math.inf

    @property
    def rms_fraction_bounds(self) -> tuple[float, float] | None:
        if self.rms_bounds is None:
            return None
        lo, hi = self.mean_bounds
        return (self.rms_bounds[0] / hi, self.rms_bounds[1] / lo) if lo > 0 else None


def _rms(values: list[float]) -> float:
    return math.sqrt(fmean(v * v for v in values)) if values else 0.0


def _gap_fail(smallest: float, nominal: float) -> bool:
    return smallest > 2.0 * nominal


def analyse(time: list[float], value: list[float], *, vdd: float, window_s: tuple[float, float],
            nominal_period_s: float, min_periods: int, solver_s: float | None = None,
            level_fraction: float = 0.5, high_fraction: float = 0.9, low_fraction: float = 0.1) -> Setting:
    """Judge one trace over ``window_s`` (absolute times, after ``EN``)."""
    if len(time) < 2 or len(time) != len(value) or any(time[i] <= time[i - 1] for i in range(1, len(time))):
        raise ValueError("the trace needs at least two points at increasing times")
    w0, w1 = window_s
    if not w0 < w1:
        raise ValueError("the window must be [start, end] with start < end")
    level = vdd * level_fraction
    s = Setting(window_s, nominal_period_s, min_periods, level_fraction, vdd)
    rises = find_crossings(time, value, level, "rising", solver_s)
    falls = find_crossings(time, value, level, "falling", solver_s)
    s.trace_end_s = time[-1]
    s.window_complete = time[-1] >= w1
    s.max_half_width_s = max((r.half_width for r in rises), default=0.0)
    s.max_solver_term_s = solver_s
    if not rises:
        s.clock_verdict, s.clock_reason = FAIL, "no_rising_crossing"
        return s
    inside = [r for r in rises if r.b >= w0 and r.a <= w1]
    if not inside:
        s.clock_verdict, s.clock_reason = FAIL, "no_rising_crossing_in_window"
        return s
    # complete periods: rise i and rise i+1 both contained under the enclosures
    contained = []
    for a, b in zip(inside, inside[1:]):
        if a.a >= w0 and b.b <= w1:
            contained.append((a, b))
        elif a.a < w0 <= a.b or b.a <= w1 < b.b:
            s.boundary_straddle = True
    if contained:
        s.first_gap_bounds = (inside[0].a - w0, inside[0].b - w0)
        s.last_gap_bounds = (w1 - contained[-1][1].b, w1 - contained[-1][1].a)
    gaps = [(b.a - a.b, b.b - a.a) for a, b in zip(inside, inside[1:])]
    if gaps:
        s.max_gap_bounds = (max(g[0] for g in gaps), max(g[1] for g in gaps))
        s.gap_ok = not _gap_fail(s.max_gap_bounds[0], nominal_period_s)
    else:
        s.gap_ok = None
    if s.first_gap_bounds is not None and _gap_fail(s.first_gap_bounds[0], nominal_period_s):
        s.gap_ok = False
    if s.window_complete and s.last_gap_bounds is not None and _gap_fail(s.last_gap_bounds[0], nominal_period_s):
        s.gap_ok = False
    s.n = len(contained)
    if not contained:
        s.clock_verdict, s.clock_reason = FAIL, "no_complete_period_in_window"
        return s
    a0, an = contained[0][0], contained[-1][1]
    falling_ok = True
    for a, b in contained:
        s.periods.append(b.t - a.t)
        s.period_bounds.append((b.a - a.b, b.b - a.a))
        s.period_edges.append((a.k, b.k, -1))
        index = len(s.periods) - 1
        peak, floor = max(value[a.k:b.k + 1]), min(value[a.k:b.k + 1])
        if peak < high_fraction * vdd or floor > low_fraction * vdd:
            s.level_failures.append(index)
        certain = [f for f in falls if f.a > a.b and f.b < b.a]
        straddle = any(not (f.b < a.a or f.a > b.b) and f not in certain for f in falls)
        if len(certain) != 1 or straddle:
            falling_ok = False
        elif certain:
            s.period_edges[index] = (a.k, b.k, certain[0].k)
    s.falling_count_ok = falling_ok
    n = s.n
    s.mean_s = fmean(s.periods)
    s.mean_bounds = ((an.a - a0.b) / n, (an.b - a0.a) / n)
    m_lo, m_hi = s.mean_bounds
    if m_lo <= 0:
        s.clock_verdict, s.clock_reason = FAIL, "non_positive_mean_period"
        return s
    mins, maxes = [], []
    for lo, hi in s.period_bounds:
        d_lo, d_hi = lo - m_hi, hi - m_lo
        mins.append(0.0 if d_lo <= 0 <= d_hi else min(abs(d_lo), abs(d_hi)))
        maxes.append(max(abs(d_lo), abs(d_hi)))
    s.rms_s = _rms([p - s.mean_s for p in s.periods])
    s.rms_bounds = (_rms(mins), _rms(maxes))
    s.cycle_to_cycle_s = _rms([b - a for a, b in zip(s.periods, s.periods[1:])])
    reasons = []
    if s.gap_ok is False:
        reasons.append("gap_over_two_periods")
    if s.level_failures:
        reasons.append("output_level_miss")
    if not s.falling_count_ok:
        reasons.append("falling_crossing_count")
    if s.window_complete and n < min_periods:
        reasons.append(f"fewer_than_{min_periods}_periods")
    if reasons:
        s.clock_verdict, s.clock_reason = FAIL, "+".join(reasons)
    elif not s.window_complete:
        s.clock_verdict, s.clock_reason = UNRESOLVED, "window_incomplete"
    elif s.boundary_straddle:
        s.clock_verdict, s.clock_reason = UNRESOLVED, "window_boundary_straddle"
    else:
        s.clock_verdict, s.clock_reason = PASS, "clock_ok"
    return s


# ---- bounds and the grade --------------------------------------------------------

def power_scale_bounds(num_lo: float, num_hi: float, k_min: float, k_max: float) -> tuple[float, float]:
    """Section 7.4's special case: a common power ratio ``k`` scales RMS jitter
    by ``sqrt(k)`` for the same realization (linear timing response,
    unchanged mean period, one source or a common scale)."""
    if not 0 < k_min <= k_max:
        raise ValueError("the power ratio must satisfy 0 < k_min <= k_max")
    return num_lo / math.sqrt(k_max), num_hi / math.sqrt(k_min)


def full_spectrum_interval(in_band: tuple[float, float], e_out: float | None) -> tuple[float, float] | None:
    """``J_lo = max(0, L_in - E_out)``, ``J_hi = U_in + E_out``; ``None`` when
    the omitted-band contribution ``E_out`` is not bounded."""
    if e_out is None:
        return None
    if e_out < 0:
        raise ValueError("the omitted-band contribution cannot be negative")
    return max(0.0, in_band[0] - e_out), in_band[1] + e_out


def grade(setting: Setting, *, limit_fraction: float, in_band: tuple[float, float] | None,
          e_out: float | None) -> tuple[str, str, tuple[float, float] | None]:
    """The R11 verdict of one setting: its fractional ``[J_lo, J_hi]`` and why.

    A pass needs ``J_hi`` at or below the limit, a failure ``J_lo`` above it
    or an observed clock failure; anything else is ``unresolved``.
    """
    if setting.clock_verdict == FAIL:
        return FAIL, f"clock_failure:{setting.clock_reason}", None
    if setting.clock_verdict != PASS:
        return UNRESOLVED, f"clock_{setting.clock_verdict}:{setting.clock_reason}", None
    if in_band is None:
        return UNRESOLVED, "in_band_stimulus_unbounded", None
    full = full_spectrum_interval(in_band, e_out)
    if full is None:
        return UNRESOLVED, "omitted_band_unbounded", None
    j_lo, j_hi = full
    if j_hi <= limit_fraction:
        return PASS, "j_hi_at_or_below_limit", full
    if j_lo > limit_fraction:
        return FAIL, "j_lo_above_limit", full
    return UNRESOLVED, "interval_crosses_limit", full


def noise_off_floor(off: Setting, on: Setting, ratio: float = 0.1) -> tuple[bool, float | None]:
    """NC-5: the noise-free period spread below ``ratio`` of the noise-on jitter.

    A noise-off trace that fails its clock checks, or too few periods on either
    side to have a spread, is not a floor: it does not pass and has no ratio.
    """
    if off.clock_verdict == FAIL or off.n < 2 or on.n < 2 or not on.rms_s:
        return False, None
    return off.rms_s < ratio * on.rms_s, off.rms_s / on.rms_s


def refinement_change(coarse: Setting, fine: Setting) -> float:
    """The signed relative move of the RMS jitter under step halving."""
    return fine.rms_s / coarse.rms_s - 1.0 if coarse.rms_s else math.inf


def compose_verdict(verdict: str, reason: str, *, nc5_pass: bool | None,
                    refinement: tuple[float, str] | None, max_change: float) -> tuple[str, str]:
    """R11 from the grading setting's grade, NC-5 and the half-step run.

    ``nc5_pass`` is ``None`` without a noise-off unit; ``refinement`` is the
    half-step run's ``(rms_change, verdict)``, ``None`` without one. A pass, or
    a failure on the jitter value, needs both checks. An observed clock failure
    stands without them, but not against a half-step run that disagrees.
    """
    if refinement is not None and refinement[1] != verdict:
        return UNRESOLVED, "half_step_verdict_differs"
    if verdict == UNRESOLVED or (verdict == FAIL and reason.startswith("clock_failure:")):
        return verdict, reason
    if nc5_pass is not True:
        return UNRESOLVED, "nc5_not_run" if nc5_pass is None else "nc5_failed"
    if refinement is None:
        return UNRESOLVED, "half_step_not_run"
    if not abs(refinement[0]) < max_change:
        return UNRESOLVED, "half_step_change_over_limit"
    return verdict, reason


def lower_pulse_peak(value: list[float], setting: Setting, period: int, peak: float) -> list[float]:
    """NC-17: one period's high level scaled down to ``peak`` with its
    half-supply crossings preserved. Every sample from the start of the rising
    crossing segment to the end of the falling one is scaled about the level by
    one factor, which leaves both interpolated crossing times where they were."""
    if not 0 <= period < setting.n:
        raise ValueError(f"period {period} is outside 0..{setting.n - 1}")
    rise_k, next_k, fall_k = setting.period_edges[period]
    level = setting.vdd * setting.level_fraction
    if fall_k < 0:
        raise ValueError(f"period {period} has no single falling crossing")
    out = list(value)
    top = max(value[rise_k - 1:fall_k + 1], default=level)
    if top <= level:
        raise ValueError(f"period {period} has no high level to lower")
    scale = (peak - level) / (top - level)
    for k in range(rise_k - 1, fall_k + 1):
        out[k] = level + (out[k] - level) * scale
    return out


# ---- synthetic traces -----------------------------------------------------------

def synthetic_trace(periods: list[float], vdd: float, *, edge_s: float = 0.4e-9,
                    step_s: float = 0.05e-9, start_s: float = 0.0, duty: float = 0.5,
                    peaks: list[float] | None = None
                    ) -> tuple[list[float], list[float]]:
    """A trapezoid clock with the given periods and per-period peaks (the
    supply by default), with a sample on every half-supply crossing and on
    every corner, and every ``step_s`` in between."""
    corners: list[tuple[float, float]] = [(start_s, 0.0)]
    t = start_s
    for i, period in enumerate(periods):
        high, v = duty * period, (peaks[i] if peaks else vdd)
        # every edge passes through half the supply at the same time whatever the peak
        corners += [(t + edge_s / 2, vdd / 2), (t + edge_s, v), (t + high, v),
                    (t + high + edge_s / 2, vdd / 2), (t + high + edge_s, 0.0), (t + period, 0.0)]
        t += period
    time, value = [corners[0][0]], [corners[0][1]]
    grid = start_s + step_s
    for (t0, v0), (t1, v1) in zip(corners, corners[1:]):
        if t1 <= t0:
            continue
        while grid < t1:
            if grid > time[-1]:
                time.append(grid)
                value.append(v0 + (v1 - v0) * (grid - t0) / (t1 - t0))
            grid += step_s
        time.append(t1)
        value.append(v1)
    return time, value


# ---- the record -------------------------------------------------------------------

def _ps(x: float | None) -> str | None:
    return None if x is None else f"{x * 1e12:.3f}"


def setting_summary(s: Setting) -> dict:
    return {
        "window_s": list(s.window_s), "window_complete": s.window_complete,
        "trace_end_s": s.trace_end_s, "period_count": s.n, "mean_period_s": s.mean_s,
        "mean_period_bounds_s": list(s.mean_bounds),
        "rms_ps": s.rms_s * 1e12, "rms_fraction": s.rms_fraction if s.mean_s > 0 else None,
        "rms_bounds_ps": None if s.rms_bounds is None else [b * 1e12 for b in s.rms_bounds],
        "rms_fraction_bounds": list(s.rms_fraction_bounds) if s.rms_fraction_bounds else None,
        "cycle_to_cycle_ps": s.cycle_to_cycle_s * 1e12,
        "period_min_ps": min(s.periods) * 1e12 if s.periods else None,
        "period_max_ps": max(s.periods) * 1e12 if s.periods else None,
        "max_crossing_half_width_ps": s.max_half_width_s * 1e12,
        "solver_term_ps": _ps(s.max_solver_term_s),
        "first_gap_bounds_ps": None if s.first_gap_bounds is None else [g * 1e12 for g in s.first_gap_bounds],
        "last_gap_bounds_ps": None if s.last_gap_bounds is None else [g * 1e12 for g in s.last_gap_bounds],
        "max_gap_bounds_ps": None if s.max_gap_bounds is None else [g * 1e12 for g in s.max_gap_bounds],
        "gap_ok": s.gap_ok, "level_failures": s.level_failures, "falling_count_ok": s.falling_count_ok,
        "boundary_straddle": s.boundary_straddle, "clock_verdict": s.clock_verdict,
        "clock_reason": s.clock_reason, "periods_ps": [p * 1e12 for p in s.periods],
    }


def record(plan: dict, stimulus: dict, units: dict, *, missing: list[str]) -> dict:
    """The R11 record of the units that ran, against the declared plan."""
    j, point = plan["jitter"], plan["point"]
    en = j["en_rise_s"]
    declared = (en + j["window_after_en_s"][0], en + j["window_after_en_s"][1])
    nominal = 1.0 / 16e6
    rec: dict = {
        "status": "characterization", "stage": "schematic", "signoff": "none",
        "netlist": dict(plan["dut"]), "trim_code": point["trim_code"],
        "point": {k: point[k] for k in ("corner", "temp_c", "vdd", "load_f")},
        "stimulus_record": stimulus["record_id"],
        "generator_seed": plan["generator"]["seed"],
        "declared_window_s": list(declared), "min_periods": j["min_periods"],
        "limit_fraction": j["limits"]["fraction"], "missing_units": missing,
    }
    settings, analyses, reached = {}, {}, None
    for name, u in units.items():
        window = (declared[0], min(declared[1], u["trace_end_s"]))
        reached = window if reached is None else (min(reached[0], window[0]), min(reached[1], window[1]))
        settings[name] = {k: u[k] for k in ("noise", "stop_s", "tmax_s", "solver", "runtime_s", "samples",
                                             "trace_end_s", "sources", "deck_sha256", "deck_bytes", "ngspice")}
        # judged on the declared window, so a short trace is an incomplete window, not a short one
        analyses[name] = analyse(u["time"], u["value"], vdd=point["vdd"], window_s=declared,
                                 nominal_period_s=nominal, min_periods=j["min_periods"])
    if "noise-on" not in analyses:
        rec["r11_verdict"], rec["reason"] = UNRESOLVED, "no_noise_on_unit"
        return rec
    end_s = min(declared[1], units["noise-on"]["time"][-1])
    solver_term, solver_basis = solver_term_from(units, point["vdd"] * j["level_fraction"], end_s)
    # the noise-on settings are enclosed with the same solver term
    for name in ("noise-on", "noise-on-half"):
        if name in units:
            analyses[name] = analyse(units[name]["time"], units[name]["value"], vdd=point["vdd"],
                                     window_s=declared, nominal_period_s=nominal,
                                     min_periods=j["min_periods"], solver_s=solver_term)
    on = analyses["noise-on"]
    ratios = [s["interval"] for s in stimulus["grade"]["main"]["sources"]]
    k_range = (min(r[0] for r in ratios), max(r[1] for r in ratios))
    in_band = None
    if solver_term is None:
        in_band_reason = (f"the solver term of the crossing enclosure is unbounded ({solver_basis}); "
                          "and the in-band power scale is not a common factor (per-source density "
                          "intervals below), with the timing response not verified linear")
    else:
        in_band_reason = ("the in-band power scale is not a common factor (per-source density intervals "
                          "below), with the timing response not verified linear")
    e_out = None
    omitted_reason = ("unbounded: the circuit's timing sensitivity to noise below 390.625 Hz and above "
                      "2.5e8 Hz has not been measured (spec Section 7.4 band extension not run)")
    verdict, reason, full = grade(on, limit_fraction=j["limits"]["fraction"], in_band=in_band, e_out=e_out)
    rec.update({
        "window_reached_s": list(reached) if reached else None,
        "window_complete": on.window_complete,
        "settings": settings,
        "noise_on": {**setting_summary(on), "in_band": {"per_source_density_ratio_min": k_range[0],
                                                         "per_source_density_ratio_max": k_range[1],
                                                         "interval_fraction": in_band, "reason": in_band_reason},
                     "omitted_band": {"e_out_fraction": e_out, "reason": omitted_reason},
                     "full_spectrum_fraction": list(full) if full else None,
                     "verdict": verdict, "reason": reason},
        "solver_term_basis": solver_basis,
    })
    rec["noise_off"] = setting_summary(analyses["noise-off"]) if "noise-off" in analyses else None
    if "noise-off" in analyses:
        ok, ratio = noise_off_floor(analyses["noise-off"], on, j["limits"]["noise_off_ratio"])
        rec["nc5"] = {"pass": ok, "ratio": ratio, "limit": j["limits"]["noise_off_ratio"]}
    else:
        rec["nc5"] = None
    ref = analyses.get("noise-on-half")
    refinement = None
    if ref is not None:
        refinement = (refinement_change(on, ref),
                      grade(ref, limit_fraction=j["limits"]["fraction"], in_band=in_band, e_out=e_out)[0])
    rec["refinement"] = None if refinement is None else {
        "rms_change": refinement[0] if math.isfinite(refinement[0]) else None,
        "verdict_unchanged": refinement[1] == verdict}
    rec["r11_verdict"], rec["reason"] = compose_verdict(
        verdict, reason, nc5_pass=None if rec["nc5"] is None else rec["nc5"]["pass"],
        refinement=refinement, max_change=j["limits"]["half_step_change"])
    nc17 = nc17_control(units["noise-on"], on, point["vdd"], nominal, j["min_periods"], declared)
    rec["nc17"] = nc17
    rec["cost"] = {
        "noise_on_s_per_us": settings["noise-on"]["runtime_s"] / (units["noise-on"]["stop_s"] * 1e6),
        "noise_off_s_per_us": settings["noise-off"]["runtime_s"] / (units["noise-off"]["stop_s"] * 1e6)
        if "noise-off" in settings else None,
        "declared_window_us": (declared[1] - declared[0]) * 1e6,
        "extrapolated_noise_on_hours": settings["noise-on"]["runtime_s"]
        / (units["noise-on"]["stop_s"] * 1e6) * (declared[1] * 1e6) / 3600.0,
        "basis": ("one local unit of each kind to the reached stop (this host, load average about 12 on 8 "
                  "vCPU); two earlier units to 17.015 us were stopped at 3400 s with no output"),
    }
    return rec


def nc17_control(unit: dict, on: Setting, vdd: float, nominal: float, min_periods: int,
                 declared: tuple[float, float], peak: float | None = None) -> dict:
    """NC-17 on the noise-on trace: one pulse's peak lowered to 1.12 V at 1.80 V."""
    peak = 1.12 if peak is None else peak
    period = min(on.n - 1, max(0, on.n // 2))
    value = lower_pulse_peak(unit["value"], on, period, peak)
    fault = analyse(unit["time"], value, vdd=vdd, window_s=on.window_s, nominal_period_s=nominal,
                    min_periods=min_periods)
    return {
        "period": period, "peak_v": peak, "period_count_unchanged": fault.n == on.n,
        "rms_unchanged": math.isclose(fault.rms_s, on.rms_s, rel_tol=1e-12, abs_tol=0.0),
        "gaps_unchanged": fault.gap_ok == on.gap_ok and fault.periods == on.periods,
        "level_fails": fault.level_failures == [period],
        "pass": (fault.n == on.n and math.isclose(fault.rms_s, on.rms_s, rel_tol=1e-12)
                 and fault.gap_ok == on.gap_ok and fault.periods == on.periods
                 and fault.level_failures == [period]),
    }


def render(rec: dict) -> str:
    on, point = rec.get("noise_on"), rec["point"]
    j = rec["window_reached_s"]
    lines = [
        f"# R11 first jitter reading {rec['record_id']}", "",
        f"**Status: characterization; R11 verdict: `{rec['r11_verdict']}` "
        f"({rec['reason']}).** Schematic-stage reading at a provisional code on an incomplete window. "
        "It is not a signoff of R11.", "",
        f"- Point: {point['corner']}, {point['temp_c']} C, {point['vdd']} V, {point['load_f'] * 1e15:g} fF; "
        f"trim code {rec['trim_code']} (nearest 16 MHz at tt in the Section 7.1 sweeps; not a calibrated "
        f"`code_opt`).",
        f"- Netlist: `{rec['netlist']['path']}` sha256 `{rec['netlist']['sha256']}`.",
        f"- Stimulus: record `{rec['stimulus_record']}` (qualified for this netlist and code), "
        f"generator seed {rec['generator_seed']}.",
        f"- Declared window: [{rec['declared_window_s'][0] * 1e6:g}, {rec['declared_window_s'][1] * 1e6:g}] us "
        f"after the EN 50 % crossing; reached: [{j[0] * 1e6:g}, {j[1] * 1e6:g}] us"
        f"{'' if rec['window_complete'] else ' (incomplete)'}.",
        f"- Units: {', '.join(rec['settings'])}; not run: {', '.join(rec['missing_units']) or 'none'}.", "",
    ]
    if on:
        frac = on["rms_fraction"] * 100
        lines += [
            "## Reading (noise on)", "",
            f"- Period count {on['period_count']}; mean period {on['mean_period_s'] * 1e9:.4f} ns "
            f"({1 / on['mean_period_s'] / 1e6:.4f} MHz); periods {on['period_min_ps']:.2f} to "
            f"{on['period_max_ps']:.2f} ps.",
            f"- RMS period jitter **{on['rms_ps']:.2f} ps** = **{frac:.4f} %** of the mean period "
            f"(limit 62.5 ps / 0.1 %); cycle-to-cycle {on['cycle_to_cycle_ps']:.2f} ps.",
            f"- Numerical crossing enclosure: RMS in [{on['rms_bounds_ps'][0]:.2f}, {on['rms_bounds_ps'][1]:.2f}] ps "
            f"(largest interpolation half-width {on['max_crossing_half_width_ps']:.3f} ps; solver term "
            f"{'unbounded: ' + rec['solver_term_basis'] if on['solver_term_ps'] is None else on['solver_term_ps'] + ' ps'}).",
            f"- In-band stimulus uncertainty: {'unbounded' if on['in_band']['interval_fraction'] is None else 'bounded'} "
            f"({on['in_band']['reason']}; per-source density ratio {on['in_band']['per_source_density_ratio_min']:.3f} "
            f"to {on['in_band']['per_source_density_ratio_max']:.3f}).",
            f"- Omitted-band contribution E_out: {on['omitted_band']['reason']}.",
            f"- Full-spectrum interval `[J_lo, J_hi]`: "
            + ("not formed: every term above must be bounded first. " if on['full_spectrum_fraction'] is None
               else f"[{on['full_spectrum_fraction'][0] * 100:.4f} %, {on['full_spectrum_fraction'][1] * 100:.4f} %]. ")
            + "The reading would have to clear 0.1 % / 62.5 ps after every term is bounded.",
            f"- Clock checks on the window reached: gaps {'ok' if on['gap_ok'] else 'FAIL'} (largest "
            f"{on['max_gap_bounds_ps'][0]:.2f}..{on['max_gap_bounds_ps'][1]:.2f} ps against 125000 ps), output levels "
            f"{'ok' if not on['level_failures'] else 'FAIL ' + str(on['level_failures'])}, falling crossings "
            f"{'ok' if on['falling_count_ok'] else 'FAIL'}; verdict `{on['verdict']}` ({on['reason']}).", "",
        ]
    off = rec.get("noise_off")
    if off:
        nc5 = rec["nc5"]
        lines += ["## NC-5 noise floor (noise off, same netlist and settings)", "",
                  f"- Period count {off['period_count']}; RMS period spread {off['rms_ps']:.3f} ps "
                  + ("(no mean period), " if off['rms_fraction'] is None
                     else f"({off['rms_fraction'] * 100:.5f} %), ")
                  + ("no ratio (a trace is not usable as a floor)" if nc5['ratio'] is None
                     else f"{nc5['ratio']:.4f} of the noise-on jitter")
                  + f" against the {nc5['limit']} limit: {'pass' if nc5['pass'] else 'FAIL (R11 unresolved)'}.", ""]
    nc17 = rec.get("nc17")
    if nc17:
        lines += ["## NC-17 low pulse in the jitter trace", "",
                  f"- Period {nc17['period']}'s peak lowered to {nc17['peak_v']} V: the output-level "
                  f"check {'fails on that period only' if nc17['level_fails'] else 'does not fail'}, period "
                  f"count, RMS jitter and gaps {'unchanged' if nc17['rms_unchanged'] and nc17['gaps_unchanged'] and nc17['period_count_unchanged'] else 'CHANGED'}: "
                  f"{'pass' if nc17['pass'] else 'FAIL'}.", ""]
    ref = rec.get("refinement")
    cost = rec.get("cost", {})
    lines += ["## Refinement and cost", ""]
    if ref is None:
        lines += [f"- Half-step run: not run. Measured cost to the reached stop: noise on "
                  f"{cost.get('noise_on_s_per_us', 0):.0f} s per simulated us, noise off "
                  f"{cost.get('noise_off_s_per_us') or 0:.0f} s per us on this host; the declared 256 us window "
                  f"extrapolates to about {cost.get('extrapolated_noise_on_hours', 0):.1f} h for one noise-on unit, "
                  f"beyond the batch fleet's 3600 s job ceiling and this host's rules. R11 is `unresolved`.", ""]
    else:
        moved = "unmeasurable" if ref['rms_change'] is None else f"{ref['rms_change'] * 100:+.2f} %"
        lines += [f"- Half-step run: RMS jitter moved {moved} "
                  f"(limit 10 %); verdict unchanged: {ref['verdict_unchanged']}.", ""]
    lines += ["## Open", "",
              "- The full [5, 261] us window (at least 2048 complete periods), the half-step run on it, "
              "the band extensions and a bounded in-band and omitted-band term: each is needed before "
              "R11 can pass or fail.",
              "- The circuit's timing sensitivity to the injected and omitted noise bands.",
              "- Corners, G_vt and mismatch; the Stretch tier.", ""]
    return "\n".join(lines)
