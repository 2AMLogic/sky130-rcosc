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
| `testbench/tb.json` | The manifest: `corners: ["tt", "ll", "hh"]`, the five temperatures, the `op` and the fifteen measurements. |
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
digest, requires every unit to have run with a finite reading, and requires
the control to show the gap it exists for: the uhrpoly subcircuit within
1 % of zero at 125 °C while its body card reads below −20 %. A record is
written whatever the verdict; only a `pass` record exits 0.

## Records

Records are append-only. A later record supersedes an earlier one by saying
why, never by replacing it.

| Record | Backend | Status | Reading |
|---|---|---|---|
| `20261229-181948-58fcc20` | batch | pass | Every modelled body coefficient is positive and xhrpoly's (+514 ppm/°C; −2.71 % / +6.16 % at −40 / 125 °C) is the smallest, so no series or parallel combination of bodies cancels it. The only negative modelled coefficient is the uhrpoly head's (quadratic); the uhrpoly body's card (−22.0 % at 125 °C) is not applied. Of the sized composites, 47 minimum-length xhrpoly segments (head-dominated) drift −0.80 % / +1.82 % and 16 short segments −2.09 % / +4.74 %; both gains rest on the xhrpoly head carrying no coefficient, which the PDK source's commented-out head card would erase. |

Characterization only: nothing here signs off a spec row, and the drift limit
(R6, ±2.5 %) is not changed.
