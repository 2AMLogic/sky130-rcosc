# Design notes: trimmed sky130 relaxation RC oscillator (issue #15)

Schematic stage. Everything below is design arithmetic or a single-corner
local probe; the recorded evidence is under `sim/oscillator/records/`.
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
  devices on both stages pull their outputs to a defined state when disabled.
- **Enable-gated NAND SR latch.** `CHG` is the charging command.
  `S-bar = NAND(CMPL, EN)`, `R-bar = NAND(CMPH, EN)`, `CHGB = NAND3(R-bar,
  CHG, EN)`: `EN = 0` forces `CHG = 0`, so `DRV` is low and `CAP` discharges
  through `R_tim` to 0 V. The disabled state is unique (`CHG = 0`, `CAP -> 0`)
  and draws only leakage (see the timing record below).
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

## Trim arithmetic (nominal passives, 25 C, 1.80 V)

Recorded readings of the committed netlist (tt, 25 C, 1.80 V, 20 fF, one
local `klt sim` unit each):

| Code | Reading | Record |
|---|---|---|
| 110 | `CLK_OUT` 18.20 MHz | `sim/oscillator/records/20261224-100459-3fbf0a` |
| 125 | `CLK_OUT` 17.69 MHz; first rise 159 ns after `EN`; duty 49.5 to 49.9 %; active 86.8 uA; standby 7.1 nA | `sim/oscillator-timing/records/20261224-100430-806fb1` |

The older records `20261224-094913-87c03b` (code 99, 18.59 MHz) and
`20261224-100240-d2b892` (code 125, standby failing) were taken before the
bias clamps were added and are superseded by the two above.

**Not yet recorded:** the full sweep, so the calibrated code, the span, the
step sizes and monotonicity are open. Design-exploration probes, with no
record behind them, suggested a span that covers 12.0 to 20.64 MHz, an LSB
near 30 kHz and a coarse step near 75 kHz. Treat these as estimates.

The three full sweeps (`tt`, `ll`, `hh`) were submitted to the batch fleet
as one sharded `klt sim --batch-set` (the command is in `sim/README.md`);
the fleet refused every launch for its shared vCPU budget and no unit ran
(record `20261224-154249-08f776`, `sim/oscillator/records/`). The set did
not upload `ll` and `hh` behind the refused `tt` member, and the five
pending `tt` jobs were cancelled so they hold no fleet capacity. Resubmit
the same staging command once `klt sim --list-jobs` shows vCPU headroom.

## Headroom at the passive extremes (estimate, unverified)

Passive spread alone moves the raw frequency by about +32 % (`ll`) and
-21 % (`hh`) (spec Section 2.3). With the delays held:

| Corner | f at code 0 | C ratio to reach 32 MHz core | Estimated `code_opt` | Unused codes |
|---|---|---|---|---|
| tt (nominal) | 46 MHz core | 1.44 | about 125 | 125 / 130 |
| tt_ll (fast) | 61 MHz core | 1.90 | about 215 | 215 / 40 |
| tt_hh (slow) | 36 MHz core | 1.13 | about 50 | 50 / 205 |

The recorded 17.69 MHz at code 125 shows the `tt` `code_opt` lies above
this estimate, so the margin at the fast extreme is smaller than the table
says and may not exist. The `ll` and `hh` sweeps have to settle it. The
comparator delay share `d` (estimated 14 to 23 % of the core period) is
included in these estimates.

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
- **Step bound at the fast extreme.** At `tt_ll` the top-of-range step is
  about 1.3x its nominal value, so codes near 0 exceed the proposed 80 kHz
  bound there even though the codes around `code_opt` stay near 30 kHz.
- **Bias current tracks `(VDD - VGS)/R`**, about +-17 % over the proposed
  supply range, which the delay share turns into roughly +-2 % of
  frequency. Ratiometric thresholds alone do not remove it.
- The fine unit is a 0.89 um square MIM, close to the minimum MIM size.
