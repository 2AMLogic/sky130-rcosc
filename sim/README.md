# sim

Testbenches and PVT corner results (ngspice). harness/ carries the generic sim-harness-core scaffold (see harness/README.md) plus this block's own modules; pdk.json and toolchain.json pin the sky130A install (open_pdks `f6eeac7…`, the spec Section 2 pin) and the simulator floor every record under sim/ is taken against.

## Oscillator extractors (`harness/`)

| Module | Extracts |
|---|---|
| `waveform.py` | Complete periods between like-direction CLK_OUT crossings at half the point's VDD, mean frequency, duty cycle, startup time from the EN rising edge, and RMS period / cycle-to-cycle jitter (`measure_waveform`), judged against a `WaveformLimits` (`evaluate_waveform`). |
| `trim.py` | The 1-point digital trim calibration at 25 °C / 1.80 V: every adjacent code pair is checked for strict monotonicity (`check_monotonicity`) before the bracketed binary search (`calibrate`), and an end code is flagged as a trim clip. |
| `vtsweep.py` | The voltage/temperature sweep at that one nominal trim code: signed percent error per point and the worst absolute error (`evaluate_vt_sweep`); a point measured at any other code is refused. |
| `oscmodel.py` | The synthetic behavioural RC oscillator the hermetic tests run against, with planted faults (startup transient, deterministic period jitter, asymmetric duty cycle, stalled output). |
| `targets.py` | The draft target numbers the extractors default to; every extractor takes them as keyword overrides. |
| `joint_corners.py` | The 45 joint `(MOS, R, C)` process corners of spec Section 6.1 as the `joint` corner set: 24 named by the PDK library, 21 composed at run time into a bench-local library with exactly the Section 6.1 substitutions; the include comparison against the pinned MOS template, the deck A probe comparisons within 0.1 %, and the NC-21 control. |
| `klt_sim.py` | `klt sim` wiring: a request built from a testbench and its corners, the command that runs it on the batch fleet, and the report read back as readings. |
| `cornerprobe.py` | Judges a `klt sim` corner-probe report against the pinned PDK and writes the append-only record. |

## Experiment: `pdk-corner-probes/`

Spec Appendix A deck A on all 45 joint corners at 25 °C, with its records under
pdk-corner-probes/records/ and each record's bundle (report, composed
library, kept decks and logs) under pdk-corner-probes/corners/. See
[pdk-corner-probes/README.md](pdk-corner-probes/README.md); the grid runs
through `klt sim` (`harness.cli klt-request`, then `harness.cli probe-check`),
not through the harness's local `run_grid`.

## Hermetic tests (`tests/`)

`sim/tests/` runs without ngspice, a PDK or the network:

```
npm test                                            # from the repository root
python3 -m unittest discover -s sim/tests -t sim    # the same command directly
```

The corner tests build a sky130A-shaped PDK tree at run time around
`tests/fixtures/sky130.lib.spice`, the 24 named sections of the pinned
library copied verbatim, and run no simulator.

`npm run check:ci` runs those tests, `scripts/reuse-check.py` against `reuse.lock.json`, and the static `layout/toolchain.json` pin check; it is the entry point `.github/workflows/ci.yml` runs.
