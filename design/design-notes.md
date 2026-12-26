# Design notes: trimmed sky130 relaxation RC oscillator (issue #15)

Schematic stage. Everything below is design arithmetic, a single-corner
local probe, or the recorded sweeps and timing readings under
`sim/oscillator/records/` and `sim/oscillator-timing/records/`.
`spec/target-spec.md` is `Status: proposed`; nothing here signs off a row.

## Topology

A 555-type ratiometric RC relaxation core, a synchronous divide-by-two and
an output buffer, built from `sky130_fd_pr` primitives only (no standard
cells, behavioural sources or ideal switches in the DUT).

- **Timing core.** `R_tim` (xhrpoly, 7.5 kOhm) drives the timing node `CAP`
  from the push-pull buffer `DRV`; the timing capacitance is the fixed MIM
  `C_tim0` plus the switched trim bank. `CAP` charges toward VDD and
  discharges toward ground through the same resistor, so the period is
  `T_core = R*C*(ln((VDD-V_L)/(VDD-V_H)) + ln(V_H/V_L)) + t_d(H) + t_d(L)`.
- **Ratiometric reference.** Three equal xhrpoly segments give
  `V_H = REFP = 2/3 VDD` and `V_L = REFN = 1/3 VDD`, decoupled by 0.5 pF MIMs
  and switched by a PMOS header on `ENB`. Both log terms are `ln 2`, so
  `T_core = 2 R C ln2 + delays`: `T` depends on a resistor ratio, not on the
  absolute `VDD`.
- **Comparators.** Two mirror-loaded pairs, two inverters each. The high
  comparator takes NMOS inputs (common mode 1.2 V); the low one takes PMOS
  inputs (common mode 0.6 V): an NMOS pair at 0.6 V common mode is starved
  (`Vgs ~ VT`; an unrecorded exploration probe showed about 10 ns delay) and PMOS inputs fix it. Keeper PMOS
  devices on both stages of the high comparator pull its outputs to VDD
  when `EN` is low; the low comparator has none, and its outputs drift for
  tens of us after disable (see the standby current under Known limitations).
- **Enable-gated NAND SR latch.** `CHG` is the charging command.
  `S-bar = NAND(CMPL, EN)`, `R-bar = NAND(CMPH, EN)`, `CHGB = NAND3(R-bar,
  CHG, EN)`: `EN = 0` forces `CHG = 0`, so `DRV` is low and `CAP` discharges
  through `R_tim` to 0 V. The disabled state is unique (`CHG = 0`, `CAP -> 0`)
  and the latch itself draws only leakage; the supply current after disable
  is set by the low comparator (see the timing record below).
- **Bias.** `R_bias` (108 kOhm) into an NMOS diode gives `BIAS`; a PMOS
  diode fed by a mirrored copy gives `BIASP`. 10 uA per comparator tail.
  `EN = 0` clamps `BIAS` to VSS and `BIASP` to VDD. Without the clamps the
  diode nodes decay only through subthreshold leakage and keep the tails on:
  record `20261224-100240-d2b892` (netlist before the clamps) reads 1.48 uA
  in the first standby window.
- **Divide-by-two.** A transmission-gate master-slave D flip-flop with
  `D = Q-bar`, its first master and slave gates NANDed with `EN`, so `EN = 0`
  holds both stages at a defined state and `CLK_OUT` is low. `CLK_OUT` is
  the flip-flop output through two inverters (the last one sized for 20 fF).
- **Trim bank (8 bits, 2 segments).** Bit `i < 7` switches a fine unit
  (`2^i` x 2.2 fF) when set, and a coarse delta (`2^i` x 7.6 fF) when set and
  `TRIM7` is high; `TRIM7` adds the range capacitor (127 fine + 1 coarse).
  Each transmission gate is sized with the weight it switches (`mult`), so
  switch parasitics scale with the weight and the binary ratios hold.
  Declared direction: `s = -1`, frequency decreases strictly with the code.

## Trim range (25 C, 1.80 V): recorded sweeps and timing readings

Recorded readings of the committed netlist (tt, 25 C, 1.80 V, 20 fF, one
local `klt sim` unit each):

| Code | Reading | Record |
|---|---|---|
| 110 | `CLK_OUT` 18.20 MHz | `sim/oscillator/records/20261224-100459-3fbf0a` |
| 125 | `CLK_OUT` 17.69 MHz; first rise 159 ns after `EN`; duty 49.5 to 49.9 %; active 86.8 uA; standby 7.1 nA | `sim/oscillator-timing/records/20261224-100430-806fb1` |
| 142 | `CLK_OUT` 15.988 MHz; first rise 147 ns after `EN`; duty 49.6 to 49.9 %; active 86.4 uA; standby 3.56 uA (R10 fails) | `sim/oscillator-timing/records/20261226-183517-573d4d` |

The older records `20261224-094913-87c03b` (code 99, 18.59 MHz) and
`20261224-100240-d2b892` (code 125, standby failing) were taken before the
bias clamps were added and are superseded by the two above.

