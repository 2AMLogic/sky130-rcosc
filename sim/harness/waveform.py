"""CLK_OUT waveform extraction: complete periods between like-direction
crossings at half the point's supply, mean frequency, duty cycle, startup time
from the EN edge, and period jitter.

BLOCK-SPECIFIC (sky130-rcosc), layered on the generic core. The input is a
:class:`Trace` -- two parallel sample arrays, as a transient analysis emits
them -- so the same extractors serve an ngspice run and the synthetic hermetic
traces in ``sim/tests/``. Nothing here launches a simulator.

Definitions:

- A *crossing* is where CLK_OUT passes ``vdd / 2`` for the trace's own supply,
  located by linear interpolation between the two bracketing samples.
- A *complete period* runs from one rising crossing to the next; only
  crossings at or after the EN rising edge count.
- *Steady state* is the longest suffix of complete periods in which every
  cycle's frequency lies within ``band`` of the suffix's own mean frequency.
  It must hold at least ``min_cycles`` periods and reach the end of the trace.
- *Frequency* is the reciprocal of the mean steady-state period. *Duty cycle*
  is total high time over total time of the steady-state periods.
- *Startup time* runs from the EN rising edge to the END of the first
  steady-state cycle: a cycle is only known to be in band once it completes.
- *Period jitter* is the RMS deviation of the steady-state periods about
  their mean; *cycle-to-cycle jitter* is the RMS of consecutive differences.

When no sustained steady state is found every steady-state quantity is
``None`` and :attr:`WaveformMeasurement.startup` carries the reason.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .targets import DUTY_MAX, DUTY_MIN, STARTUP_BAND, STARTUP_MAX_S, TARGET_FREQUENCY_HZ

DIRECTIONS = ("rising", "falling")
MIN_STEADY_CYCLES = 10
STALL_FACTOR = 2.0


class TraceError(ValueError):
    """A trace that cannot be measured."""


def validate_trace(trace: Trace) -> list[str]:
    """Why ``trace`` cannot be measured; empty when it can."""
    problems: list[str] = []
    if len(trace.time) != len(trace.value):
        problems.append(f"time and value hold {len(trace.time)} and {len(trace.value)} samples")
    if len(trace.time) < 2:
        problems.append("a trace needs at least two samples")
    if not all(math.isfinite(t) for t in trace.time) or not all(
        math.isfinite(v) for v in trace.value
    ):
        problems.append("every sample must be finite")
    if any(b <= a for a, b in zip(trace.time, trace.time[1:])):
        problems.append("sample times must be strictly increasing")
    if not (math.isfinite(trace.vdd) and trace.vdd > 0):
        problems.append(f"vdd must be a finite positive supply, got {trace.vdd!r}")
    if trace.en_rise_s is not None and not math.isfinite(trace.en_rise_s):
        problems.append(f"en_rise_s must be finite, got {trace.en_rise_s!r}")
    return problems


@dataclass(frozen=True)
class Trace:
    """One sampled CLK_OUT transient at supply ``vdd``.

    ``en_rise_s`` is the time of the EN rising edge the startup time is
    measured from; ``None`` when the trace does not record it.
    """

    time: tuple[float, ...]
    value: tuple[float, ...]
    vdd: float
    en_rise_s: float | None = None
    name: str = ""

    def __post_init__(self) -> None:
        label = self.name or "trace"
        try:
            samples = tuple(float(t) for t in self.time)
            values = tuple(float(v) for v in self.value)
            vdd = float(self.vdd)
            en_rise = None if self.en_rise_s is None else float(self.en_rise_s)
        except (TypeError, ValueError) as exc:
            raise TraceError(f"{label}: samples must be numbers: {exc}") from exc
        object.__setattr__(self, "time", samples)
        object.__setattr__(self, "value", values)
        object.__setattr__(self, "vdd", vdd)
        object.__setattr__(self, "en_rise_s", en_rise)
        problems = validate_trace(self)
        if problems:
            raise TraceError(f"{label} cannot be measured: " + "; ".join(problems))


def crossings(trace: Trace, direction: str, level: float | None = None) -> list[float]:
    """Times at which ``trace`` passes ``level`` (default ``vdd / 2``) in
    ``direction`` (``"rising"`` or ``"falling"``), in time order."""
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {', '.join(DIRECTIONS)}, got {direction!r}")
    threshold = trace.vdd / 2.0 if level is None else level
    found: list[float] = []
    for index in range(1, len(trace.time)):
        t0, t1 = trace.time[index - 1], trace.time[index]
        v0, v1 = trace.value[index - 1], trace.value[index]
        if t1 <= t0 or v1 == v0:
            continue
        if direction == "rising" and not v0 < threshold <= v1:
            continue
        if direction == "falling" and not v0 > threshold >= v1:
            continue
        found.append(t0 + (threshold - v0) * (t1 - t0) / (v1 - v0))
    return found


@dataclass(frozen=True)
class StartupResult:
    """Startup time from the EN rising edge, or why it could not be established."""

    ok: bool
    time_s: float | None = None
    reason: str = ""

    def as_dict(self) -> dict:
        record: dict = {"ok": self.ok, "time_s": self.time_s}
        if self.reason:
            record["reason"] = self.reason
        return record


@dataclass(frozen=True)
class WaveformMeasurement:
    """Steady-state measurements of one trace; ``None`` wherever no steady state was found."""

    name: str
    frequency_hz: float | None
    mean_period_s: float | None
    periods_s: tuple[float, ...]
    duty_cycle: float | None
    startup: StartupResult
    jitter_rms_s: float | None
    cycle_to_cycle_rms_s: float | None

    def drift_pct(self, target_hz: float = TARGET_FREQUENCY_HZ) -> float | None:
        """Signed frequency error from ``target_hz`` in percent."""
        if self.frequency_hz is None:
            return None
        return 100.0 * (self.frequency_hz / target_hz - 1.0)

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "frequency_hz": self.frequency_hz,
            "mean_period_s": self.mean_period_s,
            "periods_s": list(self.periods_s),
            "duty_cycle": self.duty_cycle,
            "startup": self.startup.as_dict(),
            "period_jitter_rms_s": self.jitter_rms_s,
            "cycle_to_cycle_jitter_rms_s": self.cycle_to_cycle_rms_s,
        }


def _steady_state_start(periods: list[float], band: float) -> int:
    """Smallest ``k`` whose suffix ``periods[k:]`` lies entirely within ``band``
    of the suffix's own mean frequency."""
    total = 0.0
    shortest = math.inf
    longest = 0.0
    count = len(periods)
    best = count - 1
    for k in range(count - 1, -1, -1):
        period = periods[k]
        total += period
        shortest = min(shortest, period)
        longest = max(longest, period)
        mean = total / (count - k)
        if longest * (1.0 - band) <= mean <= shortest * (1.0 + band):
            best = k
    return best


