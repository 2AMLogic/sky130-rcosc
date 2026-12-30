# Design notes: trimmed sky130 relaxation RC oscillator (issue #15)

Schematic stage. Everything below is design arithmetic, a single-corner
local probe, or the recorded sweeps, timing readings and core phase-time
record under `sim/oscillator/records/`, `sim/oscillator-timing/records/`
and `sim/comparator-delay/records/`.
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
  when `EN` is low; NMOS keepers on both outputs of the low comparator
  (gates on `ENB`, added 2026-12-26) pull them to VSS. Disabled, `CMPH`
  therefore reads high and `CMPL` low (a nominal DC operating point gave
  1.80 V and 0.59 µV), and no inverter input is left to drift (see the
  standby current below).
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
- **Trim bank (8 bits, two slopes).** Bit `i < 7` switches a unit
  (`2^i` x 2.2 fF MIM through a gate sized `2^i`) when set, and a second,
  identical unit when set and `TRIM7` is high; `TRIM7` switches the range
  branch, 128 such units through one gate. Codes 0–127 therefore add one
  unit a step, the step 127 → 128 adds one unit, and codes 128–255 add two
  units a step (382 units over the range). The second-unit branch is a
  replica of the fine branch, so its step is the fine step again by
  construction; until the 2026-12-26 revision it was a 3.5-unit "coarse
  delta" and the upper band stepped 3.7 fine units (see Step bound below).
  Declared direction: `s = -1`, frequency decreases strictly with the code.

## Trim range (25 C, 1.80 V): recorded sweeps and timing readings

