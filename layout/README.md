# layout

Cell layouts, reference netlists and physical verification runners.

`toolchain.json` is the klt / klayout pin. `toolchain_pin.py` validates it statically — required fields, a nonempty command list, and agreement between the install SHA and the recorded SHA — without running DRC, `klt` or the network:

```
python3 layout/toolchain_pin.py
```

Layout runners call `toolchain_pin.check_installed()` to validate the file and check the required subcommands in `klt --help` before starting.

## Fine-trim unit

[Bit-0 layout](fine-trim/fine_trim.gds) contains the parallel 0.42/0.84 µm
transistors, well and substrate taps, and a 1.00 µm square MIM plate.
The five M1 ports are `CAP`, `T0B`, `TRIM0`, `VDD` and `VSS`.
`CF0` labels the internal switched plate.

From the repository root, with the pinned klt on PATH, generate the GDS or run
the complete verification and AC probe.

```sh
python3 layout/fine-trim/run.py --draw fine_trim.gds
python3 layout/fine-trim/run.py
```

The full run also needs standalone KLayout, ngspice and the sky130A install
resolved by the [simulation harness](../sim/pdk.json). It compares the
regenerated and committed streams, runs curated and native DRC with an
undersized control, checks the remaining plate geometry, runs dimension-aware
LVS, extracts parasitics and measures all three units. Raw JSON reports,
netlists, decks and ngspice logs go into a fresh
`sim/fine-trim/_build/probe-*/` directory. See the
[one-cell measurement record](../sim/fine-trim/records/20261229-210318-1928c6.md)
for the measured loads and their implications for R3 and R4.
