# DR-0001: Adopt the SKY130 trimmed 16 MHz RC relaxation oscillator target specification

- **Status**: proposed
- **Date**: 2026-12-19
- **Decided by**: Builder agent, issue #1. Proposed for the two-key review
  that `CLAUDE.md` defines (an EE review and a market review by two distinct
  reviewers who authored neither this PR nor the design, then the operator).
  Neither this record nor its author ratifies anything.

## Context

This repository opened with a DRAFT target-specification table in its top-level
`README.md` and nothing under `spec/`: no decision record, no measurement
definitions, no calibration protocol, no corner matrix. Design work cannot lock
to bounds that do not say how they are measured or what they rest on. Issue #1
asks for the evidence-backed target specification and the founding decision
record that fixes that, filed at `Status: proposed`.

Three readings changed what the specification has to say:

- **Trim-bank coverage depends on the passive geometries.** With the
  100 µm × 100 µm MIM, the uhrpoly example needs −24.5 % / +28.4 %
  pull before delay. With a 10 µm × 10 µm MIM, it needs −25.7 % / +30.6 %.
  Size the bank with its implemented unit cells, parasitics and comparator
  delays, then measure its endpoint frequencies and code margins at each
  corner (spec Sections 2.3 and 6.3).
- **Deck B measures xhrpoly resistance versus temperature.** With that
  resistor, fixed C and `f ∝ 1/R`, the implied frequency drift is −5.78 % at
  125 °C and +2.78 % at −40 °C relative to 25 °C (spec Section 2.4).
  The hot magnitude is 2.3× the ±2.5 % post-trim target under those assumptions.
  The 4.8:1 xhrpoly-to-uhrpoly ratio estimates compensation from body TC1
  magnitudes at different reference temperatures. For first-order
  compensation, the slopes of both terminal resistances, including their
  heads, must sum to zero at 25 °C for the chosen geometries and bias.
- **Two simulator-model findings limit future evidence**: ngspice-47.1 does
  not apply the uhrpoly body's temperature coefficient, and the resistor
  sheet and MIM area terms are inert in the installed process Monte Carlo
  models. Seeded device readings in spec Appendix A show the residual
  geometry variation.

The sibling `gf180-rcosc` wrote its founding record from recollection and had
to supersede four of its rows the same day once the sources were read
(`2AMLogic/gf180-rcosc`, records 0002 and 0003). Every PDK, paper and datasheet
number in the original survey was therefore read from a source on 2026-12-19.
The powered-standby and trim comparisons added on 2026-12-22 cite the
vendor tables in spec Section 3.3. Engineering assumptions are marked as such.

No schematic exists. Nothing in the specification or this record is a
simulated or measured result about a circuit.

## Decision

Propose [`spec/target-spec.md`](../target-spec.md) as the target specification
of the block, all thirteen rows at `Status: proposed`:

1. **Interface.** `VDD` 1.8 V ± 10 %, `VSS`, active-high `EN` with power-down,
   a static `TRIM[N-1:0]` calibration word, and `CLK_OUT` on 20 fF, over
   −40..125 °C.
2. **Bounds carried from the README draft table unchanged**: 16.0 MHz nominal
   (R2), trim step at most 0.5 % per code (R3), total frequency error within
   ±2.5 % with the code held (R6), startup at most 2.0 µs (R7), duty cycle
   48–52 % in each complete steady-state cycle (R8), 120 µA active and
   200 nA standby (R9, R10), area at most 0.025 mm²
   (R12), with the README's stretch values.
