"""Voltage/temperature sweep evaluation at the single nominal trim code.

BLOCK-SPECIFIC (sky130-rcosc), layered on the generic core. The 1-point trim
is calibrated once (see :mod:`trim`) and that code is then *reused* at every
point of the voltage/temperature sweep: what the sweep measures is the error
a part calibrated at 25 °C / 1.80 V carries across supply and temperature,
not what a per-point recalibration could achieve.

:func:`collect_vt_sweep` drives the sweep with the one nominal code, and
:func:`evaluate_vt_sweep` refuses measurements taken at any other code with
:class:`TrimCodeMismatch`, so a recalibrated sweep can never be reported as
a fixed-code one. Each point's error is signed, relative to the target.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass

from .corners import PvtPoint
from .targets import TARGET_FREQUENCY_HZ


class TrimCodeMismatch(ValueError):
    """A sweep point was not measured at the nominal trim code."""


def _positive(value: object, label: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(f"{label} must be a finite positive number, got {value!r}")
    return float(value)


@dataclass(frozen=True)
class SweepMeasurement:
    """The frequency measured at one PVT point with one trim code."""

    point: PvtPoint
    trim_code: int
    frequency_hz: float

    def __post_init__(self) -> None:
        if (
            isinstance(self.trim_code, bool)
            or not isinstance(self.trim_code, int)
            or self.trim_code < 0
        ):
            raise ValueError(f"trim_code must be a non-negative integer, got {self.trim_code!r}")
        _positive(self.frequency_hz, f"{self.point.corner_id}: frequency")


def collect_vt_sweep(
    points: Iterable[PvtPoint],
    measure: Callable[[PvtPoint, int], float],
    nominal_code: int,
) -> tuple[SweepMeasurement, ...]:
    """Measure every ``point`` with ``measure(point, nominal_code)`` -- the one
    code for the whole sweep -- in grid order."""
    return tuple(
        SweepMeasurement(point, nominal_code, measure(point, nominal_code)) for point in points
    )


@dataclass(frozen=True)
class PointError:
    corner: str
    temp_c: float
    vdd: float
    trim_code: int
    frequency_hz: float
    error_pct: float

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class VtSweepReport:
    target_hz: float
    nominal_code: int
    limit_pct: float | None
    points: tuple[PointError, ...]
    worst_abs_error_pct: float
    worst: PointError | None

    @property
    def within_limit(self) -> bool | None:
        """Whether the worst absolute error meets ``limit_pct``; ``None`` without a limit."""
        if self.limit_pct is None:
            return None
        return self.worst_abs_error_pct <= self.limit_pct

    def as_dict(self) -> dict:
        return asdict(self)


def evaluate_vt_sweep(
    measurements: Iterable[SweepMeasurement],
    *,
    nominal_code: int,
    target_hz: float = TARGET_FREQUENCY_HZ,
    limit_pct: float | None = None,
) -> VtSweepReport:
    """Signed percent error of every point from ``target_hz`` at ``nominal_code``.

    ``limit_pct`` (optional) bounds the worst absolute error. A point measured
    at any other trim code, an empty sweep, or the same point twice is refused.
    """
    target_hz = _positive(target_hz, "target_hz")
    if limit_pct is not None:
        _positive(limit_pct, "limit_pct")
    measurements = tuple(measurements)
    if not measurements:
        raise ValueError("the sweep holds no measurements")
    strayed = [m for m in measurements if m.trim_code != nominal_code]
    if strayed:
        listed = ", ".join(f"{m.point.corner_id} (code {m.trim_code})" for m in strayed)
        raise TrimCodeMismatch(
            f"{len(strayed)} sweep point(s) were not measured at the nominal trim code "
            f"{nominal_code}: {listed}"
        )
    identities = [(m.point.corner.name, m.point.temp_c, m.point.vdd) for m in measurements]
    if len(set(identities)) != len(identities):
        raise ValueError("the sweep holds the same PVT point more than once")
    points = tuple(
        PointError(
            corner=m.point.corner.name,
            temp_c=m.point.temp_c,
            vdd=m.point.vdd,
            trim_code=m.trim_code,
            frequency_hz=m.frequency_hz,
            error_pct=100.0 * (m.frequency_hz / target_hz - 1.0),
        )
        for m in measurements
    )
    worst = max(points, key=lambda p: abs(p.error_pct))
    return VtSweepReport(
        target_hz=target_hz,
        nominal_code=nominal_code,
        limit_pct=limit_pct,
        points=points,
        worst_abs_error_pct=abs(worst.error_pct),
        worst=worst,
    )
