"""One-point digital trim calibration at the nominal (25 °C, 1.80 V) point.

BLOCK-SPECIFIC (sky130-rcosc), layered on the generic core. A
:class:`TrimSweep` is the measured frequency at every trim code at one PVT
point; :func:`calibrate` returns the code closest to the target.

The search is bracketed, so it is only trustworthy on a strictly monotone
``f(TRIM)``: :func:`check_monotonicity` inspects every adjacent code pair
first and :func:`calibrate` / :func:`bracket` refuse a sweep with a reversed
or flat step rather than searching it.

Selecting an end code (``0`` or ``2**N - 1``) is a *trim clip*: the target
fell outside the bracket, or landed inside it but nearest the end, so the
trim has no margin on that side. :attr:`Calibration.clipped` and
:attr:`Calibration.clip_end` flag it; the closest end code is still returned
so the size of the miss is on record.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from .corners import PvtPoint
from .targets import CALIBRATION_TEMP_C, CALIBRATION_VDD_V, TARGET_FREQUENCY_HZ

INCREASING = "increasing"
DECREASING = "decreasing"
POINT_TOLERANCE = 1e-9
LISTED_VIOLATIONS = 5


class TrimSweepError(ValueError):
    """A trim sweep that cannot be calibrated."""


class NonMonotoneTrim(ValueError):
    """``f(TRIM)`` is not strictly monotone, so a bracketed search is untrustworthy."""


@dataclass(frozen=True)
class TrimSweep:
    """Measured frequency at every trim code ``0 .. 2**N - 1`` at one PVT point."""

    point: PvtPoint
    frequencies_hz: tuple[float, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "frequencies_hz", tuple(self.frequencies_hz))
        count = len(self.frequencies_hz)
        problems: list[str] = []
        if count < 2 or count & (count - 1):
            problems.append(f"one frequency per trim code, 2**N of them, is needed; got {count}")
        for code, frequency in enumerate(self.frequencies_hz):
            if _is_frequency(frequency):
                continue
            problems.append(
                f"code {code}: frequency must be a finite positive number, got {frequency!r}"
            )
        if problems:
            raise TrimSweepError(
                f"{self.point.corner_id}: trim sweep is unusable: " + "; ".join(problems)
            )

    @property
    def codes(self) -> int:
        return len(self.frequencies_hz)

    @property
    def bits(self) -> int:
        return self.codes.bit_length() - 1


def _is_frequency(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def _check_target(target_hz: float) -> None:
    if not _is_frequency(target_hz):
        raise ValueError(f"target must be a finite positive frequency, got {target_hz!r}")


@dataclass(frozen=True)
class MonotonicityViolation:
    """One adjacent code pair whose frequency step does not follow the trend."""

    low_code: int
    high_code: int
    low_frequency_hz: float
    high_frequency_hz: float


@dataclass(frozen=True)
class Monotonicity:
    strict: bool
    direction: str | None
    violations: tuple[MonotonicityViolation, ...]


def check_monotonicity(sweep: TrimSweep) -> Monotonicity:
    """Inspect every adjacent code pair for a strict step in one direction.

    ``direction`` is the sweep's overall trend (``"increasing"`` /
    ``"decreasing"``, or ``None`` for a flat sweep); a step that reverses or
    vanishes against that trend is a violation.
    """
    frequencies = sweep.frequencies_hz
    steps = [b - a for a, b in zip(frequencies, frequencies[1:])]
    trend = frequencies[-1] - frequencies[0] or next((step for step in steps if step), 0.0)
    if trend > 0:
        direction = INCREASING
    elif trend < 0:
        direction = DECREASING
    else:
        direction = None
    violations = []
    for code, step in enumerate(steps):
        if direction == INCREASING:
            follows = step > 0
        elif direction == DECREASING:
            follows = step < 0
        else:
            follows = False
        if not follows:
            violations.append(
                MonotonicityViolation(code, code + 1, frequencies[code], frequencies[code + 1])
            )
    return Monotonicity(strict=not violations, direction=direction, violations=tuple(violations))


def _non_monotone_message(sweep: TrimSweep, monotonicity: Monotonicity) -> str:
    described = []
    for violation in monotonicity.violations[:LISTED_VIOLATIONS]:
        step = violation.high_frequency_hz - violation.low_frequency_hz
        described.append(f"code {violation.low_code} -> {violation.high_code} steps {step:+.6g} Hz")
    if len(monotonicity.violations) > LISTED_VIOLATIONS:
        described.append(f"and {len(monotonicity.violations) - LISTED_VIOLATIONS} more")
    return (
        f"{sweep.point.corner_id}: f(TRIM) is not strictly monotone, so a bracketed search "
        f"is untrustworthy: " + "; ".join(described)
    )


@dataclass(frozen=True)
class Bracket:
    """The adjacent code pair the target falls between; ``inside`` is False
    when the target lies beyond the sweep's range, naming the end pair."""

    low_code: int
    high_code: int
    inside: bool