3. **New rows**: trim coverage without clipping (R4), one-point calibration
   within ±0.5 % at 25 °C and 1.80 V (R5), RMS period jitter of at most 0.1 %
   of the measured mean period by device-noise transient injection (R11),
   and an `Area-Eff` row (R13). R13 Target requires the three `klt economy`
   geometry checks and a passing `economy-review` on the same GDSII and
   top cell. Record the layout hash, report and spacing rationale. Stretch
   inherits that review, independently of its conditional utilization floor.
   R11 grades the reference point and reports worst-grid characterization
   with noise derived at each point. Its nominal equivalents are 62.5 ps at 16 MHz
   and 12.5 ps for the 0.04 % stretch bound at 32 MHz. Jitter counts every
   complete period in the fixed 256 µs window (5–261 µs after enable), with
   noise coverage down to at least 390.625 Hz and convergence as both edges
   of the injection bandwidth extend. Match each realization across the
   common band. Its paired change, including numerical, sampling and
   calibration uncertainty, must stay within the strict 10 % convergence
   limit at each extension. The absolute jitter grade includes circuit-weighted noise
   below and above each injected band. An unbounded tail leaves the grade
   unresolved. The verdict must agree across timestep and bandwidth
   refinements. Independent device sources use
   separate noise streams. Joint linear-load tests check the complex
   cross-spectra of independent and model-correlated pairs before grading
   jitter. At each setting enclose the noise-on crossing times and propagate
   them through period differences, mean removal, RMS and normalization by
   mean period. Carry the enclosure through the joint spectral uncertainty
   (including correlations) and omitted-noise bounds. A final interval
   straddling the tier limit leaves R11 unresolved
   (spec Section 7.4). Sampling-based decisions need a simultaneous
   confidence of at least 95 % over all intervals used, under a fixed sample
   plan or a sequentially valid rule declared before the first graded run.
   R10 requires
   standby runs with the falling 50 % crossing of the 10 ns `EN` ramp placed
   relative to the enabled core and divider events. Cover every interval,
   including those shorter than the ramp, and every event. Bound the shutdown
   outcomes over the relative timings, including event races. Verify high
   and low output before disable in the respective runs. Every run must meet
   the current and disabled-low bounds and show the active pull-down path,
   zero core switching events in the first 10–11 µs observation window
   and the state that inhibits the next cycle. R10 bounds the mean over
   **every** 1 µs window starting at least 10 µs after disable at G_ref
   (200 nA Target, 50 nA Stretch). Bound the later draw from all reachable
   disabled states, including slow bias or leakage tails, while the core
   stays stopped and the pin driven low. Bound the pin below 0.1·`VDD` at
   every instant from 10 µs onward over the same states. Without that
   evidence the first window alone leaves R10 unresolved (spec Section 7.3).
4. **Calibration protocol.** One trim at (25 °C, 1.80 V) per process corner,
   then that code held across −40, 0, 25, 85, 125 °C and 1.62, 1.80, 1.98 V.
   Check each point's recorded code against the code saved for the claimed
   output configuration. A mismatch invalidates the sweep even when the
   measured frequencies coincide. Every code sweep, including every die,
   must follow the design-declared trim direction for its tier. Every
   adjacent pair must resolve both the sign
   and the 80 kHz limit under solver refinement, with a justified numerical
   error bound on the frequency difference (spec Sections 6.3 and 7.1).
   The optional stretch configuration drives 32 MHz on the loaded `CLK_OUT`
   and is calibrated independently, with a 24.0–41.28 MHz minimum reference
   span, an 80 kHz maximum adjacent step, and ten unused codes at each end
   of every corner sweep.
5. **Joint corner matrix.** Five MOS corners crossed with resistor and
   capacitor corners at min, nominal and max: 45 process corners, 675
   temperature and supply points. Verify the resolved MOS includes of
   each composed section against its named template. Compare both MOS
   drain currents, both resistances and both capacitances with the named
   references in spec Section 6.1. Every point carries the comparator delay
   and its share of the oscillator core period, counting both comparator
   polarities before any divider. Check the sum of both ramps and distinct
   delays against the observed core period using the actual ramp starts,
   including any overshoot (spec Sections 3.2, 5 and 6.3). Mark 1.98 V
   simulations with the pinned models as extrapolated. Signoff there requires
   qualified models or independent silicon evidence (spec Section 11).
   The grid establishes sampled R6, R7 and R8 results; a full-range claim
   needs the corresponding between-point bounds of spec Section 6.2,
   including the effect of MIM temperature drift on the held-code
   frequency, sustained startup, per-cycle duty and clock levels.