def _check_window(band: float, min_cycles: int, stall_factor: float) -> None:
    if not 0.0 < band < 1.0:
        raise ValueError(f"band must be a fraction between 0 and 1, got {band!r}")
    if min_cycles < 2:
        raise ValueError(f"min_cycles must be at least 2, got {min_cycles!r}")
    if stall_factor <= 1.0:
        raise ValueError(f"stall_factor must exceed one period, got {stall_factor!r}")


def measure_waveform(
    trace: Trace,
    *,
    band: float = STARTUP_BAND,
    min_cycles: int = MIN_STEADY_CYCLES,
    stall_factor: float = STALL_FACTOR,
) -> WaveformMeasurement:
    """Extract frequency, duty cycle, startup time and jitter from ``trace``.

    ``band`` is the fraction of the steady frequency a cycle may deviate by
    and still count as settled; ``min_cycles`` is how many such cycles must
    run to the end of the trace; ``stall_factor`` is how many periods of
    silence after the last crossing count as the oscillator having stopped.
    """
    _check_window(band, min_cycles, stall_factor)

    def failed(reason: str) -> WaveformMeasurement:
        return WaveformMeasurement(
            trace.name, None, None, (), None, StartupResult(False, None, reason), None, None
        )

    level = trace.vdd / 2.0
    rises = crossings(trace, "rising", level)
    falls = crossings(trace, "falling", level)
    if trace.en_rise_s is not None:
        rises = [t for t in rises if t >= trace.en_rise_s]
        falls = [t for t in falls if t >= trace.en_rise_s]
    if not rises:
        return failed("CLK_OUT never crossed vdd/2 after the EN rising edge")
    periods = [b - a for a, b in zip(rises, rises[1:])]
    if len(periods) < min_cycles:
        return failed(
            f"CLK_OUT completed only {len(periods)} cycle(s) after the EN rising edge; "
            f"{min_cycles} complete cycles are needed to establish steady state"
        )
    start = _steady_state_start(periods, band)
    steady = periods[start:]
    if len(steady) < min_cycles:
        return failed(
            f"CLK_OUT never sustained {min_cycles} cycles within +/-{band:.0%} of a steady "
            f"frequency (longest in-band run: {len(steady)} cycles)"
        )
    mean_period = math.fsum(steady) / len(steady)
    last_crossing = max(rises[-1], falls[-1]) if falls else rises[-1]
    idle = trace.time[-1] - last_crossing
    if idle > stall_factor * mean_period:
        return failed(
            f"CLK_OUT stopped toggling at {last_crossing:.6e} s; the trace runs "
            f"{idle / mean_period:.1f} periods past the last crossing"
        )
    total = math.fsum(steady)
    high = 0.0
    fall_index = 0
    for index in range(start, len(periods)):
        while fall_index < len(falls) and falls[fall_index] <= rises[index]:
            fall_index += 1
        if fall_index >= len(falls) or falls[fall_index] > rises[index + 1]:
            return failed(f"CLK_OUT period {index} has no falling crossing at vdd/2")
        high += falls[fall_index] - rises[index]
    differences = [b - a for a, b in zip(steady, steady[1:])]
    startup = (
        StartupResult(True, rises[start + 1] - trace.en_rise_s)
        if trace.en_rise_s is not None
        else StartupResult(
            False, None, "the trace records no EN rising edge, so startup time is unmeasurable"
        )
    )
    return WaveformMeasurement(
        name=trace.name,
        frequency_hz=1.0 / mean_period,
        mean_period_s=mean_period,
        periods_s=tuple(steady),
        duty_cycle=high / total,
        startup=startup,
        jitter_rms_s=math.sqrt(math.fsum((p - mean_period) ** 2 for p in steady) / len(steady)),
        cycle_to_cycle_rms_s=math.sqrt(math.fsum(d * d for d in differences) / len(differences)),
    )


