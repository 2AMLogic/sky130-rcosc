# Roadmap

sky130-rcosc is an open-source canary block: a trimmed 1.8 V CMOS relaxation RC
oscillator on the sky130 open PDK, designed and verified by AI agents with
xschem, ngspice and klayout-tools ([README](README.md)). It is driving toward a
self-contained 16.0 MHz on-chip clock whose digital trim word calibrates out the
foundry RC spread at one point (25 °C, 1.8 V) and then holds the proposed
target specification ([spec/target-spec.md](spec/target-spec.md))
across 1.62–1.98 V, -40 to 125 °C and the joint MOS and passive `(R, C)`
corners, with every claim traced to a recorded testbench result. Its second
job is the canary's: each klayout-tools gap met on the way is filed against the
tool ([CLAUDE.md](CLAUDE.md)).

Status as of 2026-12-25, `main` @ `91e1165` (issue and pull request states read
from GitHub the same day; the #30 and PR #35 entries were updated after that PR
merged, `main` @ `713543c`). This file orders the work. It is not evidence and not
the spec: the targets live in [spec/target-spec.md](spec/target-spec.md),
results live as append-only records under `sim/`, and the README `Status` block
is the stage of record. `WORK_PLAN.md` is a generated snapshot of the tracker,
not direction.

## Where it stands

