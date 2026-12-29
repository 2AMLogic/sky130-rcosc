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

The nine (variant, corner) runs are one fleet submission. From `sim/`:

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
| _(none yet)_ | | | The 2026-12-29 submission left its three reference members `pending` on the fleet's shared vCPU budget for 77 minutes (`klt-sim-0a62b6cfde8d`, `klt-sim-62ae832d234d`, `klt-sim-4cd86c2bd29f` for `tt`, `ll`, `hh`; the six composite members were refused with `batch_no_capacity`), so they were cancelled to release their reservations. The staged command above reruns the set; a member the fleet launches after its client stops waiting is collected with `klt sim <its request> --backend batch --attach <job id> -o <set-out>/<member> --report-out <set-out>/<member>/report.json`. Two single-unit local probes of the reference at `tt` (25 and 125 °C, code 139) read 15.9947 and 15.0314 MHz, -6.03 % at the hot end; they are a probe, not a record (`design/design-notes.md`). |

Characterization at schematic level: no spec row is signed off, and the drift
limit (R6, ±2.5 %) is not changed.