def _search(frequencies: tuple[float, ...], direction: str, target_hz: float) -> Bracket:
    last = len(frequencies) - 1
    rising = direction == INCREASING
    lowest, highest = (
        (frequencies[0], frequencies[last]) if rising else (frequencies[last], frequencies[0])
    )
    if target_hz < lowest:
        return Bracket(0, 1, False) if rising else Bracket(last - 1, last, False)
    if target_hz > highest:
        return Bracket(last - 1, last, False) if rising else Bracket(0, 1, False)
    low, high = 0, last
    while high - low > 1:
        middle = (low + high) // 2
        toward_low = (
            frequencies[middle] <= target_hz if rising else frequencies[middle] >= target_hz
        )
        if toward_low:
            low = middle
        else:
            high = middle
    return Bracket(low, high, True)


def bracket(sweep: TrimSweep, target_hz: float) -> Bracket:
    """Binary-search the adjacent code pair bracketing ``target_hz``."""
    _check_target(target_hz)
    monotonicity = check_monotonicity(sweep)
    if not monotonicity.strict:
        raise NonMonotoneTrim(_non_monotone_message(sweep, monotonicity))
    return _search(sweep.frequencies_hz, monotonicity.direction, target_hz)


@dataclass(frozen=True)
class Calibration:
    """The 1-point trim result: the measured code closest to the target."""

    code: int
    frequency_hz: float
    error_hz: float
    error_pct: float
    clipped: bool
    clip_end: str | None
    bits: int
    target_hz: float
    point: PvtPoint
    monotonicity: Monotonicity
    bracket: Bracket

    @property
    def margin_codes(self) -> int:
        """Codes between the selection and the nearest end of the trim range."""
        return min(self.code, (1 << self.bits) - 1 - self.code)

    def as_dict(self) -> dict:
        return asdict(self)


def calibrate(
    sweep: TrimSweep,
    target_hz: float = TARGET_FREQUENCY_HZ,
    *,
    temp_c: float = CALIBRATION_TEMP_C,
    vdd: float = CALIBRATION_VDD_V,
) -> Calibration:
    """Find the trim code whose measured frequency is closest to ``target_hz``.

    The sweep must have been taken at the calibration point (``temp_c``,
    ``vdd``; by default 25 °C and 1.80 V) and must be strictly monotone.
    Only a finite difference within :data:`POINT_TOLERANCE` on both axes
    counts as that point, so a NaN or infinite coordinate on either side is
    refused rather than slipping past the comparison.
    """
    _check_target(target_hz)
    point = sweep.point
    at_point = (
        abs(point.temp_c - temp_c) <= POINT_TOLERANCE and abs(point.vdd - vdd) <= POINT_TOLERANCE
    )
    if not at_point:
        raise TrimSweepError(
            f"{point.corner_id}: trim sweep was taken at ({point.temp_c:g} C, {point.vdd:g} V), "
            f"not the calibration point ({temp_c:g} C, {vdd:g} V)"
        )
    monotonicity = check_monotonicity(sweep)
    if not monotonicity.strict:
        raise NonMonotoneTrim(_non_monotone_message(sweep, monotonicity))
    frequencies = sweep.frequencies_hz
    found = _search(frequencies, monotonicity.direction, target_hz)
    code = min(
        (found.low_code, found.high_code), key=lambda c: (abs(frequencies[c] - target_hz), c)
    )
    clip_end = "low" if code == 0 else "high" if code == sweep.codes - 1 else None
    error = frequencies[code] - target_hz
    return Calibration(
        code=code,
        frequency_hz=frequencies[code],
        error_hz=error,
        error_pct=100.0 * error / target_hz,
        clipped=clip_end is not None,
        clip_end=clip_end,
        bits=sweep.bits,
        target_hz=target_hz,
        point=point,
        monotonicity=monotonicity,
        bracket=found,
    )