**Full sweeps (recorded 2026-12-26, batch fleet).** Every code at 25 C and
1.80 V in two fleet jobs per corner, 17 to 24 s a unit on ngspice 47 (the
first half of the `ll` sweep reached the fleet only on a resume; see Fleet
below):

| Corner | `CLK_OUT` at code 0 | at code 255 | Code nearest 16 MHz | Unused codes, low / high end | Largest adjacent step | Measured adjacent steps above 80 kHz | Record |
|---|---|---|---|---|---|---|---|
| tt | 23.121 MHz | 9.385 MHz | 142 (15.989 MHz), by inspection | 142 / 113 | 124.7 kHz | 38 of 255 | `20261226-183400-7bc71a` |
| tt_ll (fast passives) | 27.852 MHz | 11.933 MHz | 182 (16.029 MHz), by inspection | 182 / 73 | 161.3 kHz | 58 of 255 | `20261226-192942-2639b1` |
| tt_ll, first pass | not run | 11.933 MHz | 182 (16.029 MHz), by inspection | 182 / 73 | 161.3 kHz | 47 of 127 | `20261226-190029-a829f5` (spot check of codes 128 to 255, superseded by the row above) |
| tt_hh (slow passives) | 19.581 MHz | 7.520 MHz | 82 (16.009 MHz) | 82 / 173 | 119.4 kHz | 20 of 255 | `20261226-182410-b4c2a1` |

All four records are `fail` (under `sim/oscillator/records/`); none is a
signoff.

- **Step bound (R3).** With `TRIM7` set, each lower bit switches a coarse
  delta beside its fine unit. At `tt` the median absolute adjacent step is
  42.5 kHz within codes 0–127 and 57.4 kHz within codes 128–255 (1.35×).
  The two code bands cover different output frequency ranges. At `tt`, 3 of
  the 127 steps within codes 0–127 exceed 80 kHz (starting at codes 3, 35 and
  49; up to 110.6 kHz), with more at scattered codes within 128–176. At `ll`,
  11 of those 127 steps exceed it (starting at codes 5 to 65; up to
  133.4 kHz), with more within 128–187. The `hh` exceedances are all within
  128–154. At `ll` the fine band itself is therefore over the bound, so a
  smaller coarse unit alone would not meet it there. Meeting the proposed
  bound needs a design change such as smaller units or a finer split of the
  range. The sweeps should then be repeated on the new netlist.
- **Monotonicity (R3).** The `tt` sweep holds one reversed step, code 48 to
  49 (+6.4 kHz), and the `ll` sweep four (codes 1 to 2, 13 to 14, 32 to 33
  and 42 to 43; up to +20 kHz), so the harness refuses to calibrate them
  and their records name no `code_opt`; codes 142 and 182 above are the
  nearest codes by inspection of the records' tables, not calibrations.
  `hh` calibrates. Steps that should be equal (adding `TRIM0` alone at a
  like frequency) read from -6 to 71 kHz at `tt` and from -20 to 116 kHz
  at `ll`, a scatter of about 0.1 % of `f`. That is the size spec Section
  7.1 expects of solver settings (the sibling design moved 0.37 % between
  two), and the sweep bench grades [1, 3] us at the default tolerances, so
  the reversed steps lie inside this bench's numerical noise. Whether the
  trim is strictly monotone is not decided by these records: it needs the
  Section 7.1 window and solver-convergence check.
- **Interior code (R4).** The reference span reaches 9.385 to 23.121 MHz
  (12.0 to 20.64 MHz proposed), and the passive extremes put the code
  nearest 16 MHz at 182 (`ll`, by inspection) and 82 (`hh`, calibrated),
  both interior: no clip at either end of
  R4's condition at tt MOS. The MOS corners are #16's.
- **Residual (R5) and levels.** 0.178 % at `ll`'s nearest code and 0.054 %
  (`hh`); VOH at least 1.91 V and VOL at most -0.11 V on every unit of the
  three sweeps.

**Standby current at code 142.** The timing record at the measured `tt`
code nearest 16 MHz exceeds the proposed R10 limit of 200 nA. It reads
3.56 uA in the first standby window, which starts 10 us after `EN` falls,
and 2.80 uA in the third window. The other timing checks pass. An unrecorded
probe of the same deck read 7.5 uA 4 us after `EN` falls, 2.9 uA at 8 us,
1.4 uA at 13 us and 0.9 uA at 16 us, with `cmp_l_out` at 0.69 V and
`cmp_l_dl` at 0.23 V at 13 us: the low comparator's outputs are held only
by an NMOS mirror whose gate has fallen into subthreshold, so they drift
through the first inverter's trip region on leakage and keep both of its
devices partly on. Whether the tail is still running 10 us after disable
depends on the state the comparator was left in, so it varies with the code:
the code-125 record read 7.1 nA. A disabled-state keeper on the low
comparator could address this leakage path.

