# R11 noise-on oscillator bench (issue #56)

`records/` holds the append-only readings. The first,
[20261228-040958-bca1ac5](records/20261228-040958-bca1ac5.md), is
schematic-stage characterization at a provisional code (139) on an
incomplete window: **R11 is `unresolved`**, not signed off.

- Stimulus: `sim/noise-stimulus/records/20261228-023339-bca1ac5`, qualified
  for `design/rcosc.spice` sha256 `adc604e0…` at code 139 (NC-13 rejects the
  duplicated pair; the independent pair passes).
- Reading: 31 periods in [5.015, 7.015] us after `EN`, RMS period jitter
  59.17 ps (0.095 % of the mean period), cycle-to-cycle 76.8 ps. Noise off on
  the same netlist and settings: 0.21 ps (NC-5 passes). NC-17 passes.
- The RMS estimate from 31 periods has a sampling uncertainty of about
  7.6 ps (`rms / sqrt(2(n - 1))`), far wider than the numerical enclosure the
  record prints; do not read 59.17 ps against 62.5 ps as margin.
- Every bound Section 7.4 needs before a grade is open: the solver term (no
  half-step run), the in-band stimulus scale and the omitted-band
  contribution. The record names each.

```sh
# from sim/; needs the pinned PDK, ngspice and numpy
uv run --no-project --with-requirements requirements-noise.txt \
    python3 -m harness.jitterbench run noise-on --out "$PWD/oscillator-jitter/_local/noise-on"
uv run --no-project --with-requirements requirements-noise.txt \
    python3 -m harness.jitterbench run noise-off --out "$PWD/oscillator-jitter/_local/noise-off"
uv run --no-project --with-requirements requirements-noise.txt \
    python3 -m harness.jitterbench run noise-on-half --out "$PWD/oscillator-jitter/_local/noise-on-half"
uv run --no-project --with-requirements requirements-noise.txt \
    python3 -m harness.jitterbench run noise-off-half --out "$PWD/oscillator-jitter/_local/noise-off-half"
uv run --no-project --with-requirements requirements-noise.txt \
    python3 -m harness.jitterbench record oscillator-jitter/_local \
    --stimulus-record "$PWD/noise-stimulus/records/<record>.json"
```

The solver term is the one `plan.json` declares: the largest crossing shift
between `noise-off` and `noise-off-half`. A quiet trace can miss a
noise-induced shift (spec NC-31); using the noise-on pair instead needs a new
declaration. The half-step runs have not been made.

Each unit is one local ngspice process at one corner and code. The stop is
the plan's `jitter.reached_stop_s` (`sim/noise-stimulus/plan.json`); the
window the record judges is the plan's declared `[5, 261]` us after `EN`, so
a shorter run reads as an incomplete window. The analysis is
`../harness/jitter.py`: crossing enclosures, the Section 7.4 period and RMS
interval, the clock checks (gaps, period count, output levels, one falling
crossing a period), the composed grade and the NC-5 and NC-17 controls.

## Cost (2026-12-28, local dispatch worker, load average about 12)

| Unit | Stop | Runtime | Samples |
|---|---:|---:|---:|
| noise-on | 7.015 us | 1426 s | 278055 |
| noise-off | 7.015 us | 219 s | 145819 |
| noise-on, noise-on-half | 17.015 us | stopped at 3400 s, no output | - |

The 88 inline `PWL` sources (one sample every 0.25 ns, about 77 MB of deck
at 7 us) make the noise-on unit about 6.5 times the cost of the noise-free
one, 203 s against 31 s a simulated microsecond. One noise-on unit over the
declared window extrapolates to about 15 h on this host, with a deck of
about 2.9 GB: past the batch fleet's 3600 s job ceiling, and the inline
`PWL` form is not the way to run it. Getting to a grade needs a noise-on
window of at least 2048 complete periods (128 us) at a cost the fleet can
carry, its half-step twin, the band extensions and a measured timing
sensitivity for the in-band and omitted-band bounds.
