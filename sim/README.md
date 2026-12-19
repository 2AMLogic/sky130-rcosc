# sim

Testbenches and PVT corner results (ngspice). harness/ carries the generic sim-harness-core scaffold (see harness/README.md) plus this block's oscillator extractors; testbenches and results are empty until there is something to simulate.

## Oscillator extractors (`harness/`)

| Module | Extracts |
|---|---|
| `waveform.py` | Complete periods between like-direction CLK_OUT crossings at half the point's VDD, mean frequency, duty cycle, startup time from the EN rising edge, and RMS period / cycle-to-cycle jitter (`measure_waveform`), judged against a `WaveformLimits` (`evaluate_waveform`). |
| `trim.py` | The 1-point digital trim calibration at 25 °C / 1.80 V: every adjacent code pair is checked for strict monotonicity (`check_monotonicity`) before the bracketed binary search (`calibrate`), and an end code is flagged as a trim clip. |
| `vtsweep.py` | The voltage/temperature sweep at that one nominal trim code: signed percent error per point and the worst absolute error (`evaluate_vt_sweep`); a point measured at any other code is refused. |
| `oscmodel.py` | The synthetic behavioural RC oscillator the hermetic tests run against, with planted faults (startup transient, deterministic period jitter, asymmetric duty cycle, stalled output). |
| `targets.py` | The draft target numbers the extractors default to; every extractor takes them as keyword overrides. |

## Hermetic tests (`tests/`)

`sim/tests/` runs without ngspice, a PDK or the network:

```
npm test                                            # from the repository root
python3 -m unittest discover -s sim/tests -t sim    # the same command directly
```

`npm run check:ci` runs those tests, `scripts/reuse-check.py` against `reuse.lock.json`, and the static `layout/toolchain.json` pin check; it is the entry point `.github/workflows/ci.yml` runs.