**Fleet.** Record `20261224-154249-08f776` is the refused submission of
2026-12-24 (no unit ran). On 2026-12-26 the five-shard form of the staging
command was refused again: the fleet admitted none of its shards in ten
minutes of `--wait-for-capacity 600`, nor two at a time in eleven more,
while single launches from other sweeps were admitted every few minutes
(`klt sim --list-jobs` showed 64 vCPU of the fleet's 224 held by durable
requests of finished jobs, still counted: 2am#10251). Staged as two jobs
per corner with a stated whole-job bound (`--hosts 2 --job-timeout-s 3000`),
five of the six jobs were admitted within about 20 minutes (the first
after 2.5) and each ran for about 5 min; the sixth, the first half of the
`ll` sweep, was refused through all four of its passes in 43 minutes.
Resumed on its own as two 64-unit jobs, it ran 37 minutes later; the full
`ll` record `20261226-192942-2639b1` supersedes the spot check
`20261226-190029-a829f5` of the half that had run.
`sim/README.md` now stages that form.

## Headroom at the passive extremes (recorded 2026-12-26, tt MOS)

Passive spread alone moves the raw frequency by about +32 % (`ll`) and
-21 % (`hh`) (spec Section 2.3). The recorded sweeps replace the estimate
that stood here:

| Corner | `CLK_OUT` at code 0 | Nearest code to 16 MHz | Unused codes, low / high end | Estimate before the sweep |
|---|---|---|---|---|
| tt (nominal) | 23.121 MHz | 142 (by inspection) | 142 / 113 | about 125 |
| tt_ll (fast) | 27.852 MHz | 182 (by inspection) | 182 / 73 | about 215 |
| tt_hh (slow) | 19.581 MHz | 82 | 82 / 173 | about 50 |

The recorded sweeps settle what the estimate left open. The fast extreme
keeps 73 unused codes above its nearest code and the slow extreme 82 below
its calibrated code, so the trim does not clip at either passive extreme at
tt MOS (R4's interior-code condition). The
estimate was pessimistic at the fast extreme and optimistic at the slow
one, and the measured `tt` code (142) lies above the estimate of 125, as
the 17.69 MHz reading at code 125 had suggested. What no sweep here shows
is the MOS corners (#16): `ss` and `ff` move the raw frequency and the
comparator delay together. The comparator delay share `d` (estimated 14 to
23 % of the core period) is in the old estimates only.

## Temperature coefficient: how the resistor network avoids the inert uhrpoly coefficient

Every resistor in the DUT is xhrpoly (`res_high_po`, `tc1 = +514 ppm/C`),
including the bias and reference resistors; uhrpoly (`res_xhigh_po`) is not
used anywhere. Nothing in the design therefore relies on the uhrpoly body
temperature coefficient that ngspice does not apply (spec Section 2.5), and
the spec's own ruling (Section 11: raise it against the model before such a
design is chosen) is respected by not choosing it.

The consequence is stated plainly: the timing resistor's own drift is the
xhrpoly body's, so with the code held the RC term drifts about -5.8 % at
125 C and +2.8 % at -40 C (spec Section 2.4), which alone exceeds the
proposed R6 bound of +-2.5 %. The design does not claim R6. Closing that gap
is work for the corner campaign (#16), by one of: a composite xhrpoly +
uhrpoly timing resistor once the model applies the uhrpoly body coefficient;
or a modelled mechanism (the comparator delay's own temperature
dependence, with `d` reduced by a faster comparator). The trim bank is
sized so that neither option clips it.

## Known limitations (schematic stage)

- **Comparator delay share 14 to 23 %.** The mirror-loaded pairs recover
  slowly from the rail between decisions (2 to 5 ns on a 40 mV/ns ramp).
  This is the dominant supply- and temperature-sensitive term and the first
  thing #16 must reduce (a regenerative second stage or more tail current).
- **Trim step bound (recorded).** R3's proposed step bound fails at all
  three measured corners. See the trim-range table for the adjacent-step counts.
- **Standby current after disable (recorded).** R10's proposed current
  limit is exceeded at `tt` code 142. See the standby readings above for
  the timing windows and the low comparator's disabled-state behavior.
- **Trim monotonicity is inside the bench's numerical noise (recorded).**
  The `tt` sweep shows one reversed step (48 to 49, +6.4 kHz) and `ll` four
  (up to +20 kHz), inside a scatter of about 0.1 % of `f` between steps that
  should be equal. The
  sweep bench grades [1, 3] us at the default solver tolerances; spec
  Section 7.1's window and solver-convergence check has to be applied before
  R3's monotonicity is judged either way.
- **Bias current tracks `(VDD - VGS)/R`**, about +-17 % over the proposed
  supply range, which the delay share turns into roughly +-2 % of
  frequency. Ratiometric thresholds alone do not remove it.
- The fine unit is a 0.89 um square MIM, close to the minimum MIM size.