@dataclass(frozen=True)
class WaveformLimits:
    """Pass/fail limits for one waveform; ``None`` disables a check."""

    target_hz: float = TARGET_FREQUENCY_HZ
    duty_window: tuple[float, float] = (DUTY_MIN, DUTY_MAX)
    startup_max_s: float = STARTUP_MAX_S
    drift_limit_pct: float | None = None
    jitter_max_s: float | None = None


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class WaveformVerdict:
    checks: tuple[Check, ...]

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)

    @property
    def failures(self) -> tuple[str, ...]:
        return tuple(check.name for check in self.checks if not check.passed)


def _bounded_check(
    name: str,
    value: float | None,
    limit: float,
    label: str,
    unit: str,
    scale: float = 1.0,
    *,
    signed: bool = False,
) -> Check:
    """A check that ``|value|`` stays within ``limit``; an unmeasured value fails."""
    if value is None:
        return Check(name, False, f"{label} not measured")
    shown = f"{value * scale:+.4f}" if signed else f"{value * scale:.4f}"
    return Check(
        name, abs(value) <= limit, f"{label} {shown} {unit}, limit +/-{limit * scale:.4f} {unit}"
    )


def evaluate_waveform(measurement: WaveformMeasurement, limits: WaveformLimits) -> WaveformVerdict:
    """Judge one measurement against ``limits``."""
    startup = measurement.startup
    startup_detail = startup.reason
    if startup.ok:
        startup_detail = (
            f"startup {startup.time_s * 1e6:.4f} us, limit {limits.startup_max_s * 1e6:.4f} us"
        )
    low, high = limits.duty_window
    duty = measurement.duty_cycle
    checks = [
        Check("startup", startup.ok and startup.time_s <= limits.startup_max_s, startup_detail),
        Check(
            "duty_cycle",
            duty is not None and low <= duty <= high,
            "duty cycle not measured"
            if duty is None
            else f"duty cycle {duty:.2%}, window {low:.0%}-{high:.0%}",
        ),
    ]
    if limits.drift_limit_pct is not None:
        checks.append(
            _bounded_check(
                "frequency_drift",
                measurement.drift_pct(limits.target_hz),
                limits.drift_limit_pct,
                "frequency drift",
                "%",
                signed=True,
            )
        )
    if limits.jitter_max_s is not None:
        checks.append(
            _bounded_check(
                "period_jitter",
                measurement.jitter_rms_s,
                limits.jitter_max_s,
                "RMS period jitter",
                "ps",
                scale=1e12,
            )
        )
    return WaveformVerdict(tuple(checks))