**Timing readings of the keeper netlist (sha256 `8c6f6a20…`, committed
until the revised bank below; with the low comparator's keepers).** Recorded 2026-12-26 at the code nearest 16 MHz
of each passive corner, as the sweeps of the previous netlist locate it
(one local `klt sim` unit each, 25 C, 1.80 V, 20 fF):

| Corner | Code | Reading | Record |
|---|---|---|---|
| tt | 142 | `CLK_OUT` 15.919 MHz; first rise 149 ns after `EN`; duty 49.6 to 49.8 %; active 86.4 uA; standby 7.3 nA | `sim/oscillator-timing/records/20261226-201646-b84850` |
| tt_ll (fast passives) | 182 | `CLK_OUT` 15.945 MHz; first rise 111 ns; duty 49.6 to 49.9 %; active 97.9 uA; standby 7.6 nA | `sim/oscillator-timing/records/20261226-201731-40b75d` |
| tt_hh (slow passives) | 82 | `CLK_OUT` 15.924 MHz; first rise 191 ns; duty 49.5 to 49.9 %; active 78.1 uA; standby 6.5 nA | `sim/oscillator-timing/records/20261226-201803-e02f95` |

All three pass every timing comparison, including R10's proposed 200 nA
standby limit. The keepers moved the frequency of a given code down by
about 0.4 % (code 142 read 15.988 MHz before them), so the three codes
above are the previous netlist's nearest codes, not calibrations of this
one; the revised bank below moves the code scale again (16 MHz falls near
code 140 at `tt` by its arithmetic), so the sweeps and these readings have
to be retaken on it before a `code_opt` is named.

**Readings of the previous netlist (sha256 `40b3a646…`, before the
keepers; tt, 25 C, 1.80 V, 20 fF, one local `klt sim` unit each):**

| Code | Reading | Record |
|---|---|---|
| 110 | `CLK_OUT` 18.20 MHz | `sim/oscillator/records/20261224-100459-3fbf0a` |
| 125 | `CLK_OUT` 17.69 MHz; first rise 159 ns after `EN`; duty 49.5 to 49.9 %; active 86.8 uA; standby 7.1 nA | `sim/oscillator-timing/records/20261224-100430-806fb1` |
| 142 | `CLK_OUT` 15.988 MHz; first rise 147 ns after `EN`; duty 49.6 to 49.9 %; active 86.4 uA; standby 3.56 uA (R10 fails) | `sim/oscillator-timing/records/20261226-183517-573d4d` |

The older records `20261224-094913-87c03b` (code 99, 18.59 MHz) and
`20261224-100240-d2b892` (code 125, standby failing) were taken before the
bias clamps were added and are superseded by the two above.

**Full sweeps (recorded 2026-12-26, batch fleet; of the previous netlist
`40b3a646…`, before the keepers).** Every code at 25 C and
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
  at `ll`, a spread of about 0.1 % of `f`. The short-window sweeps used
  the previous netlist. Adding the keepers and changing the grading window
  both preceded the two pair checks below, so the cause of the earlier
  reversals remains open.
- **Step budget (design arithmetic, 2026-12-26).** Measured with an AC probe
  of the bank alone: `C(0)` is 1.19 pF (0.82 pF of MIM and about 0.37 pF of
  transmission-gate parasitic on `CAP`), a fine unit adds 4.1 fF and a unit
  of the coarse delta 11.4 fF, so a coarse-band unit is 15.4 fF. With
  `R_tim` 7.6 kOhm and the drive buffer's output resistance, a step is
  about `2 k u f^2` with `k` 11.9 ns/pF: about 52 kHz for the fine unit at
  code 0 at `tt` (69 kHz at `ll`) but 95 kHz for a coarse unit at code 128
  at `tt` (109 kHz at `ll`). The fine-band estimate is below the proposed
  80 kHz bound. The top of the coarse band exceeds it. A coarse unit of 11 fF would meet the bound at `ll`
  and shrink the range to about 11.2 MHz at code 255 at `tt` (14.2 MHz at
  `ll`, 15.4 MHz with fast MOS besides), which leaves the fast extreme
  about ten codes of margin above 16 MHz. Eight bits in two segments
  therefore sit at the edge of R3 and R4 together: meeting both with
  margin needs a finer split of the range (four bands of 64 codes under a
  two-bit band select) or a ninth trim bit, and the sweeps retaken either
  way. The revision below takes the first half of that: it halves the
  upper band's step and gives up range at the slow end, which the reference
  corner did not need.

**Revised bank (sha256 `adc604e0…`, 2026-12-26).** The second-unit branch of
each bit is now a replica of its fine branch (MIM `u_w` square, gate sized
with the bit's weight) and the range branch is 128 fine units, so the step
is one unit to code 128 and two units above it. The fixed timing MIM grew
from 20 to 22.5 um square (0.80 to 1.01 pF) to bring the top of the range
down from 23.1 MHz: the step grows with `f^2`, so a lower top end buys step
margin for the whole bank. Design arithmetic, from the previous sweeps'
least-squares fit (`T = T0 + 0.1061 ns x fine code + 0.390 ns x coarse
code` at `tt`, 0.0800 and 0.296 ns at `ll`, 0.139 and 0.504 ns at `hh`, rms
residual 61 to 78 ps): a unit is 0.106 ns at `tt` and 0.080 ns at `ll`, so
the largest step of the revised bank is the upper band's first, at `ll`:
`2 x 0.080 ns x (20.6 MHz)^2`, about 67 kHz, against 132 to 161 kHz
measured for the old upper band at `ll`. The range is 382 units, 40.5 ns at
`tt`: 21.4 to 11.6 MHz, inside R4's 12.0 to 20.64 MHz with about 3.5 %
margin at each end. That margin is the cost: eight bits at an 80 kHz step
cover about this range and no more, and the fixed MIM is what places it.

Local spot checks of the revised netlist (one `klt sim --backend local` unit
a code, 25 C, 1.80 V, 20 fF; the 3 us bench, whose [1, 3] us window still
carries the startup transient and scatters equal steps by about 20 kHz, so
these locate the bands and are not step measurements):

| Corner | `CLK_OUT` at code 0 | 127 | 128 | 129 | 255 | Step 127 to 128 | Step 128 to 129 |
|---|---:|---:|---:|---:|---:|---:|---:|
| tt | 21.421 MHz | 16.614 MHz | 16.602 MHz | 16.546 MHz | 11.575 MHz | 11.7 kHz | 56.6 kHz |
| tt_ll (fast passives) | 26.059 MHz | 20.631 MHz | 20.604 MHz | 20.545 MHz | 14.677 MHz | 27.5 kHz | 59.1 kHz |
| tt_hh (slow passives) | 17.935 MHz | 13.634 MHz | 13.617 MHz | 13.572 MHz | 9.291 MHz | 17.1 kHz | 44.4 kHz |

Records (local backend, schematic stage): `tt` 127 to 129
[20261226-232653-b1af06](../sim/oscillator/records/20261226-232653-b1af06.md),
`ll` [20261226-232700-ebc56b](../sim/oscillator/records/20261226-232700-ebc56b.md),
`hh` [20261226-232701-530671](../sim/oscillator/records/20261226-232701-530671.md);
the range ends (codes 0 and 255, which put 16 MHz between them at all
three corners): `tt` [20261226-232700-33960e](../sim/oscillator/records/20261226-232700-33960e.md),
`ll` [20261226-232700-232e47](../sim/oscillator/records/20261226-232700-232e47.md),
`hh` [20261226-232701-f93bba](../sim/oscillator/records/20261226-232701-f93bba.md);
and the first fine step of each of the two faster corners, code 0 to 1:
`tt` [20261226-233122-e32d01](../sim/oscillator/records/20261226-233122-e32d01.md)
(51.6 kHz) and `ll` [20261226-234049-940ee2](../sim/oscillator/records/20261226-234049-940ee2.md)
(66.6 kHz).
Every step has the declared direction and none
exceeds 80 kHz, but the fine steps (about 50 kHz at `ll` code 0 by the
arithmetic) lie within this bench's scatter of equal steps. The Section
7.1 sweeps at both solver settings on this netlist and the calibrated code
at each passive point remain open; the sweeps and timing records above are
of the two earlier netlists.

Timing readings of the revised netlist at the code its arithmetic locates
nearest 16 MHz at each passive corner (one local `klt sim` unit each, 25 C,
1.80 V, 20 fF; `sim/oscillator-timing/records/`); every timing comparison
holds, R10's proposed 200 nA standby limit included:

| Corner | Code | Reading | Record |
|---|---|---|---|
| tt | 140 | `CLK_OUT` 15.939 MHz; first rise 150 ns after `EN`; duty 49.6 to 49.9 %; active 86.4 uA; standby 6.3 nA | `20261226-235135-792e34` |
| tt_ll (fast passives) | 218 | `CLK_OUT` 16.013 MHz; first rise 111 ns; duty 49.5 to 49.9 %; active 97.8 uA; standby 7.1 nA | `20261227-000214-479505` |
| tt_hh (slow passives) | 54 | `CLK_OUT` 15.813 MHz; first rise 192 ns; duty 49.6 to 49.9 %; active 78.1 uA; standby 6.2 nA | `20261227-000214-08153d` |

At `hh` the nearest code is lower than 54 (the fine step there is about
30 kHz); the sweeps will name it.

**Section 7.1 pairs at `ll` on the revised netlist (batch fleet, both
settings, 11 key codes).** Record
[20261227-001822-4d1fe3](../sim/oscillator-convergence/records/20261227-001822-4d1fe3.md).
The signed step is `f(code) − f(code + 1)`; each entry uses every complete
period in [5.015, 21.015] µs (417 to 235 periods a code).

| Codes | Step, default | Step, refined |
|---|---:|---:|
| 0 to 1 | 36.3 kHz | 54.7 kHz |
| 1 to 2 | 26.4 kHz | 54.4 kHz |
| 63 to 64 | 10.0 kHz | 38.8 kHz |
| 127 to 128 (boundary) | 22.1 kHz | 23.4 kHz |
| 128 to 129 (largest) | 59.6 kHz | 66.6 kHz |
| 191 to 192 | 87.5 kHz | 40.5 kHz |

At the refined setting every pair decreases with the code, the largest
step is 66.6 kHz (0.42 % of 16 MHz, under the 80 kHz bound) and the
running-clock check holds with every cycle within 0.01 % of the mean. The
boundary step is 0.7 of a fine step, as before the revision: the range
branch's gate adds less parasitic than the seven gates it replaces. The
default setting's mean periods move 0.03 to 0.27 % under refinement, so
every paired verdict is unresolved and its 191 to 192 step reads 87.5 kHz
against 40.5 kHz refined: that setting's scatter (about 100 ps a cycle)
is the size of these steps. At `ll`, 16 MHz lies between codes 192 and 255
(17.116 and 14.687 MHz): interior, not calibrated.
- **Interior code (R4).** The reference span reaches 9.385 to 23.121 MHz
  (12.0 to 20.64 MHz proposed), and the passive extremes put the code
  nearest 16 MHz at 182 (`ll`, by inspection) and 82 (`hh`, calibrated),
  both interior: no clip at either end of
  R4's condition at tt MOS. The MOS corners are #16's.
- **Residual (R5) and levels.** 0.178 % at `ll`'s nearest code and 0.054 %
  (`hh`); VOH at least 1.91 V and VOL at most -0.11 V on every unit of the
  three sweeps.

**Standby current.** The keepers on the low comparator close the path that
held 3.56 uA at code 142 (record `20261226-183517-573d4d`, previous
netlist): with `EN` low, `cmp_l_out` and `cmp_l_dl` are pulled to VSS
instead of drifting through the first inverter's trip region, and the
three timing records of the keeper netlist above read at most 6.5 to
7.6 nA in the three 1 us standby windows each run measures from 10 us after
disable. R10's proposed limit holds in those windows at the three codes
measured, locally and one unit each; the sustained-standby bound of spec
Section 7.3 is still open.

**Standby over 30 us at the Section 7.1 codes (2026-12-27, local, one unit
each).** The timing bench now reads 30 us after disable: 39 one-microsecond
windows of the supply current start at 13.03 us, 10 us after the `EN` 50 %
crossing, every 0.5 us, the last ending at 33.03 us, so every instant of the
standby lies in two windows and a window starting between two measured
starts differs from the measured one at the earlier start by at most 0.5 us
times the standby peak-to-peak current. The bench also reads the standby
peak (the most negative `i(vvdd)` over the interval, whose negative bounds
every sliding window's mean) and `CLK_OUT` over the whole interval. At the
codes the Section 7.1 sweeps name nearest 16 MHz at `tt` and `ll`, and the
code the default setting names at `hh` (`sim/oscillator-timing/records/`):

| Corner | Code | Reading | Record |
|---|---|---|---|
| tt | 139 | `CLK_OUT` 15.984 MHz; first rise 149 ns after `EN`; duty 49.6 to 49.8 %; active 86.3 uA; standby 6.758 (first window) to 6.748 nA (last), largest window 6.758 nA, peak 6.85 nA; `CLK_OUT` at most 0.16 uV from 13.03 us | `20261227-112531-7a66c5` |
| tt_ll (fast passives) | 218 | `CLK_OUT` 16.013 MHz; first rise 111 ns; duty 49.5 to 49.9 %; active 97.8 uA; standby 7.120 to 7.108 nA, largest 7.120 nA, peak 7.26 nA | `20261227-112827-945b10` |
| tt_hh (slow passives) | 48 | `CLK_OUT` 16.020 MHz; first rise 192 ns; duty 49.6 to 49.8 %; active 78.2 uA; standby 5.745 to 5.733 nA, largest 5.745 nA, peak 5.82 nA | `20261227-112827-db4eb6` |

At each code the window means fall by about 0.01 nA from the first window
to the last, the largest mean is the first, and the peak is within 0.15 nA
of it: the standby draw is settled 10 us after disable and does not grow
over the next 20 us. Every sliding window's mean is therefore at most the
peak, under the proposed 200 nA limit by a factor of at least 27, and `CLK_OUT`
stays below 0.2 uV. These readings are at ngspice's default tolerances;
Section 7.3's refined rerun and its charge bound are not run, and the
transient ends at 33.1 us, so standby beyond that is unmeasured.

**The same three codes on the fleet, with Section 7.3's numerical check of
the current integrals (2026-12-27, batch fleet, one unit each, schematic
stage, append-only).** Each code ran twice as its own fleet job on an
m6i.4xlarge with the thread count pinned to one: the bench at ngspice's
defaults (`reltol` 1e-3, `abstol` 1e-12, `chgtol` 1e-14, 0.2 ns maximum
step) and again at `--solver refined-currents` (`reltol`, `abstol` and
`chgtol` tenfold tighter, the step halved), as the spec's numerical check
asks. `osc-record --timing --refined-report` keeps every current window's
two means and their difference. Three records under
`sim/oscillator-timing/records/`, each `pass` on the bench's comparisons:

| Corner | Code | `CLK_OUT` default / refined (change) | First rise after `EN` | Duty | Active current | `dI` active | Standby first / last window | Largest standby-window `dI` | Standby peak / peak `dI` | Record |
|---|---|---|---:|---|---:|---:|---|---:|---|---|
| tt | 139 | 15.9837 / 16.0012 MHz (+17.49 kHz, +0.109 %) | 149 ns | 49.57 to 49.84 % | 86.31 uA | 69.3 nA (0.080 %) | 6.758 / 6.748 nA | 1.74 pA | 6.85 nA / 90.88 pA | `20261227-171200-266e01` |
| tt_ll (fast passives) | 218 | 16.0128 / 16.0226 MHz (+9.73 kHz, +0.061 %) | 111 ns | 49.49 to 49.88 % | 97.84 uA | 188.6 nA (0.193 %) | 7.120 / 7.108 nA | 0.04 pA | 7.26 nA / 142.90 pA | `20261227-164246-771779` |
| tt_hh (slow passives) | 48 | 16.0203 / 16.0276 MHz (+7.28 kHz, +0.045 %) | 192 ns | 49.60 to 49.84 % | 78.22 uA | 121.7 nA (0.156 %) | 5.745 / 5.733 nA | 0.39 pA | 5.82 nA / 69.57 pA | `20261227-171200-c3d447` |

- **Standby windows.** Every one of the 39 windows at both settings reads
  at most 7.12 nA, under the proposed 200 nA limit by a factor of 28, and
  the refinement moves a window mean by at most 1.74 pA; the standby peak
  moves by 143 pA at most (a single-sample reading, 6.85 to 6.76 nA at
  `tt`). `CLK_OUT` stays at most 0.16 uV over 13.03 to 33.03 us, a
  20 us measurement interval within the 30 us standby run, at both
  settings. The sliding-window and peak readings of the local runs stand.
- **Active current and frequency.** `dI` covers one fixed 1 to 3 us
  window, not the three settled, period-aligned R9 windows, which are
  outstanding. That window moves by 0.08 to
  0.19 % of its reading under the refinement, far inside the 1 % margin
  the spec asks of `u`, but `CLK_OUT` moves by 0.045 to 0.109 %, and at
  `tt` the refined-currents reading of code 139 (16.0012 MHz) sits 863 ppm
  above the Section 7.1 refined reading of the same code (15.9874 MHz,
  `reltol` 1e-5 with `vntol` and `chgtol` tightened instead of `abstol`).
  The two refinements are not the same setting, and the current bench
  says nothing about period stability; which tolerance moves the mean is
  for the Section 7.1 records to settle, not this one.
- **What stays open.** The check is recorded `unresolved` at every code:
  the charge bound `q` behind the margin `u = dI + q/D` is not derived,
  the settling bound `r` of R9 is not established, and the 30 us
  transient still ends at 33.1 us, so the sustained-standby bound is
  unmeasured. The earlier fleet readings of the same three codes
  (`20261227-154012-a2b2c7`, `20261227-154012-af8004`,
  `20261227-154012-5104bc`) ran without the thread pin and without the
  rerun; they stand as the unpinned default-setting readings.

**The core stopped in standby (2026-12-28, local, one unit each, both
solver settings).** A low `CLK_OUT` and a low supply current do not show
that the timing core stopped: the divider's `EN`-gated stages hold the pin
whatever the core does. The timing bench therefore also reads, over the
same 13.03 to 33.03 us standby interval, the largest `CHG` (the latch's
charging command), `DRV` (the timing resistor's drive) and `CAP` (the
timing node), all upstream of the divider. With `EN` low, `S-bar`, `R-bar`
and `CHGB` are high whatever the comparators do, so `CHG` is low, `DRV` is
low, and `CAP` discharges through `R_tim` (7.5 kOhm, tens of nanoseconds
against the timing capacitance) to 0 V. Three records under `sim/oscillator-timing/records/`
pair the bench at ngspice's defaults with `--solver refined-currents`, as
the fleet pairs above:

| Corner | Code | Setting | `CHG` max | `DRV` max | `CAP` max | `CLK_OUT` max | Standby first / last window | Record |
|---|---|---|---:|---:|---:|---:|---|---|
| tt | 139 | default | 2.36 uV | 0.76 uV | 10.4 uV | 0.16 uV | 6.757 / 6.748 nA | `20261228-012049-69fe74` |
| tt | 139 | refined-currents | 2.36 uV | 0.76 uV | 10.4 uV | 0.16 uV | 6.760 / 6.748 nA | `20261228-012049-69fe74` |
| tt_hh (slow passives) | 48 | default | 2.36 uV | 0.74 uV | 11.3 uV | 0.16 uV | 5.745 / 5.733 nA | `20261228-012049-388a0c` |
| tt_hh (slow passives) | 48 | refined-currents | 2.36 uV | 0.74 uV | 11.3 uV | 0.16 uV | 5.745 / 5.733 nA | `20261228-012049-388a0c` |
| tt_ll (fast passives) | 218 | default | 2.36 uV | 0.80 uV | 9.5 uV | 0.16 uV | 7.120 / 7.108 nA | `20261228-012611-8c55af` |
| tt_ll (fast passives) | 218 | refined-currents | 2.36 uV | 0.80 uV | 9.5 uV | 0.16 uV | 7.120 / 7.108 nA | `20261228-012611-8c55af` |

The same records carry the timing readings at the three codes (default
setting; the refined-currents `CLK_OUT` follows each). Startup time is
the bench's `t_start`: the first rising `CLK_OUT` crossing of 0.9 V after
the `EN` rising 50 % crossing at 15 ns, with `VDD` and the trim already
stable and no imposed initial condition on `CAP`. R7's sustained-cycle
definition (spec Section 7.2) is not graded; the first rise is the
reading. Duty cycle is the high time over each complete rise-to-rise
period of `CLK_OUT` in [1, 3] us, with the 20 fF load, and the active
current the charge-based mean supply current over that window.

| Corner | Code | Startup, first rise | Duty range | Active current | `CLK_OUT` default / refined-currents |
|---|---|---:|---|---:|---|
| tt | 139 | 149.1 ns | 49.55 to 49.88 % | 86.32 uA | 15.9863 / 16.0011 MHz |
| tt_hh (slow passives) | 48 | 191.7 ns | 49.56 to 49.81 % | 78.21 uA | 16.0148 / 16.0275 MHz |
| tt_ll (fast passives) | 218 | 110.7 ns | 49.54 to 49.90 % | 97.80 uA | 16.0181 / 16.0226 MHz |

No charging command, drive or timing-node excursion occurs in the 20 us
interval at any of the three codes, at either setting: `CAP` stays within
11.3 uV of ground, more than four orders below the low threshold `V_L` = 0.6 V, and
the core is stopped there. The records grade it (`R10_core_stopped`: all
three maxima below 0.1 VDD); a unit that lacks one of the three readings
is ungraded and fails the record. The 2026-12-27 fleet pairs predate the
probes and replay against the retained copy of that bench
(`sim/tests/fixtures/timing-bench-20261227`) as written.

- **Standby beyond the measured transient.** Every one of the 39 window
  means falls from the window before it, at all three codes and both
  settings, locally and on the fleet: the standby approaches its DC value
  from above, with no late peak in the 20 us. The rate falls from 0.77 to
  1.0 pA per 0.5 us in the first window to 0.09 to 0.11 pA per 0.5 us in
  the last (an exponential approach with a time constant near 10 us, which
  no RC decay of the disabled state accounts for and which is not
  attributed to a path here); read as such, about 2 pA remain between the
  last window and the DC value. If the approach stays monotone, no window
  after 33.03 us exceeds the last one; the falling rate supports that and
  no bound proves it. The records carry the monotone
  reading (`i_standby_monotone`). The states Section 7.3 also asks for,
  power-up with `EN` low and disable during startup, are not run.
- **Charge resolution (the premises of `q`, not the bound).** The graded
  standby windows hold no switching event (the probes above), so there is
  no narrow supply pulse for either setting to miss there. The saved
  current trace is at 0.05 ns and the solver's largest step is 0.1 ns at
  the refined setting (0.2 ns at the default), four orders below the
  fastest change the standby readings show. Every VDD-to-VSS path in the
  disabled state is broken by an OFF device whose gate a source, or an
  `EN`/`ENB`-gated logic state, holds at a rail (`XM_bias_sw`, `XM_ref_sw`,
  the comparators' tails and mirrors, the drive inverter's pull-up), so each
  path's current is that device's subthreshold current, a smooth function of
  the node voltages the solver holds to within `reltol`·`v` + `vntol`. What
  the bound still needs is a per-device OFF-current bound from the PDK model
  and the factor between the solver's tolerance and its voltage error; `q`
  stays underived and the Section 7.3 check `unresolved`.

**Solver convergence (spec Section 7.1).** Both pairs were rerun on the
keeper netlist at 25 °C and 1.80 V, with 20 fF on `CLK_OUT`. The signed
step is `f(code) − f(code + 1)`. Each entry uses every complete period in
[5.015, 21.015] µs. The default run used `reltol=1e-3` and a 0.2 ns
maximum step. The refined run used `reltol=1e-4` and 0.1 ns.

| Corner | Codes | Default step | Refined step | Largest period change | Solver verdict | Formal R3 | Record |
|---|---|---:|---:|---:|---|---|---|
| tt | 48–49 | 79.2 kHz | 45.1 kHz | 0.2453% | unresolved | unresolved | [20261226-213934-1af240](../sim/oscillator-convergence/records/20261226-213934-1af240.md) |
| ll | 1–2 | 63.4 kHz | 62.1 kHz | 0.0078% | pass | unresolved | [20261226-214227-976c3c](../sim/oscillator-convergence/records/20261226-214227-976c3c.md) |

At `tt`, code 49 changes its rising-edge count under refinement and its
mean-period change exceeds 0.05 %. At `ll`, the new reductions use 442
and 441 complete periods at each setting. The earlier `ll` record used
399 per code and its pair verdict is superseded. Independent frequency
enclosures are still missing for both pairs. The full sweeps are open.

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
`sim/README.md` now stages that form. The Section 7.1 sweeps of the
committed netlist were submitted on 2026-12-26 (`tt`, default setting,
two jobs of 128 units, `--job-timeout-s 3600`) and refused at once with
`batch_no_capacity` (job `klt-sim-eb97d667fc02`: 96 vCPU running and 128
in flight against the fleet's 224), so no unit ran; the request stays
staged under `sim/oscillator-convergence/_klt/` only until the tree is
cleaned, and `sim/README.md` sizes the campaign.

**Fleet, revised bank (2026-12-26 23:02Z to 2026-12-27).** The Section 7.1
default sweeps of the three corners (four jobs of 64 units a corner) and
the refined key codes (two jobs a corner) were submitted together with
`--wait-for-capacity 600`. The fleet ran one default shard each for `ll`
and `tt` and three for `hh` in about an hour (85 to 92 s a unit, 12 min a
shard on a c7i.4xlarge) and refused every other launch
(`batch_no_capacity`, limit `shared_vcpu_budget`: 96 vCPU in use and 128
to 160 reserved of 224, the oldest reservation 46 h old). The refined `ll`
key codes ran (370 to 560 s a unit) and, with the default rerun of the
same eleven codes, gave the paired record above; the `hh` default key codes
ran as well (11 units, 230 s on an m6i.4xlarge) but have no refined
partner, and every job still pending at the end was cancelled so it holds
no capacity. The default-only shards
are not recorded: the paired recorder wants both settings' requests to
carry the same corners, and a default sweep paired with a refined subset
of it is refused ("the two solver settings did not use the same corners
and models"). One member report of the set described its fleet-run units
as `local-parallel` (klayout-tools#11407); an `--attach --collect-partial`
report of the same shards was labelled correctly.

**Section 7.1 sweeps of the revised bank (2026-12-27, batch fleet).** The
complete default-setting sweep at each passive point (256 codes; `tt` in two
128-unit shards, `ll` and `hh` as the 128-unit shard the set finished plus
two resumed 64-unit shards) and a refined subset at each (the eleven key
codes and the codes bracketing 16 MHz: 19 codes at `tt` and `ll`, 23 at
`hh`, one shard each), on m6i.4xlarge workers under ngspice 47 at 25 C,
1.80 V and 20 fF, every complete period in [5.015, 21.015] us. A default
unit took a median 107 to 115 s, a refined one 495 to 525 s. Three
convergence records under `sim/oscillator-convergence/records/`, each
`fail`: the refined setting holds a subset, and the default one is not
converged.

| Corner | Codes, default / refined | Default sweep | Refined adjacent pairs measured | Nearest measured code to 16 MHz, default / refined | Regraded record |
|---|---|---|---|---|---|
| tt | 256 / 19 | 11.577–21.433 MHz, 12 reversals (up to +38.2 kHz), 15 steps over 80 kHz (up to 132.5 kHz) | all decreasing, largest 57.4 kHz (128 to 129) | 139 (15.9704 MHz, 0.185 %) / 139 (15.9870 MHz, 0.081 %) | [tt record](../sim/oscillator-convergence/records/20261227-031341-679412.md) |
| tt_ll (fast passives) | 256 / 19 | 14.678–26.031 MHz, 16 reversals (up to +27.8 kHz), 15 steps over 80 kHz (up to 211.1 kHz) | all decreasing, largest 66.6 kHz (128 to 129) | 218 (16.0187 MHz, 0.117 %) / 218 (16.0184 MHz, 0.115 %) | [ll record](../sim/oscillator-convergence/records/20261227-031342-eeccab.md) |
| tt_hh (slow passives) | 256 / 23 | 9.280–17.920 MHz, monotone, 3 steps over 80 kHz (85.0 to 90.8 kHz) | all decreasing, largest 50.6 kHz (128 to 129) | 47 (16.0039 MHz, 0.025 %) / 48 (15.9958 MHz, 0.026 %) | [hh record](../sim/oscillator-convergence/records/20261227-031342-1d5f78.md) |

- **Reference span (R4).** The complete `tt` default sweep ranges from
  11.577 MHz at code 255 to 21.433 MHz at code 1, spanning the proposed
  12.0–20.64 MHz interval. The default sweeps bracket 16 MHz at 138–139
  (`tt`), 218–219 (`ll`) and 47–48 (`hh`). Counting codes below and above
  the nearest measured default code gives 139 / 116, 218 / 37 and 47 / 208,
  respectively. The nearest measured refined codes have the same margins
  at `tt` and `ll`. At `hh` refined code 48 has 48 below and 207 above.
- **Step and direction (R3).** At the refined setting every adjacent pair
  measured is strictly decreasing at all three corners (13, 13 and 17
  pairs); the largest step is 66.6 kHz at `ll`, the upper band's first, and
  57.4 kHz at `tt` and 50.6 kHz at `hh`; the fine steps near 16 MHz are 52 to
  54 kHz at `tt`, 39 kHz at `ll` and 34 to 36 kHz at `hh`. The `ll` key pairs
  read the same steps as the record above, to 0.1 kHz. At the default
  setting the sweeps scatter: 72 to 91 ps rms a code (median per corner, up
  to 138 ps), and 41 of the 61 refined codes move 0.05 % or more under
  refinement. Of the shared pairs, none passes the solver comparison at
  `tt` and two each pass at `ll` and `hh`. Only one of the 12 default
  `tt` reversals had both endpoints rerun. From code 0 to 1,
  `f(1) − f(0)` was +38.2 kHz default and −49.0 kHz refined. From 1 to 2,
  the corresponding changes were −132.5 and −48.7 kHz. The other 11
  reversals still lack a paired measurement.
- **Calibration.** The table minimizes the absolute frequency error among
  the codes measured at each setting. The default `tt` and `ll` reversals
  prevent the monotonicity check from accepting a calibration estimate.
  At `hh` the eligible default estimate is 47. The refined subsets give
  adjacent-bracket estimates of 139, 218 and 48, respectively. Formal
  calibration remains unresolved at every corner pending full refined
  coverage and the independent frequency enclosures required by §7.1.
- **Levels and running clock.** VOH at least 1.846 V and VOL at most −0.021 V
  on every unit; the running-clock check holds at both settings at all three
  corners (cycle over mean frequency 0.9889 to 1.0092 at the default
  setting, 1.0000 to 1.0000 refined).

**Which refinement steadies the bench (local probe, not a record).** Four
single units at `tt`, code 140, one solver setting each, on the dispatch
worker under ngspice 47; requests and reports retained under
`sim/oscillator-convergence/runs/20261227-011648-local-probe-tt140/`:

| Tolerance set and maximum timestep | Period rms | `CLK_OUT` | Runtime |
|---|---:|---:|---:|
| Default tolerances, 0.2 ns | 45.1 ps | 15.931685 MHz | 408 s |
| Refined tolerances, 0.1 ns | 0.12 ps | 15.933902 MHz | 1755 s |
| Default tolerances, 0.1 ns | 22.8 ps | 15.895220 MHz | 606 s |
| Refined tolerances, 0.2 ns | 0.17 ps | 15.934645 MHz | 1580 s |

At code 140 the refined tolerance set changed `reltol` from 1e-3 to 1e-4,
`vntol` from 1e-6 to 1e-7 and `chgtol` from 1e-14 to 1e-17 together.
`abstol` was 1e-12 throughout. With the default tolerances, halving the
maximum timestep left 22.8 ps of period scatter and a mean period 0.24 %
from the fully refined run. At the original 0.2 ns step the three tighter
tolerances brought the scatter to 0.17 ps and the mean within 47 ppm of
the fully refined run, at 90 % of its runtime. A campaign using `reltol`
1e-4 by default and 1e-5 for refinement still needs a paired convergence
check with its chosen absolute tolerances.

**Which tolerance steadies the bench (local probe, not a record,
2026-12-27).** The probe above tightened `reltol`, `vntol` and `chgtol`
together. Four further single units at `tt`, code 138, one solver setting
each, on the dispatch worker under ngspice 47 (load average 33 to 45
while they ran, so the runtimes compare with each other and not with the
probe above); requests and reports retained under
`sim/oscillator-convergence/runs/20261227-050800-local-probe-tt138-tolerances/`.
The fleet readings of code 138 in the two settings of the 2026-12-27
sweeps are 16.038331 MHz at ngspice's defaults and 16.040482 MHz at the
three tolerances tightened with the 0.1 ns step.

| Tolerances | Method | Maximum timestep | Period rms | `CLK_OUT` | Runtime |
|---|---|---|---:|---:|---:|
| ngspice's, `reltol` 1e-4 alone | trap | 0.2 ns | 19.6 ps | 16.036959 MHz | 3321 s |
| ngspice's, `chgtol` 1e-17 alone | trap | 0.2 ns | 40.3 ps | 16.043449 MHz | 3327 s |
| ngspice's | gear | 0.2 ns | 84.1 ps | 16.175907 MHz | 1387 s |
| `reltol` 1e-4, `vntol` 1e-7, `chgtol` 1e-17 | trap | 0.2 ns | 0.22 ps | 16.041291 MHz | 1727 s |

Neither tolerance alone steadies the periods: `reltol` 1e-4 alone leaves
19.6 ps rms and `chgtol` 1e-17 alone 40.3 ps, against 0.22 ps for the
three together. Gear order 2 at ngspice's defaults is worse than
trapezoidal (84 ps rms, the mean 0.85 % above the refined reading) and
ran 1387 s. Switching to Gear therefore did not cure the scatter at this
point; the probe does not identify what causes the trapezoidal run's
scatter. At code 138 the mean is within 0.05 % of the
refined reading at every trapezoidal setting tried, ngspice's defaults
included (-0.013 %), so this one code does not discriminate the mean;
the complete default sweeps do (0.003 to 0.412 %). Each tolerance alone
cost about twice the wall time of the three together in the same load,
so the default takes the three together. The three together at 0.2 ns
read the same 16.041291 MHz on the dispatch worker and, later the same
day, on a fleet worker, to the last digit.

**Declared default (2026-12-27).** The Section 7.1 bench now declares
its default solver settings in its manifest
(`sim/oscillator-convergence/testbench/tb.json`, `options`):
`reltol=1e-4 vntol=1e-7 chgtol=1e-17` at the deck's 0.2 ns maximum
timestep, the setting the probes show converged. Its Section 7.1
refinement is then `reltol` 1e-5, `vntol` 1e-8, `chgtol` 1e-20 at 0.1 ns.
The 2026-12-27 sweeps at ngspice's own tolerances stay on record as that
setting's, replayable against the retained copy of the earlier bench
(`sim/tests/fixtures/ngspice-default-bench/`, the same DUT). On the
fleet's c7i.4xlarge workers a default unit now takes a median 348 to
374 s by corner (up to 552 s at `ll`) against 85 to 115 s at ngspice's
defaults, so a complete default sweep is six shards of 43 codes a corner
(`--hosts 6`) instead of two of 128. A refined unit at `reltol` 1e-5
took 1417 and 1441 s in its first two units at `tt` (`klt-sim-1e382f7ecfdb`,
codes 138 and 140), with 0.007 ps rms period scatter and the means 27 and
25 ppm below the declared default's. Shard sizing here assumes about
8 GiB for such a unit. In
the eight-code brackets, five units were OOM-killed in each 32 GiB job
and two in the 64 GiB job. The six surviving `tt` units took 1858 to
1893 s each, so two rounds of that duration exceed the 3600 s job limit
before overhead. No report records a unit's peak memory, so the 8 GiB
is a planning assumption drawn from those OOM kills, not a per-process
measurement. Set `mem_per_worker_mb` to 8000 and size refined jobs
for one round, with up to three codes on 32 GiB or seven on guaranteed
64 GiB. The eight-code bracket uses three shards of 3, 3 and 2 codes
when the fleet can assign either instance size. At the declared default
the periods scatter 0.12 to 0.27 ps rms a code over the 61 codes run, and
each code reads 4 to 117 ppm above the earlier refined reading of the
same tolerances at the 0.1 ns step (ngspice's defaults read 2149 ppm
below to 4118 ppm above it), so halving the step at these tolerances
moves the mean by about a tenth of the Section 7.1 bound.

**First paired records at the declared settings (2026-12-27, batch fleet,
schematic stage, append-only).** Three convergence records under
`sim/oscillator-convergence/records/`, each pairing the declared-default
run of the earlier subset's codes with the `reltol` 1e-5 run of the
eight codes bracketing 16 MHz. Each is `fail` because neither setting
holds a complete sweep, and each refined job lost units to OOM kills
(above), so the `hh` record holds no adjacent pair. Every code measured
at both settings moved 22 to 32 ppm under refinement with its
rising-edge count unchanged, the running-clock check holds for every
code at both settings, and all four distinct adjacent pairs measured at
both settings pass the solver comparison at the newly declared settings.
The earlier [`ll`](../sim/oscillator-convergence/records/20261227-031342-eeccab.md)
and [`hh`](../sim/oscillator-convergence/records/20261227-031342-1d5f78.md)
records each contain two passing comparisons at the previous settings.

| Corner | Codes, default / refined | Pairs at both settings | Step, default / refined | Nearest 16 MHz, default / refined | Record |
|---|---|---|---|---|---|
| tt | 19 / 6 | 138→139, 141→142, 142→143 | 53.5 / 53.5, 52.4 / 52.4, 52.1 / 52.0 kHz | 139 / 139 (15.98736 MHz, 0.079 %) | [20261227-055547-f45f72](../sim/oscillator-convergence/records/20261227-055547-f45f72.md) |
| tt_ll (fast passives) | 19 / 3 | 218→219 | 39.4 / 39.3 kHz | 218 / 218 (16.01875 MHz, 0.117 %) | [20261227-055153-af1357](../sim/oscillator-convergence/records/20261227-055153-af1357.md) |
| tt_hh (slow passives) | 23 / 3 | none (codes 47, 49, 51) | — | 48 / 47 (16.03177 MHz): 48 was killed at the refined setting | [20261227-055100-7bca69](../sim/oscillator-convergence/records/20261227-055100-7bca69.md) |
| tt, shard 129 to 171 | 43 / 6 | 138→139, 141→142, 142→143 | as above | 139 / 139 | [20261227-063527-53590f](../sim/oscillator-convergence/records/20261227-063527-53590f.md) |
| tt_hh, shard 43 to 85 | 43 / 3 | none (codes 47, 49, 51) | — | 48 / 47: 48 is still missing at the refined setting | [20261227-063829-3ed64b](../sim/oscillator-convergence/records/20261227-063829-3ed64b.md) |

The two shards are the first complete 43-code stretches at the
declared default. At `tt` (129 to 171) the 42 adjacent pairs are
strictly decreasing, the largest 57.1 kHz (129 to 130) and the smallest
43.4 kHz (170 to 171); at `hh` (43 to 85) the largest is 36.4 kHz.
Over the same spans the 256-code sweeps at ngspice's defaults have no
step over 80 kHz at `tt` and one at `hh`; over all 255 adjacent pairs
they have 15 at `tt`, 15 at `ll` and 3 at `hh`.

The formal pair verdicts stay `unresolved` pending the Section 7.1
enclosures. The complete sweeps at the declared settings, and so the
strict monotonicity and 80 kHz bound over every pair, remain open.

**Fleet, 2026-12-27, declared settings.** Submitted 05:10Z to 05:45Z as
single `klt sim --wait-for-capacity 600` jobs (`--capacity-retries 3`)
while the fleet showed 48 to 64 vCPU free: the declared-default subsets
of the three corners (`--timeout-s 1500 --job-timeout-s 3600`), the
`reltol` 1e-5 bracket of 16 MHz at each corner and a two-code refined
sizing job at `tt` (`--timeout-s 3500`). The three default subsets were
admitted within four minutes and ran in 17 to 20 min on c7i.4xlarge; the
sizing job after a two-minute wait; the refined brackets after two to six
minutes, on c6i.4xlarge (`ll`, `hh`) and m6i.4xlarge (`tt`). Three
default sweep shards of 43 codes were then submitted: `ll` 215 to 255
was admitted and lost to a Spot reclamation notice 132 s in; `tt` 129 to
171 (`klt-sim-00433d7a6c07`) and `hh` 43 to 85 (`klt-sim-ba57864c5f05`)
were admitted about 05:50Z on m6i.4xlarge, where a default unit took a
median 453 s; both finished, at 06:35Z and 06:38Z, as the last two
records above. Two refined brackets restaged with `mem_per_worker_mb`
8000 (`hh` `klt-sim-24161d193423`, `tt` `klt-sim-30b625f9b698`) were
launched at 06:00Z on m6i.4xlarge, where two rounds of seven at about
1900 s a unit exceed the 3600 s ceiling, so expect their first round
only; they were still running at 06:40Z. Collect an unfinished job with `klt sim
<request> --backend batch --attach <job id>`; the staged requests stay
under `sim/oscillator-convergence/_klt/set-20261227-0515/` in the
issue's worktree until the tree is cleaned.

**Default sweeps at the declared settings as single-job members (2026-12-27,
batch fleet, schematic stage, append-only).** The stretches still open were
staged as single-job members of one `--batch-set` (43 codes a member; the set
keeps six in flight as instances free up, re-submits a member the fleet
refuses and resumes one whose Spot instance the fleet reclaims), and each
corner's finished members, with the shard recorded earlier that day, are
merged by `klt sim-merge` into the report one request would have written
(`sim/README.md`). Two convergence records under
`sim/oscillator-convergence/records/`, each `fail` because neither setting
holds every code:

| Corner | Codes at the default setting (fleet jobs) | Adjacent steps | Largest step | Steps over 80 kHz | 127→128 / 128→129 | Nearest 16 MHz, default / refined | Record |
|---|---|---|---|---|---|---|---|
| tt | 86–171 (2) | 85, all strictly decreasing | 57.5 kHz (128→129) | none | 23.0 / 57.5 kHz | 139 (15.9877 MHz, 0.077 %) / 139 | [20261227-094755-bbc908](../sim/oscillator-convergence/records/20261227-094755-bbc908.md) |
| tt_hh (slow passives) | 0–171 (4) | 171, all strictly decreasing | 50.5 kHz (128→129) | none | 21.8 / 50.5 kHz | 48 (15.9966 MHz, 0.022 %) / 47: 48 was OOM-killed at the refined setting | [20261227-094722-907ee7](../sim/oscillator-convergence/records/20261227-094722-907ee7.md) |

- **Step and direction (R3) at the declared default.** Every adjacent step
  measured is strictly decreasing at both corners, the segment boundary
  included: the range branch's first step, 127 to 128, is 0.4 of the upper
  band's step (23.0 kHz against 57.5 kHz at `tt`, 21.8 against 50.5 kHz at
  `hh`), as it was at ngspice's defaults and refined. Within codes 86–128 at
  `tt` the median step is 31.1 kHz and within 128–171, 49.6 kHz; at `hh`,
  33.0 kHz over 0–128 and 43.3 kHz over 128–171. The largest step at either
  corner is the upper band's first, 57.5 kHz at `tt`, under the 80 kHz
  bound; over the same codes the sweeps at ngspice's defaults read 15 steps
  over 80 kHz at `tt` and 3 at `hh`. The running-clock check holds for
  every code (cycle over mean frequency 1.0000 to 1.0000) and VOH is at
  least 1.846 V, VOL at most −0.021 V.
- **Calibration.** Over 86–171 the default setting's eligible estimate at
  `tt` is 139, the refined bracket's as well, residual 0.077 %; at `hh`
  the default setting names 48 and the refined codes 47. The three (`tt`)
  and five (`hh`) adjacent pairs measured at both settings all pass the
  solver comparison (52.0 to 53.5 kHz at `tt`, 35.0 to 36.0 kHz at `hh`),
  every shared code moving 22 to 32 ppm under refinement. The refined
  setting holds 6 codes at `tt` and 7 at `hh`, and the §7.1 enclosures are
  still missing.
- **Still open at the declared settings.** `tt` 0–85 and 172–255, `hh`
  172–255 and every `ll` stretch at the default setting (`ll` holds the
  19-code subset of record `20261227-055153-af1357` only), the complete
  refined sweeps at every corner, and the enclosures. The `hh` refined
  bracket is the job `klt-sim-24161d193423` the fleet had failed at the
  job ceiling, collected with `--attach`: 7 of its 8 codes ran, code 48 was
  OOM-killed again. The `tt` bracket job `klt-sim-30b625f9b698`, reclaimed
  by Spot, retained no unit.
- **Fleet.** Submitted 07:42Z as one set of 18 members (the 16 open
  stretches, then re-runs of the two recorded shards) with `--max-in-flight
  6 --capacity-retries 3 --retry-interrupted 2 --wait-for-capacity 600`.
  The fleet sat at or over its 224 vCPU budget throughout. Four members
  finished and are recorded above, in 1846 to 2544 s on c7i.4xlarge and
  c6i.4xlarge and 2721 to 3020 s on m6i.4xlarge. The `ll` 0–42 member hit
  the 3600 s ceiling on an m6i.4xlarge with no unit retained: the fleet's
  runner, klt 0.10.0, predates corner completion records (2am#9955), so a
  mis-sized job costs its whole instance-hour. The `tt` 0–42 and `ll` 43–85
  members were reclaimed by Spot twice each, and their third launches,
  like the two 22-unit members `ll` 0–42 was re-staged as at 09:11Z, were
  cancelled through `klt sim --cancel` seconds after they started
  executing (this session cancelled nothing). Six members launched after
  09:30Z were still running at 09:50Z and are not recorded; the two re-run
  members never launched. Their staging directory went with that session's
  worktree, so they were never collected.

**The complete default sweeps at the declared settings (2026-12-27, batch
fleet, schematic stage, append-only).** The stretches still open were staged
with `--codes` as single-job members of one set (`ll` at 22 codes a member
for m6i's pace, `tt` and `hh` at 43) and submitted at 11:11Z; the members
the fleet ran are merged by `klt sim-merge`, each corner with its earlier
merged report as one shard (`sim/README.md`). Three convergence records
under `sim/oscillator-convergence/records/`, each `fail` only because the
refined setting holds a subset of the codes:

| Corner | Codes at the default setting (fleet jobs) | Adjacent steps | Largest step | Steps over 80 kHz | 127→128 / 128→129 | Nearest 16 MHz, default / refined | Record |
|---|---|---|---|---|---|---|---|
| tt | 0–255 (6) | 255, all strictly decreasing | 57.5 kHz (128→129) | none | 23.0 / 57.5 kHz | 139 (15.9877 MHz, −0.077 %) / 139 | [20261227-134224-fef058](../sim/oscillator-convergence/records/20261227-134224-fef058.md) |
| tt_ll (fast passives) | 0–255 (12) | 255, all strictly decreasing | 66.7 kHz (128→129) | none | 23.3 / 66.7 kHz | 218 (16.0193 MHz, +0.120 %) / 218 | [20261227-124950-a9fc7f](../sim/oscillator-convergence/records/20261227-124950-a9fc7f.md) |
| tt_hh (slow passives) | 0–255 (6) | 255, all strictly decreasing | 50.5 kHz (128→129) | none | 21.8 / 50.5 kHz | 48 (15.9966 MHz, −0.022 %) / 47 (subset) | [20261227-125012-97eee4](../sim/oscillator-convergence/records/20261227-125012-97eee4.md) |

- **Step and direction (R3) at the declared default.** Every adjacent step
  of all three complete sweeps is strictly decreasing, the segment boundary
  included, and none is over 80 kHz. The range branch's first step, 127 to
  128, is 0.4 of the upper band's first at every corner (23.3 kHz against
  66.7 kHz at `ll`, 21.8 against 50.5 kHz at `hh`). Within 0–128 the step
  falls with the code, from 54.8 kHz at 0 to 1 to 33.5 kHz at 126 to 127 at
  `ll` (49.0 to 29.0 kHz at `tt`, 45.0 to 25.5 kHz at `hh`), and within
  128–255 it falls from the upper band's first step to 33.0 kHz at 254 to
  255 at `ll` (27.4 kHz at `tt`, 23.0 kHz at `hh`). Over the same codes the sweeps at ngspice's defaults read 12
  reversed steps and 15 over 80 kHz at `tt` and 16 reversed at `ll`; at the
  declared default the step that read +38.2 kHz at `ll`, 0 to 1, is 54.8
  kHz decreasing. The running-clock check holds for every code at every
  corner (cycle over mean frequency 1.0000 to 1.0000).
- **Span, interior code and residual (R4, R5).** At `tt` the sweep runs
  from 21.396 MHz (code 0) to 11.576 MHz (code 255), beyond both ends of
  the proposed 12.0 to 20.64 MHz. At `ll` it runs 26.087 to 14.688 MHz and
  at `hh` 17.920 to 9.271 MHz. The code nearest 16 MHz is interior at
  every corner: 139 at `tt` (residual −0.077 %, 139 codes below it and 116
  above), 218 at `ll` (+0.120 %, 218 and 37) and 48 at `hh` (−0.022 %, 48
  and 207). VOH is at least 1.846 V and VOL at most −0.021 V on every unit.
- **Calibration.** The default setting's eligible estimate is 139 at `tt`
  and 218 at `ll`, each the code the refined setting names as well; at `hh`
  the default names 48 and the refined subset 47, so its combined estimate
  is undetermined. The largest mean-period change under refinement is 0.0032
  % at `ll` and 0.0026 % at `hh` over the shared codes (bound 0.05 %). The
  refined setting holds 6 codes at `tt`, 3 at `ll` and 7 at `hh`; the
  complete refined sweeps and the Section 7.1 enclosures remain open, so no
  `code_opt` is calibrated.
- **Fleet.** Four `ll` members were reclaimed by Spot at 11:48Z, one
  reclamation across four m6i instances; the set was stopped once the
  fleet freed and the four were re-staged with the five members the set had
  not launched (submitted 12:10Z, nine members, six in flight within three
  minutes). The members ran 1161 to 1653 s at `ll` (22 units) and 1428 to
  2639 s at `tt` and `hh` (41 to 43 units) on c6i, c7i and m6i.4xlarge.
  The `tt` 43–85 member's job was cancelled at 13:03Z by another hand
  (`batch_job_cancelled`, no unit retained) and re-staged as two 22-unit
  members at 13:13Z, which ran in 1610 and 1686 s on m6i.4xlarge
  (`sim/README.md`).

**Fleet, 2026-12-27.** Submitted at 01:08Z as one `--batch-set
--wait-for-capacity 600` of six members: the three default sweeps
(`--hosts 2`, 128 units a shard) and the three refined subsets. The second
shard of `ll` and of `hh` was refused through its 600 s wait and left
pending in S3, so the set was stopped at 01:56Z and those two jobs
cancelled, after which the fleet showed no launch reservations and 96 vCPU
free. The refined subsets were then submitted on their own (`--hosts 1
--wait-for-capacity 3300`) and all three admitted within about two minutes;
`tt` was collected with `--attach` on its shard map, and `ll` and `hh` with
`--resume` on the set's member directories, which harvested the finished
shards and submitted only codes 128 to 255, in two 64-unit shards each,
which ran from 02:25 to 02:42Z. Every unit ran: 768 default and 61 refined.

**The refined sweeps as five-code members (2026-12-27, batch fleet,
schematic stage, append-only).** The earlier six-code members settled the
sizing: with `mem_per_worker_mb` 10000 the fleet's m6i.4xlarge runs a pool
of five, so a six-code member spends a second round on one code. Of the
fifteen submitted at 15:25Z to 15:45Z, five came home (3389 to 3582 s),
nine were killed at the 3600 s ceiling (3605 to 3624 s) with every unit
lost and nothing recovered, and the four-code `tt` 0–3 never launched
(`batch_poll_timeout`; cancelled). The remaining codes were staged as
members of five codes or fewer (`--member-units 5`, the earlier subsets
excluded so no two members hold a code), ordered outward from each
corner's code nearest 16 MHz, and submitted in two `--batch-set` clients
(three and two in flight). A five-code member ran 1862 to 2024 s, one
round, its units 1659 to 1984 s. The fleet was oversubscribed throughout
(20 to 50 launches waiting on the 640 vCPU budget), and two timing jobs
were refused through their 600 s wait before a resubmission was admitted.
Each corner's complete members are merged by `klt sim-merge --as refined`
into one refined report and recorded against the corner's complete default
sweep. Three convergence records under `sim/oscillator-convergence/records/`,
each `fail` only because the refined setting holds a subset:

| Corner | Codes at the refined setting (fleet jobs) | Adjacent steps there | Largest step | Nearest 16 MHz, default / refined | Period change | Record |
|---|---|---|---|---|---|---|
| tt | 108–117, 137–153, 160–170 (7) | 35, all strictly decreasing; 33 pairs `pass`, 2 `unresolved` | 53.9 kHz (137→138) | 139 (15.9877 / 15.9874 MHz, −0.077 / −0.079 %) | 0.0035 % | [20261227-182753-b3d4b9](../sim/oscillator-convergence/records/20261227-182753-b3d4b9.md) |
| tt_hh (slow passives) | 28–32, 45–68 (6) | 27, all strictly decreasing, every pair `pass` | 39.1 kHz (28→29) | 48 (15.9966 / 15.9962 MHz, −0.022 / −0.024 %) | 0.0029 % | [20261227-182730-9e9cdd](../sim/oscillator-convergence/records/20261227-182730-9e9cdd.md) |
| tt_ll (fast passives) | 205–209, 216–224 (3) | 12, all strictly decreasing; 10 pairs `pass`, 2 `unresolved` | 42.1 kHz (205→206) | 218 (16.0193 / 16.0188 MHz, +0.120 / +0.117 %) | 0.0036 % | [20261227-182754-eb57ba](../sim/oscillator-convergence/records/20261227-182754-eb57ba.md) |

- **Direction and step at the refined setting (R3).** Every adjacent step
  of every stretch is strictly decreasing at both settings, the largest
  53.9 kHz at `tt` (the range branch's first step, 137 to 138), 42.1 kHz
  at `ll` and 39.1 kHz at `hh`, all under 80 kHz with the solver interval
  of about 0.6 to 1.2 kHz beside them. The running-clock check holds for
  every refined code.
- **Pairs left `unresolved` by an edge count.** At `tt` the pairs 115–116
  and 116–117, and at `ll` 207–208 and 208–209, count one rising edge
  differently at the two settings (272 against 271, 263 against 262): a
  boundary period of the 16 us window falls in at one setting and out at
  the other. The mean periods agree within 0.0036 %, so the pair is
  unresolved on the edge-count check alone, as the recorder is built to
  show.
- **Calibration.** At all three corners the two settings now name the same
  interior code nearest 16 MHz: 139 at `tt`, 48 at `hh` and 218 at `ll`
  (`hh`'s earlier refined subset had named 47 because code 48 had been
  OOM-killed). The largest mean-period change under refinement is 0.0036 %
  (bound 0.05 %). Formal calibration stays unresolved: the independent
  enclosures of Section 7.1 are missing, and the refined setting holds 38
  of 256 codes at `tt`, 29 at `hh` and 14 at `ll`.
- **Held out.** The one-code members `tt` 136 and `ll` 215 ran and passed
  (872 and 855 s a unit, half the pooled time: a lone worker keeps the
  host's ambient thread setting) but their workers reported no thread pin,
  so the recorder cannot verify the setting they ran with and they are not
  merged; both codes are absent from the refined stretches above and need a
  rerun with `--threads-per-worker 1`. Two members (`tt` 105–107, `ll`
  231–233) were still running when the records were taken; the remaining
  members are staged but not submitted.

**The refined sweeps extended as two-code members (2026-12-27, evening,
batch fleet, schematic stage, append-only; netlist `adc604e0…`, unchanged,
`design/netlist.sh --check` clean).** The stretches still open
next to each corner's code nearest 16 MHz were staged two codes a member,
every member pinned to one thread (`--threads-per-worker 1`), so its
workers report the setting the earlier merges are checked against. Each
corner's members are merged with its earlier refined report (`klt
sim-merge --as refined`) and recorded against its complete default sweep.
Three convergence records under `sim/oscillator-convergence/records/`,
each `fail` only because the refined setting holds a subset:

| Corner | Codes at the refined setting (fleet jobs) | Adjacent steps there | Largest step | Pairs added, both settings | Nearest 16 MHz, default / refined | Period change | Record |
|---|---|---|---|---|---|---|---|
| tt | 108–117, 137–170 (11) | 42, all strictly decreasing; 40 `pass`, 2 `unresolved` | 53.9 kHz (137→138) | 153–160: 7 `pass`, 45.6 to 48.4 kHz | 139 (15.9877 / 15.9874 MHz, −0.077 / −0.079 %) | 0.0035 % | [20261227-215505-b3d4b9](../sim/oscillator-convergence/records/20261227-215505-b3d4b9.md) |
| tt_hh (slow passives) | 28–68 (12) | 40, all strictly decreasing, every pair `pass` | 39.1 kHz (28→29) | 32–45: 13 `pass`, 36.1 to 38.3 kHz | 48 (15.9966 / 15.9962 MHz, −0.022 / −0.024 %) | 0.0029 % | [20261227-220506-9e9cdd](../sim/oscillator-convergence/records/20261227-220506-9e9cdd.md) |
| tt_ll (fast passives) | 205–224 (7) | 19, all strictly decreasing; 17 `pass`, 2 `unresolved` | 42.1 kHz (205→206) | 209–216: 7 `pass`, 39.5 to 41.1 kHz | 218 (16.0193 / 16.0188 MHz, +0.120 / +0.117 %) | 0.0036 % | [20261227-215506-eb57ba](../sim/oscillator-convergence/records/20261227-215506-eb57ba.md) |

- **Direction and step at the refined setting (R3).** Every adjacent step
  of every stretch is strictly decreasing at both settings, and the 27
  pairs added are all `pass`: 45.6 to 48.4 kHz at `tt`, 39.5 to 41.1 kHz
  at `ll` and 36.1 to 38.3 kHz at `hh`, each with a solver interval of
  0.6 to 1.1 kHz. The four pairs left `unresolved` on an edge count are
  unchanged (`tt` 115–116 and 116–117, `ll` 207–208 and 208–209). The
  running-clock check holds for every refined code.
- **Calibration.** 139 at `tt`, 48 at `hh` and 218 at `ll` at both
  settings, as before. Formal calibration stays unresolved: the
  independent enclosures of Section 7.1 are missing, and the refined
  setting holds 44 of 256 codes at `tt`, 41 at `hh` and 20 at `ll`.
- **Still open.** `tt` 0–107, 118–136 and 171–255; `hh` 0–27 and 69–255;
  `ll` 0–204 and 225–255, at the refined setting, and the enclosures. Of
  the two unpinned singletons held out above, `ll` 215 is rerun here
  pinned; `tt` 136 is not.
- **Fleet.** The first set (submitted 20:20Z) staged the same stretches
  five codes a member beside two singletons, and all three five-code
  members it launched drew 32 GiB `c6i`/`c7i.4xlarge` instances, where a
  10000 MiB hint leaves a pool of two and five codes take three rounds;
  they were cancelled 41 min in with no unit retained. The singleton
  `tt` 159, on a `c7i.4xlarge` too, passed in 1315 s. The singleton
  `ll` 215 ran 1945 s on an
  `m6i.4xlarge` and was collected with `--attach` after the set's client
  was stopped. The two-code set (submitted 21:03Z, 12 members, six in
  flight) launched four members at once and the other eight as the fleet
  freed capacity, one (`ll` 212–213) only after its 600 s wait had run
  out: the set's envelope lists it `not_launched` while the fleet ran its
  job and the member's report holds both units. A unit took 1288 to
  1438 s on `c7i.4xlarge` and 1829 to 1945 s on `c6i`/`m6i.4xlarge`. No
  job was lost at the ceiling and no unit was killed. Two isolated units
  report their peak RSS (9.27 GiB at `tt` 159, 10.04 GiB at `ll` 215).

**The refined sweeps extended a third time as two-code members (2026-12-27,
night, batch fleet, schematic stage, append-only; netlist `adc604e0…`,
unchanged, `design/netlist.sh --check` clean).** The gap between `tt`'s two
refined stretches (118 to 136, with the unpinned singleton 136 rerun pinned
to one thread) and the codes next to each corner's refined stretch were
staged two codes a member, every member pinned to one thread, and submitted
as one `--batch-set` with the members nearest 16 MHz first. Each corner's
members are merged with its earlier refined report and recorded against its
complete default sweep. Three convergence records under
`sim/oscillator-convergence/records/`, each `fail` only because the refined
setting holds a subset:

| Corner | Codes at the refined setting (fleet jobs) | Adjacent steps there | Largest step | Pairs added, both settings | Nearest 16 MHz, default / refined | Period change | Record |
|---|---|---|---|---|---|---|---|
| tt | 108–172 (22) | 64, all strictly decreasing; 62 `pass`, 2 `unresolved` | 57.4 kHz (128→129) | 118–136 and its two bounds, 170–172: 22 `pass`, 23.0 to 57.4 kHz | 139 (15.9877 / 15.9874 MHz, −0.077 / −0.079 %) | 0.0035 % | [20261228-002554-b3d4b9](../sim/oscillator-convergence/records/20261228-002554-b3d4b9.md) |
| tt_hh (slow passives) | 22–82 (22) | 60, all strictly decreasing, every pair `pass` | 40.2 kHz (22→23) | 22–28 and 68–82: 20 `pass`, 30.7 to 40.2 kHz | 48 (15.9966 / 15.9962 MHz, −0.022 / −0.024 %) | 0.0030 % | [20261228-002555-9e9cdd](../sim/oscillator-convergence/records/20261228-002555-9e9cdd.md) |
| tt_ll (fast passives) | 195–236 (18) | 41, all strictly decreasing; 39 `pass`, 2 `unresolved` | 44.4 kHz (195→196) | 195–205 and 224–236: 22 `pass`, 36.1 to 44.4 kHz | 218 (16.0193 / 16.0188 MHz, +0.120 / +0.117 %) | 0.0037 % | [20261228-002556-eb57ba](../sim/oscillator-convergence/records/20261228-002556-eb57ba.md) |

- **Direction and step at the refined setting (R3).** Every adjacent step
  of every stretch is strictly decreasing at both settings, and the 64
  pairs added are all `pass`: 23.0 to 57.4 kHz at `tt` (the largest is the
  range branch's first step, 128 to 129, measured before), 30.7 to 40.2 kHz
  at `hh` and 36.1 to 44.4 kHz at `ll`, each with a solver interval of 0.5
  to 1.2 kHz. The four pairs left `unresolved` on an edge count are
  unchanged (`tt` 115–116 and 116–117, `ll` 207–208 and 208–209). The
  running-clock check holds for every refined code, and no step exceeds
  80 kHz at either setting.
- **Calibration.** 139 at `tt`, 48 at `hh` and 218 at `ll` at both
  settings, as before. Formal calibration stays unresolved: the
  independent enclosures of Section 7.1 are missing, and the refined
  setting now holds 65 of 256 codes at `tt` (108 to 172 in one stretch),
  61 at `hh` (22 to 82) and 42 at `ll` (195 to 236).
- **Still open.** `tt` 0–107 and 173–255; `hh` 0–21 and 83–255; `ll` 0–194
  and 237–255, at the refined setting, and the enclosures. The members
  staged for `tt` 173–182 and 104–107, `hh` 83–86 and `ll` 237–242 were
  not submitted: the session's time budget closed before they could land.
- **Fleet.** The first set (`--wait-for-capacity 600`) launched two
  members in its first 20 minutes and gave up on six whose jobs then sat
  `pending` in S3 with no client retrying their launch, so the set started
  nothing behind them; those six were cancelled and the set stopped. The
  remaining 42 members were resubmitted as one set with
  `--wait-for-capacity 1800` and set-level `--capacity-retries 2`: ten
  launched within three minutes of the fleet freeing budget and the next
  ten as those finished. Thirty-two members came home, every unit `pass`,
  1260 to 1527 s a unit on `c7i.4xlarge` (49 units), 1888 to 1958 s on
  `c6i.4xlarge` and 1664 to 1930 s on `m6i.4xlarge`; no job was lost at the
  ceiling and no unit was killed. A member the set launched but did not
  collect before the client
  was stopped is collected with `--attach` on the request as the set
  submitted it, which for this set is the staged request with
  `batch.capacity_retries` 2.

**The refined sweeps extended a fourth time (2026-12-28, night, batch
fleet, schematic stage, append-only; netlist `adc604e0…`, unchanged).**
The stretches the night before left unstaged were staged the same way, two
codes a member and pinned to one thread, 55 members in one `--batch-set`
with the 1800 s wait. The fleet sat at its instance cap and 400 to 700
vCPU oversubscribed for the whole submission, so that of the ten members
kept in flight eight waited through most of their capacity window and were
resubmitted; eleven came home in the session's two hours, every unit
`pass`, up to 1697 s a member on `m6i.4xlarge`, and the rest were still
running or unlaunched when the records were taken. Three records under
`sim/oscillator-convergence/records/`, each `fail` only because the
refined setting holds a subset:

| Corner | Codes at the refined setting (fleet jobs) | Adjacent steps there | Largest step | Pairs added, both settings | Nearest 16 MHz, default / refined | Record |
|---|---|---|---|---|---|---|
| tt | 108–172 and 175–182 (30) | 71, all strictly decreasing; 69 `pass`, 2 `unresolved` | 57.4 kHz (128→129) | 175–182: 7 `pass`, 40.5 to 41.8 kHz | 139 (15.9877 / 15.9874 MHz) | [20261228-030510-b3d4b9](../sim/oscillator-convergence/records/20261228-030510-b3d4b9.md) |
| tt_hh (slow passives) | 22–90 (28) | 68, all strictly decreasing, every pair `pass` | 40.2 kHz (22→23) | 82–90: 8 `pass`, 29.6 to 30.5 kHz | 48 (15.9966 / 15.9962 MHz) | [20261228-030617-9e9cdd](../sim/oscillator-convergence/records/20261228-030617-9e9cdd.md) |
| tt_ll (fast passives) | 195–242 (24) | 47, all strictly decreasing; 45 `pass`, 2 `unresolved` | 44.4 kHz (195→196) | 236–242: 6 `pass`, 35.1 to 35.9 kHz | 218 (16.0193 / 16.0188 MHz) | [20261228-030513-eb57ba](../sim/oscillator-convergence/records/20261228-030513-eb57ba.md) |

The 21 pairs added are all `pass`, the four `unresolved` pairs are
unchanged, and the nearest codes are as before at both settings. Still
open at the refined setting: `tt` 0–107, 173–174 and 183–255; `hh` 0–21
and 91–255; `ll` 0–194 and 243–255, and the enclosures.

**The refined sweeps extended a fifth time (2026-12-28, morning, batch
fleet, schematic stage, append-only; netlist `adc604e0…`, unchanged,
`design/netlist.sh --check` clean).** The night session's set had launched
nine members no client collected: eight finished (`tt` 104–107, `hh` 18–21
and 91–92, `ll` 191–192 and 243–246; every unit `pass`) and are collected
here with `--attach` on their re-staged requests, and `ll` 193–194 was
reclaimed by Spot and rerun. The next stretches outward from 16 MHz were
staged the same way as before (two codes a member, pinned to one thread,
49 members in one `--batch-set` with the 1800 s wait), and the members the
fleet ran before the records were taken are merged with each corner's
earlier refined report. Three records under
`sim/oscillator-convergence/records/`, each `fail` only because the
refined setting holds a subset:

| Corner | Codes at the refined setting (fleet jobs) | Adjacent steps there | Largest step | Pairs added, both settings | Nearest 16 MHz, default / refined | Record |
|---|---|---|---|---|---|---|
| tt | 94–97, 104–172 and 175–192 (36) | 88, all strictly decreasing; 86 `pass`, 2 `unresolved` | 57.4 kHz (128→129) | 94–97, 104–108 and 182–192: 17 `pass`, 31.1 to 40.3 kHz | 139 (15.9877 / 15.9874 MHz, −0.077 / −0.079 %) | [20261228-071026-b3d4b9](../sim/oscillator-convergence/records/20261228-071026-b3d4b9.md) |
| tt_hh (slow passives) | 12–15 and 18–102 (40) | 87, all strictly decreasing, every pair `pass` | 42.3 kHz (12→13) | 12–15, 18–22 and 90–102: 19 `pass`, 28.2 to 42.3 kHz | 48 (15.9966 / 15.9962 MHz, −0.022 / −0.024 %) | [20261228-071026-9e9cdd](../sim/oscillator-convergence/records/20261228-071026-9e9cdd.md) |
| tt_ll (fast passives) | 191–254 (32) | 63, all strictly decreasing; 61 `pass`, 2 `unresolved` | 45.2 kHz (192→193) | 191–195 and 242–254: 16 `pass`, 33.1 to 45.2 kHz | 218 (16.0193 / 16.0188 MHz, +0.120 / +0.117 %) | [20261228-071027-eb57ba](../sim/oscillator-convergence/records/20261228-071027-eb57ba.md) |

- **Direction and step at the refined setting (R3).** Every adjacent step
  of every stretch is strictly decreasing at both settings, and the 52
  pairs added are all `pass`: 31.1 to 40.3 kHz at `tt`, 28.2 to 42.3 kHz
  at `hh` and 33.1 to 45.2 kHz at `ll`, each with a solver interval of 0.4
  to 1.3 kHz. The largest step at `hh` and `ll` is now the first step of
  the new stretch nearest code 0 (12 to 13 and 192 to 193), both under the
  80 kHz bound. The four pairs left `unresolved` on an edge count are
  unchanged (`tt` 115–116 and 116–117, `ll` 207–208 and 208–209). The
  running-clock check holds for every refined code, and no step exceeds
  80 kHz at either setting.
- **Calibration.** 139 at `tt`, 48 at `hh` and 218 at `ll` at both
  settings, as before. Formal calibration stays unresolved: the
  independent enclosures of Section 7.1 are missing, and the refined
  setting now holds 91 of 256 codes at `tt`, 89 at `hh` and 64 at `ll`
  (`ll` 191 to 254 in one stretch).
- **Still open.** `tt` 0–93, 98–103, 173–174 and 193–255; `hh` 0–11,
  16–17 and 103–255; `ll` 0–190 and 255, at the refined setting, and the
  enclosures. The set's members for `tt` 98–103 and 193–194, `hh` 16–17
  and 103–104, and `ll` 185–190 were launched or re-launched when the
  records were taken (`sim/README.md`).
- **Fleet.** The set (submitted 05:27Z, ten members in flight) launched its
  first ten within three minutes and had them home by 06:03Z; 19 members
  came home in the session, every unit `pass`, 1212 to 1473 s a unit on
  `c7i.4xlarge`, 1570 to 1672 s on `c6i.4xlarge` and 1553 to 2041 s on
  `m6i.4xlarge`, and the attached eight took 1450 to 1482 s and 1641 to
  2011 s on the same two types. Two members used up their 1800 s capacity
  window under a fleet 80 to 160 vCPU oversubscribed and were re-submitted
  by the set, which leaves the first `pending` job in place
  (klayout-tools#10053): both were cancelled by hand. Two Spot
  reclamations took `hh` 016–017 at 467 s and `ll` 187–188 at 1797 s; the
  set holds an interrupted member's slot through its 1800 s grace before
  `--retry-interrupted` resumes it, and the client was stopped inside
  that grace, so no unit was lost at the 3600 s ceiling.

**The refined sweeps extended a sixth time (2026-12-28, morning, batch
fleet, schematic stage, append-only; netlist `adc604e0…`, unchanged,
`design/netlist.sh --check` clean).** The morning set's seven finished
members (`tt` 98–103 and 193–194, `hh` 103–104, `ll` 185–186 and 189–190;
every unit `pass`) are attached on their re-staged requests, the two it
lost to Spot (`hh` 016–017, `ll` 187–188) are rerun, and every refined
code still open was staged as one 256-member set (two codes a member,
pinned to one thread, outward from 16 MHz corner by corner). Spot
reclaimed six of its first ten at about 500 s, so the client was stopped
and the set resubmitted with twelve in flight; the 39 members that came
home are merged with each corner's earlier refined report. Three records
under `sim/oscillator-convergence/records/`, each `fail` only because the
refined setting holds a subset:

| Corner | Codes at the refined setting (fleet jobs) | Adjacent steps there | Largest step | Pairs added, both settings | Nearest 16 MHz, default / refined | Record |
|---|---|---|---|---|---|---|
| tt | 77–82 and 84–202 (125) | 123, all strictly decreasing; 119 `pass`, 4 `unresolved` | 57.4 kHz (128→129) | 77–82, 84–94, 97–104, 172–175 and 192–202: 35 (33 `pass`, 2 `unresolved`), 31.5 to 42.8 kHz | 139 (15.9877 / 15.9874 MHz, −0.077 / −0.079 %) | [20261228-100526-b3d4b9](../sim/oscillator-convergence/records/20261228-100526-b3d4b9.md) |
| tt_hh (slow passives) | 0–116 (117) | 116, all strictly decreasing, every pair `pass` | 45.0 kHz (0→1) | 0–12, 15–18 and 102–116: 29 `pass`, 26.6 to 45.0 kHz | 48 (15.9966 / 15.9962 MHz, −0.022 / −0.024 %) | [20261228-100528-9e9cdd](../sim/oscillator-convergence/records/20261228-100528-9e9cdd.md) |
| tt_ll (fast passives) | 0 and 163–255 (94) | 92, all strictly decreasing; 88 `pass`, 4 `unresolved` | 53.3 kHz (163→164) | 163–191 and 254–255: 29 (27 `pass`, 2 `unresolved`), 33.0 to 53.3 kHz | 218 (16.0193 / 16.0188 MHz, +0.120 / +0.117 %) | [20261228-100530-eb57ba](../sim/oscillator-convergence/records/20261228-100530-eb57ba.md) |

- **Direction and step at the refined setting (R3).** Every adjacent step
  of every stretch is strictly decreasing at both settings, and the 93
  pairs added are 89 `pass` and 4 `unresolved`: 31.5 to 42.8 kHz at `tt`,
  26.6 to 45.0 kHz at `hh` and 33.0 to 53.3 kHz at `ll`, each with a
  solver interval of 0.4 to 1.6 kHz. The largest step at `hh` and `ll` is
  now the first step of the new stretch nearest code 0 (`hh` 0 to 1,
  `ll` 163 to 164, its lowest measured code), as the step grows with the
  square of the frequency toward the top of the range; both are under the
  80 kHz bound. The four new pairs left
  `unresolved` on an edge count (`tt` 101–102 and 102–103, `ll` 174–175
  and 175–176) are of the same kind as the earlier four: a window-boundary
  crossing that falls inside the window at one setting and outside it at
  the other, with the two steps agreeing within 0.1 kHz. The running-clock
  check holds for every refined code, and no step exceeds 80 kHz at either
  setting.
- **Calibration.** 139 at `tt`, 48 at `hh` and 218 at `ll` at both
  settings, as before. Formal calibration stays unresolved: the
  independent enclosures of Section 7.1 are missing, and the refined
  setting now holds 125 of 256 codes at `tt`, 117 at `hh` and 94 at `ll`
  (`hh` 0 to 116 in one stretch). At `hh`, code 0 reads 17.9201 MHz at the
  default setting and 17.9195 MHz refined, the top of the range at the
  slow passive extreme, with every step from it to code 116 measured. At `ll`, code 0 reads 26.0873 MHz at the
  default setting and 26.0850 MHz refined, the top of the range at the fast
  passive extreme.
- **Still open.** `tt` 0–76, 83 and 203–255; `hh` 117–255; `ll` 1–162, at
  the refined setting, and the enclosures. Five members of the set were
  still running at 10:05Z (`sim/README.md`).
- **Fleet.** The set's first ten launched within three minutes of the
  07:57Z submission; Spot reclaimed six between 496 and 573 s, which the
  set would have held through its 1800 s grace, so the client was stopped,
  its four launched jobs attached by hand and the set resubmitted with
  twelve in flight, launched within 25 minutes without a capacity wait.
  39 members came home and seven were attached, every unit `pass`, 1163 to
  2229 s a unit on `c7i.4xlarge`, 1578 to 2088 s on `c6i.4xlarge` and 1521
  to 2138 s on `m6i.4xlarge`; no unit was lost at the 3600 s ceiling.

**The refined sweeps extended a seventh time (2026-12-28, midday, batch
fleet, schematic stage, append-only; netlist `adc604e0…`, unchanged,
`design/netlist.sh --check` clean).** The morning set's six launched
members all finished on the fleet (`tt` 75–76 and 203–204, `hh` 117–120,
`ll` 159–162; every unit `pass`) and are attached on their re-staged
requests, and every refined code still open was staged as one 211-member
set (two codes a member, pinned to one thread, outward from 16 MHz corner
by corner, sixteen in flight). 60 members came home before the client was
stopped and four that finished after it were attached by hand; the 64 are
merged with each corner's earlier refined report. Three
records under `sim/oscillator-convergence/records/`, each `fail` only
because the refined setting holds a subset:

| Corner | Codes at the refined setting (fleet jobs) | Adjacent steps there | Largest step | Pairs added, both settings | Nearest 16 MHz, default / refined | Record |
|---|---|---|---|---|---|---|
| tt | 53–224 (172) | 171, all strictly decreasing; 163 `pass`, 8 `unresolved` | 57.4 kHz (128→129) | 53–76, 83 and 203–224: 48 (44 `pass`, 4 `unresolved`), 31.5 to 38.5 kHz | 139 (15.9877 / 15.9874 MHz, −0.077 / −0.079 %) | [20261228-130441-b3d4b9](../sim/oscillator-convergence/records/20261228-130441-b3d4b9.md) |
| tt_hh (slow passives) | 0–164 (165) | 164, all strictly decreasing, every pair `pass` | 50.6 kHz (128→129) | 117–164: 48 `pass`, 21.8 to 50.6 kHz | 48 (15.9966 / 15.9962 MHz, −0.022 / −0.024 %) | [20261228-130442-9e9cdd](../sim/oscillator-convergence/records/20261228-130442-9e9cdd.md) |
| tt_ll (fast passives) | 0, 115–116, 119–122 and 125–255 (138) | 134, all strictly decreasing; 126 `pass`, 8 `unresolved` | 66.7 kHz (128→129) | 115–116, 119–122 and 125–162: 42 (38 `pass`, 4 `unresolved`), 23.4 to 66.7 kHz | 218 (16.0193 / 16.0188 MHz, +0.120 / +0.117 %) | [20261228-130442-eb57ba](../sim/oscillator-convergence/records/20261228-130442-eb57ba.md) |

- **Direction and step at the refined setting (R3).** Every adjacent step
  of every stretch is strictly decreasing at both settings, and the 138
  pairs added are 130 `pass` and 8 `unresolved`: 31.5 to 38.5 kHz at `tt`,
  21.8 to 50.6 kHz at `hh` and 23.4 to 66.7 kHz at `ll`, each with a
  solver interval of 0.2 to 2.3 kHz. The eight new pairs left
  `unresolved` on an edge count (`tt` 67–68, 68–69, 71–72 and 72–73; `ll`
  119–120, 120–121, 134–135 and 135–136) are of the same kind as the
  earlier eight: one code of the pair counts one rise fewer at one
  setting than at the other (`tt` 68 and 72, `ll` 120 and 135), with the two steps
  agreeing within 0.1 kHz. The largest step at `ll` is now the 128→129
  bank boundary at 66.7 kHz, the same boundary that sets the largest step
  at `tt` and `hh`; the earlier `ll` records held no code below 163 beside
  it. It is under the 80 kHz bound with 13.3 kHz to spare, and the
  steps next to it (`ll` 134→135 and 135→136) read 64.0 and 63.5 kHz. The
  running-clock check holds for every refined code, and no step exceeds
  80 kHz at either setting.
- **Calibration.** 139 at `tt`, 48 at `hh` and 218 at `ll` at both
  settings, as before. Formal calibration stays unresolved: the
  independent enclosures of Section 7.1 are missing, and the refined
  setting now holds 172 of 256 codes at `tt`, 165 at `hh` and 138 at `ll`
  (`tt` 53 to 224 and `hh` 0 to 164 each in one stretch). At `tt`, code 53
  reads 19.0894 MHz at the default setting and 19.0886 MHz refined, the
  lowest code measured at the reference corner.
- **Still open.** `tt` 0–52 and 225–255; `hh` 165–255; `ll` 1–114,
  117–118 and 123–124, at the refined setting, and the enclosures. Seven
  members of the set were still running at 13:05Z and five were reclaimed
  by Spot
  (`sim/README.md`).
- **Fleet.** The first sixteen launched within three minutes of the 10:37Z
  submission; from 11:10Z the fleet ran 16 to 160 vCPU over its budget and
  the members behind them waited through 39 launch refusals, each admitted
  within its 1800 s window. Spot reclaimed five members at 12:48Z, which
  the set would have held through its 1800 s grace, so the client was
  stopped at 12:53Z and four finished members attached by hand. 70 members
  hold 139 units, every unit `pass`, 1388 to 2373 s a unit on `m6i.4xlarge`, 1408
  to 2199 s on `c6i.4xlarge` and 1058 to 1941 s on `c7i.4xlarge`; no unit
  was lost at the 3600 s ceiling and no `pending` job was left.

**The refined sweeps extended an eighth time (2026-12-28, afternoon,
batch fleet, schematic stage, append-only; netlist `adc604e0…`, unchanged,
`design/netlist.sh --check` clean).** The seventh set's seven launched
members all finished on the fleet (`tt` 49–50 and 227–228, `hh` 167–170,
`ll` 109–112 and 117–118; every unit `pass`) and are attached on their
re-staged requests. A builder session interrupted at 16:55Z had left eight
members running with no client; seven finished (`tt` 33–38, `ll` 81–88),
were identified from their reports and attached, and this set's re-runs of
those codes were cancelled at launch. Every refined code then open was
staged as one 140-member set (two codes a member, pinned to one thread,
outward from 16 MHz corner by corner, twenty in flight); the client was
stopped at 18:53Z so that no launched member would be left behind; the
members in flight and the five Spot reclamations, resubmitted by hand, were
attached as they finished, and a second set of fourteen that the fleet
never launched was cancelled. The members that came home are merged with
each corner's earlier refined report. Three records
under `sim/oscillator-convergence/records/`, each `fail`. The refined
setting holding a subset is one reason, not the only one: the recorder
passes a record only when every comparison is true, so comparisons that
stay ungraded without the independent enclosures of Section 7.1 (R3's pair
check, and the calibration checks) would still fail a complete refined
sweep, and the 8 `tt` and 8 `ll` pairs stay `unresolved`:

| Corner | Codes at the refined setting (fleet jobs) | Adjacent steps there | Largest step | Pairs added, both settings | Nearest 16 MHz, default / refined | Record |
|---|---|---|---|---|---|---|
| tt | 29–248 (220) | 219, all strictly decreasing; 211 `pass`, 8 `unresolved` | 57.4 kHz (128→129) | 29–52 and 225–248: 48 `pass`, 28.3 to 42.8 kHz | 139 (15.9877 / 15.9874 MHz, −0.077 / −0.079 %) | [20261228-194117-b3d4b9](../sim/oscillator-convergence/records/20261228-194117-b3d4b9.md) |
| tt_hh (slow passives) | 0–212 (213) | 212, all strictly decreasing, every pair `pass` | 50.6 kHz (128→129) | 165–212: 48 `pass`, 29.1 to 39.0 kHz | 48 (15.9966 / 15.9962 MHz, −0.022 / −0.024 %) | [20261228-194119-9e9cdd](../sim/oscillator-convergence/records/20261228-194119-9e9cdd.md) |
| tt_ll (fast passives) | 0, 71–102 and 105–255 (184) | 181, all strictly decreasing; 173 `pass`, 8 `unresolved` | 66.7 kHz (128→129) | 71–102, 105–114, 117–118 and 123–124: 47 `pass`, 33.8 to 40.9 kHz | 218 (16.0193 / 16.0188 MHz, +0.120 / +0.117 %) | [20261228-194121-eb57ba](../sim/oscillator-convergence/records/20261228-194121-eb57ba.md) |

- **Direction and step at the refined setting (R3).** Every adjacent step
  of every stretch is strictly decreasing at both settings, and the 143
  pairs added all pass the solver comparison: 28.3 to 42.8 kHz at `tt`,
  29.1 to 39.0 kHz at `hh` and 33.8 to 40.9 kHz at `ll`. The steps that
  join this session's codes to the earlier stretches (`tt` 52→53 and
  224→225, `hh` 164→165, `ll` 114→115 and 124→125) are measured at both
  settings and pass, so `tt` and `hh` each read as one stretch from end to
  end; the largest step at each corner is still the 128→129 bank boundary
  (57.4, 50.6 and 66.7 kHz), under the 80 kHz bound. No new pair is left
  `unresolved`; the eight at `tt` and eight at `ll` are the edge-count
  pairs the seventh records name. The running-clock check holds for every
  refined code, and no step exceeds 80 kHz at either setting.
- **Calibration.** 139 at `tt`, 48 at `hh` and 218 at `ll` at both
  settings, as before. Formal calibration stays unresolved: the
  independent enclosures of Section 7.1 are missing, and the refined
  setting now holds 220 of 256 codes at `tt`, 213 at `hh` and 184 at `ll`
  (`tt` 29 to 248 and `hh` 0 to 212 each in one stretch). At `tt`, code 29
  reads 20.0645 MHz refined, the lowest code measured at the reference
  corner; at `hh`, code 212 reads 10.3810 MHz refined, below the 12.0 MHz
  end of R4's span at the slow passive extreme.
- **Reference span (R4).** At `tt` the default sweep, all 256 codes, runs
  from 11.5756 MHz (code 255) to 21.3960 MHz (code 0), covering 12.0 to
  20.64 MHz. The refined subset runs from 11.7696 MHz (code 248) to
  20.0645 MHz (code 29), so its 20.64 MHz end is still open (codes 0–28 are
  unmeasured) and the record leaves the span ungraded.
- **Still open.** `tt` 0–28 and 249–255; `hh` 213–255; `ll` 1–70 and
  103–104, at the refined setting, and the enclosures. The `ll` 103–104
  member was still running when the records were taken (`sim/README.md`).
- **Fleet.** The first twenty launched within three minutes of the 17:27Z
  submission; one launch waited on capacity and was admitted inside its
  window. Spot reclaimed five members between 1591 and 2223 s; the set
  held two through its 1800 s grace, so the client was stopped at 18:53Z
  after 67 launches and 38 members home, and the five were resubmitted by
  hand at 18:56Z; four came home. A second set of fourteen, submitted at
  18:58Z, stayed `pending` for half an hour on a fleet at its budget and
  was cancelled. 71 members hold 142 units, every unit `pass`, 1188 to
  2603 s a unit on `m6i.4xlarge`, 1202 to 2571 s on `c6i.4xlarge` and 912
  to 1937 s on `c7i.4xlarge`; no unit was lost at the 3600 s ceiling and
  no `pending` job was left.

**The refined sweeps extended a ninth time (2026-12-28, night, batch fleet,
schematic stage, append-only; netlist `adc604e0…`, unchanged,
`design/netlist.sh --check` clean).** `ll` 103–104, left running by the
eighth extension, was attached. A 75-member set then staged every other
open code; 43 members came home and are merged, with `ll` 103–104, into
each corner's earlier refined report. Three records under
`sim/oscillator-convergence/records/`, each `fail` for the reasons given
above (incomplete refined coverage, comparisons ungraded without the
enclosures, and edge-count pairs):

| Corner | Codes at the refined setting | Adjacent steps there | Largest step | Pairs added, both settings | Nearest 16 MHz, default / refined | Record |
|---|---|---|---|---|---|---|
| tt | 0 and 15–255 (242) | 240, all strictly decreasing; 230 `pass`, 10 `unresolved` | 57.4 kHz (128→129) | 21: 19 `pass`, 2 `unresolved`, 27.3 to 45.4 kHz | 139 (15.9877 / 15.9874 MHz, −0.077 / −0.079 %) | [20261228-224502-b3d4b9](../sim/oscillator-convergence/records/20261228-224502-b3d4b9.md) |
| tt_hh (slow passives) | 0–212, 215–232, 235–236 and 239–240 (235) | 231, all strictly decreasing, every pair `pass` | 50.6 kHz (128→129) | 19 `pass`, 24.8 to 28.4 kHz | 48 (15.9966 / 15.9962 MHz, −0.022 / −0.024 %) | [20261228-223856-9e9cdd](../sim/oscillator-convergence/records/20261228-223856-9e9cdd.md) |
| tt_ll (fast passives) | 0, 21–22, 25–26, 31–34 and 37–255 (228) | 223, all strictly decreasing; 215 `pass`, 8 `unresolved` | 66.7 kHz (128→129) | 42 `pass`, 36.2 to 49.9 kHz | 218 (16.0193 / 16.0188 MHz, +0.120 / +0.117 %) | [20261228-224909-eb57ba](../sim/oscillator-convergence/records/20261228-224909-eb57ba.md) |

- **R3 at the refined setting.** No measured step reverses or exceeds
  80 kHz at either setting. The two new `unresolved` pairs are `tt` 20–21
  and 21–22 (code 21 counts one rise fewer refined than default).
- **Reference span (R4).** With code 0 now joined by codes down to 15, the
  refined `tt` readings run from 11.5755 MHz (code 255) to 21.3948 MHz
  (code 0), outside both ends of 12.0 to 20.64 MHz, as at the default
  setting. The record leaves the comparison ungraded while codes 1–14 are
  missing.
- **Calibration.** The nearest measured codes are unchanged. No `code_opt`
  is calibrated: the refined sweeps are incomplete and the independent
  enclosures are missing.
- **Still open at the refined setting (63 codes).** `tt` 1–14; `hh`
  213–214, 233–234, 237–238 and 241–255; `ll` 1–20, 23–24, 27–30 and
  35–36. The fleet was at its vCPU budget; see `sim/README.md` for the
  cancelled jobs, including one instance that `klt sim --cancel` could not
  terminate.

**The refined `tt` sweep extended a tenth time (2026-12-29, batch fleet,
schematic stage, append-only; netlist `adc604e0…`, unchanged).** Codes 1–8
are merged into the `tt` refined report; record
[20261229-033427-b3d4b9](../sim/oscillator-convergence/records/20261229-033427-b3d4b9.md)
(`fail` for the same reasons as above; it supersedes `20261229-033023-b3d4b9`,
written before codes 1–2 came home). The refined setting holds `tt` 0–8 and
15–255 (250 codes), 248 adjacent pairs, all strictly decreasing: 238 `pass`,
10 `unresolved`. The eight pairs added (0–1 to 7–8) all `pass`, 47.3 to
49.0 kHz. 139 is still the nearest code at both settings. `hh` and
`ll` gained nothing: the members meant for them were staged at the `tt`
corner by mistake (`sim/README.md`). Still open (55 codes): `tt` 9–14; `hh` 213–214, 233–234, 237–238 and 241–255; `ll` 1–20, 23–24, 27–30
and 35–36.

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
comparator delay together. The comparator delay share `d` is measured at
the nominal point only (next section); at any other corner it is the
14 to 23 % estimate.

## Comparator delay and core phase times (recorded 2026-12-28, tt MOS)

The core phase-time record of spec Section 6.3 step 3, at `tt`, 25 C,
1.80 V, TRIM code 125 and a 20 fF load, on `design/rcosc.spice` sha256
`adc604e0...ffe1`:
[20261228-013706-0ca09c](../sim/comparator-delay/records/20261228-013706-0ca09c.md)
(under `sim/comparator-delay/records/`, status `fail`). Both oscillator
transients ran at the `[1, 3]` us window after `EN` (66 core periods), and
the ramp law's `R`, `V_inf` and `C` come from the timing-node probe with
the drive forced low and high (`sim/comparator-delay-rc`), so no
oscillation period enters the prediction:

| Quantity | base (`reltol` 1e-3, 0.1 ns) | tight (`reltol` 1e-4, 0.05 ns) |
|---|---|---|
| mean core period `T_core` | 30.0343 ns | 29.9670 ns |
| divide ratio | 2.0000 | 2.0000 |
| H: ramp measured / ramp law | 12.5399 / 12.5096 ns | 12.5421 / 12.5251 ns |
| H: comparator delay; latch, driver | 1.7651 ns; 0.0595, 0.3540 ns | 1.7659 ns; 0.0600, 0.3246 ns |
| L: ramp measured / ramp law | 11.3903 / 11.3622 ns | 11.3819 / 11.3758 ns |
| L: comparator delay; latch, driver | 3.6139 ns; 0.0548, 0.2568 ns | 3.6151 ns; 0.0574, 0.2200 ns |
| predicted total / residual | 29.9758 ns / -0.195 % | 29.9440 ns / -0.077 % |
| delay share `d = B / T_core` | 17.91 % | 17.96 % |

Measured against the proposed bounds, unchanged: the timing residual is
graded against 0.05 % of `T_core` and misses at both settings (-0.195 % and
-0.077 %); the mean core period moves -0.224 % between the settings against
the strict 0.05 % limit. The record is a `fail` and the point's R6 evidence
is incomplete. `d` is within the 14 to 23 % estimate; the low comparator
(PMOS inputs) takes twice the delay of the high one. Per spec Section 5 at
fixed `A`, a fractional comparator-delay change `dB/B` moves the frequency
by `-d * dB/B`: at `d` = 17.96 %, +10 % delay gives -1.80 % (first order,
-1.76 % finite) and doubling the delay -17.96 % (-15.22 %). That holds `A`
fixed, which a real delay change does not (it moves the switch instant and
the next ramp's start voltage), and one nominal point measures neither
`dB/B` over temperature nor the ramp contribution: the 45-corner campaign
(#16) has to. The window is also not Section 7.1's: `REFP` and `REFN` are
still settling across it (+25 mV from start to end, trip voltage +22 mV
from the first to the last cycle), so the mean period is not a settled
period, and the base setting is the bench's own, looser than the
oscillator benches' declared default.

## Converged core phase times (recorded 2026-12-29, tt MOS)

[20261229-180849-e79ab7](../sim/comparator-delay/records/20261229-180849-e79ab7.md)
supersedes the record above (which is kept). Same netlist, code and load, on
the Section 7.1 window, [5, 21] us after `EN` (532 core periods), at the
oscillator benches' two solver settings:

| Quantity | default | refined |
|---|---|---|
| mean core period `T_core` | 29.9787 ns | 29.9796 ns |
| H: ramp measured / ramp law | 12.6018 / 12.5857 ns | 12.6017 / 12.5857 ns |
| L: ramp measured / ramp law | 11.3375 / 11.3311 ns | 11.3377 / 11.3315 ns |
| comparator delay, H / L | 1.766 / 3.624 ns | 1.767 / 3.625 ns |
| predicted - measured | -0.075 % | -0.074 % |
| delay share `d` | 17.98 % | 17.98 % |

The period now moves +0.0031 % between settings and the trip voltages are
steady to 1 uV across the window, so solver convergence and settling are no
longer in question. The timing check still fails: about -22 ps of residual
against a 15 ps limit, of which the H ramp is -16 ps and the L ramp -6 ps.
The record's ungraded breakdown integrates `C(v)/I(v)` over the same probe
instead of using one chord `R` and one mean `C`: H then closes to +2 ps,
L moves to -12 ps, and the sum is -10 ps (-0.033 %). So the H term is mostly
the single-`R`, single-`C` approximation; the L term is not explained by it,
and its cause is not identified. The graded law is unchanged: which form
Section 6.3 step 3 should use is a question for the spec, not for a re-run.
The point's R6 evidence stays incomplete, and no other corner was recorded.

## Temperature coefficient: the resistor survey and what it leaves open (#74)

Every resistor in the DUT is xhrpoly (`res_high_po`, `tc1 = +514 ppm/C`),
including the bias and reference resistors; uhrpoly (`res_xhigh_po`) is not
used anywhere. Nothing in the design therefore relies on the uhrpoly body
temperature coefficient that ngspice does not apply (spec Section 2.5), and
the spec's own ruling (Section 11: raise it against the model before such a
design is chosen) is respected by not choosing it.

The consequence is stated plainly: the timing resistor's own drift is the
xhrpoly body's, so with the code held the RC term drifts about -5.8 % at
125 C and +2.8 % at -40 C (spec Section 2.4), which alone exceeds the
proposed R6 bound of +-2.5 %. The design does not claim R6.

**The survey (2026-12-29, batch fleet, schematic stage; record
[20261229-181948-58fcc20](../sim/resistor-tc/records/20261229-181948-58fcc20.md),
`pass`).** Every `sky130_fd_pr` resistor a schematic can place, at deck B's
bias, from -40 to 125 C at `tt`, `ll` and `hh`, as R / R(25 C) - 1 at -40 /
125 C (the corners differ only in the 25 C value; the drifts are the same
to 0.05 %):

| Resistor | R(25 C) at tt | -40 C | 125 C | Modelled? |
|---|---:|---:|---:|---|
| xhrpoly, the present `R_tim` (2.85 x 65.8 um) | 7630.28 ohm | -2.71 % | +6.16 % | yes, +514 ppm/C body, head none |
| xhrpoly, minimum length (2.85 x 0.15 um) | 160.27 ohm | -0.78 % | +1.76 % | yes: 72 % head, which carries none |
| uhrpoly, deck B (5.73 x 10 um) | 3556.21 ohm | -0.04 % | -0.26 % | head only; the body's card would give -22.0 % |
| uhrpoly, minimum length (5.73 x 0.15 um) | 73.94 ohm | -2.19 % | -14.20 % | head only, quadratic (`tc2` -13e-6/C^2) |
| generic poly, 48 ohm/sq | 486.59 ohm | -5.43 % | +9.74 % | yes, +892 ppm/C |
| li1, 12.3 ohm/sq | 1207.98 ohm | -4.10 % | +5.70 % | yes, +605 ppm/C |
| n+ diffusion, 120 ohm/sq | 1192.54 ohm | -8.97 % | +14.89 % | yes, +1422 ppm/C |
| p+ diffusion, 197 ohm/sq | 1963.49 ohm | -7.21 % | +14.74 % | yes, +1259 ppm/C |
| isolated p-well, 3816 ohm/sq | 3734.21 ohm | -19.77 % | +42.57 % | yes, +3531 ppm/C |
| met1, 0.124 ohm/sq | 12.82 ohm | -20.66 % | +32.29 % | yes, +3179 ppm/C |

- **No modelled body cancels another.** Every modelled body coefficient is
  positive (xhrpoly has the smallest 25 to 125 C secant; li1 has a smaller
  worst absolute drift over -40 to 125 C, 5.70 % against 6.16 %, and both
  exceed 2.5 %), so a series or parallel combination of bodies has a
  coefficient between its members' and cannot cancel it. met2 to met5 are not
  in that record; local probes at `tt` read +31 to +35 % at 125 C. The only
  negative modelled coefficient in the family belongs to the uhrpoly head
  (quadratic, and beside a body whose card the simulator does not apply), and
  the xhrpoly head carries none at all. The control in the record shows the
  exclusion: the uhrpoly subcircuit reads -0.26 % at 125 C where its body
  card, on a plain resistor, reads -22.00 %.
- **Head dilution is the one modelled lever.** A string of short xhrpoly
  segments keeps more of its resistance in the heads, which the model gives
  no coefficient, so the body's drift scales with the body share. Sized to
  the reference's 25 C resistance: 16 segments of 2.85 x 2.925 um (head share
  24 %) drift -2.09 % / +4.74 %. The record's other string, 47 segments of
  0.167 um (-0.80 % / +1.82 %), is **below the PDK's 0.50 um drawable
  minimum** and so is a model experiment, not a candidate. The shortest
  drawable string is 38 segments of 2.85 x 0.504 um (head share 57 %): +2.66 %
  at 125 C (a local single-unit probe at `tt`, not a record) and about -1.2 %
  at -40 C (model arithmetic), outside the bound at hot on the resistor term
  alone. Poly body area is 133 um^2 (16) and 55 um^2 (38) against the
  reference's 188 um^2, but the heads, contacts and spacing a layout adds per
  segment are not in the model and would dominate a 38-segment footprint. The
  model puts a poly capacitor on each terminal of each segment: 24.2 and
  29.7 fF for the strings against the reference's 20.5 fF (the record's
  10.1, 11.9 and 15.6 fF counted one). A 1 % error in the head share (the
  head's mismatch coefficient is 6.3 %/sqrt(area), 3.7 % a head at W 2.85;
  its corner factor +-12.5 % against the body's -14.8 / +13.8 %) moves the
  38-segment string's hot drift by about 0.04 %.
- **That lever rests on an omission.** The xhrpoly head's zero coefficient is
  the active model's silence, not a characterised value: the PDK source
  carries an alternative head model commented out ("to be verified",
  `tc1 = -4.3e-4`, `tc2 = 12e-6` at 30 C). Under it the 16-segment string
  would read +6.31 % / +0.00 % (the record's 47-segment experiment +6.42 % /
  +5.33 %), no better than the reference at hot. The strings are therefore
  study netlists (`design/rcosc_seg16.spice`, `design/rcosc_seg38.spice`),
  not a design change, until the head's coefficient is characterised.
- **What the exclusion costs.** Sized by spec Section 2.4's rule on the two
  body cards (slopes balanced at 25 C), xhrpoly and uhrpoly in series put
  1291 ohm of uhrpoly beside 6339 ohm of xhrpoly (ratio 0.204) and imply
  +1.46 % / +0.63 % at 125 / -40 C, with a 0.39 % change at 125 C for a 10 %
  error in that ratio. ngspice does not apply the uhrpoly body's card, so
  that composite cannot be verified in the simulator and is not a
  candidate; the numbers are the case for raising the model or simulator
  issue spec Section 11 asks for.

**Is 2.5 % reachable with a PDK resistor?** Not with any drawable string
probed: even counting on the head's omitted coefficient, 38 segments read
+2.66 % at 125 C on the resistor term alone. With
modelled bodies alone the resistor term is -2.71 % / +6.16 % at best, and
the resistor is one of two temperature-sensitive terms: the comparator
delay (17.9 % of the core period at the nominal point) and the bias current
move the same period, in the same direction, with temperature.

**The oscillator's own hot drift (2026-12-29, local, two single units, a
probe and not a record).** The drift bench `sim/oscillator-drift/` read the
reference DUT at `tt`, code 139, 1.80 V, over [1, 5] us at the declared
solver settings: `CLK_OUT` 15.9947 MHz at 25 C and 15.0314 MHz at 125 C,
-6.03 % at the hot end against the resistor's own -5.79 % (1 / 1.0616 - 1).
Those two readings establish the total hot drift only. **How it splits is an
estimate, not a measurement.** Assuming the comparator delay's 17.9 % share
of the core period (read at code 125 and 25 C) also holds at code 139, the RC
term would account for about -4.8 % of frequency (0.821 x 6.16 % of period),
leaving about -1.3 % for everything else: comparator delay, bias current and
the other terms of the ramp law, none of which the drift bench measures hot.
Carrying that residual over unchanged, the 38-segment string (+2.66 % on the
resistor at 125 C from the model arithmetic) would read about -3.4 % at the
hot end with the code held, and the card-implied xhrpoly + uhrpoly composite
(+1.46 %) about -2.5 %: an extrapolation, to be replaced by the fleet record
or a hot phase-time measurement.
**Update (2026-12-30).** The held-code drift of all three netlists over the
full range at `tt`, `ll` and `hh` is now on record
([20261230-053511-8ec4833](../sim/oscillator-drift/records/20261230-053511-8ec4833.md))
and replaces the extrapolation above for the 38-segment string: it reads
-3.65 % at `tt`, 125 C (estimated about -3.4 %) and -4.58 % at `ll`, 125 C,
its worst sampled point. The reference's worst is -6.95 % and the 16-segment
string's -6.00 %. None is within +-2.5 %, and the design does not claim R6.
The card-implied composite has no oscillator record. Closing the gap remains
work for the corner campaign (#16), by a model or simulator fix that applies
the uhrpoly body coefficient (the card-implied composite above), or by a
modelled mechanism (the comparator delay's own temperature dependence, with
`d` reduced by a faster comparator). The trim bank is sized so that none of
these clips it.

## Known limitations (schematic stage)

- **Comparator delay share, measured 17.9 % (estimate 14 to 23 %).** The
  phase-time record at `tt`, code 125
  ([20261229-180849-e79ab7](../sim/comparator-delay/records/20261229-180849-e79ab7.md))
  reads `d` = 17.98 %: 1.77 ns (high comparator) and 3.62 ns (low) on a
  29.98 ns core period. It passes the solver-convergence check and fails the
  Section 6.3 step 3 timing check (residual -0.074 % against 0.05 %). The mirror-loaded pairs recover slowly from
  the rail between decisions. This is the dominant supply- and
  temperature-sensitive term and the first thing #16 must reduce (a
  regenerative second stage or more tail current).
- **Trim step bound (recorded).** R3's proposed step bound failed at all
  three measured corners on the previous bank. The revised bank halves the
  upper band's step by construction (`sim/tests/test_trim_bank.py`); its
  local spot checks are under the bound, and at `ll`, the binding passive
  corner, its six Section 7.1 key pairs at the refined setting are strictly
  decreasing with a largest step of 66.6 kHz. On the fleet (2026-12-27) the
  refined subsets at all three passive points are strictly decreasing, with
  largest steps of 57.4, 66.6 and 50.6 kHz over 13 to 17 pairs each, while
  the complete default-setting sweeps are not monotone at `tt` and `ll` and
  read 15 steps over 80 kHz at each. At the declared default all three complete
  default sweeps (256 codes each) are strictly decreasing, the largest step
  66.7 kHz at `ll`, 57.5 kHz at `tt` and 50.5 kHz at `hh`, with none over
  80 kHz (records `20261227-124950-a9fc7f`, `20261227-134224-fef058` and
  `20261227-125012-97eee4`). The complete refined sweep is not recorded at
  any corner, so R3 is undecided for it.
- **ngspice's default tolerances do not converge on this bench (recorded).**
  On the complete default sweeps of 2026-12-27 the periods scatter 72 to
  91 ps rms a code (median per corner, up to 138 ps), 12 steps reverse at
  `tt` and 16 at `ll`, and 41 of the 61 codes rerun refined move 0.05 % or
  more, so no paired solver comparison passes at `tt` and two each do at
  `ll` and `hh`. Local probes at `tt` show that neither `reltol` 1e-4
  alone nor `chgtol` 1e-17 alone steadies the periods, nor does gear
  order 2, and that the three tolerances tightened together do. The bench
  therefore declares `reltol=1e-4 vntol=1e-7 chgtol=1e-17` as its default
  since 2026-12-27, with `reltol` 1e-5 as its refinement, and the sweeps
  are retaken at those settings. The recorded sweeps at ngspice's
  defaults fail the §7.1 comparison and stay as that setting's records.
- **No complete paired sweep at the declared settings.** The three
  default-setting sweeps at the declared settings are complete (2026-12-27,
  batch fleet): every adjacent step strictly decreasing and under 80 kHz at
  `tt`, `ll` and `hh`, 139, 218 and 48 nearest 16 MHz (15.9877, 16.0193 and
  15.9966 MHz). The refined setting holds 250, 228 and 235 codes at `tt`,
  `ll` and `hh` (records `20261229-033427-b3d4b9`, `20261228-224909-eb57ba`
  and `20261228-223856-9e9cdd`). Of the 248, 223 and 231 adjacent pairs
  measured at both settings, 238, 215 and 231 pass the solver comparison and
  the rest are `unresolved` on an edge count; every shared code moves under
  90 ppm under refinement. All three corners name the same nearest code at
  both settings. The complete refined sweeps that Section 6.3 needs before a
  `code_opt` is calibrated are open at every corner (`tt` 9–14; `ll` 1–20,
  23–24, 27–30 and 35–36; `hh` 213–214, 233–234, 237–238 and 241–255), as
  are the independent enclosures.
- **Standby current after disable (recorded, met over a 30 us standby).**
  R10's proposed limit holds at the three codes measured on the committed
  netlist after the keepers were added, and at the Section 7.1 codes
  (`tt` 139, `ll` 218, `hh` 48) over 39 half-overlapping one-microsecond
  windows spanning 13.03 to 33.03 us, both locally (default setting) and
  on the fleet (default and refined-currents settings). Since 2026-12-28
  the bench also reads `CHG`, `DRV` and `CAP` over that interval, and at
  the same three codes (local, both settings) none of the three leaves the
  microvolt range: the core is stopped there, and the 39 window means fall
  from one window to the next at every code and setting. It is not yet
  shown at a calibrated code (`code_opt` is not calibrated), Section 7.3's
  charge bound is not derived, so that check is `unresolved`, the approach
  to the DC value is not bounded beyond 33.1 us, and power-up with `EN`
  low and disable during startup are not run.
- **Retained requests of two earlier records.** The `refined-request.json`
  retained by `20261227-094722-907ee7` and `20261227-125012-97eee4` plans
  codes 44 to 51, while the refined report beside it holds 45 to 52. The
  records take each code from the report's own units, but their refined
  provenance is wrong and `osc-record` now refuses to replay either bundle.
  Both are kept as written; `20261228-002555-9e9cdd` is the current `hh`
  record.
- **Trim monotonicity remains open (R3).** On the previous netlist, the
  [1, 3] µs sweep showed one reversed step at `tt` (48 to 49, +6.4 kHz)
  and four at `ll` (up to +20 kHz). The two pairs rechecked on the keeper
  netlist decrease at both settings on the longer window. The design and
  measurement changes prevent attributing the difference to either alone.
- **Bias current tracks `(VDD - VGS)/R`**, about +-17 % over the proposed
  supply range, which the delay share turns into roughly +-2 % of
  frequency. Ratiometric thresholds alone do not remove it.
- The schematic fine unit is a 0.89 µm square MIM, below the 1.00 µm
  minimum width. The [single-cell probe](../sim/fine-trim/records/20261229-210318-1928c6.md)
  reproduces its 4.1 fF estimate and measures 5.57 fF for the routed 1.00 µm cell.
