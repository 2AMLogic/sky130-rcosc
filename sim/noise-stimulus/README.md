# R11 transient-noise stimulus (issue #31)

`plan.json` declares the point, the device inventory, the generator, the
estimator, the seeds and the sampling plan. `records/` holds the append-only
results. **No record here grades R11**: the oscillator is not run with noise.

```sh
# from sim/; needs the pinned PDK, ngspice and numpy (../requirements-noise.txt)
uv run --no-project --with-requirements requirements-noise.txt \
    python3 -m harness.noisebench
```

The run is local (one ngspice unit at a time, about ten minutes). The
modules are `../harness/noisestim.py` (generator, estimator, intervals) and
`../harness/noisebench.py` (bias cycle, device noise, injection check,
record).

## Reading record 20261225-174640-ae13942

- The bias bound is numerical. On the six devices repeated on a 5 mV grid the
  maxima were 0.953 to 1.007 of the 10 mV values (`refined` in the JSON).
- Density and coherency are estimated from the generator's sequences, combined
  stage by stage, not from one ngspice transient over the whole band. ngspice
  confirms only that the injected waveform equals those samples.
- One earlier run of the same plan was stopped by a 10-minute command limit
  during main grading, after the controls had printed and before any main
  result. The plan, seeds and code were unchanged for the recorded run.
