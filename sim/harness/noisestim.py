"""BLOCK-SPECIFIC: the R11 transient-noise stimulus and its estimator (issue #31).

Generator. Source ``x`` is a sum of independent stages ``j``; stage ``j`` is a
unit white Gaussian sequence held on the grid ``T_j = T0 * ratio**j`` and
linearly interpolated, scaled by ``sigma_xj``. Its one-sided density is
``2 * sigma_xj**2 * T_j * sinc(f*T_j)**4``, so the non-negative variances are
fitted to a target ``A + B / f**ef`` (:func:`fit_variances`). Every value is a
pure function of ``(seed, stream name, stage, index)`` through the Philox bit
generator, so a realization replays from the seed with no saved state.

Estimator. One record of one source at analysis frequency ``f`` is
``sum_j sqrt(share_xj(f)) * U_xj(f*T_j)``, where ``U`` is the unit-variance
normalised DTFT of ``segment`` consecutive samples of that stage's sequence:
the spectrum of the interpolated sum, with each stage's term estimated from
its own samples. Auto- and cross-spectra are averaged over ``records`` records
before normalising. Intervals are Bonferroni-split over every graded interval
(spec Section 7.4, "Confidence and sampling rule").

The stage design, limits and intervals need only the standard library; the
sample sequences and the estimator need numpy, imported where used.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from statistics import NormalDist

DENSITY_TOLERANCE = 0.20
COHERENCY_LIMIT = 0.20

PASS, FAIL, UNRESOLVED = "pass", "fail", "unresolved"


# ---- stage design ---------------------------------------------------------

def sinc(x: float) -> float:
    return 1.0 if x == 0 else math.sin(math.pi * x) / (math.pi * x)


def stage_intervals(t0: float, ratio: int, stages: int) -> list[float]:
    return [t0 * ratio**j for j in range(stages)]


def log_frequencies(f_lo: float, f_hi: float, per_octave: int) -> list[float]:
    """Log-spaced analysis frequencies including both band edges."""
    n = max(1, math.ceil(math.log2(f_hi / f_lo) * per_octave))
    out = [f_lo * (f_hi / f_lo) ** (i / n) for i in range(n + 1)]
    out[-1] = f_hi
    return out


def target_density(f: float, white: float, flicker: float, ef: float) -> float:
    """One-sided current density in A^2/Hz."""
    return white + flicker / f**ef


def stage_density(f: float, variance: float, interval: float) -> float:
    return 2.0 * variance * interval * sinc(f * interval) ** 4


def model_density(f: float, variances: list[float], intervals: list[float]) -> float:
    return sum(stage_density(f, v, t) for v, t in zip(variances, intervals))


def fit_variances(white: float, flicker: float, ef: float, intervals: list[float],
                  freqs: list[float], sweeps: int = 300) -> list[float]:
    """Non-negative stage variances minimising the relative density error.

    Coordinate descent on ``sum_f (model(f)/target(f) - 1)**2``; convex with
    a bound constraint, so it converges to the fitted optimum.
    """
    if white < 0 or flicker < 0 or white + flicker <= 0:
        raise ValueError("target density must be non-negative and non-zero")
    target = [target_density(f, white, flicker, ef) for f in freqs]
    # basis[j][i]: stage j's contribution at freq i per unit scaled variance
    scales, basis = [], []
    for t in intervals:
        scale = target_density(min(0.1 / t, freqs[-1]), white, flicker, ef) / (2 * t)
        scales.append(scale)
        basis.append([stage_density(f, scale, t) / s for f, s in zip(freqs, target)])
    norms = [sum(b * b for b in col) for col in basis]
    weight = [0.0] * len(intervals)
    resid = [-1.0] * len(freqs)  # model/target - 1
    for _ in range(sweeps):
        for j, col in enumerate(basis):
            if norms[j] == 0:
                continue
            new = max(0.0, weight[j] - sum(r * b for r, b in zip(resid, col)) / norms[j])
            step = new - weight[j]
            if step:
                weight[j] = new
                resid = [r + step * b for r, b in zip(resid, col)]
    return [w * s for w, s in zip(weight, scales)]


def fit_error(variances: list[float], intervals: list[float], white: float,
              flicker: float, ef: float, freqs: list[float]) -> float:
    """Largest ``|model/target - 1|`` over ``freqs``."""
    return max(abs(model_density(f, variances, intervals)
                   / target_density(f, white, flicker, ef) - 1) for f in freqs)


# ---- sample sequences -----------------------------------------------------

def stream_key(seed: int, stream: str) -> list[int]:
    digest = hashlib.sha256(f"{seed}|{stream}".encode()).digest()
    return [int.from_bytes(digest[:8], "little"), int.from_bytes(digest[8:16], "little")]


def unit_samples(seed: int, stream: str, stage: int, start: int, count: int):
    """Samples ``start .. start+count-1`` of one unit white Gaussian sequence.

    Random access: Philox block ``b`` yields four 64-bit words, turned into
    samples ``4b .. 4b+3`` by Box-Muller (the transform is written out here
    so the values do not depend on numpy's distribution methods).
    """
    import numpy as np

    if start < 0 or count < 0:
        raise ValueError("start and count must be non-negative")
    first = start // 4
    blocks = (start + count + 3) // 4 - first
    bits = np.random.Philox(key=np.array(stream_key(seed, stream), dtype=np.uint64),
                            counter=np.array([first, stage, 0, 0], dtype=np.uint64))
    raw = bits.random_raw(4 * blocks)
    uniform = (raw >> np.uint64(11)).astype(np.float64) * 2.0**-53
    radius = np.sqrt(-2.0 * np.log1p(-uniform[0::2]))
    angle = 2.0 * np.pi * uniform[1::2]
    out = np.empty(4 * blocks)
    out[0::2] = radius * np.cos(angle)
    out[1::2] = radius * np.sin(angle)
    offset = start - 4 * first
    return out[offset:offset + count]


def composite_samples(seed: int, stream: str, variances: list[float], ratio: int,
                      start: int, count: int):
    """The source current on the ``T0`` grid, samples ``start ..``.

    Every stage grid is a subset of the ``T0`` grid, so the piecewise-linear
    waveform through these samples *is* the interpolated sum.
    """
    import numpy as np

    index = np.arange(start, start + count)
    total = np.zeros(count)
    for stage, variance in enumerate(variances):
        if variance <= 0:
            continue
        step = ratio**stage
        low, frac = np.divmod(index, step)
        frac = frac / step
        first = int(low[0])
        u = unit_samples(seed, stream, stage, first, int(low[-1]) - first + 2)
        low = low - first
        total += math.sqrt(variance) * ((1 - frac) * u[low] + frac * u[low + 1])
    return total


# ---- estimator ------------------------------------------------------------

@dataclass(frozen=True)
class Source:
    """One injected source: its stream name, stage variances and target."""

    name: str
    stream: str
    variances: list
    white: float
    flicker: float
    ef: float
    gain: float = 1.0  # amplitude factor on the generator (controls)


def spectral_records(sources: list[Source], intervals: list[float], freqs: list[float],
                     seed: int, records: int, segment: int):
    """``X[source, frequency, record]``: one complex spectral value per record,
    normalised so that ``E|X|^2`` is the model density."""
    import numpy as np

    total = records * segment
    out = np.zeros((len(sources), len(freqs), records), dtype=np.complex64)
    n = np.arange(segment)
    for stage, interval in enumerate(intervals):
        nu = np.array([(f * interval) % 1.0 for f in freqs])
        kernel = (np.exp(-2j * np.pi * np.outer(n, nu)) / math.sqrt(segment)).astype(np.complex64)
        weight = np.array([
            [math.sqrt(stage_density(f, s.variances[stage], interval)) * s.gain for f in freqs]
            for s in sources], dtype=np.float32)
        for i, source in enumerate(sources):
            if not weight[i].any():
                continue
            u = unit_samples(seed, source.stream, stage, 0, total).astype(np.float32)
            u = u.reshape(records, segment)
            dtft = (u @ kernel.real) + 1j * (u @ kernel.imag)  # records x freqs
            out[i] += (dtft * weight[i]).T
    return out


def spectra(x):
    """Auto-spectra ``[source, freq]`` and complex coherency
    ``[freq, source, source]``, averaged over records before normalising."""
    import numpy as np

    records = x.shape[2]
    auto = (np.abs(x.astype(np.complex128)) ** 2).mean(axis=2)
    coherency = np.empty((x.shape[1], x.shape[0], x.shape[0]), dtype=np.complex64)
    for m in range(x.shape[1]):
        y = x[:, m, :]
        cross = (y @ y.conj().T) / records
        norm = np.sqrt(np.real(np.diag(cross)))
        coherency[m] = cross / np.outer(norm, norm)
    return auto, coherency


# ---- intervals and verdicts ------------------------------------------------

def interval_count(n_sources: int, n_freqs: int) -> int:
    return n_freqs * (n_sources + n_sources * (n_sources - 1) // 2)


def density_interval(ratio: float, records: int, alpha: float) -> tuple[float, float]:
    """Confidence interval on true/target from a measured/target ``ratio``.

    ``2K * estimate / true`` is chi-square with ``2K`` degrees of freedom
    (Gaussian samples); quantiles by Wilson-Hilferty.
    """
    z = NormalDist().inv_cdf(1 - alpha / 2)
    k = 9.0 * records
    lo_q = (1 - 1 / k - z / math.sqrt(k)) ** 3
    hi_q = (1 - 1 / k + z / math.sqrt(k)) ** 3
    return ratio / hi_q, ratio / lo_q


def coherency_halfwidth(records: int, alpha: float) -> float:
    """``h`` with ``P(|coherency| > h) = alpha`` for independent channels,
    where ``P(|g|^2 > x) = (1-x)^(K-1)``. Used as the sampling half-width for
    any true coherency (the spread is largest at zero)."""
    return math.sqrt(1 - alpha ** (1.0 / (records - 1)))


def density_verdict(low: float, high: float, tolerance: float = DENSITY_TOLERANCE) -> str:
    if low >= 1 - tolerance and high <= 1 + tolerance:
        return PASS
    if low > 1 + tolerance or high < 1 - tolerance:
        return FAIL
    return UNRESOLVED


def coherency_verdict(difference: float, halfwidth: float,
                      limit: float = COHERENCY_LIMIT) -> str:
    if difference + halfwidth <= limit:
        return PASS
    if difference - halfwidth > limit:
        return FAIL
    return UNRESOLVED


def worst(verdicts) -> str:
    seen = set(verdicts)
    return FAIL if FAIL in seen else UNRESOLVED if UNRESOLVED in seen else PASS


def qualify(sources: list[Source], intervals: list[float], freqs: list[float],
            seed: int, records: int, segment: int, alpha_each: float,
            modeled: dict | None = None) -> dict:
    """Grade every source against its density and every pair against the
    modeled complex coherency (``modeled[(name, name)]``, default zero)."""
    import numpy as np

    modeled = modeled or {}
    auto, coherency = spectra(spectral_records(sources, intervals, freqs, seed, records, segment))
    per_source = []
    for i, s in enumerate(sources):
        ratios = [float(auto[i, m]) / target_density(f, s.white, s.flicker, s.ef)
                  for m, f in enumerate(freqs)]
        bounds = [density_interval(r, records, alpha_each) for r in ratios]
        m = max(range(len(freqs)), key=lambda k: abs(ratios[k] - 1))
        per_source.append({
            "name": s.name,
            "worst_freq_hz": freqs[m],
            "worst_ratio": ratios[m],
            "interval": [min(b[0] for b in bounds), max(b[1] for b in bounds)],
            "verdict": worst(density_verdict(*b) for b in bounds),
        })
    half = coherency_halfwidth(records, alpha_each)
    expected = np.zeros(coherency.shape[1:], dtype=np.complex64)
    index = {s.name: i for i, s in enumerate(sources)}
    for (a, b), value in modeled.items():
        expected[index[a], index[b]] = value
        expected[index[b], index[a]] = value.conjugate()
    difference = np.abs(coherency - expected)
    upper = np.triu_indices(len(sources), 1)
    pairs = difference[:, upper[0], upper[1]]  # freqs x pairs
    result = {
        "records": records,
        "segment": segment,
        "seed": seed,
        "alpha_each": alpha_each,
        "sources": per_source,
        "pair_count": int(pairs.shape[1]),
        "coherency_halfwidth": half,
    }
    if pairs.size:
        m, p = np.unravel_index(int(np.argmax(pairs)), pairs.shape)
        value = float(pairs[m, p])
        result["worst_pair"] = [sources[upper[0][p]].name, sources[upper[1][p]].name]
        result["worst_pair_freq_hz"] = freqs[int(m)]
        result["worst_pair_difference"] = value
        result["pairs_passing"] = int((pairs.max(axis=0) + half <= COHERENCY_LIMIT).sum())
        result["pairs_failing"] = int((pairs.max(axis=0) - half > COHERENCY_LIMIT).sum())
        result["pair_verdict"] = coherency_verdict(value, half)
    else:
        result["pair_verdict"] = PASS
    result["verdict"] = worst([result["pair_verdict"], *(s["verdict"] for s in per_source)])
    return result
