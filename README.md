# sky130-rcosc

A Trimmed CMOS relaxation RC oscillator on the [sky130](https://github.com/google/skywater-pdk) open PDK,
designed by AI agents driving
[klayout-tools](https://github.com/2AMLogic/klayout-tools) and the open-source
flow — xschem + ngspice, with layout, DRC, and LVS through klayout-tools.

It generates a self-contained on-chip CMOS clock from matched SKY130 precision poly resistors and MIM capacitors with digital frequency trim to calibrate out foundry RC process spread.

## Status

```
Area (measured, post-layout): not yet measured
Design stage: schematic-sim
```

<!-- Keep the two fields above current. Design stage rests on the transistor-level
     netlist design/rcosc.spice and its simulation record
     sim/oscillator-timing/records/20261226-201646-b84850.md. They
     are a fixed-location summary a chip-level integrator reads without parsing
     the prose below, so the keys, their spelling, and their order do not change.

     Area (measured, post-layout): the as-built area of a DRC-clean,
     LVS-matched layout, as a number with units (e.g. 1.059 mm²), taken from
     this repo's own committed measurement. Never a target, a plan, or an
     estimate — the bound is the Area row of the target-specification table
     below, proposed until ratified. Until a layout exists, the literal "not yet measured".

     Design stage: exactly one token, from this ladder, in order —
     spec | schematic-sim | layout-DRC-LVS-clean | extracted-verified | silicon
     — describing what this repo has produced and recorded evidence for, never
     what it is aiming at. One token; not a range, not a hedge, not prose. -->

**Schematic stage.** A transistor-level design
([design/](design/README.md)) has first simulation records, at schematic level
and the nominal point only (`tt`, 25 °C, 1.80 V; for example the
[timing record](sim/oscillator-timing/records/20261224-100430-806fb1.md)). No
trim code is calibrated and no spec row is signed off. Bit 0 has a
[layout and extraction record](sim/fine-trim/records/20261229-210318-1928c6.md).
Full oscillator layout, tape-out and silicon measurements are pending.
[ROADMAP.md](ROADMAP.md) says what is next.

**Not being built yet:**
- **Non-volatile OTP/eFuse trim storage or closed-loop crystal FLL calibration.** The digital trim word (`TRIM[N-1:0]`) is presented on input pins and verified across process corners.
- **Sub-picosecond RF LO phase-noise synthesis** (`sky130-pll` and `sky130-adpll` own low-jitter multiplied clocks).

## Built agent-native

Every specification, decision record, testbench, and line of documentation in
this repo is produced by AI agents working from a written spec and an
append-only evidence trail — not human-authored work that agents merely
assisted with. Verification is the product: every claim traces to a recorded
result. Where the agents hit friction with the open-source tooling — most often
[klayout-tools](https://github.com/2AMLogic/klayout-tools) — that friction gets
filed as a public issue against the tool itself, so the fix benefits everyone
using sky130, not just this repo.

## Target specification (proposed, not ratified)

| Parameter | Target | Stretch |
|---|---|---|
| Supply (`VDD`, 1.8 V core domain) | 1.8 V ± 10% (`1.62–1.98 V`) across `-40 °C` to `125 °C` | — |
| Nominal calibrated output frequency | 16.0 MHz (monotone digital trim range covering full fast/slow R and MIM-C corners) | 32.0 MHz |
| Post-trim frequency accuracy (1-point `25 °C, 1.8 V` trim, swept over `1.62–1.98 V` and `-40..125 °C`) | Within `±2.5%` across voltage and temperature | Within `±1.2%` |
| Trim resolution (`LSB` step around nominal) | ≤ 0.5% per code with guaranteed overlap/coverage at extreme `(R_min, C_min)` and `(R_max, C_max)` corners | ≤ 0.25% |
| Startup time from `EN` rising to stable frequency (within `±5%`) | ≤ 2.0 µs across all 45 PVT corners | ≤ 0.8 µs |
| Output duty cycle (`50% VDD`, `20 fF` load) | 48% – 52% (divide-by-2 output stage or symmetric dual-branch topology) | 49% – 51% |
| Active / standby supply current (`tt`, `25 °C`, `1.8 V`) | Active ≤ 120 µA; standby (`EN = 0`) ≤ 200 nA | Active ≤ 60 µA; standby ≤ 50 nA |
| Area | ≤ 0.025 mm² | ≤ 0.015 mm² |

This table is a summary. The full specification is
[spec/target-spec.md](spec/target-spec.md), filed by
[DR-0001](spec/decision-records/DR-0001-target-spec.md); both are `proposed`.
A later PR ratifies them: it marks the rows `RATIFIED`, then a separate EE
reviewer and a separate market reviewer, neither the author of that PR or of the
design, read centrally pinned instructions and record their reviews against its
current head. The operator then ratifies, and the `2am/ratification` status
turns green. The review instructions are not stored in this repo, and a new
push to the PR starts the reviews over.

## Repo layout

```
design/        schematics (xschem)
layout/        physical verification (DRC/LVS) + its tooling; artifact locations set by the adopted flow
measurements/  silicon characterization (empty until tape-out)
sim/           analog testbenches + PVT corner results
spec/          target spec (proposed) + decision records
WORK_LOG.md    chronological record of completed work
WORK_PLAN.md   backlog snapshot from GitHub labels
```

## License

Apache License 2.0 — see [LICENSE](LICENSE).
