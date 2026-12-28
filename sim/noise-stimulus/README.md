# R11 transient-noise stimulus (issues #31, #56)

`plan.json` declares the point, the device inventory, the generator, the
estimator, the seeds, the sampling plan and, since issue #56, the oscillator
run the stimulus is declared for (`jitter`). `records/` holds the append-only
results. **No record here grades R11**: the noise-on oscillator run is
recorded under [../oscillator-jitter/](../oscillator-jitter/README.md).

## Reading record 20261228-023339-bca1ac5 (issue #56)

- Re-derived and re-qualified for the current netlist (`adc604e0…`) at code
  139, the code the Section 7.1 sweeps place nearest 16 MHz at `tt` (not a
  calibrated `code_opt`), with a new seed (5600001): a changed netlist starts
  a new declaration. The inventory holds the trim gates conducting at code
  139 (f0, f1, f3, the range gate and the d0, d1, d3 replicas).
- Same generator, estimator, band and sampling plan as record
  `20261225-174640-ae13942`, which stays as the qualification of the earlier
  DUT. Density and coherency pass; NC-13 rejects the duplicated pair and the
  independent pair passes.
- The stimulus is **not modulated** by the device bias: it stays at each
  device's largest density over the cycle, so it can overstate jitter by the
  max/mean ratios in the record.

```sh
# from sim/; needs the pinned PDK, ngspice and numpy (../requirements-noise.txt)
uv run --no-project --with-requirements requirements-noise.txt \
    python3 -m harness.noisebench
```

The run is local (one ngspice unit at a time, about ten minutes). The
modules are `../harness/noisestim.py` (generator, estimator, intervals) and
`../harness/noisebench.py` (bias cycle, device noise, injection check,
record).

## Reading record 20261225-174640-ae13942 (issue #31, earlier DUT)

- The bias bound is numerical. On the six devices repeated on a 5 mV grid the
  maxima were 0.953 to 1.007 of the 10 mV values (`refined` in the JSON).
- Density and coherency are estimated from the generator's sequences, combined
  stage by stage, not from one ngspice transient over the whole band. ngspice
  confirms only that the injected waveform equals those samples.
- One earlier run of the same plan was stopped by a 10-minute command limit
  during main grading, after the controls had printed and before any main
  result. The plan, seeds and code were unchanged for the recorded run.