6. **Negative controls.** Require measured endpoints both above nominal
   frequency at the faulted fast RC corner and both below at the slow
   corner before grading the two clips. Exercise startup deadlock with a
   clamped timing node, and duty asymmetry with skewed edges and alternating
   40 %/60 % cycles. Other controls cover a code change in the held sweep,
   the jitter noise floor, a late period excursion, a stuck-high or floating
   disabled output, a gated-low output with a running core, a reversed full
   code sweep, shared numerical bias near both R3 limits, slow startup drift
   and uncorrelated global process draws.
   NC-12 reduces the swing of one cycle while preserving its edge times.
   NC-13 duplicates a comparator noise stream while preserving both spectra.
   NC-14 delays full output swing past the startup limit while keeping the
   frequency in band. NC-15 checks probe polarity on known over-limit loads
   and the signed R10 mean when a capacitor returns charge. NC-16 covers
   rising current with 15 µs and 1 ms decay times. NC-17 and NC-18 cover a low pulse on the
   jitter trace and under-resolved current pulses, including two solver
   settings that agree while missing pulse charge. NC-19 exercises a
   false jitter pass caused by understated noise power. NC-20 demonstrates
   startup and duty violations between sampled temperatures. NC-21
   substitutes a TT section with the correct passives for an SF section.
   NC-22 moves startup and duty beyond their limits with MIM drift.
   NC-23 swaps the seed giving the largest RMS across bands, and NC-24
   adds an analytically known noise tail that pushes jitter over Target.
   NC-25 tests overdue edges and valid partial cycles at the startup horizon
   and both running-window boundaries. NC-26 hides a non-starting disabled
   state from the operating-point solve. NC-27 makes the inhibit fail only
   when the disable crossing falls inside a 2 ns core interval. NC-28
   tests ambiguous calibration and held-code frequency decisions, NC-29
   tests near-limit crossing times and levels, and NC-30 exposes a standby
   path that exceeds the limit after passing the first window. NC-31 puts
   a shared noise-on timing error across the Target jitter limit. NC-32 raises
   a disabled pin past its limit after the first window, and NC-33 rejects a
   bench-chosen confidence level and records added to a fixed plan.
7. **Measurement definitions**, building on the extractors already on `main`
   (`sim/harness/waveform.py`, `trim.py`, `vtsweep.py`) with the additional
   checks of spec Section 7 and solver convergence on every frequency-graded
   record. R5 supplies R2's frequency tolerance at each tier. Both solver
   settings must agree on the selected code and on whether its residual,
   the R4 reference endpoints and code margins, and the R6 held-code error
   at each point meet their respective limits. Require justified frequency
   intervals for every code and every held-code point. All admissible values
   must select the same nearest code under the lower-code tie rule before
   assigning its code margins. Grade each endpoint, residual and held-code
   frequency against its bound using the whole interval.
   Every graded cycle on the loaded output must reach at least
   0.9·`VDD` high and at most 0.1·`VDD` low to qualify for R2 and R8,
   including every held-code G_vt point. Grade high and low separately in
   both runs, and duty per cycle in both runs at each G_vt point. Enclose
   crossing times and phase voltage extrema. A changed verdict or a bound
   straddling a limit requires better evidence before the row can pass (spec
   Section 7.1). R7 uses a fixed 20 µs startup
   trace and a final-frequency reference
   independently checked in two fixed 5 µs windows. The startup limit applies
   to the first completed cycle within ±5 % of that reference and meeting the
   loaded output levels, whose successors do both through the horizon, with no
   edge overdue at the horizon (more than `1/(0.95·f_final)` since the last
   one). Propagate edge and level bounds through both reference windows,
   qualification and the horizon check. The latest admissible completion
   relative to the enable crossing must meet R7. R7 applies after at least
   10 µs of `EN` low. Startup following a shorter low pulse is outside the
   proposed guarantee. Each disabled state is
   shown unique or startup is run or bounded from every reachable value (spec
   Section 7.2). Supply current is positive into the DUT and averaged as
   net delivered charge over elapsed time. With verified polarity, account
   for charge returned to the supply and grade the signed window mean
   against the upper limit. Frequency and duty grade every complete cycle from 5 µs after
   enable to the predeclared stop time, at least 21 µs. The gap at either
   end must be at most `1/(0.95·f_mean)` using that window's mean frequency.
   R9 requires a circuit-supported bound on the difference
   between the latest window mean and the settled mean. R9 uses that bound
   and the numerical margin to grade the current. Both R9 and R10 require
   solver refinement of their integrals and an independently justified
   bound on the refined integral's charge error, included in the margin.
   R11 checks output levels on every period of the noise-on trace (spec Sections 7.1, 7.3 and 7.4).
