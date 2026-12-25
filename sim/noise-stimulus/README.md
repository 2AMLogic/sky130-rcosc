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
