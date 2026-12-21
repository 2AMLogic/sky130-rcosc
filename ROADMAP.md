# Roadmap

sky130-rcosc is an open-source canary block: a trimmed 1.8 V CMOS relaxation RC
oscillator on the sky130 open PDK, designed and verified by AI agents with
xschem, ngspice and klayout-tools ([README](README.md)). It is driving toward a
self-contained 16.0 MHz on-chip clock whose digital trim word calibrates out the
foundry RC spread at one point (25 °C, 1.8 V) and then holds the draft target
table in the [README](README.md#target-specification-draft--engineering-to-ratify-see-issue-1)
across 1.62–1.98 V, -40 to 125 °C and the joint MOS and passive `(R, C)`
corners, with every claim traced to a recorded testbench result. Its second
job is the canary's: each klayout-tools gap met on the way is filed against the
tool ([CLAUDE.md](CLAUDE.md)).

Status as of 2026-12-21, `main` @ `6c19547`. This file orders the work. It is
not evidence and not the spec: the targets live in the [README](README.md)
table until `spec/` is ratified, results live as append-only records under
`sim/`, and the README `Status` block is the stage of record. `WORK_PLAN.md`
is a generated snapshot of the tracker, not direction.

## Where it stands

The README `Status` block reads `Design stage: spec` and
`Area (measured, post-layout): not yet measured`. Nothing is designed, taped
out or measured.

Done and on `main`:

- The oscillator measurement harness (#2, closed): waveform, 1-point trim
  calibration and voltage/temperature sweep extractors, and a synthetic
  behavioural oscillator with planted faults that the hermetic tests run
  against ([sim/README.md](sim/README.md)).
- Headless CI: `npm run check:ci` runs the hermetic tests, the reuse-lock check
  and the static layout toolchain pin check, with no PDK
  ([.github/workflows/ci.yml](.github/workflows/ci.yml),
  [layout/README.md](layout/README.md)).

Not on `main`:

- A specification. [spec/](spec/README.md) is empty; the target table is a
  DRAFT and the harness defaults mirror it
  ([sim/harness/targets.py](sim/harness/targets.py)).
- Any schematic ([design/](design/README.md)), any testbench or simulation
  record ([sim/](sim/README.md)), any layout, any measurement
  ([measurements/](measurements/README.md)).

## Now

- **Ratify the target specification (#1, PR #7).** PR #7 adds
  `spec/target-spec.md` and `DR-0001` at `Status: proposed`. It is the founding
  record: every later result is judged against it. See
  [Blocked and waiting](#blocked-and-waiting) for what holds it.

## Next

- **Transistor-level design and corner characterization (#3).** A
  `sky130_fd_pr` schematic under `design/` with no ideal behavioural
  comparators or switches in the DUT, then 1-point trim calibration and
  voltage/temperature sweeps across the joint MOS and passive corners, committed
  as append-only records under `sim/`. This is the step that moves the README
  stage from `spec` to `schematic-sim`. The sweep must cross the passive
  `(R, C)` extremes with the MOS corners and account for comparator delay, so
  the trim range cannot clip ([CLAUDE.md](CLAUDE.md)).

## Later

The README stage ladder continues `layout-DRC-LVS-clean`, `extracted-verified`,
`silicon`. No issue covers any of these yet, and the repository does not say
how far up the ladder this block is meant to go (see the open questions).

- Layout, DRC and LVS through klayout-tools, importing the one shared pin
  implementation ([layout/README.md](layout/README.md)); the measured
  post-layout area then replaces `not yet measured` in the README.
- Silicon characterization under [measurements/](measurements/README.md), which
  stays empty until tape-out.

## Blocked and waiting

- **PR #7 (closes #1)** waits on ratification. A spec row needs an EE review and
  a market review from distinct reviewers, neither the author, then the operator
  ratifies and the `2am/ratification` status turns green; a new push starts the
  reviews over ([CLAUDE.md](CLAUDE.md), [README](README.md)). The hold is
  tracked in #5, which is an auto-maintained digest and not a work item.
- **#3** is blocked by #1: the design is sized and verified against the
  ratified rows, and agents do not relax them to pass.

## Not planned

Only what the repository already rules out:

- Non-volatile OTP/eFuse trim storage and closed-loop crystal FLL calibration.
  The README lists these as not being built yet: the trim word is presented on
  input pins.
- Sub-picosecond RF LO phase-noise synthesis; the README assigns low-jitter
  multiplied clocks to `sky130-pll` and `sky130-adpll`.
- Relaxing a ratified bound to make a result pass, or deleting a recorded
  result; a result is superseded only by a later record that says why
  ([CLAUDE.md](CLAUDE.md)).
- Forking or vendoring a sibling canary's harness wholesale
  ([sim/harness/README.md](sim/harness/README.md)).

## Open direction questions

1. How far up the README stage ladder is this block meant to go: does it stop
   at `extracted-verified`, or is a tape-out intended, and if so on what
   vehicle? No issue exists past the schematic-sim step (#3).
2. PR #7 lists harness gaps against the proposed spec (no adjacent-code step
   check, no composition of passive corners, no comparator-delay probe, no
   solver-convergence check, no jitter controls, no `sim/pdk.json` on `main`)
   and none has an issue. Should they be closed before #3 starts, or inside it?
3. Is the Stretch column of the target table (for example 32.0 MHz, ±1.2%
   post-trim accuracy) something to pursue after the Target column is met, or a
   reference only?
4. The README says trim storage and closed-loop calibration are not being built
   "yet". Are they a later phase of this block, or out of scope for it?