8. **Accuracy signoff.** The 45 deterministic corners retain systematic
   comparator trip shifts and omit random mismatch-induced offset. For the
   Section 5 budget, normalize calibration residual, temperature shift at
   1.80 V and supply shift at each temperature to the tier's `f_nom`.
   Include temperature–supply interaction in the supply term. The absolute
   allocations sum to 2.30 % for Target and 1.20 % for Stretch. Grade the
   measured total separately against R6.
   R3–R6 also need the seeded die campaign of spec Section 6.5: verified
   process and mismatch variation, one calibration per die with the code held,
   and at least 99 % yield at one-sided 95 % confidence. Verify the shared draw
   per global parameter across all applicable instances with local mismatch
   disabled. Label the deterministic result and die yield as sampled-grid
   evidence until the held-code error is bounded between the sampled
   temperatures and supplies. Full-range R6 also needs the MIM drift and
   1.98 V model coverage of spec Section 11.

This record does not decide the topology, the compensation, chopping or delay
technique, the trim word length beyond the minimum the step and coverage rows
imply, or the resistor flavor.

**Ratification.** This record and all thirteen rows are proposed. The PR
that introduces them (#7) merges them at `proposed` and ratifies nothing. A
later PR ratifies them, carrying the evidence that ratification is judged on.
(Operator ruling of 2026-12-23, recorded in the
[PR #7 discussion](https://github.com/2AMLogic/sky130-rcosc/pull/7#issuecomment-8016327854).)
That later PR makes the status change. For full adoption it marks the record
and all rows `RATIFIED`. For partial adoption it marks only the selected rows
`RATIFIED` and leaves the others proposed. The status change is pushed before
EE and market reviews of that commit are requested from distinct reviewers who
authored neither that PR nor the design. Any later push requires fresh reviews
on the new head. Once the operator ratifies and `2am/ratification` is green,
the reviewed commit merges per `CLAUDE.md`. Until then, design work treats the
rows as proposed targets.

## Alternatives considered

- **Adopt the bounds while drafting them** — rejected. The draft records the
  proposed bounds and their basis for review. Adoption follows the
  ratification sequence above.
- **Keep the target table only in the top-level README**, as `sky130-comparator`
  and `sky130-bandgap` do — rejected. Issue #1 names `spec/target-spec.md`, and
  the protocol, matrix and definitions do not fit a README summary table. The
  README keeps its draft table as the fixed-location summary.
- **Carry `gf180-rcosc`'s bounds across** — rejected. Its trim range, accuracy
  and current rows rest on gf180mcu device data that does not transfer.
- **Write bounds from recollection and flag them**, the pattern
  `gf180-rcosc`'s record 0002 used — rejected where a source could be read.
  The remaining assumptions are the budget lines of spec Section 5 and the
  limits of R13, each marked.
- **Three temperatures per sweep**, the harness default of −40, 27, 125 °C —
  rejected. The trim point is 25 °C, the resistor drift is quadratic, and a
  compensated design can hold an interior extremum.
- **Fix the trim word at 8 bits now** — rejected. The word length follows from
  the step and coverage rows: at least 7 bits at the target tier, 8 at the
  stretch tier.
- **Relax the ±2.5 % drift bound to fit the uncompensated resistor drift** —
  rejected. No result exists to fit, and `CLAUDE.md` forbids relaxing a bound
  to make one pass. Deck B quantifies the risk for the inverse-R timing
  assumption in spec Section 2.4.
- **Bind a utilization floor in the `Area-Eff` row now** — rejected. The fleet
  convention sets no floor for an analog, isolation-heavy block without the
  block's own evidence.

## Spec lines affected

Every row R1–R13 of `spec/target-spec.md` is new; this is the founding record.
Against the README draft table: supply is R1; nominal frequency R2; post-trim
accuracy R6; trim resolution R3; startup time R7; duty cycle R8; active and
standby current R9 and R10; area R12. R4, R5, R11 and R13 have no README row.
No README bound is changed. `spec/README.md`, which said the directory was
empty until issue #1 closed, now indexes this record and states the proposed
status. The top-level README is untouched: its draft table stays the
fixed-location summary until ratification.

## Consequences

- **R6 applies to the complete timing loop.** Every topology must meet the
  held-code accuracy test in spec Section 6. The resistor probe leaves the
  choice of timing law and drift-control technique open. Doubling a 2 %
  comparator-delay share at fixed ramp duration shifts
  frequency by −1.96 %, exceeding the temperature allowance (spec Section 5).
- **The harness is part of the way there.** `sim/harness/` on `main` already
  carries the trim calibration with its clip flag, the held-code sweep that
  refuses another code, and the waveform extractors. It still needs a
  solver-refined adjacent-code step and direction check with frequency-error
  bounds, composition of the passive corners that have no named library
  section with MOS and passive reference checks, a core phase-time probe,
  frequency intervals for calibration and held-code grades, correlated
  die-campaign checks, fixed-reference startup, running-window edge
  deadlines and per-cycle duty and levels with crossing and voltage bounds,
  signed supply-current measurement with charge-resolution bounds,
  fixed-window jitter extraction with matched realizations, a verdict-stability
  check and bounds on noise-on crossing errors, in-band stimulus errors and omitted noise,
  disabled-state startup and sustained standby coverage and the joint noise controls. Evidence against
  each row waits on its corresponding checks.
- **The sampled grid and die campaign require batch simulation.** Each claimed tier needs
  45 full code sweeps and 675 swept points with startup and transient-noise
  runs, plus a die campaign of at least 299 dies, each with a full code sweep
  and 15 held-code points.
- **The two simulator findings must be raised** against the model or the
  simulator before any design that relies on uhrpoly's temperature
  coefficient, or any Monte Carlo campaign, is attempted.
- **A schematic-stage pass is not a claim.** The bounds apply to the extracted
  netlist; `gf180-rcosc` reads 27–32 % slower extracted than schematic.
- **Full-range signoff is open.** R6 needs the die campaign, between-point
  error bounds and MIM temperature drift evidence. R7 and R8 need
  between-point startup and duty/clock-level coverage, respectively,
  including a bound on the effect of MIM drift or a demonstration of
  insensitivity for the implemented topology.
  Qualification at 1.98 V also needs evidence.
- **Deferred** are a hot-temperature standby bound, a shutdown deadline
  across the full operating range, and live `TRIM` behaviour. At G_ref the
  R10 standby requirements apply from 10 µs after disable (spec Section 7.3).
