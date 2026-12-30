# oscillator-drift

The held-code frequency drift of the oscillator over temperature (issue #74):
`CLK_OUT` at one held `TRIM` code, 1.80 V, 20 fF load, over spec Section 2.4's
temperatures (−40, −20, 0, 25, 125 °C), for the reference DUT and for the
timing-resistor composites of [resistor-tc](../resistor-tc/README.md) that
exist as design netlists. The drift is `f(T) / f(25 °C) − 1` at that code:
the temperature term of spec Section 5's budget, measured with the comparator
delay and the bias current (whose resistor is xhrpoly too) in the loop, where
the resistor survey measures the resistor alone.

Three benches share one fragment and differ only in the netlist they embed
(manifest `dut`):

| Bench | DUT | Timing resistor |
|---|---|---|
| `oscillator-drift` | `design/rcosc.spice` | the present xhrpoly (reference) |
| `oscillator-drift-seg16` | `design/rcosc_seg16.spice` | 16 short xhrpoly segments |
| `oscillator-drift-seg38` | `design/rcosc_seg38.spice` | 38 shortest-drawable xhrpoly segments (0.504 µm) |

The held code is the Section 7.1 sweeps' code nearest 16 MHz at each resistor
corner (`tt` 139, `ll` 218, `hh` 48; `harness/resistor_tc.py` `HELD_CODES`),
so a corner's five temperatures run as one fleet member at that code. The
bench declares the Section 7.1 bench's converged solver settings
(`reltol=1e-4 vntol=1e-7 chgtol=1e-17` at the deck's 0.2 ns step) and reads
every complete `CLK_OUT` period in [1, 5] µs (64 periods at 16 MHz). The
window is shorter than Section 7.1's and still carries some startup
transient (a local probe at `tt`, 25 °C, code 139 read 15.9947 MHz against
the Section 7.1 record's 15.9877 MHz), which is why this is characterization
and not a frequency enclosure.

| Path | What it holds |
|---|---|
| `testbench/drift.spice` (each bench) | Supply, `EN` held high for the run, eight static trim sources swept together by `--supply`, the 20 fF load and the `* @dut@` marker. |
| `testbench/tb.json` (each bench) | The manifest: `tt` as the placeholder corner (overridden by `--corners`), the five temperatures, the transient, the solver options and the embedded DUT with its sha256. |
| `records/<record-id>.{md,json}` | One append-only record per `drift-record`: every variant's drift at every corner, the held codes, `f(25 °C)`, the levels, and each run's problems. |
| `corners/<record-id>/` | The record's bundle: one `klt sim` report and request per (variant, corner), and per unit the kept deck and engine log. |

## Running it

The nine (variant, corner) runs can be one fleet submission. From `sim/`:

```
python3 -m harness.cli drift-request --out "$PWD/oscillator-drift/_klt/drift" --timeout-s 600
<the klt sim --batch-set command it prints>     # --wait-for-capacity 600
python3 -m harness.cli drift-record --set-out "$PWD/oscillator-drift/_klt/drift/out"
```

`drift-request` stages one request a (variant, corner) under
`_klt/drift/<variant>-<corner>/`, named so the batch set's members do not
collide, each at its corner's held code; `--timeout-s 600` keeps the
five-unit member under the fleet's whole-job ceiling (`5 x 600 + 120 s`).
`drift-record` finds each member's report at `<set-out>/<variant>-<corner>/report.json`
(or takes one explicitly with `--report <variant>=<corner>=<path>`). It holds
every report to the pinned PDK and to its bench's embedded DUT (the report's
deck digest) and to the staged request
beside it (same measurement window, transient and solver settings as the bench,
and evidence that the run executed them), requires every unit to have run with a finite `f_clk`, and
refuses a unit at another code. A variant-corner without a report is listed
`not run` and fails the record, so an unrun member stays visible.

The fleet rations launches, and a member it leaves `pending` holds a
reservation: `klt sim --job-status <job id>` reads one, `klt sim <request>
--backend batch --attach <job id>` collects a job the fleet launched after
its client stopped waiting, and `klt sim --cancel <job id>` releases one that
never will (see `sim/README.md`).

## Records

Records are append-only. A later record supersedes an earlier one by saying
why, never by replacing it.

| Record | Backend | Status | Reading |
|---|---|---|---|
| [20261230-025147-d49558b](records/20261230-025147-d49558b.md) | batch | **error** (7 of 9) | Reference and 16-segment string complete; 38-segment string at `hh` only. `seg38/tt` and `seg38/ll` have no report: the fleet did not launch them before the 02:50 UTC cutoff (shared vCPU budget). |
| [20261230-053511-8ec4833](records/20261230-053511-8ec4833.md) | batch | **pass** (9 of 9) | All 45 points. Supersedes `025147-d49558b` because that record lacks `seg38/tt` and `seg38/ll`: it reuses its seven runs' reports, requests, decks and logs unchanged and adds the two missing runs. |

## Reading of `20261230-053511-8ec4833`

All 45 points are measured. Each variant's drift is against its own 25 C
reading at the corner's held code.

| Variant | Largest absolute sampled drift | Where | Sampled points | Within +-2.5 % at every point |
|---|---:|---|---:|---|
| reference | 6.950 % | `ll`, 125 C | 15 of 15 | no |
| 16 segments | 6.001 % | `ll`, 125 C | 15 of 15 | no |
| 38 segments | 4.581 % | `ll`, 125 C | 15 of 15 | no |

Against the reference's worst case, the 16-segment string removes 0.95 points
(14 % less) and the 38-segment string 2.37 points (34 % less). At 125 C the
16-segment string removes 0.94 to 0.95 points at each corner, and the
38-segment string 2.37 points at each (39 % less at `tt`, 34 % at `ll`, 45 %
at `hh`). All nine variant/corner combinations miss +-2.5 % at 125 C. At `ll`,
-40 C, the reference (+3.052 %) and the 16-segment string (+2.563 %) miss it
too; only the 38-segment string's misses are confined to 125 C.

The code was chosen for the reference and is not recalibrated per variant, so
the strings' `f(25 C)` differ from the reference's (38 segments at `ll`:
15.7894 MHz against 16.0213 MHz). The drift figures are ratios and do not
include that offset.

The seven reused runs were submitted with `klt` 0.10.16 and the two new ones
with 0.10.17; the record lists each run's job and version. To rebuild a set
directory from a bundle, place each member's report as
`<out>/<variant>-<corner>/report.json`, its request beside it as
`<variant>-<corner>.request.json`, and each deck and log under the unit
directory the report names (`<unit>/corner.cir`, `<unit>/ngspice.log`).

The resistor-side costs of the three, from the
[survey record](../resistor-tc/records/20261229-231859-9e7e594.md):

| Variant | Poly body area | Poly-to-substrate capacitance, both terminals (added) | Head share | Change in 125 C resistor drift per 1 % relative head-share error |
|---|---:|---:|---:|---:|
| reference | 188 um^2 | 20.50 fF (-) | 1.5 % | 0.001 points |
| 16 segments | 133 um^2 | 24.18 fF (+3.68 fF) | 24.1 % | 0.015 points |
| 38 segments | 55 um^2 | 29.65 fF (+9.15 fF) | 57.3 % | 0.035 points |

The reference's row is the same model arithmetic (`head_share`,
`ratio_sensitivity` in `harness/resistor_tc.py`) applied to its single
segment. Poly area counts bodies only, not the heads, contacts or spacing a
layout adds for each segment.

**Confidence.** Each improvement comes from resistance moved into the xhrpoly
head, to which the simulated model gives no temperature coefficient. That is
an omission in the model, not a measured zero. Under the head card the PDK
source keeps commented out, the survey's resistor-only drift at `tt` would be
+6.31 % (16 segments) and +6.39 % (38 segments) at 125 C against +4.74 % and
+2.66 % as simulated, no better than the reference's +6.16 %. The oscillator
improvements above should therefore be treated as unconfirmed until silicon
or a characterised head model says otherwise. The head-share sensitivity is
small beside that uncertainty.

Characterization at schematic level: no spec row is signed off, and the drift
limit (R6, ±2.5 %) is not changed.
