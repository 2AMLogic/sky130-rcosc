"""Synthetic behavioural RC oscillator: the hermetic stand-in for ngspice.

BLOCK-SPECIFIC (sky130-rcosc). A relaxation oscillator's period is set by an
RC product, ``T = 2*R*C*ln(k) + 2*t_comp``, so this model varies the period
with the trim code, the supply and the temperature, and lays the cycles out
as a trapezoidal CLK_OUT waveform. Faults are planted as model parameters --
a startup transient (``startup_cycles`` / ``startup_stretch``), a
deterministic per-cycle period deviation standing in for ``trnoise``
(``period_deviation``), an asymmetric duty cycle, and a stalled output
(``stall_after_cycles``) -- so the extractors in :mod:`waveform`,
:mod:`trim` and :mod:`vtsweep` can be tested against traces whose answers
are known in closed form, without a simulator or a PDK.

Each edge is centred on its nominal crossing time and linear across
``edge_time_s``, so sampling with :func:`sample_piecewise_linear` puts a
sample on every corner and linear interpolation recovers the crossing times
exactly; ``exact_corners=False`` samples the plain uniform grid instead, the
way a fixed-step transient analysis does.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .corners import CORNERS, PvtPoint
from .targets import CALIBRATION_TEMP_C, CALIBRATION_VDD_V
from .trim import TrimSweep
from .waveform import Trace

EDGE_TIME_FRACTION = 0.05


def sample_piecewise_linear(
    corners: tuple[tuple[float, float], ...],
    t_start: float,
    t_stop: float,
    t_step: float,
    *,
    include_corners: bool = True,
) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """Sample a waveform given as ``(time, value)`` corners.

    The waveform is linear between consecutive corners and flat outside the
    first and last. Samples fall on the uniform ``t_step`` grid from
    ``t_start`` to ``t_stop`` (the trace always ends at ``t_stop``); with
    ``include_corners`` every corner time inside the window is a sample too,
    which makes the sampled trace reproduce the waveform exactly.
    """
    if not corners:
        raise ValueError("the waveform needs at least one corner")
    if not t_step > 0 or not t_stop > t_start:
        raise ValueError("t_step must be positive and t_stop must exceed t_start")
    if any(b <= a for (a, _), (b, _) in zip(corners, corners[1:])):
        raise ValueError("corner times must be strictly increasing")
    intervals = int(math.floor((t_stop - t_start) / t_step + 1e-9))
    grid = [t_start + i * t_step for i in range(intervals + 1)]
    if grid[-1] < t_stop - t_step * 1e-9:
        grid.append(t_stop)
    if include_corners:
        grid += [t for t, _ in corners if t_start < t < t_stop]
    first, last = corners[0][0], corners[-1][0]
    times: list[float] = []
    values: list[float] = []
    segment = 0
    for t in sorted(grid):
        if times and t <= times[-1]:
            continue
        if t <= first:
            value = corners[0][1]
        elif t >= last:
            value = corners[-1][1]
        else:
            while corners[segment + 1][0] <= t:
                segment += 1
            (t0, v0), (t1, v1) = corners[segment], corners[segment + 1]
            value = v0 + (v1 - v0) * (t - t0) / (t1 - t0)
        times.append(t)
        values.append(value)
    return tuple(times), tuple(values)


@dataclass(frozen=True)
class SyntheticOscillator:
    """A behavioural oscillator whose frequency is linear in trim code,
    supply and temperature around its nominal point.

    ``base_frequency_hz`` is the frequency at code 0, 1.80 V and 25 °C;
    ``trim_step_hz`` is the frequency change per code; the gains are the
    fractional frequency change per volt and per degree away from nominal.
    """

    base_frequency_hz: float = 16.4e6
    trim_step_hz: float = -40e3
    trim_bits: int = 5
    vdd_gain_per_v: float = 0.0
    temp_gain_per_c: float = 0.0
    duty_cycle: float = 0.5
    period_deviation: tuple[float, ...] = ()
    startup_cycles: int = 0
    startup_stretch: float = 0.0
    stall_after_cycles: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "period_deviation", tuple(self.period_deviation))
        if not (math.isfinite(self.base_frequency_hz) and self.base_frequency_hz > 0):
            raise ValueError(
                f"base_frequency_hz must be a finite positive frequency, "
                f"got {self.base_frequency_hz!r}"
            )
        if not math.isfinite(self.trim_step_hz):
            raise ValueError(f"trim_step_hz must be finite, got {self.trim_step_hz!r}")
        if (
            isinstance(self.trim_bits, bool)
            or not isinstance(self.trim_bits, int)
            or self.trim_bits < 1
        ):
            raise ValueError(f"trim_bits must be a positive integer, got {self.trim_bits!r}")
        for name in ("vdd_gain_per_v", "temp_gain_per_c"):
            if not math.isfinite(getattr(self, name)):
                raise ValueError(f"{name} must be finite, got {getattr(self, name)!r}")
        if not 0.0 < self.duty_cycle < 1.0:
            raise ValueError(
                f"duty_cycle must be a fraction between 0 and 1, got {self.duty_cycle!r}"
            )
        for deviation in self.period_deviation:
            if not math.isfinite(deviation) or abs(deviation) >= 1.0:
                raise ValueError(
                    f"period_deviation entries must be finite and below 100 %, got {deviation!r}"
                )
        for name in ("startup_cycles", "stall_after_cycles"):
            value = getattr(self, name)
            if value is None and name == "stall_after_cycles":
                continue
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer, got {value!r}")
        if not (math.isfinite(self.startup_stretch) and self.startup_stretch >= 0.0):
            raise ValueError(
                f"startup_stretch must be finite and non-negative, got {self.startup_stretch!r}"
            )

    def frequency_hz(
        self,
        code: int = 0,
        vdd: float = CALIBRATION_VDD_V,
        temp_c: float = CALIBRATION_TEMP_C,
    ) -> float:
        """Frequency at ``code``, ``vdd`` and ``temp_c``."""
        supply = 1.0 + self.vdd_gain_per_v * (vdd - CALIBRATION_VDD_V)
        temperature = 1.0 + self.temp_gain_per_c * (temp_c - CALIBRATION_TEMP_C)
        return (self.base_frequency_hz + self.trim_step_hz * code) * supply * temperature

    def period_s(
        self,
        code: int = 0,
        vdd: float = CALIBRATION_VDD_V,
        temp_c: float = CALIBRATION_TEMP_C,
    ) -> float:
        """Unjittered, settled period at ``code``, ``vdd`` and ``temp_c``."""
        return 1.0 / self.frequency_hz(code, vdd, temp_c)

    def cycle_periods(
        self,
        code: int = 0,
        vdd: float = CALIBRATION_VDD_V,
        temp_c: float = CALIBRATION_TEMP_C,
        count: int = 1,
    ) -> tuple[float, ...]:
        """The first ``count`` periods, cycle 0 first, with startup stretch and
        the periodic deviation applied."""
        period = self.period_s(code, vdd, temp_c)
        deviations = self.period_deviation
        periods = []
        for cycle in range(count):
            factor = 1.0 + (deviations[cycle % len(deviations)] if deviations else 0.0)
            if cycle < self.startup_cycles:
                factor *= (
                    1.0 + self.startup_stretch * (self.startup_cycles - cycle) / self.startup_cycles
                )
            periods.append(period * factor)
        return tuple(periods)

    def trim_sweep(self, point: PvtPoint | None = None) -> TrimSweep:
        """Frequency at every trim code at ``point`` (default: typical, 25 °C, 1.80 V)."""
        if point is None:
            point = PvtPoint(CORNERS["tt"], CALIBRATION_TEMP_C, CALIBRATION_VDD_V)
        frequencies = tuple(
            self.frequency_hz(code, point.vdd, point.temp_c) for code in range(1 << self.trim_bits)
        )
        return TrimSweep(point=point, frequencies_hz=frequencies)

    def trace(
        self,
        code: int = 0,
        *,
        vdd: float = CALIBRATION_VDD_V,
        temp_c: float = CALIBRATION_TEMP_C,
        cycles: int = 40,
        samples_per_cycle: int = 40,
        en_rise_s: float | None = 0.0,
        start_delay_s: float | None = None,
        edge_time_s: float | None = None,
        exact_corners: bool = True,
        name: str = "",
    ) -> Trace:
        """CLK_OUT from ``t = 0`` over ``cycles`` nominal cycles.

        EN rises at ``en_rise_s`` (``None`` leaves it unrecorded) and the
        first rising edge follows ``start_delay_s`` later (default: one
        period). The window runs ``cycles`` periods past the first edge even
        when the output stalls, so the silence is on the trace.
        """
        if cycles < 1 or samples_per_cycle < 1:
            raise ValueError("cycles and samples_per_cycle must be positive integers")
        if en_rise_s is not None and not (math.isfinite(en_rise_s) and en_rise_s >= 0.0):
            raise ValueError(f"en_rise_s must be a non-negative time, got {en_rise_s!r}")
        period = self.period_s(code, vdd, temp_c)
        delay = period if start_delay_s is None else start_delay_s
        edge = period * EDGE_TIME_FRACTION if edge_time_s is None else edge_time_s
        if not (math.isfinite(delay) and delay >= 0.0):
            raise ValueError(f"start_delay_s must be a non-negative time, got {start_delay_s!r}")
        running = (
            cycles if self.stall_after_cycles is None else min(cycles, self.stall_after_cycles)
        )
        periods = self.cycle_periods(code, vdd, temp_c, running)
        if periods and not 0.0 < edge < min(self.duty_cycle, 1.0 - self.duty_cycle) * min(periods):
            raise ValueError(
                f"edge_time_s {edge:.6g} does not fit inside both the high and the low "
                f"time of every cycle"
            )
        half = edge / 2.0
        first = (0.0 if en_rise_s is None else en_rise_s) + delay
        if first - half < 0.0:
            raise ValueError(
                "the first edge must rise after the trace starts; raise en_rise_s or start_delay_s"
            )
        corners = [(0.0, 0.0)]
        rise = first
        for cycle_period in periods:
            fall = rise + self.duty_cycle * cycle_period
            corners += [
                (rise - half, 0.0),
                (rise + half, vdd),
                (fall - half, vdd),
                (fall + half, 0.0),
            ]
            rise += cycle_period
        times, values = sample_piecewise_linear(
            tuple(corners),
            0.0,
            first + cycles * period,
            period / samples_per_cycle,
            include_corners=exact_corners,
        )
        return Trace(time=times, value=values, vdd=vdd, en_rise_s=en_rise_s, name=name)
