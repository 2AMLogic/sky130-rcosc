# design

Schematics (xschem) of the trimmed 16 MHz relaxation RC oscillator.

| Path | What it is |
|---|---|
| `rcosc.sch` | The oscillator (`sky130_fd_pr` primitives only: `nfet_01v8`, `pfet_01v8`, `res_high_po`, `cap_mim_m3_1`). Written by `gen_rcosc.py`, opened and netlisted like any xschem schematic. |
| `gen_rcosc.py` | Generates `rcosc.sch` from its net table and sizing table (`SIZING`); every device pin carries a `lab_pin` label, so the netlist is exactly the net table. |
| `netlist.sh` | Regenerates `rcosc.spice` from `rcosc.sch` through `klt netlist` (`--check` reports drift). The committed netlist is a build product, never hand-edited. |
| `rcosc.spice` | The netlisted DUT (flat, 189 elements). |
| `rcosc_seg16.{sch,spice}`, `rcosc_seg38.{sch,spice}` | Timing-resistor variants of issue #74: the same oscillator with `R_tim` replaced by a series string of 16 short or 38 shortest-drawable (0.504 µm; PDK minimum 0.50 µm) xhrpoly segments of the same 25 °C resistance (`gen_rcosc.py --timing-resistor <variant>`, `netlist.sh <variant>`). Study netlists only; the reference DUT and its records do not move ([sim/resistor-tc](../sim/resistor-tc/README.md)). |
| `design-notes.md` | Topology, sizing, trim arithmetic, TC position and the headroom estimate at the passive extremes. |

Regenerate after any change: `python3 design/gen_rcosc.py && ./design/netlist.sh`
(and `python3 design/gen_rcosc.py --timing-resistor seg38 && ./design/netlist.sh seg38`
for a variant). `netlist.sh --check` reports drift, per variant. The header text record carries its number fields on its own line: written without them, xschem reads on into the next record for them and `klt netlist` refuses the schematic (`sim/tests/test_schematic_records.py`).