The README `Status` block reads `Design stage: schematic-sim` and
`Area (measured, post-layout): not yet measured`. There is a schematic and a
first set of schematic-level records at the nominal point. The isolated bit-0
[layout and extraction](sim/fine-trim/records/20261229-210318-1928c6.md) gave
a 5.57 fF switched step at nominal bias (#76). Full oscillator layout,
tape-out and silicon measurements are pending.

The specification is on `main` and still `proposed`, not ratified:
[spec/target-spec.md](spec/target-spec.md), filed by
[DR-0001](spec/decision-records/DR-0001-target-spec.md) (PR #7, merged; #1,
closed). Ratifying it is an operator decision, taken on a later PR after an EE
review and a market review ([CLAUDE.md](CLAUDE.md)). No issue or PR for that
ratification is open. Until then, design work treats the rows as proposed
targets and does not relax them.

Done and on `main`:

- The oscillator measurement harness (#2, closed) and headless CI
  (`npm run check:ci`, no PDK needed) ([sim/README.md](sim/README.md),
  [.github/workflows/ci.yml](.github/workflows/ci.yml)).
- The 45 joint MOS and passive `(R, C)` corners (#14, closed), composed in
  [sim/harness/joint_corners.py](sim/harness/joint_corners.py). The
  [probe record](sim/pdk-corner-probes/records/20261224-074546-6eb7dd2.md)
  passes at 25 °C. It checks the corner composition, not the oscillator.
- A transistor-level design built from `sky130_fd_pr` primitives, with an
  8-bit trim bank and divide-by-two output
  ([design/rcosc.spice](design/rcosc.spice),
  [design notes](design/design-notes.md); PR #27, merged).
- The code-sweep path to the batch fleet and the grading of passive-extreme
  spot checks (PR #28, merged).

Recorded results for the current netlist. Both are **schematic level and
nominal only** (`tt`, 25 °C, 1.80 V), and neither signs off a spec row:

- [Timing record at code 125](sim/oscillator-timing/records/20261224-100430-806fb1.md),
  status `pass`, schematic level, nominal only: `CLK_OUT` 17.69 MHz, first
  rising edge 159 ns after `EN`, duty 49.5-49.9 %, active current 86.8 µA,
  standby 7.1 nA. Code 125 is not the calibrated code.
- [One-code record at code 110](sim/oscillator/records/20261224-100459-3fbf0a.md),
  status `fail`, schematic level, nominal only: 18.20 MHz. One code cannot show
  the required trim span.

No full code sweep has run and no calibrated code exists. The recorded
submission of the three sweeps was refused by the batch fleet and no unit ran
([refusal record](sim/oscillator/records/20261224-154249-08f776.md), status
`error`).

## Known limits of the design

From [design/design-notes.md](design/design-notes.md). These are schematic-stage
design arithmetic and estimates, not recorded results:

- **The design does not claim R6** (held-code frequency within ±2.5 %). The
  xhrpoly timing resistor alone drifts about -5.8 % at 125 °C and +2.8 % at
  -40 °C. The resistor survey (#74) found no modelled PDK resistor to
  cancel it with: every modelled body coefficient is positive and
  xhrpoly's is the smallest, the uhrpoly body's negative card is not
  applied by ngspice, and the one modelled lever (dilution by the
  xhrpoly head, which the model gives no coefficient) rests on an
  omission the PDK source's commented-out head card would erase.
- Comparator delay is measured at 18.0 % of the core period at the nominal
  point (14-23 % was the estimate; the phase-time record fails its timing
  check), and is the dominant supply- and
  temperature-sensitive term.
- Trim headroom at the fast passive extreme (`ll`) is unverified and may not
  exist.
- At `tt_ll`, steps near code 0 are expected to exceed the proposed 80 kHz
  bound.
- Bias current varies about ±17 % over the supply range, roughly ±2 % of
  frequency.
- The 0.89 µm schematic fine unit needs a resize to meet the 1.00 µm MIM
  width rule (#76).

## Now

The current chain is #15, then #16, the two open children of #3.

- **Nominal sweep and trim-range checks (#15, open).** The design has landed;
  what remains is the full `tt` code sweep with readings at the calibrated code,
  and checks at the `ll` and `hh` passive extremes. It waits on those runs
  getting through the batch fleet (commands in
  [sim/README.md](sim/README.md)); the admission fault that held them
  (2AMLogic/2am#10101) is closed, but no sweep record has followed. It also carries `loom:operator` and
  `loom:triage`, after the fleet's curation step refused this repository, so no
  builder takes it until that is cleared. If an extreme clips, the design
  changes and the records are retaken.
- **45-corner campaign (#16, open, blocked).** One-point trim on every corner,
  then the held-code temperature and supply sweep. It waits on #15 for the
  netlist to characterize.

#3 stays open and blocked until both are done. The sweeps must cross the passive
`(R, C)` extremes with the MOS corners and account for comparator delay, so the
trim range cannot clip ([CLAUDE.md](CLAUDE.md)).

## Next

Beside that chain, two spec checks are outstanding, and one study is
measured with its improvement still unconfirmed:

- **Comparator delay share and core phase times (#30, #55, #75, #90).** The
  nominal schematic [phase-time record](sim/comparator-delay/records/20261229-180849-e79ab7.md)
  still fails the 0.05 % timing check on Section 7.1's window. The solver
  check holds (+0.003 %) and `d` is 18.0 %, but the graded ramp-law residual
  is -0.075 % / -0.074 %, leaving the point's R6 evidence incomplete.
  The [low-ramp diagnostic](sim/comparator-delay/records/20270102-165119-ea97ef.md)
  traces the integral's roughly -12 ps L error mainly to the selected
  trim branches. After the first 0.5 ns their contribution changes from
  -12.65 / -12.68 ps at 40 mV/ns to -0.47 / -0.50 ps at 60 mV/ns.
  The comparator terms also change with probe rate. Integrating the
  original probe gives a total residual of -0.034 % / -0.033 %. Whether
  Section 6.3 step 3 allows that integral remains open. The other corners
  wait on a passing nominal point.
- **The timing resistor's temperature coefficient (#74, study measured).**
  Every PDK resistor's modelled drift is on record
  ([survey](sim/resistor-tc/records/20261229-231859-9e7e594.md), with its
  [caveats](sim/resistor-tc/README.md)), and so is the held-code oscillator
  drift of the reference and the two segmented strings over -40 to 125 °C
  ([drift](sim/oscillator-drift/records/20261230-053511-8ec4833.md)). The
  worst sampled drift, at `ll` and 125 °C, is 6.95 % (reference), 6.00 %
  (16 segments) and 4.58 % (38 segments). The improvement rests on the
  xhrpoly head having no modelled coefficient
  ([reading](sim/oscillator-drift/README.md)). R6 is not claimed.
- **Transient-noise stimulus for the R11 jitter row (#31).** A stimulus is
  qualified at the nominal point, code 125
  ([record](sim/noise-stimulus/records/20261225-174640-ae13942.md)), and
  re-qualified for the current netlist at code 139
  ([record](sim/noise-stimulus/records/20261228-023339-bca1ac5.md), #56).
  A first noise-on reading exists
  ([record](sim/oscillator-jitter/records/20261228-040958-bca1ac5.md), #56):
  59.2 ps RMS over 31 periods of the Section 7.4 window, `unresolved`. R11
  is not graded: the full window (at least 2048 periods) costs about 15 h a
  unit as run, and the half-step run, the crossing-error solver term, the
  in-band and omitted-band bounds and the band extensions have no issue yet.

## Later

The README stage ladder continues `layout-DRC-LVS-clean`, `extracted-verified`,
`silicon`. No issue covers those stages for the full block yet. How far the block
is meant to go remains an open question.

- Layout, DRC and LVS through klayout-tools, importing the one shared pin
  implementation ([layout/README.md](layout/README.md)); the measured
  post-layout area then replaces `not yet measured` in the README.
- Silicon characterization under [measurements/](measurements/README.md), which
  stays empty until tape-out.

## Blocked and waiting

- **#16** is blocked by #15, and **#3** by #15 and #16.
- **#15** needs fleet capacity for its sweeps and its `loom:operator` label
  cleared (see [Now](#now)).
- **Ratification** of the spec waits on an operator decision on a later PR. It
  does not block design or simulation.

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
   vehicle? No issue exists for layout or any later step.
2. [spec/target-spec.md](spec/target-spec.md#11-risks-and-open-items) lists
   harness gaps against the proposed spec. Joint corner composition has landed
   (#14), the phase-time probes landed with PR #35 and their nominal record ran
   (#55, rerun under #75, `fail`: see Next), and
   #31 covers the jitter stimulus. #16 leaves the remaining gaps out of scope,
   so its results are characterization and not a row signoff. When should the rest be closed, and under which
   issues?
3. Is the Stretch column of the target table (for example 32.0 MHz, ±1.2%
   post-trim accuracy) something to pursue after the Target column is met, or a
   reference only?
4. The README says trim storage and closed-loop calibration are not being built
   "yet". Are they a later phase of this block, or out of scope for it?
