# resistor-tc

The timing resistor's temperature coefficient (issue #74): every
`sky130_fd_pr` resistor a schematic can place, three series composites sized
to the present timing resistor's 25 °C resistance, and the control that shows
which coefficient the simulator does not apply, each probed at deck B's 0.5 V
bias over spec Section 2.4's temperatures (−40, −20, 0, 25, 125 °C) on the
three resistor corners (`tt`, `ll`, `hh`). One `op` per unit, read as
`r_<key> = 0.5 / i(V<key>0)`.

| Path | What it holds |
|---|---|
| `testbench/resistor_tc.spice` | The deck: every probed resistor between a 0.5 V source and a 0 V ammeter, the composites as series strings, and `carduh`, the deck B uhrpoly body's 25 °C resistance on a plain resistor under the body card's own `tc1`/`tc2` (`tnom = 25`). `harness/resistor_tc.py` writes it (`survey_fragment()`); change the device table there, not the file. |
| `testbench/tb.json` | The manifest: `corners: ["tt", "ll", "hh"]`, the five temperatures, the `op` and the nineteen measurements. |
| `records/<record-id>.{md,json}` | One append-only record per `rtc-record`. The Markdown is the summary; the JSON holds every reading, each resistor's drift against its 25 °C value at every corner, the first-order secant coefficient, the composites' costs and sensitivities, and the body-card composite's numbers. |
| `corners/<record-id>/` | The record's bundle: the `klt sim` report, the staged request, and per unit the kept deck and engine log. |

## Running it

The grid runs through `klt sim` on the batch fleet. From `sim/`:

```
python3 -m harness.cli klt-request resistor-tc --corners tt,ll,hh --timeout-s 120 --out "$PWD/resistor-tc/_klt/survey"
<the klt sim command it prints>                    # --backend batch --wait-for-capacity 600
python3 -m harness.cli rtc-record resistor-tc resistor-tc/_klt/survey/report.json
```

`rtc-record` holds the report to the pinned PDK and the testbench's deck
digest and to the staged request beside it, requires every unit to have run with a finite reading, and requires
the control to show the gap it exists for: the uhrpoly subcircuit within
1 % of zero at 125 °C while its body card reads below −20 %. A record is
written whatever the verdict; only a `pass` record exits 0.

## Records

Records are append-only. A later record supersedes an earlier one by saying
why, never by replacing it.

| Record | Backend | Status | Reading |
|---|---|---|---|
| `20261229-181948-58fcc20` (see corrections below) | batch | pass | Every modelled body coefficient is positive and xhrpoly's (+514 ppm/°C; −2.71 % / +6.16 % at −40 / 125 °C) is the smallest, so no series or parallel combination of bodies cancels it. The only negative modelled coefficient is the uhrpoly head's (quadratic); the uhrpoly body's card (−22.0 % at 125 °C) is not applied. Of the sized composites, 47 minimum-length xhrpoly segments (head-dominated) drift −0.80 % / +1.82 % and 16 short segments −2.09 % / +4.74 %; both gains rest on the xhrpoly head carrying no coefficient, which the PDK source's commented-out head card would erase. |
| [`20261229-231859-9e7e594`](records/20261229-231859-9e7e594.md) | batch | pass | The corrected device table: 19 readings on `tt`, `ll`, `hh` at five temperatures (15 units). At `tt`, 125 C: reference +6.16 %, 16 segments +4.74 %, 38 segments of 0.504 um +2.66 %; met2 to met5 +31 % to +35 %; uhrpoly control -0.26 % against its body card's -22.00 %. |

Characterization only: nothing here signs off a spec row, and the drift limit
(R6, ±2.5 %) is not changed.

## Corrections to `20261229-181948-58fcc20` (2026-12-29, PR #78 review)

The record's readings stand. Four things in it are wrong or incomplete; the
record itself is not edited.

1. **The 47-segment string cannot be drawn.** Its segments are 0.167 µm long
   and the PDK's layout generators stop at 0.50 µm. It is a model experiment,
   not a candidate, and so are the 0.15 µm probes and the `xhuh` composite
   (0.15 µm uhrpoly). The candidate is now 38 segments of 0.504 µm.
2. **Parasitic capacitance was undercounted for xhrpoly**, which has a
   capacitor on each terminal and an effective width of `w - 0.001`. By the
   model arithmetic:

   | String | Recorded | Corrected |
   |---|---:|---:|
   | reference | 10.05 fF | 20.50 fF |
   | 16 segments | 11.86 fF | 24.18 fF |
   | 47 segments | 15.64 fF | 31.89 fF |
   | 38 segments (not in the record) | — | 29.65 fF |

3. **met2 to met5 were not surveyed.**
4. **"Smallest coefficient" means the 25 to 125 °C secant.** Over the whole
   −40 to 125 °C range li1's worst absolute drift (5.70 %) is smaller than
   xhrpoly's (6.16 %); both exceed 2.5 %.

The bundle also has no copy of its staged request, so its transient and
measurement settings are tied to it only by the report and kept decks.

A survey of the corrected deck (job `klt-sim-c436420ce70d`) was refused by
the fleet with `batch_no_capacity` after a 600 s wait, so **there is no record
of the corrected device table yet**. Two single-unit local probes of it at
`tt` (not a record, `tt` only, 25 and 125 °C only) read at 125 °C:

| Probed | Drift, 25 to 125 °C |
|---|---:|
| 38 segments of 0.504 µm | +2.665 % |
| met2 | +31.1 % |
| met3, met4 | +33.7 % |
| met5 | +34.5 % |

So the drawable string is outside ±2.5 % at the hot end on the resistor term
alone, and none of met2 to met5 is a candidate.

**Update (2026-12-30).** The corrected deck has since been recorded in
[`20261229-231859-9e7e594`](records/20261229-231859-9e7e594.md), which
supersedes the statement above that there was no such record, and the local
probes. The oscillator measurement is in
[oscillator-drift](../oscillator-drift/README.md) (incomplete, 7 of 9 runs).

25 C resistance of each composite against the reference (7630.28 ohm at `tt`,
6505.96 at `ll`, 8685.23 at `hh`):

| String | `tt` | `ll` | `hh` |
|---|---:|---:|---:|
| 16 segments | 7616.32 ohm (-0.18 %) | 6533.24 ohm (+0.42 %) | 8646.10 ohm (-0.45 %) |
| 38 segments | 7620.74 ohm (-0.12 %) | 6594.46 ohm (+1.36 %) | 8617.04 ohm (-0.79 %) |
