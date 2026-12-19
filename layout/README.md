# layout

Physical verification (DRC/LVS) and its tooling. Where the artifacts land is decided by the flow this repo adopts.

`toolchain.json` is the klt / klayout pin. `toolchain_pin.py` validates it statically — required fields, a nonempty command list, and agreement between the install SHA and the recorded SHA — without running DRC, `klt` or the network:

```
python3 layout/toolchain_pin.py
```

It is the one shared implementation the DRC/LVS/extraction runners are to import (`load_pin` / `validate_pin`), as the pin file's field reference requires.
