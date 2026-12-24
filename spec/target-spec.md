# SKY130 trimmed 16 MHz CMOS relaxation RC oscillator — target specification

**Status: proposed — not ratified.** This document is drafted per issue #1 and
filed by [DR-0001](decision-records/DR-0001-target-spec.md), also `Status:
proposed`. PR #7 merges it at that status. A later PR ratifies it: that PR
marks the rows submitted for ratification `RATIFIED` before requesting EE and
market reviews of that commit. The reviewers must be distinct and neither may
have authored that PR or the design. The rows become commitments when the
operator ratifies, `2am/ratification` is green and the reviewed commit merges
per `CLAUDE.md`.

Every row states its basis. A basis is one of:

- **PDK** — read from the installed sky130 models or the public SkyWater
  documentation at the pinned revision (Section 2).
- **Literature** — a published paper or a vendor datasheet (Sections 3 and 12).
- **Derived** — arithmetic on PDK or Literature values, shown in this document.
- **Engineering choice** — a judgment with no external source, flagged as such.

No simulation result on a design exists yet: this repository has no schematic.
Nothing below is a measured or simulated claim about a circuit.

## 1. Block definition and interface

A trimmed CMOS relaxation RC oscillator on sky130 that produces a self-contained
on-chip clock from matched precision poly resistors and MIM capacitors, with a
digital frequency trim that calibrates out foundry RC process spread.

| Port | Direction | Domain | Function |
|---|---|---|---|
| `VDD` | power | 1.8 V core, 1.62–1.98 V | Supply |
| `VSS` | ground | 0 V | Ground |
| `EN` | input, static | 1.8 V core CMOS | Active-high enable |
| `TRIM[N-1:0]` | input, static | 1.8 V core CMOS | Digital frequency calibration word |
| `CLK_OUT` | output | 1.8 V core CMOS, 20 fF load | Calibrated clock |

Interface conventions proposed here:

- **`EN = 0`** stops the oscillator and drives `CLK_OUT` low. At G_ref,
  from 10 µs after disable the core must stay stopped, `CLK_OUT` must stay
  below 0.1·`VDD`, and every 1 µs window must meet the R10 mean-current
  limit (Section 7.3). A shutdown deadline across the full operating range
  is deferred (Section 11).
- **`EN` rising** starts the oscillator. R7 bounds the startup time, measured
  from the `EN` 50 % crossing with `VDD` and `TRIM` already stable and `EN`
  held low for at least 10 µs beforehand (engineering choice, the settling
  time R10 also allows). Shorter low pulses are not specified.
- **`TRIM`** is static. Its effect on frequency must be strictly monotone in
  the code (R3); the code-to-frequency direction is fixed by the design and
  recorded before any calibration evidence is minted. Behaviour while `TRIM`
  changes with the oscillator running is not specified (Section 11).
- **`CLK_OUT`** frequency is written `f`; the period is `T = 1/f`. The
  nominal calibrated frequency `f_nom` is 16.0 MHz (62.5 ns) for Target
  and 32.0 MHz (31.25 ns) for Stretch (Section 4.1). On the 20 fF load,
  each graded clock cycle must reach both the high and low output levels
  defined in Section 7.1.

## 2. Survey of the timing devices

All model values in this section were read from the installed PDK at the fleet
pin, open_pdks `f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7`, `sky130A`
(`libs.tech/combined/`), the same pin the sibling canaries `sky130-bandgap`,
`sky130-comparator` and `sky130-sar-adc` use. Upstream: [R2], [R3].

### 2.1 Model and documentation values

| Device | Model | Nominal | Low corner | High corner | TC1 | TC2 | Process sigma | Source |
|---|---|---|---|---|---|---|---|---|
| xhrpoly, `sky130_fd_pr__res_high_po` (P+ poly precision) | sheet `sw_sky130_fd_pr__res_high_po_rs` | 325 Ω/sq | 277 Ω/sq (−14.77 %) | 370 Ω/sq (+13.85 %) | body +514 ppm/°C | +1.22e-6 /°C² | 3.5 % | PDK |
| uhrpoly, `sky130_fd_pr__res_xhigh_po` (P- poly precision) | sheet `sw_sky130_fd_pr__res_xhigh_po_rs` | 2000 Ω/sq | 1700 Ω/sq (−15.0 %) | 2300 Ω/sq (+15.0 %) | body −2.47e-3 /°C at 2000 Ω/sq | +2.7e-6 /°C² | 4.0 % | PDK |
| MIM, `sky130_fd_pr__cap_mim_m3_1`, `cap_mim_m3_2` | `sw_cap_mim_ca` | 2.0 fF/µm² | 1.78 fF/µm² (−11.0 %) | 2.23 fF/µm² (+11.5 %) | none in the model | none in the model | 2.7 % | PDK |

Where each number comes from:

- **Sheet and area values**: `continuous/parameters_res_{nom,low,high}.spice` and
  `continuous/parameters_cap_{nom,low,high}.spice`.
- **TC1 and TC2**: `continuous/models_resistors.spice`. The xhrpoly body uses
  `tc1 = 0.514e-3`, `tc2 = 1.22e-6` at `tnom = 30 °C`; its head carries no
  temperature coefficient. The uhrpoly body uses
  `tc1 = -1.47e-3 - 5e-7·rs` (so −2.32e-3 /°C at 1700 Ω/sq and −2.62e-3 /°C at
  2300 Ω/sq) and `tc2 = 2.7e-6` at `tnom = 25 °C`; its head uses
  `tc1 = -4.3e-4`, `tc2 = -1.3e-5`.
- **Process sigma**: the statistics block documented in
  `continuous/models_global.spice` (`vary ... dist=gauss std=3.5 ... percent=yes`
  and likewise 4.0 and 2.7). Section 2.5 explains why it is not what the
  installed ngspice models deliver.
- **Mismatch**: local mismatch coefficients `sw_mm_sky130_fd_pr__res_high_po`
  = 2.06e-2, `sw_mm_sky130_fd_pr__res_xhigh_po` = 4.64e-2 and `sw_mm_cmim`
  = 4.7e-3, each scaled by `1/sqrt(area)` in the `_mm` sections.

The public documentation [R1] adds, for xhrpoly, the e-test limits of fixed
resistors: for example the 5.73 µm × 20-square part at 6556 Ω nominal with
limits 5636 Ω and 7475 Ω (−14.0 % / +14.0 %), and the 1.41 µm × 20-square part
at 6764 Ω with limits 5774 Ω and 7754 Ω (−14.6 % / +14.6 %). It lists a
non-linearity of 30 % (limits 25 %, 35 %) for the 0.69 µm-wide part, and it
limits model validity to 0–5.0 V across the resistor and currents up to
500 µA/µm of width (preferred use at or below 100 µA/µm). For MIM it lists
`CMIMA` 2 fF/µm² nominal with limits 1.8 and 2.2 fF/µm², `CMIMP` 0.19 fF/µm and
`RSCAPM` 5.8 Ω/sq. For uhrpoly it states that a separate implant sets 2000 Ω/sq
and that "electrical and e-test specs are still TBD"; its spread therefore rests
on the model corner files alone. The documentation publishes no temperature
coefficient for either resistor or for MIM. Only the resistor models supply one.

### 2.2 Measured corner values

Probed with ngspice-47.1 on the installed models at 25 °C, one operating point
per library section (deck A in Appendix A):

| Quantity | `tt` | `ll` (R low, C low) | `hh` (R high, C high) | `ll` / `tt` | `hh` / `tt` |
|---|---|---|---|---|---|
| xhrpoly, w = 5.73 µm, l = 55.73 µm | 3226.22 Ω | 2751.06 Ω | 3672.13 Ω | −14.73 % | +13.82 % |
| uhrpoly, w = 5.73 µm, l = 10 µm | 3555.28 Ω | 3023.32 Ω | 4087.25 Ω | −14.96 % | +14.96 % |
| MIM `cap_mim_m3_1` and `cap_mim_m3_2`, 100 µm × 100 µm | 20.060 pF | 17.820 pF | 22.409 pF | −11.17 % | +11.71 % |

The resistor readings move slightly less than the sheet values because their
heads, about 2 % of the reading, follow a narrower corner factor of their own.
A small MIM moves more than its area
term: with w = l = 10 µm the same sections read 206.0 fF, 180.0 fF and
234.1 fF (−12.7 % / +13.6 %, using the unrounded capacitances), because the
0.15 µm width offset also shifts by corner.

### 2.3 Spread the trim must cover

In the RC-only estimate, frequency scales as `1/(R·C)`. The table uses the
resistor geometries in Section 2.2 with the 100 µm × 100 µm MIM:

| Timing resistor | Passive corner | R·C / R·C at `tt` | Raw frequency | Trim pull needed |
|---|---|---|---|---|
| xhrpoly | `ll` | 0.7575 | +32.0 % | −24.3 % |
| xhrpoly | `lh` (R low, C high) | 0.9526 | +5.0 % | −4.7 % |
| xhrpoly | `hl` (R high, C low) | 1.0111 | −1.1 % | +1.1 % |
| xhrpoly | `hh` | 1.2715 | −21.4 % | +27.2 % |
| uhrpoly | `ll` | 0.7554 | +32.4 % | −24.5 % |
| uhrpoly | `lh` | 0.9500 | +5.3 % | −5.0 % |
| uhrpoly | `hl` | 1.0212 | −2.1 % | +2.1 % |
| uhrpoly | `hh` | 1.2843 | −22.1 % | +28.4 % |

In that example, the untrimmed spread reaches about −22 % / +32 %, and the
trim pull reaches −24.5 % / +28.4 % relative to the raw corner frequency.
With the measured 10 µm × 10 µm MIM and the same uhrpoly, the products
`(3023.32/3555.28)·(180.0/206.0)` and `(4087.25/3555.28)·(234.1/206.0)`
give RC ratios of about 0.743 and 1.306. The corresponding pull is
−25.7 % / +30.6 % before comparator delay.

R4's reference span is a design target derived from the large-MIM example.
Size the implemented trim bank using its actual unit-cell geometries,
parasitics and comparator delays. The full code sweeps establish whether
that bank covers every joint corner (Sections 4.1 and 6.3).

### 2.4 Temperature drift the models imply

xhrpoly resistance measured against its 25 °C value (deck B in Appendix A):

| Temperature | −40 °C | −20 °C | 0 °C | 25 °C | 125 °C |
|---|---|---|---|---|---|
| R / R(25 °C) − 1 | −2.70 % | −1.98 % | −1.16 % | 0 | +6.14 % |
| Implied f / f(25 °C) − 1, at fixed C with `f ∝ 1/R` | +2.78 % | +2.02 % | +1.17 % | 0 | −5.78 % |

The body's local coefficient rises from 343 ppm/°C at −40 °C to 746 ppm/°C
at 125 °C. With the probed xhrpoly, fixed capacitance and `f ∝ 1/R`, the
hot frequency shift is `R(25 °C)/R(125 °C) − 1`. The measured values
(3226.218 Ω and 3424.306 Ω) give −5.78 %, 2.3× the ±2.5 % R6 limit.
Deck B measures resistance alone. Other timing laws, devices and
the temperature dependence of comparator delay can change the net drift
(Section 3.2). Every topology must meet R6 with its calibrated code held
(Section 6), regardless of how it achieves that result.

The nominal body TC1 magnitudes give a **body-only estimate** of the
xhrpoly-to-uhrpoly resistance ratio, `2470/514 ≈ 4.8`. The uhrpoly TC1
is specified at 25 °C and the xhrpoly TC1 at 30 °C (Section 2.1).
To size a series pair, evaluate each two-terminal resistance and its slope
in Ω/°C at **25 °C** for the chosen geometries and operating bias. Use each
body's TC1 and TC2 about its own reference temperature and include the
series heads with their own resistance and temperature dependence. Solve
`dR_xh/dT + dR_uh/dT = 0` at 25 °C for the geometry or number of units.
This cancels only the local first-order resistor drift. Verifying the
slopes requires a model or measurement that captures the uhrpoly body
drift missing in the pinned simulator (Section 2.5).

### 2.5 Two simulator-model findings

Decks C and D in Appendix A reproduce these model behaviors with the pinned
PDK and ngspice.

1. **uhrpoly's body temperature coefficient is not applied by ngspice.** The
   uhrpoly body is a voltage-dependent expression resistor. In ngspice-47.1 a
   resistor model's `tc1`/`tc2` is applied to a numeric or constant-expression
   resistor but not to one whose expression reads a node voltage. Measured on
   the real subcircuit, `R(125 °C) / R(25 °C)` is 0.9974 and
   `R(−40 °C) / R(25 °C)` is 0.9996: the head's coefficient only. The body's
   own model card would give −22.0 % and +17.2 %. The mechanism was not
   root-caused beyond that deck.
2. **The process Monte Carlo terms for the resistor sheets and MIM area
   coefficient are inert in the installed models.** Each parameter is written
   `{nominal} + ... GAUSS(0, sigma, 1)`. ngspice's three-argument `gauss()`
   scales its variation by its first argument, so a first argument of zero
   yields no variation. For all six seeds in deck D, the two sheet parameters
   stay at 325 and 2000 Ω/sq and the MIM area coefficient stays at
   2.0 fF/µm². The subcircuits still vary: the xhrpoly readings run from
   3221.932 to 3228.649 Ω with the poly critical-dimension term active, and
   the 100 µm × 100 µm MIM readings run from 20.052712 to 20.067953 pF with
   the width-offset term active. The MIM model applies that offset to both
   dimensions. These six readings demonstrate geometry variation with the
   sheet and area terms inert. The PDK's stated sheet and area sigmas come
   from Section 2.1.

Neither finding changes a bound in Section 4. They do mean that (a) any design
relying on uhrpoly's temperature coefficient is unverifiable in ngspice until
the model or the simulator changes, and (b) a Monte Carlo evidence campaign must
inject the documented sigmas itself and prove their presence with a control
(Section 11).

## 3. Prior art

### 3.1 Published CMOS relaxation oscillators

Figures are as stated in each paper's abstract; full texts were not read. Years
are as given by the OpenAlex record. The two 130 nm designs are marked.

| Reference | Node | Output | Drift or accuracy | Supply, power | Jitter | Area | Technique |
|---|---|---|---|---|---|---|---|
| Sundaresan 2006 [R4] | 0.25 µm | 7 MHz | ±2.6 % worst case over process, −40..125 °C and supply; 94 samples, untrimmed | 2.4–2.75 V: ±0.31 % | — | — | RC-referenced ring with adaptive biasing |
| Sadeghi 2013 [R5], 130 nm | 0.13 µm | 1 MHz | 108 ppm/°C, 25..180 °C | 2.5 V, 428 µW; ±1.09 %/V | — | 0.0072 mm² | Resistive and varactor temperature compensation |
| Wang 2016 [R7] | 0.18 µm | 12.77 MHz | 31 ppm/°C, −30..120 °C, after compensation | 0.9 V, 56.2 µW; ±0.5 %/V | — | — | Digital loop-delay tuning, replica comparator |
| Tsai 2016 [R8] | 90 nm | 51.3 MHz | 21.8 ppm/°C, −20..100 °C; within ±0.13 % | 0.8–1.2 V: ±0.53 % | 89.27 ps rms | — | Integrated error feedback, composite resistors |
| Hsiao 2012 [R6] | 60 nm | — | ±0.1 % over −20..100 °C | 1.6–3.2 V: ±0.1 %; 2.8 µA at 1.6 V | — | 0.048 mm² | Self-chopped, adaptive supply generation |
| Mikulić 2019 [R9] | 0.35 µm | 1 MHz | ±0.26 % over −40..125 °C, 8 chips | 3.0–4.5 V: ±0.08 %/V; about 160 µW | 235 ppm | 0.032 mm² | Self-compensating chopped comparator pair |
| Mikulić 2021 [R10] | 180 nm | 32 kHz | ±0.44 % over −40..105 °C | 1.62–1.98 V: ±0.3 %; 1.5 µA | — | — | Chopped comparator offset cancellation; 15.4 µs start-up |
| Lu 2018 [R12] | 0.18 µm | 8.2 MHz | 123 ppm/°C, −20..100 °C, untrimmed | 46.3 µW; 0.9 % per 0.1 V | 7.66 ps rms | — | Self-threshold-tracking loop, swing boosting |
| Chang 2018 [R13] | 0.18 µm | 943.1 kHz | 618 → 93.88 ppm/°C; within ±0.7 %, −10..100 °C | 0.9 V, 5.2 µW; 4.37 %/V | — | — | Two digital comparator-delay compensation loops |
| Chang 2019 [R14] | 0.18 µm | 13.4 MHz | 1098.7 → 193.15 ppm/°C; within ±2 %, −20..100 °C | 1.2 V, 157.8 µW | — | — | Digital compensation loop |
| Jiang 2018 [R15] | 0.18 µm SOI | 1.22 kHz | 40 ppm/°C (mean 94 ppm/°C, n = 5) | 0.4 V, 1.14 nW | — | — | Comparator's CTAT delay set against the PTAT RC term |
| Liu 2019 [R16] | — | 1.05 MHz | 2.5 ppm/°C | 1 V, 69 µW; 110 nW power-gated | 160 ps rms | — | PTAT reference, tunable resistor bank, digital compensation; 8 µs start-up |
| Asano 2018 [R17] | 0.18 µm | 32.6 MHz | ±0.38 %; line regulation ±0.69 % | sub-1 µs start-up | — | — | Current-mode architecture |
| Tokairin 2012 [R18] | 90 nm | 100 kHz | ±1 % | 280 nW; 1-cycle start-up | — | — | Feedforward period control |
| Xia 2025 [R19] | 180 nm BCD | 7 MHz | mean 52 ppm/°C (worst 81), −40..165 °C; 40 untrimmed samples | 870 ppm/V, 1.7–4.2 V | — | — | Digitally assisted calibration loop |
| Li 2025 [R20] | 0.18 µm BCD | 8.45 MHz | 42 ppm/°C, −20..125 °C; 10 samples | 50 µs start-up calibration | — | — | Charge-pump delay cancellation, chopped auxiliary comparator |
| Sun 2026 [R21], post-layout simulation | 180 nm | 50 MHz | 7.8 ppm/°C, −40..125 °C | 1.8 V, 140.9 µW; 0.05 %/V | 43.4 ps | — | Comparator offset and delay cancellation |
| Yun 2026 [R22], 130 nm | 130 nm | 16 MHz | 405.83 → 93.83 ppm/°C; mean 77.32 ppm/°C, −40..80 °C | 60 µW, 3.75 µW/MHz | — | 0.048 mm² | Current calibration against a bandgap reference |
| Shao 2026 [R23] | 110 nm | 24.5 MHz | 1.88 % maximum error, −55..125 °C | 160 µW; 3.0–3.6 V: 0.4 % | — | 0.026 mm² | Supply-tracking threshold, dual-path charge and discharge |

What the table supports:

- **Uncompensated poly-RC oscillators drift by hundreds of ppm/°C.** Where a
  paper gives an uncompensated figure beside its compensated one, it is 618,
  1098.7 and 405.83 ppm/°C [R13], [R14], [R22]. The 130 nm design [R22] sits in
  the same range as the xhrpoly body's 343–746 ppm/°C (Section 2.4).
- **Compensated oscillators reach tens of ppm/°C in silicon**, at 7 MHz to
  51 MHz [R7], [R8], [R19], [R20], two of them on a few tens of µW [R7], [R8].
  R6's ±2.5 % allows an average 250 ppm/°C on the hot side (100 °C from the
  trim point) and 385 ppm/°C on the cold side: a modest target by this table,
  and one the raw xhrpoly drift alone exceeds.
- **Period jitter of 63–390 ppm is the published best**: 7.66 ps at 8.2 MHz for
  46 µW [R12], 160 ps at 1.05 MHz [R16], 235 ppm [R9] and 390 ppm [R24].
  Designs reporting tens of ps at 50 MHz are 2000–4600 ppm [R8], [R21].
- **Active area is 0.007–0.048 mm² where stated**: 0.048 mm² for the 16 MHz
  130 nm design [R22], 0.026 mm² for the 24.5 MHz design [R23], none stated for
  the 32 MHz design [R17].

### 3.2 Comparator offset and delay in the literature

For symmetric RC ramps with fixed starting voltages and trip thresholds,
`T_core = 2·R·C·ln(...) + 2·t_comp` assumes equal comparator delays and
that a clamp or reset fixes each ramp's initial voltage independently of
the preceding delay. Any time spent resetting must also be accounted for.
If the capacitor keeps charging past a trip threshold until the switch
changes state, the overshoot changes the next ramp's starting voltage and
traversal time. Section 6.3 checks the implemented topology against core traces.
Three families of technique address the comparator's share:

- **Chopping** the comparator or amplifier to remove offset: [R6], [R9], [R10],
  [R11], [R20]. The 180 nm, 1.62–1.98 V part [R10] is the closest supply match
  to this block: ±0.3 % over the same supply range.
- **Threshold tracking**, so the switching point holds a fixed ratio of the
  supply and the tracking loop absorbs comparator delay: [R12], [R23]. Lu and
  Liao report that their loop also compensates the comparator delay.
- **Delay compensation or cancellation** by an auxiliary path or loop: the two
  digital compensation loops of [R13] (6.6× lower drift), the charge-pump
  cancellation of [R20], the offset and delay cancellation of [R21], and the
  deliberate use of the delay's own temperature behaviour in [R15].

No paper using "dual-branch" for comparator-delay cancellation was found in
this session's title and abstract search. The nearest verified works are the
dual-loop and dual-path designs [R13], [R23].

### 3.3 Commercial MCU and standalone silicon oscillators

The eight devices in the table were surveyed on 2026-12-19. The comparisons
below also use the SiTime and Microchip datasheets read on 2026-12-22.

| Device | Oscillator | Nominal | Accuracy | Drift | Trim | Start-up | Current | Duty | Source |
|---|---|---|---|---|---|---|---|---|---|
| ST STM32G031 | HSI16 RC | 16 MHz | 15.88–16.08 MHz at 3.0 V, 30 °C (−0.75 % / +0.50 %) | temperature ±1 % (0..85 °C), −2 % / +1.5 % (−40..125 °C); supply −0.1 % / +0.05 % (1.62–3.6 V) | user trim, 0.2 / 0.3 / 0.4 % per code (min / typ / max), with three larger steps at segment boundaries (−6 % and −3.8 % typical) | 0.8 µs typ, 1.2 µs max; stabilisation 3 µs typ, 5 µs max | 155 µA typ, 190 µA max | 45–55 % | [R25] |
| TI TM4C123 | PIOSC RC | 16 MHz | recalibrated ±1 %, only at the voltage and temperature of recalibration | factory calibration ±3 % over the range | 7-bit | 1 µs max (simulated) | — | — | [R26] |
| TI CC2652R | RCOSC_HF | 48 MHz | uncalibrated ±1 % typ; calibrated ±0.25 % typ against a crystal | — | yes | 5 µs typ | — | — | [R27] |
| TI MSPM0G3507 | SYSOSC with correction loop | 32 MHz | −0.60 % / +0.68 % at 25 °C | −40..125 °C: −0.80 % / +1.3 % with an ideal external resistor; −2.1 % / +1.6 % with the internal resistor | — | — | — | — | [R28] |
| TI MSP430FR2433 | REFO RC | 32768 Hz | −3.5 % / +3.5 %, −40..85 °C, 1.8–3.6 V | 0.01 %/°C typ; 1 %/V typ | — | 50 µs typ | 15 µA typ | 40 / 50 / 60 % (min / typ / max) | [R29] |
| Renesas RA2L1 | HOCO | 24–64 MHz | ±1 % at production test | — | 8-bit | 1.9 µs typ | — | — | [R30] |
| Silicon Labs CP2102N | internal oscillator | 48 MHz | 47.3–48.7 MHz over the full range | 45 ppm/°C typ; 0.02 %/V typ | — | — | — | — | [R31] |
| ADI (Maxim) MAX7375 | standalone silicon oscillator | 0.6–9.99 MHz | −2 % / +2 % at 3.0 V, 25 °C; −4 % / +4 % at 2.7–5.5 V, 25 °C | ±50 ppm/°C typ, ±325 ppm/°C max | none | — | 0.55–3.2 mA typ | 45 / 52 / 57 % (min / typ / max); 160 ps peak-to-peak typ at 8 MHz | [R32] |

The comparisons below apply to the proposed 16 MHz tier.

- **Clock output (R2, R8).** ST's internal HSI16 matches the 16 MHz nominal
  frequency and specifies 45–55 % duty [R25]. R8 proposes 48–52 %. The
  20 fF load and per-cycle high and low thresholds are tests of this macro.
- **Standby (R10).** The 1.8 V SiTime SiT8008B in standby (`ST` low)
  shuts down its internal circuits and weakly pulls the output low. Table 1
  gives 0.2 µA typical at 25 °C and 1.3 µA maximum over rated conditions
  for the 1.8 V supply option. Table 12 of the same revision lists 0.6 µA
  typical for 1.8 V standby [R35]. R10 proposes a 200 nA ceiling at G_ref
  (1.80 V, 25 °C), with the rail on and a 20 fF load. The packaged MEMS
  oscillator gives a powered-standby comparison. The SKY130 macro still
  needs its own stopped-core, output-low measurements (Section 7.3).
- **Trim (R3, R4).** ST's ordinary steps reach 0.4 % maximum, with a
  backward step of about 6 % typical at a segment boundary [R25]. R3's
  proposed advantage is monotone tuning with a 0.5 % maximum step even
  across boundaries. Microchip's PIC18F25K22 specifies trim codes −32 to
  +31 [R36]. Those endpoints specify neither MHz nor corner margin. The
  survey provides no direct public comparison for R4's 12.0–20.64 MHz
  reference span, which comes from the passive spread in Section 2.3.
- **Calibration and drift (R5, R6).** R5 proposes ±0.5 % at the calibration
  point. TI specifies ±1 % at the point of recalibration [R26]. R6 proposes
  ±2.5 % with that one code held across the sweep. TI specifies ±3 % with
  factory calibration [R26]. The MSPM0G3507 gives −2.1 % / +1.6 % using
  its internal resistor [R28].
- **Startup (R7).** The proposed 2.0 µs limit ends with the first complete
  cycle within ±5 % of the final frequency at valid output levels, whose
  successors also meet both through the observation horizon (Section 7.2). ST gives separate maxima of
  1.2 µs for startup and 5 µs for stabilisation [R25].
- **Power and area (R9, R12).** At 1.8 V the 120 µA ceiling permits
  216 µW, 3.6× the 60 µW Yun and Rhee measured at 16 MHz in 130 nm
  [R22]. R12 budgets 0.025 mm² for the complete laid-out macro. The
  paper's 0.048 mm² figure covers active area, so it cannot establish
  a like-for-like footprint advantage.
- **Jitter (R11).** The 0.1 % RMS period-jitter limit is 1000 ppm at
  G_ref for this general-purpose clock. Lu and Liao report 7.66 ps RMS at
  8.2 MHz, about 63 ppm [R12]. The proposed limit is about 16× that
  published fraction. G_vt jitter is reported as characterization.

## 4. Target specification

Grids used in the "Graded on" column are defined in Section 6.2. All bounds
apply to the post-layout extracted netlist at signoff; schematic-stage results
are reported as such and are not a claim.

| # | Parameter | Target | Stretch | Graded on | Basis | Status |
|---|---|---|---|---|---|---|
| R1 | Supply and temperature range | `VDD` 1.8 V ± 10 % (1.62–1.98 V), −40..125 °C | — | every row | README; sky130 1.8 V core domain | proposed |
| R2 | Nominal calibrated output frequency on `CLK_OUT`, 20 fF load | 16.0 MHz nominal, 15.92–16.08 MHz inclusive (R5) | 32.0 MHz nominal, 31.92–32.08 MHz inclusive (R5) | G_cal for frequency at `code_opt`. Separately grade high and low levels at G_cal and G_vt (Section 7.1); Section 6.2 for full-range level coverage | README; 16 MHz ships in [R25], [R26], [R22] | proposed |
| R3 | Trim word and step | `TRIM[N-1:0]`, strictly monotone in the design-declared direction (Section 6.3); adjacent-code step at most 80 kHz (0.5 % of 16 MHz) at every code | same monotonicity; at most 80 kHz (0.25 % of 32 MHz) at every code | G_cal and dies (6.5) | README; ST ordinary steps are 0.3 % typical, with backward steps at segment boundaries [R25] | proposed |
| R4 | Trim coverage, no clipping | on every process corner the calibration code satisfies `0 < code_opt < 2^N - 1`; at the reference point the reachable set spans at least 12.0–20.64 MHz | reference span of at least 24.0–41.28 MHz and at least 10 unused codes at each end on every corner | G_cal and dies (6.5) | Reference spans derived from Section 2.3; code margins checked in Section 6.3 | proposed |
| R5 | Calibration accuracy, one-point trim | `abs(f(code_opt) / f_nom - 1)` at most 0.5 % at 25 °C, 1.80 V, on every process corner | at most 0.25 % | G_cal and dies (6.5) | Issue #1; quantisation 0.25 % (0.125 % stretch), Section 4.1 | proposed |
| R6 | Held-code frequency accuracy (`f` is the reciprocal of the mean steady-state period, Section 7.1) | with `code_opt` held, `abs(f / f_nom - 1)` at most 2.5 % over the R1 temperature and supply range | at most 1.2 % | G_vt and dies (6.5) for sampled results, Section 6.2 for full-range coverage, Section 11 for model limits | README; total held-code error vs. TI factory ±3 % [R26]; ST reports initial error, temperature drift (−2 % / +1.5 %) and supply drift separately [R25]; [R28] −2.1 % / +1.6 % with its internal resistor (−0.8 % / +1.3 % assumes an ideal external resistor); Section 5 | proposed |
| R7 | Startup time | at most 2.0 µs from `EN` rising (after at least 10 µs low, from every disabled state) to the end of the first sustained qualifying cycle (Section 7.2) | at most 0.8 µs | G_vt for sampled results; Section 6.2 for full-range coverage | README; [R25] startup 0.8 µs typ / 1.2 µs max, stabilisation 3 µs typ / 5 µs max; [R26] 1 µs max (simulated), [R17] sub-1 µs at 32 MHz | proposed |
| R8 | Output duty cycle | 48–52 % in every complete steady-state cycle at 50 % `VDD`, 20 fF load | 49–51 % per cycle | G_vt for sampled results; Section 6.2 for full-range coverage | README; divide-by-2 or symmetric core; [R25] 45–55 %, [R32] 45–57 % | proposed |
| R9 | Active supply current | at most 120 µA at the reference point, `EN` = 1, `code_opt`, 20 fF load | at most 60 µA | G_ref | README; [R25] 155 µA typ; 216 µW at 1.80 V, 25 °C is 13.5 µW/MHz against 60 µW at 16 MHz (3.75 µW/MHz) [R22] and 2.8 µW/MHz [R21] | proposed |
| R10 | Standby supply current and state | With `EN` held low at G_ref, stop the timing core, hold `CLK_OUT` below 0.1·`VDD` at every instant from 10 µs after disable and draw at most 200 nA mean in every 1 µs window starting 10 µs or later (Section 7.3) | at most 50 nA under the same conditions | G_ref | README budget and averaging convention in Section 7.3. Powered-standby comparison in Section 3.3 [R35] | proposed |
| R11 | RMS period jitter | at most 0.1 % of the measured mean period (62.5 ps at 16 MHz), including modeled device noise outside the simulated band (Section 7.4) | at most 0.04 % (12.5 ps at 32 MHz) | G_ref; characterize G_vt and report its worst point | Engineering choice; published 63–390 ppm, including 160 ps (168 ppm) at 1.05 MHz [R16]; [R12], [R9], [R24]; transient-noise simulation target at G_ref (Section 7.4) | proposed |
| R12 | Area | at most 0.025 mm² (25 000 µm²), composed bounding box of the DRC-clean, LVS-matched layout | at most 0.015 mm² | layout | README; published active area 0.007–0.048 mm² (0.048 mm² at 16 MHz [R22]), Section 3.1 | proposed |
| R13 | Area-Eff | `bbox_tightness` = 1.0, dead margin at most 10 µm on any edge, largest empty region at most 20 % of the bounding box, and an `economy-review` verdict of `pass` on that layout | Target checks plus utilization at least 0.30 once the review supports that floor | layout | Fleet AREA-EFF convention (Section 9). Numerical limits are an engineering choice | proposed |

The README draft table and this table carry the same target and stretch numbers
for the rows both have. R4, R5, R11 and R13 are new here; the README table keeps
no row for them.

### 4.1 Trim arithmetic

The optional 32 MHz stretch configuration drives the same loaded `CLK_OUT`
interface. Document its netlist configuration and any divider setting, then
calibrate and measure it independently at 32 MHz. A 32 MHz internal core
feeding a 16 MHz output is evidence for the 16 MHz tier. Each tier uses its
own `f_nom` for R3–R6 and its own saved code per process corner.

- **Reference span.** The proposed endpoints are 75 % and 129 % of the
  tier's `f_nom`, a span of 8.64 MHz for Target or 17.28 MHz for Stretch.
  At most 80 kHz per step takes at least 108 or 216 intervals, respectively
  (109 or 217 codes including both endpoints).
- **Word length.** R3 and R4 require at least 7 bits for the target tier and
  8 bits for the stretch tier. At the maximum step, 128 codes span 63.5 % of
  `f_nom` (127 × 0.5 %) and 256 codes span 63.75 % (255 × 0.25 %).
- **Quantisation.** Where adjacent codes bracket a frequency, the nearest
  step with an 80 kHz limit is within 40 kHz (0.25 % at 16 MHz, 0.125 % at
  32 MHz). R5 allows a measured residual of up to 80 kHz at either tier.
- **Margin.** Rounding the 100 µm MIM slow-corner estimate from +28.4 % to
  +29 % leaves about 0.47 % of nominal frequency in that RC-only example,
  short of a full 0.5 % step and before accounting for comparator delay.
  Report the frequency headroom and unused codes at both ends of each
  corner's sweep (Section 6.4). The measured code margin determines whether
  R4 passes on that corner.

## 5. Post-trim error budget

For a fixed corner or die, hold the tier's calibrated code and divider setting.
Write `f(T,V)` for its loaded output frequency and use the **same** denominator
`f_nom` (16 or 32 MHz) for all three signed contributions. The following
identity includes the temperature dependence of the supply response.

```
(f(T,V) − f_nom) / f_nom = (f(25 °C,1.80 V) − f_nom) / f_nom
                        + (f(T,1.80 V) − f(25 °C,1.80 V)) / f_nom
                        + (f(T,V) − f(T,1.80 V)) / f_nom
```

Budget the absolute value of each term. Bound the second over temperature
and the third over **every temperature and supply** in R1, including interior
extrema. The sum of the bounds covers their worst-case combination. The drift
allocations are engineering assumptions pending measured attribution. R6 still
grades the total held-code error independently under Sections 6 and 7.

| Contributor | Target tier | Stretch tier | Note |
|---|---|---|---|
| Residual at the trim point (R5) | 0.50 % | 0.25 % | the calibration bound, already including quantisation |
| Temperature drift, −40..125 °C, after a one-point trim | 1.50 % | 0.70 % | the hot drift of the fixed-C, inverse-R example in Section 2.4 is about 4× the target tier's allocation |
| Supply drift, 1.62–1.98 V | 0.30 % | 0.25 % | precedents: [R25] −0.1 % / +0.05 %, [R10] ±0.3 % over the same supply range |
| **Sum** | **2.30 %** of 2.5 % | **1.20 %** of 1.2 % | 0.20 % unallocated at target |

MIM temperature drift contributes to the temperature term and can also change
the supply response. The models provide no coefficient to bound it. The
unallocated 0.20 % at Target supplies no evidence for such a bound. As an
illustration, not a measurement: at fixed R, a 50 ppm/°C capacitance
coefficient changes C by 0.5 % from 25 °C to 125 °C. The term is an open
uncertainty on R6. The same drift can consume startup and duty margins
when the ramp times change relative to the switching delays (Section 11).

Comparator delay contributes to each increment in which it changes. With `T_core = A + B`,
where `A` is the time outside comparator propagation and `d = B / T_core`
is the delay share, the first-order frequency change for small perturbations is

```
df/f  =  -(1 - d) · dA/A  -  d · dB/B
```

Here `A` includes the traversal from each actual starting voltage and any
other nonoverlapping time outside the two comparator delays. It may itself
depend on delay. `T_core` is the period of the core's charge-discharge cycle and `B`
is the sum of the comparator propagation delays in one core period
(both polarities counted separately when their delays differ; `2·t_comp` only
when they are equal). A 32 MHz core divided by two to 16 MHz with two 1 ns
comparator delays has `d = 2 ns / 31.25 ns = 6.4 %`; dividing by the 62.5 ns output
period would report 3.2 %. The harness record states `T_core` and the divide
ratio next to `d`.

For fixed `A` and divider ratio, use the finite change when budgeting
delay. Given the baseline share `d` and a delay multiplier `k = B_new/B`,
the new period is `T_core · [1 + d·(k - 1)]`. The exact fractional frequency
change relative to the baseline frequency `f_base` is `1/[1 + d·(k - 1)] - 1`.
Multiply by `f_base/f_nom` to express the increment on the budget denominator.
Starting at nominal, doubling a 2 % delay share gives a
−1.96 % frequency shift, more than either tier's temperature allowance.
When `A` also changes, use the ratio of the full periods and record
the per-point delay share (Section 6.3).

## 6. Calibration protocol and joint corner matrix

### 6.1 Process corners

A process corner `p = (mos, r, c)` takes `mos` from {tt, ss, ff, sf, fs} and
`r` and `c` independently from {min, nom, max}. At the Section 2 pin,
`libs.tech/combined/sky130.lib.spice` provides 24 named sections for the 45
corners. Check the actual `.lib` header and its three parameter includes before
using a selector. The library's introductory comment also lists `sf_lh`,
which has no section at this pin.

| Passive axes (R, C) | Named selectors | Corners to compose |
|---|---|---|
| Both nominal | The MOS name alone (`tt`, `ss`, `ff`, `sf`, `fs`) | None |
| Both at extremes | For `tt`, use `ll`, `lh`, `hl` or `hh` (R first, then C). For the other MOS corners, prefix the pair with the MOS name and an underscore, e.g. `ss_ll`. This gives 19 sections. | `(sf, min, max)` |
| Exactly one nominal | None | All four passive pairs at each of the five MOS corners (20) |

For each of the 21 composed corners, copy the body of the named nominal-passive
section for the requested MOS into a bench-local library section. Keep its
switches, `continuous/parameters_fet_<mos>.spice`, shared model includes,
`corners/<mos>.spice` and `corners/<mos>/specialized_cells.spice`. Select
`continuous/parameters_res_<r>.spice` and `continuous/parameters_cap_<c>.spice`
independently, using the filename suffixes `low`, `nom` and `high` for min,
nom and max. Resolve include paths against the pinned `libs.tech/combined/`.

- For `(sf, min, max)`, the three parameter files end in `fet_sf.spice`,
  `res_low.spice` and `cap_high.spice`. Use `rescap/res_low__cap_high.spice`
  and `rescap/res_low__cap_high__lin.spice` for the two legacy includes,
  as in the named `lh` section.
- For a single nominal axis, keep the template's `rescap/res_typical__cap_typical.spice`
  and `rescap/res_typical__cap_typical__lin.spice`. The PDK supplies no legacy
  pair with just one nominal axis. This recipe varies the continuous poly
  resistor and MIM models used here. If a design relies on a legacy device
  for the swept R or C, its corner needs separate model evidence.

Before accepting evidence from any composed `(mos, r, c)`, compare its
resolved include list with the pinned MOS template. Only the R, C and
legacy `rescap` substitutions specified above may differ. In particular
verify the FET parameters, shared FET models and both MOS corner paths.
Run Appendix A deck A on that section and its named references with the
same geometry, biases, temperature and solver settings. Compare both
resistances with `(mos, r, r)`, both capacitances with `(mos, c, c)`,
and both drain-current magnitudes with the named nominal-passive `mos`
section. Require each reading to agree within 0.1 % of its reference
(comparison tolerance at this pin). Reject the composition if either the
include check or any probe fails.

For `(sf, min, max)`, the passive references are `sf_ll` for xhrpoly
(2751.064 Ω) and uhrpoly (3023.319 Ω), and `sf_hh` for both MIMs
(22.4094 pF each). The composed and named SF probes give 52.399 µA NMOS
and 5.217 µA PMOS. The named `lh` section reproduces all four passive
readings with TT transistors, which give 32.744 µA and 11.342 µA
respectively (NC-21).

### 6.2 Grids

| Grid | Definition | Points |
|---|---|---|
| G_ref | tt, r nom, c nom, 25 °C, 1.80 V, 20 fF load, `code_opt` for the tier | 1 |
| G_cal | every process corner at 25 °C, 1.80 V | 45 |
| G_vt | every process corner at −40, 0, 25, 85, 125 °C and 1.62, 1.80, 1.98 V, `code_opt` held | 675 |

The five temperatures sample the quadratic resistor drift (Section 2.4).
A pass at all 675 points establishes R6, R7 and R8 **on the sampled grid
only**. The R2 output-level results on G_vt have the same sampled-grid
qualification as the R8 level checks. For full-range coverage, bound the
behavior inside every temperature–supply cell as well as on its boundaries,
for each claimed process corner and, for R6 yield, each claimed passing die. In particular:

- R6 needs a bound on the largest absolute held-code frequency error.
- R7 needs evidence of sustained qualifying startup throughout the cell,
  including freedom from non-start and stalls, and an upper bound on the
  startup time under the Section 7.2 definition.
- R8 needs evidence of valid oscillation and output levels throughout the
  cell and lower and upper bounds on the duty of every graded cycle.

For example, if the relevant metric has justified upper bounds on its
absolute temperature and supply slopes throughout a cell, add each slope
bound times half its axis spacing to the largest upper bound at the four
vertices (for a lower bound, subtract from the smallest lower bound).
Use the measurement bounds of Sections 7.1 and 7.2 at those vertices.
For startup and per-cycle duty, justify any assumptions of continuity and the absence of changes in
clock state or cycle behavior on which those bounds depend. A bound on
frequency alone does not establish startup or duty coverage. Subdivide and
measure more points if the bounds exceed the available margins, keeping the
original calibration code at each added point. Slopes inferred only from
adjacent samples cannot exclude an interior extremum (NC-20). Record the
bounding evidence, worst cell and margin for each row. Include the
Section 11 MIM drift bounds in the R6 error, R7 startup and R8 duty and
level margins wherever the implemented circuit is sensitive. Until that
evidence supports a row over every cell, label its results as sampled-grid
only and keep its full-range signoff open. Apply the same qualification
to R6 die yield.

The sampled-grid grade requires every G_vt point. The selectors
`ll`, `tt`, `hh`, `ss` and `ff` (logical corners tt/min/min,
tt/nom/nom, tt/max/max, ss/nom/nom, ff/nom/nom) make a smoke set only. The
README's "all 45 PVT corners" (five MOS corners at three temperatures and three
supplies) is the MOS-only grid. G_vt replaces it for rows graded on the VT sweep.

### 6.3 Protocol

The mechanics are on `main` as `sim/harness/trim.py`, `vtsweep.py` and
`waveform.py`, with the draft numbers in `targets.py`. This section states what
they must show; the gaps between the two are listed in Section 11.

1. **Code sweep.** For the claimed tier and its output configuration, at
   25 °C and 1.80 V, measure `f(code)` at every one of the
   `2^N` codes on every process corner. Declare one direction for the tier's
   design before the sweeps: `s = +1` for increasing frequency or `s = -1`
   for decreasing frequency. R3 requires `s · (f(code+1) - f(code)) > 0`
   and `abs(f(code+1) - f(code)) <= 80 kHz` for every adjacent pair, including
   segment boundaries, on every corner and every die. Record the declared
   and observed directions and largest absolute adjacent step. Apply the
   pairwise solver check in Section 7.1 before accepting R3. The existing
   harness infers a direction separately from each sweep; a strict sweep in
   the opposite direction still fails R3 (NC-8).
2. **One-point trim.** `code_opt(p)` is the code whose measured frequency is
   closest to the tier's `f_nom`, with ties taken at the lower code. R5
   passes if the absolute residual is at most 0.5 % at 16 MHz or 0.25 % at
   32 MHz. For R4, the reference sweep (tt with nominal passives) must reach
   a minimum of at most 12.0 MHz and a maximum of at least 20.64 MHz for
   Target, or at most 24.0 MHz and at least 41.28 MHz for Stretch. At every
   process corner, Target requires `0 < code_opt < 2^N - 1`, and Stretch
   requires `10 <= code_opt <= 2^N - 1 - 10`. An end code is a trim clip
   (`TRIM_CLIP`, the harness's `clipped` flag) even when the end code lands
   within the R5 residual limit. Resolve the nearest code and endpoint
   decisions using the bounded frequencies of Section 7.1 before saving the code.
3. **Code held, sweep.** With `code_opt(p)` fixed, measure `f` at every G_vt
   point of that corner. Compare the recorded code to the saved code before
   grading frequency. Any mismatch invalidates the sweep, even if the two
   codes give the same measured frequency at that point (NC-4). Grade R6 on these
   points and R8 on each steady cycle, with the coverage qualification in
   Section 6.2. Use the saved code at both solver settings for each point
   (Section 7.1). Each point
   records `f`, its signed error, minimum and maximum cycle duty, the
   worst high and low levels from Section 7.1, active current and both
   comparator delays with their summed core-period share
   `d` (Section 5). For both phases probe the actual ramp start
   voltage, trip crossing, comparator decision and switch or reset event on
   the same netlist. Use the chosen topology's ramp law with those voltages
   to predict each traversal. Add the measured delays and any distinct
   switch or reset intervals once, accounting for overlap. Compare the sum
   with the independently measured like-edge period before the divider.
   Record both totals, component times and residual. Require agreement
   within 0.05 % of the measured mean core period at both solver settings
   (Section 7.1, engineering choice). A failed timing check leaves the
   point's R6 evidence incomplete. Grade frequency on the loaded output.
4. **Startup.** At every G_vt point, with `code_opt(p)` held, run the startup
   bench of Section 7.2 (R7), including its disabled-state coverage.

Not allowed under any row: re-optimising the code at a temperature or supply
point (a different, laxer claim); trimming at a temperature other than 25 °C;
reporting a re-trimmed sweep as a held-code sweep.

Passes from steps 1–4 are **deterministic corner passes**. R6–R8 passes are
sampled-grid results until the corresponding Section 6.2 coverage is
established. The 45 process corners omit local device mismatch, including
random mismatch-induced comparator offset. Systematic shifts in comparator
trip voltage are part of the measured corner behavior. Signoff of R3–R6
also needs the local mismatch and process variation in the die campaign of
Section 6.5.

### 6.4 Record fields

Record the logical `(mos, r, c)` and the library file and section actually
loaded. For a composed corner, also record the PDK template section and the
ordered list of resolved component files, including the FET, R and C
parameter files, both MOS corner paths and both legacy `rescap` files.
Use paths relative to the pinned PDK. Save the deck A probe readings,
their named references and the differences for all six comparisons.

Record the tier, output configuration, `f_nom`, PDK revision, simulator
version, netlist hash, solver settings and netlist basis (schematic or
extracted). For each code sweep, including the reference sweep, record the
minimum and maximum frequencies and the endpoint code for each frequency.
Keep each code's frequency interval, its distance interval from nominal and
the comparison that selects the winning code. Report the bounded headrooms
`f_nom - f_min` and `f_max - f_nom` in hertz, the largest adjacent
step, the numerical bounds on each adjacent step (Section 7.1), strict monotonicity,
declared and observed directions, `code_opt`, its
residual, and the unused code counts `code_opt` and `2^N - 1 - code_opt` at
the two code ends. Record the
Section 6.3 step 3 measurements with frequency and signed error intervals
at each held-code point. Retain the crossing and level bounds used for
duty and startup, the limiting cycles, startup time interval and row verdicts.
Record the disabled-state list with its demonstrations and startup runs
(Section 7.2) and the standby event list and runs (Section 7.3).
Record the coverage qualification separately for R6, R7 and R8 (Section 6.2)
and flag all 1.98 V simulations with the pinned models as extrapolated per
Section 11.

### 6.5 Die campaign for accuracy signoff

R3–R6 require both the corner passes of Section 6.3 and a seeded Monte Carlo
campaign on the extracted netlist for each tier. Report the scope of R6
coverage per Section 6.2. The signoff conditions in Section 11 also apply.

- **A die** is one seeded draw of process variation at the documented sigmas
  plus local mismatch on every device that sets frequency: the trim elements
  and switches, the timing resistors and capacitors, and the comparator and its
  bias devices (offset and delay). Each global process parameter (for example,
  the sheet resistance of a resistor flavor or the MIM area coefficient) has
  one shared draw per die, applied to all instances governed by that parameter,
  including the trim elements. Preserve documented correlations between global
  parameters. Local mismatch is drawn per instance according to its model.
  All of a die's code and operating points use the same global and local draws.
  A readback of the drawn parameters and device values at each point shows this.
- **Variation is verified first.** Seeded probes show that each intended
  process and mismatch term changes between dies and follows its stated sigma.
  With local mismatch disabled, also read back the global process parameters
  at multiple instances of each affected device family, including differently
  sized trim elements. For each die the underlying sheet, area and other
  shared parameter draws must agree across those instances, irrespective of
  geometry. Re-enable local mismatch and verify its per-instance variation
  separately. A term the installed models leave inert (Section 2.5) is injected
  by the bench and verified the same way. A campaign with an unverified term
  or with independent per-instance draws of a global parameter is not graded
  (NC-10).
- **One calibration per die.** Sweep every code at 25 °C and 1.80 V, take
  `code_opt` as in Section 6.3 step 2, and hold it at all 15 temperature and
  supply points of Section 6.2. No die is re-trimmed.
- **A die passes the sampled grid** when it meets the R3 step and
  declared-direction bounds, the per-corner code condition of R4, and the
  R5 and sampled R6 bounds. For a full-range yield claim, a passing die
  must also meet the between-point R6 bound of Section 6.2. A die that
  does not oscillate or whose simulation does not converge counts as a failure.
- **Yield criterion** (engineering choice): the one-sided 95 % Clopper–Pearson
  lower bound on the fraction of passing dies is at least 99 %. With no failures
  this needs at least 299 dies. Declare the die count and seeds before the run;
  do not drop seeds or add dies after seeing results.

Record the seeds, die count, failures by row, the lower bound and the variation
probes. The model-coverage limits of Section 11 apply to these results too.

## 7. Measurement definitions

### 7.1 Waveform extraction and solver convergence

Crossings follow `sim/harness/waveform.py`; the grading window below does not
use its suffix selection.
R8 uses the same crossings to grade each cycle. Startup and jitter use the
independent references and windows in Sections 7.2 and 7.4.

- A **crossing** is where `CLK_OUT` passes `VDD / 2`, located by linear
  interpolation between the bracketing samples. A **complete period** runs
  from one rising crossing to the next; only crossings at or after the `EN`
  rising edge count.
- **Grading window.** Each running-frequency bench declares its transient
  stop time `H` before the run, at least 21 µs after the `EN` rising 50 %
  crossing (engineering choice). The window is [5 µs, `H`] after that crossing.
  The **steady-state cycles** named in this specification are every complete
  period contained in it. The waveform does not choose the window: no suffix is
  selected and no cycle is dropped. A trace that ends before `H` is incomplete,
  and any data captured after `H` is graded too.
- **Steadiness check.** Every steady-state cycle's frequency (its reciprocal)
  must lie within ±5 % of the window's mean frequency, taken as the reciprocal
  of the mean period. The band is on frequency, not period: a period of
  59.45 ns against a 62.5 ns mean is 5.1 % fast in frequency and outside the
  band, though only 4.9 % short in period. The longest qualifying period is
  `T_max = 1/(0.95·f_mean)`, where `f_mean` is this window's mean frequency.
  Also check both window boundaries. Measure from the window start to its
  first rising crossing and from its last rising crossing to the window end.
  Either gap exceeding `T_max`, or any complete cycle outside the band, fails
  the running-clock check for every row that uses it. A partial cycle within
  the deadline is allowed. Record both gaps and the deadline at each solver
  setting (NC-12, NC-25).
- **Frequency** is the reciprocal of the mean steady-state period. For each
  complete steady-state period from rise `r_i` to rise `r_(i+1)`, require
  one falling crossing `q_i` between them. Its **duty cycle** is
  `(q_i - r_i) / (r_(i+1) - r_i)`. At each G_vt point grade every such
  cycle in the noise-free frequency trace, with at least 64 cycles. Record
  the count, minimum and maximum. A confirmed missing or extra edge or a
  cycle outside the inclusive R8 bounds fails. An uncertain edge count
  leaves the check unresolved. The harness's ratio of
  total high time to total time can be reported as a mean.
- **Valid clock levels (R2 and R8).** In each complete graded cycle on
  the 20 fF load, take the maximum of `CLK_OUT` between the rise and fall
  and the minimum between that fall and the next rise. Require the maximum
  to reach at least 0.9·`VDD` and the minimum to reach at most 0.1·`VDD`,
  using the supply at that point (the logic levels used in Section 7.3).
  Apply this check to every steady-state cycle used for frequency or duty,
  including the calibrated output at G_cal and every held-code G_vt point
  in either tier. Record the lowest cycle high and highest cycle low, in
  volts, with their cycle indices. A single missed level fails the clock
  check at that point for both rows, even with ideal crossing times. Keep
  the failed cycle in the record (NC-12).

Two requirements sit above the harness defaults. A frequency-graded record
holds at least 64 steady-state periods, so its grading window is long
enough to average a 62.5 ns period. And the record shows solver convergence:
in the sibling `gf180-rcosc`, one tightened-settings rerun of one corner moved
a relaxation oscillator's mean period from 20.7811 to 20.7036 ns (−0.37 %) and
its high-pulse width from 1.97441 to 1.93643 ns (−1.92 %) [R33]. The period
shift is comparable to the bounds here. Tighten `reltol` tenfold and halve
the maximum timestep. Require less than 0.05 % change in mean period
relative to the preceding run. Also check the following decisions at both
settings, using the same load, stimulus, observation horizon and process
corner or seeded die.

**Numerical uncertainty.** Two solver settings can share an error. For
the refined trace, bound the true times of the relevant rising and falling
crossings, including `EN`. Account for transient-solution, threshold and
interpolation error. For example, enclose the continuous voltage between
samples and establish a minimum slew through the threshold. Verify the
edge count, order and window membership, including uncertainty in the window
origin, or cover all plausible cases. For `n` complete periods over a measured
span `L`, let `e` be the sum of the absolute error bounds on the first and
last crossing times. If `e < L`, the frequency lies in `[n/(L+e), n/(L-e)]`. Derive such an interval
for **each** code at calibration and **each** point at the saved code.

Record the two runs' estimates and decisions and the independent justification
for the refined bounds. Pass a check only if both settings pass and the whole
enclosure satisfies it. A stable violation supported by an enclosure wholly
outside the allowed range fails. A missing bound, a straddling interval or
a changed verdict leaves the check unresolved until further refinement.
Apply this rule also to the per-cycle frequency band and both edge deadlines
using the bounded mean frequency. Keep every graded cycle in the record.

- **Calibration and held-code frequency (R2/R4/R5/R6).** For each code
  take the minimum and maximum distance from `f_nom` over its frequency
  interval (the minimum is zero if the interval contains nominal). Accept a
  winner only if both runs select it and every admissible set of frequencies
  selects it under the lower-code tie rule. For independent distance
  intervals it suffices that its upper distance is strictly below the lower
  distance of every smaller code and at most the lower distance of every
  larger code. Overlap that could change the winner requires tighter bounds,
  even if both estimates select the same code. Apply R4's two unused-code
  counts to the resolved winner. On the reference sweep use the declared,
  verified trim direction to identify the low and high endpoints. The upper
  frequency bound at the low end must be at or below the tier's lower span
  limit and the lower bound at the high end at or above its upper span limit.
  Grade the winner's entire frequency interval against R2/R5. Grade each
  held-code interval against R6, including on each die (NC-28).
- **Duty and levels (R2/R8).** Match cycles by rising edge after enable.
  At each G_vt point bound both the high duration `q_i − r_i` and period
  `r_(i+1) − r_i` from the crossing intervals. Divide the high-time lower
  bound by the period upper bound and the high-time upper bound by the
  positive period lower bound to enclose duty. The whole interval must lie
  within the tier's limits on every cycle. At every required level check,
  enclose the high-phase maximum and low-phase minimum given the uncertain
  edge times and voltage. A guaranteed high sample and low sample inside
  their respective phases suffice to prove attainment if their voltage
  bounds clear the inclusive thresholds. To establish a missed level,
  bound the extremum across the whole phase, including between samples.
  Record the limiting cycles and bounds on duty and each level (NC-29).

For R3, recompute every signed adjacent step `D = s·(f_next - f_code)`
from both code sweeps on the same corner or seeded die. At 16 MHz a 0.05 %
period change is about 8 kHz for **one** code.

For each code let `b` be the largest distance in hertz from its refined
frequency to either end of its justified interval. For the signed step use
`u` equal to the larger of (i) the sum of the two codes' `b` values and
(ii) the sum of their absolute frequency changes under refinement. This
covers either trim direction. Accept only when both settings pass and
the entire refined interval meets `D - u > 0` and `D + u <= 80000 Hz`.
A stable step with `D + u <= 0` or `D - u > 80000 Hz` fails R3. For a
missing bound, a changed verdict or an interval straddling a limit, refine
or improve the bound and recheck every pair that shares an affected code.
Record both steps, settings, `u` and verdict. An unresolved pair prevents
an R3 pass (NC-8).

### 7.2 Startup time

The bench drives `EN` with a 10 ns linear ramp from 0 to `VDD`, with `VDD` and
`TRIM` already stable, and starts from the true DC operating point with no
imposed initial condition on the timing capacitor: a design that needs one to
start fails R7. The disabled states beyond that operating point are covered
below. Time zero is the `EN` rising 50 % crossing. Observe through
20 µs after that crossing, with the same horizon at every G_vt point and tier.

Determine the final frequency independently of the startup cycles. Use complete
periods contained in the fixed windows [10, 15] µs and [15, 20] µs. Each must
contain at least 64 complete periods. Let `f_final` be the reciprocal of the
mean period in the second window. The first window's mean frequency must agree
with `f_final` within 0.1 % (engineering choice, a stationarity check finer
than either tier's calibration tolerance). Every period in these windows must
satisfy `abs((1/T_cycle)/f_final - 1) <= 0.05`. Use all complete periods in each
window, with no rejection of outliers or changes to the window boundaries.

R7 retains the harness's ±5 % frequency tolerance as an engineering choice for
arrival at the steady running frequency. This allows a transient error of up to
5 % about the point's eventual frequency during startup. R6 separately grades
the measured steady-state frequency's total error from `f_nom`. For comparison, ST specifies
both startup (1.2 µs max) and stabilisation (5 µs max) [R25]; its endpoints
and R7's completed-cycle criterion have different definitions.

A cycle **qualifies** when it satisfies
`abs((1/T_cycle)/f_final - 1) <= 0.05` and meets both output levels of
Section 7.1 on the 20 fF load (high at least 0.9·`VDD`, low at most
0.1·`VDD`). Search the periods from `EN` rising for the earliest cycle that
qualifies and whose subsequent complete periods through the 20 µs horizon all
qualify. Startup time is from the `EN` rising crossing to the end of that
cycle, since a cycle is known to qualify only once it completes. Use the fixed
`f_final` throughout this search. Crossings at `VDD`/2 alone do not end
startup: a partial swing can cross half supply at the final frequency before
the pin delivers a usable clock (NC-14). Record both window means, counts, the
final reference, the first sustained qualifying cycle's end time, and the last
disqualified cycle before it with its reason.

Apply Section 7.1 at both solver settings. In the refined run propagate
the crossing and level bounds through both reference windows, the 0.1 %
stationarity test, each cycle's frequency ratio and levels, and the deadline
at the horizon. For every trace consistent with those bounds, find the end
of its first sustained qualifying cycle and subtract its `EN` crossing time.
For a fixed end crossing `E` and enable crossing `A`, the elapsed time lies
in `[E_min − A_max, E_max − A_min]`. If the qualifying cycle can change,
enclose all possible completion times. A pass requires a sustained run in
every case and an upper elapsed-time bound at or below the tier limit.
A proven late start or non-start fails. Ambiguity that can change the grade
is unresolved even if the two estimated completion times agree (NC-29).

`NON-START` is a startup failure and fails the row: no `CLK_OUT` crossing after
the `EN` edge, insufficient periods in either final window, failure of the
stationarity check, no sustained qualifying run, or a stall. A qualifying
period is at most `T_max = 1/(0.95·f_final)` (65.8 ns at 16 MHz), so a longer
period inside a candidate run already disqualifies it. A stall is an overdue
edge at the end of the trace: the horizon minus the last rising crossing at or
before it exceeds `T_max` (NC-25). A trace ending before the horizon is
incomplete evidence and cannot pass R7. The startup checker needs the fixed
final reference, horizon and edge deadline added to the harness (Section 11).

**Disabled states.** A DC operating-point solve returns one equilibrium. A
disabled latch can have several, and a floating or slowly settling node can
hold a value set by its history. List every element of the implemented netlist
that can hold state with `EN` = 0: latches, flip-flops and divider bits,
dynamic or undriven nodes, timing capacitors, and bias or filter capacitors.
For each, give the values it can hold after at least 10 µs of `EN` low,
whether reached from power-up with `EN` low or by disabling at any instant
(the intervals and events of Section 7.3).

An element has a unique state when its connectivity and device biases show
that disable drives it to one value from any history, and a bound shows that
it settles within 10 µs. This must hold at every G_vt point. Agreement of DC
solves or of a few transients does not show it. For every element without
that demonstration, run the startup bench above from each reachable
combination of values, at every G_vt point, and apply the same criteria.
Setting a listed state as an initial condition is allowed for these runs
only; the operating-point run is still required. For a continuous value,
bound startup time over its whole reachable range: endpoint runs suffice only
with an argument that no interior value is slower or fails to start (NC-26).
Record the list, each demonstration or range, and every run. An element with
an unlisted or unbounded state leaves R7 unresolved.

### 7.3 Duty cycle and currents

Duty cycle is as defined in Section 7.1, with the 20 fF load on `CLK_OUT`.
Active current is the settled mean `VDD` current with `EN` = 1, established as
below. R10 bounds the mean `VDD` current over every 1 µs window starting
at least 10 µs after disable while `EN` remains low at G_ref.
Supply current is **positive when it flows from the `VDD` source into the
DUT**. The mean over a window is the net charge delivered into the DUT (the
time integral of that current, with sign, interpolated at the window bounds)
divided by the window's elapsed time, not the average of unevenly spaced
samples. An ngspice voltage source `Vdd vdd 0 1.8` reports `i(Vdd)` as
positive into its `+` terminal, so the DUT draw is `-i(Vdd)`; any other source
orientation must be converted to the same convention and recorded. Verify
the complete measurement path on the known loads in NC-15. A failed
polarity control invalidates the current evidence. With verified polarity,
a capacitor can return more charge to `VDD` than the other paths draw in
a finite standby window. For a negative mean, identify the return path
and reconcile the signed integral with the change in stored charge and
charge through the other paths. An unexplained sign leaves the current
grade unresolved. Apply the upper limit and numerical margins below to
the verified **signed** mean, including when it is negative.

**Settled active current (R9).** A steady frequency does not show that the
supply current has settled. From the first rising crossing at or after 10 µs
following `EN` rising, divide the trace into successive windows of a whole
number of complete periods, 160 at 16 MHz and 320 at 32 MHz (about 10 µs).
Take the charge-based mean `I_k` of each and use at least three windows.
Establish an upper bound `r` on the absolute difference between the latest
window mean and the periodic steady-state mean. Justify it from the circuit's
settling modes at that operating point, including slow bias and filter states.
For example, bound the mean contribution of each decaying mode over the latest
window using its amplitude and decay time. Sum the absolute bounds and include
any residual from the approximation. A verified periodic operating point can
also establish the steady-state mean if the enabled transient converges to
that solution and the bound includes the solution's numerical uncertainty.
Small changes between successive windows can occur even when a slow mode
still contributes substantial current (NC-16).

Require `r` to be at most 1.2 µA for Target or 0.6 µA for Stretch
(1 % of the corresponding limit, an engineering choice). Declare the longest
horizon before running. Extend the run by a window when the bound is missing
or exceeds the cap. At the declared horizon either condition leaves R9
unresolved. Record every `I_k`, the horizon, and `r` with its supporting evidence.

**Numerical check of the current integrals (R9/R10).** Run each R9 and R10
transient a second time with `reltol`, `abstol` and `chgtol` tightened tenfold
and the maximum step halved. Integrate the latest three R9 windows and the
standby window of each disable run over identical time bounds in both runs.
Record both means and their absolute difference
`dI = abs(I_refined - I_previous)` for the graded window.

Two solver settings can both miss the same narrow supply-current pulse.
Establish a separate, justified absolute error bound `q` (in coulombs) on
the refined window's net delivered charge, including transient solution and
integration errors. Identify supply-current paths and their shortest relevant
transients at that operating point, including switching and displacement
currents. Justify the actual time resolution of the solver and saved current
trace against those transients, and bound any remaining unresolved charge
over the entire window. For example, bound the current within each integration
interval from circuit-supported current and slew limits, including intervals
between pulses, and integrate the envelopes. Alternatively, use an
independent charge calculation with justified error bounds, including all
supply paths, the number of events and any returned charge. A pulse of
unknown shape can be covered by an upper bound on its area and repetition
count. Agreement of sampled integrals alone supplies no charge-error bound.
Record the transient time scales, step sizes and the derivation of `q` for
each graded window and disable run.

For a window of duration `D`, use `u = dI + q/D` as the numerical margin.
For R9, apply the settling test to the refined run and use
`I_refined + r + u` as the upper bound and `I_refined - r - u` as the lower
bound. For each measured R10 window, use `I_refined + u` and `I_refined - u`.
A pass requires the justified charge bound, `u` at most 1 % of the limit
and the upper bound at or below the limit. With justified bounds, a lower
bound above the limit fails. Otherwise refine again on the latest two
settings, improve the charge bound, or extend the R9 run within its declared
horizon if the settling bound limits the grade. Missing charge-resolution
evidence or an unresolved point prevents a pass even if the means agree
(NC-18).

The disabled state must also hold `CLK_OUT` low, because a capacitive load
stuck high draws no steady current. `EN` can fall at any instant, so the
standby transients, each from steady oscillation with the same 20 fF load,
cover every state the core and any divider can be in at disable. Both output
levels are not enough: with a divide-by-two output, one plateau spans a whole
core cycle.

Over one repeating period of the enabled reference waveform, which includes a
full output period and every divider state, list the switching events (every
comparator decision, latch or divider toggle, switch or reset action and
output edge, in all branches) and the intervals between them. Ramp `EN`
linearly from `VDD` to zero in 10 ns. Place its **falling 50 % crossing**
inside each open interval and at each event time on that enabled reference.
The ramp can span several events. For example, for events 2 ns apart, a
crossing 1 ns after the first exercises the intervening interval. Record the
scheduled offsets from the reference events and the observed core and divider
transitions during disable, including events the ramp shifts or suppresses.

On each side of an event, test offsets that exercise the different reachable
orders of inhibit, decision and switching, including races. Show how the
tested offsets bound the R10 current, output voltage and stopped-core
outcome across the full interval and its event boundaries. For example,
use the circuit's inhibit path and timing bounds to show where the order
can change, then exercise or bound each reachable outcome there. A run
may represent other offsets only with a circuit-based bound or a showing
of equivalent shutdown for all R10 checks. An uncovered range or ordering
leaves R10 unresolved (NC-27). Cover joint states of branches with unrelated
periods in the same way.

Include runs with the output verified high (`CLK_OUT >= 0.9·VDD`) and
low (`CLK_OUT <= 0.1·VDD`) immediately before the ramp starts. Record the
event list, interval or event, divider state, pre-ramp output voltage and
crossing time for each run, and the timing range each run covers.

In each run bound the maximum of `CLK_OUT` from 10 µs to 11 µs after that
crossing, including between saved samples and uncertainty in the crossing
time (Section 7.1). Its upper bound must be below 0.1·`VDD` (engineering
choice). A confirmed excursion to or above the threshold fails. An interval
that admits both outcomes leaves the voltage check unresolved. Measure
mean standby current over this first window. All runs must satisfy the R10
current and voltage limits at G_ref. A stuck-high, toggling or charge-retaining floating
output that exceeds the voltage limit fails R10 whatever the current (NC-7).
In every run identify the intended pull-down path and verify from its
connectivity and device biases that it can sink current. This distinguishes
a driven low from a floating load that discharges by leakage before 10 µs.

Verify that the timing core stops in **every** run. Before disable identify
a timing capacitor threshold crossing or a comparator/latch transition
upstream of any output gate or divider that witnesses each core cycle.
For a multiphase core cover all independently cycling branches. Demonstrate
that the probes see the enabled cycles and save their traces through disable
with enough time resolution to resolve those events. From 10 to 11 µs
require zero core switching events and verify the circuit state that
inhibits the next charge/discharge cycle (NC-11). A low pin and low supply
current alone give no evidence of a stopped core. Record event counts,
inhibit and pull-down states, maximum output voltage and mean current
for each disable run.

For sustained standby, bound the largest subsequent 1 µs mean from **all
reachable disabled states** at G_ref. Include stored charge and slow leakage
or bias paths, the initial states from power-up with `EN` low, and states
reachable by disabling during startup or steady operation. For power-up
with `EN` already low, start the 10 µs allowance when the reference supply
and trim are established. Show that the inhibit and low drive persist over
these states. For example, bound each path's signed current over the
reachable node-voltage ranges and integrate its upper envelope over any
1 µs window. Include numerical and model approximation errors in the bound.
A justified monotonic approach to a bounded DC value can simplify this
calculation. A late peak also counts, even if the DC value passes. Record
the state ranges, supporting circuit evidence and worst-case current bound.
R10 requires both the first-window check and this bound to pass. A
reachable window with a lower bound above the limit fails. An unbounded
tail leaves R10 unresolved (NC-30).

The output voltage limit covers the same states and lasts as long as the
block stays disabled. At G_ref bound `CLK_OUT` below 0.1·`VDD` at **every
instant** from 10 µs after disable (or after the reference supply and trim
are established), including between saved samples, over all reachable
disabled states. The first-window maximum and a current bound do not show
this: a slow leakage path can overpower an enabled pull-down while the
supply draw stays far below 200 nA. For example, show that the pin starts
below the limit and that, at a pin voltage of 0.1·`VDD`, the least current
the pull-down can sink over the reachable states exceeds the largest total
current that leakage and coupling can inject, including numerical and model
errors. A provable crossing at any later time fails R10. Missing or
unbounded tail evidence for the voltage leaves R10 unresolved (NC-32).
Record the bound, its state ranges and its supporting circuit evidence.

At every G_vt point record active current and
all standby runs as characterization, with R10 graded at G_ref alone.

### 7.4 RMS period jitter

Run transient noise at G_ref with the tier's calibrated code and grade R11
there. Use the same method at every point of G_vt with the saved code held.
Report the worst fractional RMS jitter on G_vt with its process corner,
supply and temperature as characterization. Mark the 1.98 V noise results
as extrapolated (Section 11).

The pinned combined PDK supplies no `TRNOISE` sources. Derive the stimulus
for each point from the model's thermal and flicker noise at that point's
process corner, supply, temperature and device biases, including the
comparator input pair, bias devices and resistors. Device biases move while the
core switches, so evaluate the noise along the large-signal cycle and modulate
each source with its instantaneous bias, or show that the stationary level used
is an upper bound over the cycle, including around each comparator decision.
Record the device-noise
basis, injection points, source spectral density and bandwidth, and the
`TRNOISE` amplitudes, sampling intervals, flicker parameters and seeds.
Verify each distinct stimulus in a linear test load. Its estimated spectral
density must agree with the stated density within 20 % over the stated
bandwidth before the result can be used. The density tolerance is a stimulus
qualification check; Section 7.4 grading also accounts for its effect on
the jitter.

Assign independent random streams to distinct device noise sources unless
the device model specifies a physical correlation. Record the mapping from
stream to device and injection terminal, and the model basis and expected
complex cross-spectrum for each correlated pair. For example, the two
input devices of a comparator require separate realizations of their local
noise even when they have identical spectra.

Test the injection channels **together** in separate linear loads, using
the oscillator bench's stream assignments, polarities and source scaling
at the same device biases. For bias-dependent sources repeat at the bias
points used to characterize their noise. Estimate the auto-spectra and
complex cross-spectra from synchronized records, averaging the spectral
products over independent realizations before normalizing. For each pair
with power in the same frequency bin, compare the measured complex
coherency `Sxy / sqrt(Sxx·Syy)` with the modeled value (zero for independent
sources). Use the same cross-spectrum convention for model and measurement.
Require the magnitude of the complex difference to be at most 0.20
(engineering choice) throughout the shared injection band. Declare the
frequency resolution, estimator, uncertainty method and seeds before running.
Report the worst bin and pair, number of independent averages and sampling
uncertainty. If that uncertainty straddles the limit, collect more independent
records under the sampling rule given below. An unresolved or failed pair
check prevents use of the jitter result, even if both individual densities
pass. NC-13 tests that rejection.

**Numerical uncertainty on the noise-on trace.** For each seed, timestep
and bandwidth, enclose the rising crossing times on that realization using
Section 7.1's method for bounding transient-solution, threshold and
interpolation errors. Establish edge count, order, window membership and
the gap checks below, or bound the grade over every admissible case. Agreement under step
halving and a quiet noise-free trace can both miss the same noise-induced
crossing shift (NC-31).

For example, let `[a_i, b_i]` enclose rise `i` for `n` consecutive complete
periods. Period `i` lies in `[a_(i+1) − b_i, b_(i+1) − a_i]`. The span
of all periods gives their mean interval `[m_lo, m_hi]`, where
`m_lo = (a_n − b_0)/n` and `m_hi = (b_n − a_0)/n`. Require a positive
lower bound on the mean before normalizing. Subtract `m_hi`
from each period's lower bound and `m_lo` from its upper bound to enclose
its deviation from the mean. Take the minimum and maximum absolute
deviation in each interval (minimum zero if it contains zero). The RMS
of the minima and the RMS of the maxima bound the jitter in time units.
Divide the former by `m_hi` and the latter by `m_lo` to bound fractional
RMS. This enclosure also covers adjacent periods that share a crossing.
Record the crossing bounds, their justification and both jitter intervals.

**In-band stimulus uncertainty.** For each realization at every graded
setting, bound the fractional RMS jitter due to the modeled in-band noise,
including the measured errors and estimation uncertainty of the joint
auto- and cross-spectra and their bias dependence. A stimulus within the
20 % spectral tolerances can still understate jitter. Justify an interval
`[L_in, U_in]` for the modeled in-band result under the declared
period-statistic protocol. Propagate the full numerical jitter interval
above through the stimulus correction. Include sampling uncertainty and
approximation error in the mapping from noise to period variation. For example, with a verified small-noise linear timing
response, propagate bounds on the joint spectral matrix through the timing
sensitivity for the finite observation window, with residuals from the
linear approximation and finite-window sampling uncertainty bounded.
An independently validated conservative upper jitter bound from a joint
stimulus envelope is also acceptable for a pass (use zero as the lower
bound when only the upper bound is justified). Its conservatism must be
justified for the circuit's timing response, including physical source
correlations. Merely increasing one source's
power does not establish that bound for a correlated or nonlinear response.

In the special case of a verified linear timing response, unchanged mean
period and a single contributing source (or a common power scale factor
for the entire joint spectrum), a realized-to-modeled power ratio `k`
scales RMS jitter by `sqrt(k)` for the same realization. If the ratio is
bounded by `0 < k_min <= k <= k_max` and the numerical fractional RMS
interval is `[L_num, U_num]`, the combined numerical and power-scale
bounds are `L_num/sqrt(k_max)` and `U_num/sqrt(k_min)`, before any
additional sampling or response uncertainty. For example, 61.2 ps at
81 % of the modeled power corresponds to 68 ps at modeled power, above
the nominal Target limit (NC-19). Record the raw jitter, stimulus
uncertainty, response evidence and modeled-stimulus bounds.

**Noise below and above the injected band.** R11 covers the modeled
device noise on both sides of the band at every graded setting. Bound the
contribution to the same mean-removed, finite-window period statistic.
For a verified linear timing response, integrate the joint source spectra
in both omitted regions weighted by the circuit's phase-dependent
sensitivity to period error. Include noise converted into timing error at
switching and comparator decisions, source correlations, and uncertainty
in the spectra and response. Document the integration limits and bound
any remaining tails. A nonlinear response needs a validated bound on the
change in the statistic when the omitted noise is included.

For example, if that change in fractional RMS is at most `E_out`,
including any change in the mean period, use
`J_lo = max(0, L_in − E_out)` and `J_hi = U_in + E_out`.
A tighter variance sum requires evidence that the cross term vanishes
or a bound on it for the statistic being graded. Record both tail
contributions and the resulting full-spectrum interval for each seed and
setting. An unbounded tail leaves the jitter grade unresolved, even if
successive bandwidth extensions agree (NC-24).

Define the observation duration `W = 256 µs` at both tiers (engineering
choice). This spans about 4096 periods at 16 MHz and 8192 at 32 MHz, including
slow period variation on a common time scale. The noise stimulus must represent
its stated spectrum down to at least `1/(10·W) = 390.625 Hz`, including flicker
noise. Use a stationary noise realization or a validated equivalent generator
with sufficient duration to resolve that lower edge. Verify the spectrum with
frequency resolution sufficient for that edge and establish the low-frequency
noise state before the observation window. Record the lower and upper band
edges and the generator duration.

A density match over a chosen band does not show that the band is wide enough.
Independently double the upper edge (shorten the `TRNOISE` sampling interval,
rescale its amplitude, and reduce the maximum step to match) and halve the
lower edge. Also extend both edges together. For each of the three
comparisons use the same realization in the common band for every device
channel, with the same phases, amplitudes and modeled cross-correlations.
For example, generate one wideband source record per stream and derive
each narrower input by selecting its frequency components on the same time
origin. Verify that the common-band components match at the generator
output when the sampling interval changes. A reused seed alone does not
establish this. Keep the same window and at least 2048 complete periods.

For **each predeclared seed and each extension** report the starting and
extended in-band fractional RMS and their paired relative change
`J_extended / J_start − 1`. Bound that change including numerical crossing
errors, stimulus calibration and paired sampling uncertainty. Account for
dependence between periods and between runs, for example by resampling
matched time blocks longer than the justified correlation time. Record the
uncertainty method and coverage. The interval for every pair must lie strictly inside (−10 %, +10 %). A
straddling interval or an unresolved denominator prevents convergence.
For a resolved violation widen the starting band and repeat all three
comparisons. For unresolved sampling uncertainty obtain more paired
evidence only as the sequentially valid rule below allows. Keep all seed results (NC-23).
Once all three comparisons pass, report the jointly extended band. Grade
the absolute R11 limit using the full-spectrum intervals at every compared
setting.

**Confidence and sampling rule.** A pass or a failure that relies on
sampling estimates needs a simultaneous confidence of at least 95 %
(engineering choice): the probability that any of the intervals used for
the decision misses its true value must be at most 0.05 in total. This
covers every sampling-based interval at every seed, setting and refinement,
including the joint spectral density and coherency checks, the in-band
stimulus bounds, sampled omitted-noise terms and all paired convergence
comparisons. A per-interval 95 % level does not meet it when several
intervals are used; allocate the 0.05 among them, for example by a
Bonferroni split. Deterministic numerical and model error bounds are added
on top and take no share. Before the first graded run declare the interval
method, the seeds and one of these sampling plans:

- a fixed plan, with the record count and length, that is evaluated once.
  Records are not added after its result is seen; or
- a sequentially valid rule, such as a confidence sequence or a declared
  error-spending schedule, whose 0.05 covers every look. For example,
  spending `0.05 / (k·(k+1))` at look `k = 1, 2, …` sums to 0.05.

A borderline result under a fixed plan is unresolved. Every look at the
same netlist, including a widened band, a finer setting and a restarted
campaign, draws on the same 0.05; dropping records or starting again does
not reset it. A changed netlist starts a new declaration. Record the
allocation, the number of looks and all records (NC-33).

The grading window is [5, 261] µs after the `EN` rising 50 % crossing.
Include every consecutive complete period contained in that interval (no band
filter; only the partial periods at the window boundaries are excluded). The
trace must extend through the window end. A gap longer than two nominal
periods between rising crossings, from the window start to the first rising
crossing, or from the last rising crossing to the window end, or fewer than
2048 complete periods, is flagged as loss of oscillation and fails the point.
Record the window times and period count. This finite-window definition fixes
the time scale of slow period variation included when the window mean is
removed.

R11 also requires a **stable verdict** under refinement; the 10 % convergence
allowances alone do not give one. At 16 MHz, 62 ps passes the 62.5 ps limit
and 64 ps fails it although they differ by only about 3 %. Compare the
verdict against the tier's fractional limit at the grading settings and at
each refinement of them: the maximum step halved, the upper band edge
doubled, the lower edge halved, and both edges extended together. At each
setting a pass requires `J_hi` at or below the limit; a failure requires
`J_lo` above the limit or an observed clock failure. Take the maximum
lower and upper bounds across the predeclared seeds, each using its own
mean period. An interval crossing the limit, or missing bounds, leaves
the jitter grade unresolved. All settings must have the same resolved
verdict. For disagreement or straddling bounds, refine the solver, bandwidth
or stimulus uncertainty as needed, take the finest settings as the new
grading settings and repeat every comparison. An unresolved result cannot
pass R11; a stable violation fails. Keep all settings and results,
including the straddling ones, in the record.

Apply the output-level check of Section 7.1 to every complete period in the
window on the noise-on trace, at every seed and setting. Half-supply crossings
alone do not show a usable pulse. A period that misses either level, or has no
single falling crossing, fails R11 at G_ref; on G_vt it is reported as a failed
point, not as a jitter value. Keep the period in the record and in the
statistics, and do not shorten or move the window (NC-17).

Use the RMS deviation of the included periods about their mean.
Report the RMS in picoseconds and as a fraction of the measured mean period.
The fractional limits of 0.1 % (Target) and 0.04 % (Stretch) correspond to
62.5 ps at 16 MHz and 12.5 ps at 32 MHz, respectively. Record cycle-to-cycle
jitter as the RMS of consecutive period differences without a bound. A
noise-free run on the same netlist and settings must show a period spread
below one tenth of the reported jitter. Halving the maximum step with the
same stimulus and seed must move the RMS jitter by less than 10 % [R33].

## 8. Negative controls

Each control must fail in the way stated before the corresponding row's
evidence is accepted. A control that passes proves the checker cannot see the
defect, and the evidence is invalid until it is fixed. Existing hermetic
tests under `sim/tests/` exercise end-code clips, non-starts and stalls,
mean duty asymmetry, and refusal of a re-trimmed sweep. The per-cycle duty
and other additional checks require the harness work listed in Section 11.

| Control | Injection | Required outcome |
|---|---|---|
| NC-1 trim-range clipping at the RC extremes | Compress the implemented bank's trim weights while keeping the full code domain. Start with ±10 % about `f_nom` at nominal passives. Measure all `2^N` codes on nominal, fast (`ll`) and slow (`hh`) passives with the same fault, `tt` MOS, 25 °C and 1.80 V. Verify strict monotonicity and the endpoint conditions below before grading | At `ll`, `calibrate` selects the lowest-frequency endpoint and flags `TRIM_CLIP`. At `hh` it selects the highest-frequency endpoint and flags `TRIM_CLIP`. The nominal sweep still calibrates at an interior code within R5 |
| NC-2 startup deadlock | Clamp the timing node(s) to a fixed voltage beyond the full trip-threshold range on one side, throughout the enabled observation horizon. Verify that the comparator cannot alternate its decisions and that the core cannot cycle, then observe `CLK_OUT` | `NON-START`; remove the clamp and require the unmodified design to pass R7 on the same bench |
| NC-3 duty-cycle asymmetry | Shift one output edge in the netlist to put a cycle outside the tier's duty bounds. Also feed the checker 64 equal periods alternating 40 % and 60 % high time | R8 fails in both cases. The synthetic trace reports 40 % minimum and 60 % maximum even though its mean is 50 % |
| NC-4 code-hold self-test | Measure one G_vt point of a held-code sweep at `code_opt + 1` and record that code. Also copy a passing synthetic sweep and change only the code at that point from the saved interior `code_opt` to `code_opt + 1`, keeping the frequency identical | The original synthetic sweep passes. The evaluator refuses both mismatched sweeps on code identity before grading R6 |
| NC-5 jitter noise floor | noise injection disabled | period spread below one tenth of the reported jitter |
| NC-6 late period excursion | Lengthen one period late in the fixed jitter window by more than 5 % | the period stays in the window and raises the reported RMS; no earlier period is discarded |
| NC-7 disabled output stuck high or floating | Force `CLK_OUT` to `VDD` with `EN` = 0 on a synthetic trace and by replacing the netlist's disabled low drive with a high drive. Separately disconnect the output driver and discharge path on disable, leaving the 20 fF load with verified charge retention through 11 µs. Exercise high-output and low-output disable runs of Section 7.3 with this fault | R10 fails on output level despite current within its limit; the high-start floating run fails even if the low-start run passes |
| NC-8 opposite trim direction | Take a passing full code sweep and reverse the order of its frequency samples for one corner or die, leaving the declared direction and other sweeps fixed | R3 fails on the reversed sweep even though its maximum step and strict monotonicity are preserved |
| NC-9 slow startup drift | In a synthetic trace, hold period frequency at `1.06·f_final` for the first 4 µs, then settle to `f_final` before 10 µs and sustain it through 20 µs | R7 fails the startup time limit; a mean that includes early periods cannot move the final reference toward the startup frequency |
| NC-10 uncorrelated global process variation | With local mismatch off, deliberately draw the same sheet parameter independently for two instances across dies, using its documented sigma for both | The Section 6.5 shared-draw probe rejects the campaign even if both instance populations pass the sigma check |
| NC-11 gated output with running core | In every disable run keep the timing loop enabled upstream of the output gate and clamp the loaded pin low. Replay the resulting core events with a synthetic in-limit standby current to isolate the core check | The enabled probe detects cycling before disable and the core check fails R10 during standby even when the pin and current pass |
| NC-12 reduced clock swing | In a passing 20 fF output trace, scale one steady-state cycle about half supply so its low and high are 0.49 and 0.51·`VDD`. Preserve the crossing times and leave the other cycles at full swing. Separately, in a trace running past 37 µs, lengthen one period near 32 µs from 62.5 to 75 ns with a 0.45 to 1.12 V swing at 1.80 V, followed by at least 64 clean periods | The modified cycle fails R2 and R8 despite nominal frequency and in-limit duty. The original trace passes the level check. The combined period and swing fault stays in the grading window and fails both rows |
| NC-13 duplicated device noise | In the joint linear-load test, feed two nominally independent comparator input-device sources the same realization, retaining their respective densities and gains. Repeat with independent streams | The duplicate passes the two auto-spectrum checks but gives unit-magnitude coherency in their common band. The pair check rejects the R11 stimulus. The independent pair must pass with the same estimator |
| NC-14 delayed full swing | In a synthetic 20 fF output trace at `f_nom`, swing the output between 0.49 and 0.51·`VDD` for the first 4 µs after `EN` rising, then reach full swing for the rest of the 20 µs horizon, keeping the `VDD`/2 crossing times uniform throughout | R7 fails the startup time limit: the reported startup time is the end of the first full-level cycle, after 4 µs, even though every earlier cycle is in the frequency band. The same trace at full swing throughout passes |
| NC-15 supply-current polarity and over-limit load | Run the R9 and R10 current checkers, with the bench's supply source and probe, on a known linear load from `VDD` to ground: 12 kΩ at 1.80 V (150 µA) for R9 and 1 MΩ (1.8 µA) for R10 | Each reports a positive mean draw equal to `VDD`/R and fails its row. Feeding the checker the sign-reversed current must be refused, not passed |
| NC-16 supply current still rising | Use a full-swing 16 MHz clock on 20 fF with a rising crossing at 10 µs. Draw `150 µA − 60 µA · exp(−t / 15 µs)` and, separately, `121 µA − 2 µA · exp(−t / 1 ms)` from `VDD`, with `t` from `EN` rising. Derive each settling bound from its analytic window mean | Both stay unresolved at 40 µs. For the 1 ms tail, the 30–40 µs mean is 119.069 µA and the remaining change is 1.931 µA, above the 1.2 µA cap. With numerically resolved integrals, the 15 µs fixture fails by 80 µs and the 1 ms fixture fails by 2 ms |
| NC-17 low pulse in the jitter trace | On a passing noise-on trace, or a synthetic one with in-limit jitter, lower one pulse's peak to 1.12 V at 1.80 V while preserving its half-supply crossings | R11 fails on output level with RMS jitter, period count and gaps unchanged |
| NC-18 under-resolved current pulses | Draw `115 µA + 220 µA · exp(100 · (cos(2π · 16 MHz · t) − 1))` (mean about 123.8 µA) and start from a 6.25 ns maximum step. Also draw `115 µA + 400 µA · exp(400 · (cos(2π · 16 MHz · (t − 12 ns)) − 1))` (mean about 123.0 µA); exercise the two initially agreeing, in-limit integrals described below. For the standby current checker, scale that second current by 1/600 (true mean about 205 nA) | Neither checker passes on agreement of under-resolved integrals. Both fail when the full charge is resolved with a justified error bound |
| NC-19 understated noise stimulus | Use a synthetic linear timing response with 62.5 ns mean period, one contributing source, and 68 ps RMS period jitter at modeled power. Scale the source amplitude by 0.9, leaving the mean unchanged, and verify its 81 % power ratio | The raw 61.2 ps RMS passes the nominal limit and the density passes the 20 % check, but the modeled-stimulus grade fails at 68 ps when the scale is known. With insufficient stimulus bounds, the grade cannot pass |
| NC-20 interior startup and duty excursion | Use synthetic per-point metrics with a valid full-swing clock at every sampled temperature: duty `50 + 3·exp(-((T − 55)/7)^2)` percent and sustained startup time `1 + 2·exp(-((T − 55)/7)^2)` µs, independent of supply and process (`T` in °C) | Target R7 and R8 pass at all grid points, but at 55 °C startup takes 3 µs and duty is 53 %. Report only sampled-grid passes; a full-range bound must expose the violation |
| NC-21 wrong MOS, correct passives | Present named `lh` as composed `(sf, min, max)` at the Section 2 pin. Run deck A on the substitution and on the valid composition with their Section 6.1 references | All four passive readings agree. The TT include paths and MOS current pair reject the substitution. The valid SF composition passes all six comparisons and the include check |
| NC-22 MIM temperature drift | Use a synthetic network with normalized capacitance `c = C(T)/C(25 °C)`, sustained startup `1.998c` µs, high time `30c + 2.49375` ns and period `55c + 7.5` ns. Keep the clock full-swing and the code fixed. Increase `c` from 1 to 1.005 at the hot point | Startup rises to 2.008 µs and duty rises from 51.990 % to 52.0012 %. Both Target rows fail over this range even though the fixed-C model passes |
| NC-23 paired bandwidth change | At a fixed 62.5 ns mean period, supply exact matched-seed RMS pairs (starting, widened) of (60, 50) ps for A and (50, 60) ps for B | Both band maxima are 60 ps. The paired changes of −16.7 % and +20.0 % each fail the bandwidth check |
| NC-24 excluded noise power | Use an analytic one-pole period-noise spectrum with variance through upper edge `B` proportional to `atan(B/fc)`, integrated from zero. Fix the mean at 62.5 ns and normalize to 54 ps RMS at `2fc`. Use exact in-band calibration | RMS at `4fc` and `8fc` is 59.09 and 61.72 ps. Each increase is below 10 %. The exact integral to infinity gives 64.32 ps and fails Target. With the tail bound withheld the result must stay unresolved |
| NC-25 overdue rising crossing | Use full-swing 16 MHz, 50 % duty fixtures on 20 fF. Put the last rise 100 ns before the R7 horizon (20 µs) and, in a separate trace, 100 ns before the running-clock horizon (21 µs). Fall normally and stay low. Repeat each with a valid 50 ns trailing gap. Also exercise the 5 µs running-window start with a first rise 100 ns or 50 ns after it. Keep every complete period inside the graded window in band and the opposite boundary in limit. In the R7 fixtures, meet the startup time and level criteria up to the last rise | The deadline is 65.79 ns. The 100 ns trailing gap gives `NON-START` for R7 and fails the running-clock check at its own horizon. The 100 ns leading gap also fails the running-clock check. The 50 ns partial cycles pass their respective checks |
| NC-26 hidden disabled state | Give the netlist, or a behavioral model of it, a disabled latch with two equilibria: the DC operating point selects the one that starts, and the other cannot start | R7 fails in the run from the other state. A record holding only the operating-point run for this unforced latch is unresolved |
| NC-27 state-dependent inhibit | In a divide-by-two fixture place the comparator decision and switch 2 ns apart on the enabled reference. Let the core keep running only for a falling `EN` 50 % crossing strictly between those events. Use 10 ns ramps with crossings before, at, between and after the events. Separately withhold the intervening interval's evidence | The crossing at the midpoint exposes the running core and fails R10 even when both adjacent event runs and both output levels pass elsewhere. Omitting the interval leaves coverage unresolved |
| NC-28 shared frequency error | Give both estimates as 16.399 MHz at a held-code Target point, with a justified interval [16.398, 16.401] MHz. Repeat with a resolved interval [16.40010, 16.40014] MHz and both estimates inside it. Exercise the calibration boundaries below separately | The first R6 grade is unresolved. The second fails, including when the recorded code matches the saved code |
| NC-29 shared edge and level errors | Sample the near-limit duty and startup fixtures below with and without their edge breakpoints. Separately bound a cycle high by [0.899, 0.901]·`VDD`, with its low in limit, then bound a low by [0.099, 0.101]·`VDD` with its high in limit | With straddling bounds the duty, startup or affected level grade stays unresolved. Resolving the late edge or late startup fails R8 or R7 respectively. Tightening the high bound wholly below 0.9·`VDD` or the low bound wholly above 0.1·`VDD` fails the level check |
| NC-30 rising standby current | Hold the core stopped and output driven low at G_ref. Draw `220 − 40·exp(−t / 100 µs)` nA after disable. Integrate the analytic current and separately withhold the later-state evidence | The 10–11 µs mean of 183.99 nA passes that window. The 100–101 µs mean of 205.36 nA fails R10 Target. With only the first window the grade is unresolved |
| NC-31 shared noise-on timing error | Use 4096 full-swing periods with even rises exactly at `5 µs + i·62.5 ns` for even index `i`. For odd indices both timesteps estimate a rise 60 ps after the same uniform grid, with the true offset bounded in [60, 63] ps. Use an exact window origin, uniform noise-free periods, exact stimulus and zero tails to isolate numerical error | Both point estimates give 60 ps RMS. The mean is exactly 62.5 ns and the enclosed RMS is [60, 63] ps, so Target is unresolved. Resolve every odd offset to 63 ps at both settings and Target fails. With exact 60 ps offsets it passes |
| NC-32 late output rise | At 1.80 V load the disabled pin with 20 fF, a 6 GΩ leakage path to `VDD` and a persistent 2 GΩ pull-down. Add a strong reset for the first 1 µs after disable. Start both high and low. Separately withhold the later-state voltage evidence | The 10–11 µs maximum is about 0.128 V and the supply path draws at most 0.3 nA, so both first-window checks pass. The pin crosses 0.180 V at about 16.32 µs and fails R10. With only the first window the grade is unresolved |
| NC-33 bench-chosen confidence | Give a paired bandwidth change estimated at +8.0 % with a known Gaussian standard error of 1.1 percentage points. Take it as one of the three comparisons for one seed. Separately add records after that result under a fixed plan | The central 90 % interval, [6.19 %, 9.81 %], clears +10 % but does not qualify. The 95 % interval, [5.84 %, 10.16 %], and any stricter simultaneous one leave convergence unresolved. The added records are rejected |

For NC-1 record the two endpoint codes and frequencies at each corner.
Require `min(f(0), f(2^N-1)) > f_nom` at `ll`,
`max(f(0), f(2^N-1)) < f_nom` at `hh`, and endpoints on opposite sides
of `f_nom` at nominal passives. The RC-only estimates in Section 2.3 do
not establish these inequalities for a real bank with comparator delay.
If a precondition is missing, the injection is inconclusive. Adjust the
fault and repeat all three sweeps before using the clip detector's verdict.

For NC-7 also repeat the disconnected-driver case with leakage sufficient
to bring the high-start pin below 0.1·`VDD` before 10 µs. The missing
pull-down path must still fail R10 even if both voltage traces pass.

For NC-8 also test shared numerical bias with synthetic adjacent rising-code
frequencies. Give both solver settings the same 79.9 kHz step and enclose
the true step in [79.7, 80.1] kHz. Repeat with a 0.1 kHz step enclosed in
[−0.1, 0.3] kHz. Both pairs remain unresolved despite zero change under
refinement. With exact frequencies giving 80.1 kHz or −0.1 kHz respectively,
the checker must fail the corresponding limit.

For NC-15 also exercise charge return with the polarity-verified R10 probe.
Use an 18 MΩ load at 1.80 V and a 1 pF capacitor between `VDD` and a
bench-driven node. Ramp that node from 0 to 0.4 V during the 10–11 µs
window and hold it constant otherwise. The load draws 0.10 pC while the
capacitor returns 0.40 pC to the rail. The signed mean is −300 nA, within
the Target upper limit. Every later 1 µs mean is at most the 100 nA load
draw. Isolate the current check with the core stopped and the output
driven low. The checker must accept this fixture with resolved charge
bounds and still reject the sign-reversed resistor control.

For NC-18, the second active-current fixture is periodic with zero settling
error. Use a 16 MHz full-swing clock driving 20 fF from an independent
source, with 0.5 ns rise and fall times and 30.75 ns high plateau. At
1.80 V, run to 41 µs and average the signed supply draw over
30.00025–40.00025 µs (160 periods). Start with maximum steps 6.25 ns
and 3.125 ns and tighten `reltol`, `abstol` and `chgtol` from
`1e-3`, `1e-12` and `1e-14` tenfold on the second run. The two
under-resolved means can be about 115.0 and 115.6 µA despite the true
mean of about 123.0 µA. Exercise the acceptance checker with that pair
even on a simulator whose adaptive steps happen to resolve the pulse.
Use an independent integral of the analytic load over a whole number of
periods as the charge reference, and refine the actual trace until the
derived bounds support the failure. For the scaled standby fixture,
integrate over the 1 µs standby window (16 whole periods) with the
core-state and output checks isolated in their passing states. Exercise
the same initially agreeing, in-limit pair scaled by 1/600 (about 191.667
and 192.670 nA). The charge-resolution requirement leaves that pair
unresolved.

For NC-28, give codes 0 and 1 bounded distances from nominal of [19, 21]
and [20, 22] kHz, with all other codes farther away. Even if both point
estimates select code 1, the winner and its Target code margin are unresolved.
With both distances exactly 20 kHz, select code 0 and flag the clip. In
separate Target sweeps give the reference low endpoint [11.999, 12.001] MHz,
the high endpoint [20.639, 20.641] MHz, or the resolved winner a frequency
of [16.079, 16.081] MHz. Keep the other conditions of the decision in limit.
Each straddling interval leaves its respective R4 endpoint or R2/R5
calibration verdict unresolved.

For NC-29 use a synthetic 16 MHz clock with 40 ps linear edges centered on
the true crossings. Sample at 64 and 128 points per period. For duty, set
the first rise one period plus 0.1 coarse sample steps after time zero and
the true duty to 52.100 %. For startup, set the enable crossing at 0.84
coarse steps, the first rise 1937.6 ns later, and sustain full-swing 50 %
duty through the horizon. The first qualifying cycle ends 2000.100 ns after
enable. Both uniform grids can return an in-limit value in each fixture.
Both duty estimates are 51.5625 %. Startup measures 1999.668 and
1999.912 ns. Including the exact linear breakpoints resolves each violation.

NC-1 to NC-3 are the three the issue requires. NC-4 to NC-33 exercise the
additional protocol, startup, output-level, current, noise, standby,
model and die-campaign checks.

## 9. Area and area efficiency

R12 is the composed bounding box of the top-level layout, taken from a
DRC-clean, LVS-matched GDSII. For R13, use that same footprint and count the
SKY130A drawing layers for diffusion, taps, poly, local interconnect and
Metal 1 through Metal 5 (`met5.drawing` is `72/20`). A boundary can define
the footprint. Boundary and blanket well layers contribute no content area.

```sh
klt economy "$gds" --top "$top" --format json \
  --content-layers 65/20,65/44,66/20,67/20,68/20,69/20,70/20,71/20,72/20 \
  --area-eff-require-bbox-tightness --area-eff-max-dead-margin-um 10 \
  --area-eff-max-empty-region-fraction 0.2
```

Read `bbox_tightness`, `dead_margins` and `largest_empty_region_fraction`
under `area_eff.checks`. Each must report `pass`. The command can exit zero
with failing geometry checks.
Target also requires an `economy-review` verdict of `pass` on the same GDSII
and top cell. Record the GDSII hash, cell, layer set, geometry report and
review verdict with its rationale for the spacing used for matching, guard
rings and isolation. Passing the three geometry checks with a missing or
stale review leaves R13 unresolved. A failing review fails R13. Stretch
inherits all Target checks. Its additional 0.30 utilization floor applies
once the economy review supports it using this block's layout evidence. [Fleet Area-Eff convention](https://github.com/2AMLogic/klayout-tools/blob/72e40ba8e020582b7e8ed837c87b6a79dff230b3/docs/design-evidence-tiers.md#L1015-L1041)

## 10. What this specification does not decide

- Topology, and which temperature-compensation, chopping or delay-cancellation
  technique to use.
- The trim word length beyond the minimum of Section 4.1, and the code-to-
  frequency direction.
- The resistor flavor or flavors for the timing network.

## 11. Risks and open items

| Item | Why it matters | Disposition |
|---|---|---|
| Deck B xhrpoly with fixed C and `f ∝ 1/R` gives −5.78 % / +2.78 % frequency drift | This timing assumption alone exceeds R6 | Measure the implemented topology with its code held under Section 6 and compare its total error with R6 |
| Comparator delay is unquantified | Delay and its effect on the next ramp can change the hot-side period | Section 6.3 step 3 requires the delay share and phase-time check |
| Harness gaps against this specification | `sim/harness/` has trim calibration, the held-code sweep and waveform extractors. It still needs adjacent trim-step error bounds and direction checks, corner composition with MOS and passive reference probes, core phase-time probes, frequency intervals for nearest-code selection, calibration, endpoints and held-code grades, correlated die checks, fixed-reference startup with bounded cycle qualification, completion time and edge deadline, disabled-state startup coverage, per-cycle duty and logic-level checks with crossing-time and voltage bounds, signed charge-based supply current with settling, charge-resolution and refinement checks, a fixed running-clock window with a rising-edge deadline at both boundaries, output-level checks on the noise-on trace, standby output and core-state checks across disable offsets and event races, sustained current bounds over reachable disabled states, fixed-window jitter with noise-on crossing-time error propagated to the fractional RMS and its verdict, paired bandwidth checks, bounds on in-band and omitted device noise, and joint cross-spectrum checks | Each is follow-up harness work. Evidence against the corresponding row requires its checks |
| uhrpoly temperature coefficient is inert in ngspice (Section 2.5) | A composite-resistor design cannot be verified | Open; to be raised against the model or simulator before such a design is chosen |
| Process Monte Carlo omits the resistor sheet and MIM area variation in ngspice (Section 2.5) | The residual geometry variation cannot stand in for those terms | Open; a campaign must inject the documented sigmas and prove them with a control |
| MIM has no temperature coefficient in the model or the documentation | A change in ramp time can alter frequency, the first qualifying cycle and the relative high and low durations | Open uncertainty on R6, R7 and R8. Apply the signoff rule below |
| uhrpoly e-test limits are TBD [R1] | Its spread rests on model corner files | Carry this limitation into any trim-bank sizing that uses uhrpoly (Section 2.3) |
| `VDD` = 1.98 V is 30 mV above the documented 1.95 V range for the 1.8 V FET models [R1] | Pinned-model results at 1.98 V are extrapolations | Keep the point in the sweep and apply the signoff rule below |
| Layout parasitics | `gf180-rcosc` reads 27–32 % slower extracted than schematic [R34] | Bounds apply to the extracted netlist (Section 4) |
| Die campaign | Section 6.5 sets its acceptance terms; no bench exists | R3–R6 signoff stays open until it runs |
| Hot-temperature standby, full-range shutdown time, live `TRIM` changes | R10 sets the standby deadline at 10 µs at G_ref only (Section 7.3) | These broader guarantees are deferred |

For 1.98 V signoff, use independently validated device models covering the
actual terminal biases, temperatures and MOS process corners, and rerun the
affected rows on the extracted netlist. Foundry-qualified models or models
validated against independent silicon device characterization can supply
that coverage. Alternatively, use independent block-level silicon
measurements at 1.98 V with the saved trim codes, covering the required
temperature range and bounding the applicable MOS and passive spreads.
Document the coverage and measurement or model uncertainty for EE review.
Until that evidence supports the affected bounds, 1.98 V signoff is open.

For full-range R6, R7 and R8, bound the change in the implemented MIM
capacitances relative to the 25 °C trim point over −40..125 °C using
foundry characterization or independent silicon measurements. Include its
uncertainty. With the saved code held, propagate that range through each
Section 6.2 cell. Add the adverse frequency shift to the R6 error bound.
For R7 verify sustained startup and bound the latest qualifying cycle.
For R8 bound duty in both directions and check both loaded output levels
over the capacitance range (NC-22). A row can also use a topology-specific
demonstration that its metric and qualifying conditions are insensitive to
the drift. Report the resulting margin for each row. Where evidence is
missing, identify the model's fixed-C assumption and leave that row's
full-range signoff open.

## 12. References

Paper metadata is from OpenAlex records; quoted figures are from abstracts.
Datasheets [R25]–[R32] were fetched on 2026-12-19. Two were read through
Internet Archive snapshots. Datasheets [R35] and [R36] were read on 2026-12-22.

- [R1] SkyWater SKY130 PDK documentation, Device Details:
  https://skywater-pdk.readthedocs.io/en/main/rules/device-details.html
- [R2] `google/skywater-pdk-libs-sky130_fd_pr`: https://github.com/google/skywater-pdk-libs-sky130_fd_pr
- [R3] `RTimothyEdwards/open_pdks`: https://github.com/RTimothyEdwards/open_pdks
- [R4] Sundaresan, Allen, Ayazi, "Process and Temperature Compensation in a
  7-MHz CMOS Clock Oscillator", IEEE JSSC 41(2), 2006. https://doi.org/10.1109/JSSC.2005.863149
- [R5] Sadeghi, Sharif-Bakhtiar, Mirabbasi, "A 0.007-mm² 108-ppm/°C 1-MHz
  Relaxation Oscillator for High-Temperature Applications up to 180 °C in
  0.13-µm CMOS", IEEE TCAS-I 60(7), 2013. https://doi.org/10.1109/TCSI.2012.2226500
- [R6] Hsiao, "A 32.4 ppm/°C 3.2–1.6 V self-chopped relaxation oscillator with
  adaptive supply generation", IEEE Symp. VLSI Circuits, 2012. https://doi.org/10.1109/VLSIC.2012.6243766
- [R7] Wang, Goh, Liu, "A 12.77-MHz 31 ppm/°C On-Chip RC Relaxation Oscillator
  With Digital Compensation Technique", IEEE TCAS-I 63(11), 2016. https://doi.org/10.1109/TCSI.2016.2593705
- [R8] Tsai, Lu, "A 51.3-MHz 21.8-ppm/°C CMOS Relaxation Oscillator With
  Temperature Compensation", IEEE TCAS-II 64(5), 2016. https://doi.org/10.1109/TCSII.2016.2581825
- [R9] Mikulić, Schatzberger, Barić, "A 1-MHz Relaxation Oscillator Core
  Employing a Self-Compensating Chopped Comparator Pair", IEEE TCAS-I 66(5),
  2019. https://doi.org/10.1109/TCSI.2019.2895288
- [R10] Mikulić, Schatzberger, Barić, "Self-Referenced 32-kHz Rotating
  Capacitor Relaxation Oscillator with Chopped Comparator Offset-Voltage
  Cancellation", MIPRO, 2021. https://doi.org/10.23919/MIPRO52101.2021.9597000
- [R11] Tokunaga, Sakiyama, Dosho, "An over 20,000 quality factor on-chip
  relaxation oscillator using Power Averaging Feedback with a Chopped
  Amplifier", IEEE Symp. VLSI Circuits, 2010. https://doi.org/10.1109/VLSIC.2010.5560332
- [R12] Lu, Liao, "A Low-Power, Differential Relaxation Oscillator With the
  Self-Threshold-Tracking and Swing-Boosting Techniques in 0.18-µm CMOS",
  IEEE JSSC 54(2), 2018. https://doi.org/10.1109/JSSC.2018.2877927
- [R13] Chang, Adiono, Salman, Liu, "An On-Chip Relaxation Oscillator With
  Comparator Delay Compensation", IEEE TVLSI 27(4), 2018. https://doi.org/10.1109/TVLSI.2018.2882376
- [R14] Chang, Liu, "A 13.4-MHz Relaxation Oscillator With Temperature
  Compensation", IEEE TVLSI 27(7), 2019. https://doi.org/10.1109/TVLSI.2019.2908204
- [R15] Jiang, Wang, Mercier, Hall, "A 0.4-V 0.93-nW/kHz Relaxation Oscillator
  Exploiting Comparator Temperature-Dependent Delay to Achieve 94-ppm/°C
  Stability", IEEE JSSC 53(10), 2018. https://doi.org/10.1109/JSSC.2018.2859834
- [R16] Liu et al., "A 2.5 ppm/°C 1.05-MHz Relaxation Oscillator With Dynamic
  Frequency-Error Compensation and Fast Start-Up Time", IEEE JSSC 54(7),
  2019. https://doi.org/10.1109/JSSC.2019.2911208
- [R17] Asano, Hirose, Miyoshi, "A Sub-1-µs Start-Up Time, Fully-Integrated
  32-MHz Relaxation Oscillator for Low-Power Intermittent Systems", IEICE Trans.
  Electron. E101-C(3), 2018. https://doi.org/10.1587/TRANELE.E101.C.161
- [R18] Tokairin et al., "A 280 nW, 100 kHz, 1-cycle start-up time, on-chip
  CMOS relaxation oscillator employing a feedforward period control scheme",
  IEEE Symp. VLSI Circuits, 2012. https://doi.org/10.1109/VLSIC.2012.6243767
- [R19] Xia et al., "A 870 ppm/V 53 ppm/°C 7 MHz Non-Trimmed RC Relaxation
  Oscillator Using Mixed-Signal Compensation Loop From −40 °C to 165 °C",
  IEEE TCAS-I 72(9), 2025. https://doi.org/10.1109/TCSI.2024.3521928
- [R20] Li, Xia, Feng, Cao, "An 8.5 MHz 42 ppm/°C Relaxation Oscillator With
  Charge-Pump Delay Cancellation and Digital Chopping Demodulation", IEEE
  Solid-State Circuits Letters, 2025. https://doi.org/10.1109/LSSC.2025.3615833
- [R21] Sun et al., "A 50-MHz 7.8 ppm/°C Relaxation Oscillator Using Comparator
  Offset and Delay Cancellation Techniques", IEEE EDSSC, 2026. https://doi.org/10.1109/EDSSC70455.2026.11736618
- [R22] Yun, Rhee, "A Fully Integrated 16-MHz Voltage-Mode Relaxation Oscillator
  With Current Calibration for Temperature Compensation", IEEE TCAS-II 73(4),
  2026. https://doi.org/10.1109/TCSII.2026.3661186
- [R23] Shao et al., "A High-Precision Reference-Free Relaxation Oscillator With
  Supply-Tracking Switching Threshold", IEEE TVLSI 34(7), 2026. https://doi.org/10.1109/TVLSI.2026.3682877
- [R24] Loo et al., "A 0.5-V Ultra-Low Voltage Relaxation Oscillator With
  Identical Asymmetric Swing-Boosted RC Network and Feedback-Based Amplifier
  Achieving 390-ppm RMS Period Jitter for Self-Powered Devices", IEEE TCAS-I
  73(3), 2025. https://doi.org/10.1109/TCSI.2025.3604129
- [R25] STMicroelectronics, STM32G031x4/x6/x8 datasheet DS12992 Rev 4, Table 41
  "HSI16 oscillator characteristics". https://www.st.com/resource/en/datasheet/stm32g031g8.pdf
- [R26] Texas Instruments, TM4C123GH6PM datasheet SPMS376E, Table 24-15 "PIOSC
  Clock Characteristics", p. 1375. https://www.ti.com/lit/ds/symlink/tm4c123gh6pm.pdf
- [R27] Texas Instruments, CC2652R datasheet SWRS207J, section 8.14.3.2. https://www.ti.com/lit/ds/symlink/cc2652r.pdf
- [R28] Texas Instruments, MSPM0G3507 datasheet SLASEX6C, section 7.9.1. https://www.ti.com/lit/ds/symlink/mspm0g3507.pdf
- [R29] Texas Instruments, MSP430FR2433 datasheet SLASE59F, Table 5-7. https://www.ti.com/lit/ds/symlink/msp430fr2433.pdf
- [R30] Renesas, RA2L1 Group datasheet R01DS0385EJ0170, Table 2.21. https://www.renesas.com/us/en/document/dst/ra2l1-group-datasheet
- [R31] Silicon Labs, CP2102N datasheet Rev. 1.5, Table 3.5. https://www.silabs.com/documents/public/data-sheets/cp2102n-datasheet.pdf
  (read via https://web.archive.org/web/20260611153951/https://www.silabs.com/documents/public/data-sheets/cp2102n-datasheet.pdf)
- [R32] Analog Devices, MAX7375 datasheet 19-3060 Rev 4. https://www.analog.com/media/en/technical-documentation/data-sheets/max7375.pdf
  (read via https://web.archive.org/web/20251209134736/https://www.analog.com/media/en/technical-documentation/data-sheets/max7375.pdf)
- [R33] `2AMLogic/gf180-rcosc`, decision record 0025, on solver-artifact period
  spread. https://github.com/2AMLogic/gf180-rcosc/blob/main/spec/decision-records/0025-clock-pulse-width-informational.md
  Original default-versus-tight measurement table:
  https://github.com/2AMLogic/gf180-rcosc/blob/3ec00905c/sim/waveform/results/20261106T044600Z/README.md
- [R34] `2AMLogic/gf180-rcosc`, README status block, on the schematic-to-extracted
  frequency shift. https://github.com/2AMLogic/gf180-rcosc
- [R35] SiTime, SiT8008B Low Power Programmable Oscillator, rev. 1.08,
  Tables 1 and 12 (1.8 V standby current), p. 9 (standby operation).
  https://www.sitime.com/datasheet/SiT8008
- [R36] Microchip, PIC18(L)F2X/4XK22 Data Sheet DS40001412G, §2.6.1.1
  and register 2-3 (`OSCTUNE`).
  https://ww1.microchip.com/downloads/en/DeviceDoc/40001412G.pdf

## Appendix A. Probe decks

These four decks support the timing-device survey in Sections 2.2, 2.4
and 2.5. The original passive probes and decks B–C were run on 2026-12-19
with ngspice-47.1. Deck A including the MOS probes was run on 2026-12-22
with ngspice-47 on all 24 named sections and 21 compositions of Section 6.1.
Deck D's seeded results are recorded below. Replace `PDK` with the absolute path to
the installed `sky130A` directory at the pinned revision.

**Deck A, corner values at 25 °C.** Select the named section for `CORNER`,
or supply the bench-local library and section from Section 6.1. For the
10 µm MIM readings in Section 2.2, set `w=10 l=10` on both capacitors.
The MOS probes tie each body to its source and set both gate and drain
0.9 V from the source in the conducting polarity.

```
* A: passive values and 1.8 V MOS operating points
.lib PDK/libs.tech/combined/sky130.lib.spice CORNER
Vg g 0 0.9
Vdn dn 0 0.9
Vdp dp 0 0.9
Vsp sp 0 1.8
Xn dn g 0 0 sky130_fd_pr__nfet_01v8 w=1 l=0.15
Xp dp g sp sp sky130_fd_pr__pfet_01v8 w=1 l=0.15
Vd 2 0 dc 0.5
Xxh 2 3 0 sky130_fd_pr__res_high_po w=5.73 l=55.73
Xuh 4 2 sub sky130_fd_pr__res_xhigh_po w=5.73 l=10
Xc1 5 0 sky130_fd_pr__cap_mim_m3_1 w=100 l=100
Xc2 6 0 sky130_fd_pr__cap_mim_m3_2 w=100 l=100
Vc 5 0 ac 1
Vd2 6 0 ac 1
Vm 3 0 0
Vu 4 0 0
Vs sub 0 0
.temp 25
.control
op
let rx = 0.5/abs(i(vm))
let ru = 0.5/abs(i(vu))
print rx ru abs(i(vdn)) abs(i(vdp))
ac dec 10 1e6 1.1e6
let cx1 = -imag(i(vc))/(2*pi*frequency)
let cx2 = -imag(i(vd2))/(2*pi*frequency)
print cx1[0] cx2[0]
quit
.endc
.end
```

**Deck B, resistance against temperature** (replace `TEMP_C` with −40, −20, 0,
25 or 125):

```
* B: xhrpoly and uhrpoly resistance against temperature, tt section
.lib PDK/libs.tech/combined/sky130.lib.spice tt
V2 2 0 dc 0.5
Xxh 2 3 0 sky130_fd_pr__res_high_po w=5.73 l=55.73
Xuh 4 2 sub sky130_fd_pr__res_xhigh_po w=5.73 l=10
Vm 3 0 0
Vu 4 0 0
Vs sub 0 0
.temp TEMP_C
.control
op
let rx = 0.5/abs(i(vm))
let ru = 0.5/abs(i(vu))
print rx ru
quit
.endc
.end
```

**Deck C, model temperature coefficient on an expression resistor** (replace
`TEMP_C` with 25, then 125; only the first two currents fall to 0.909 mA):

```
* C: tc1 on numeric, constant-expression and voltage-expression resistors
.model ma r tc1=1e-3 tc2=0 tnom=25
V1 1 0 1
V2 2 0 1
V3 3 0 1
Ra 1 0 1k ma
Rb 2 0 ma r = {1k}
Rc 3 0 ma r = {1k*(1+0*v(3))}
.temp TEMP_C
.control
op
print abs(i(v1)) abs(i(v2)) abs(i(v3))
quit
.endc
.end
```

**Deck D, seeded process Monte Carlo of the resistors and MIM.** Replace
`SEED` with one of the integers in the table below. Run each seed in a fresh
`ngspice -b` invocation so the seed applies at netlist load.

```
* D: seeded process-MC sampling and gauss() scaling
.option seed=SEED
.lib PDK/libs.tech/combined/sky130.lib.spice mc
V1 1 0 1
Rs1 1 0 {sw_sky130_fd_pr__res_high_po_rs}
V2 2 0 1
Rs2 2 0 {sw_sky130_fd_pr__res_xhigh_po_rs}
V3 3 0 1
Rca 3 0 {sw_cap_mim_ca*1e15}
V4 4 0 1
Rg0 4 0 {1+gauss(0,0.035,1)}
V5 5 0 1
Rgn 5 0 {gauss(325,0.035,1)}
V6 6 0 1
Rdw 6 0 {sw_cap_mim_dw*1e9}
Vr 7 0 0.5
Xxh 7 0 0 sky130_fd_pr__res_high_po w=5.73 l=55.73
Vc 8 0 ac 1
Xc 8 0 sky130_fd_pr__cap_mim_m3_1 w=100 l=100
.temp 25
.control
set numdgt=9
op
let rs_xhr = -1/i(v1)
let rs_uhr = -1/i(v2)
let ca_ff_um2 = -1/i(v3)
let g_zero_nom = -1/i(v4)
let g_nonzero_nom = -1/i(v5)
let dw_nm = -1/i(v6)
let rx_ohm = 0.5/abs(i(vr))
print rs_xhr rs_uhr ca_ff_um2 g_zero_nom g_nonzero_nom dw_nm rx_ohm
ac lin 1 1e6 1e6
let c_pf = -imag(i(vc))/(2*pi*frequency)*1e12
print c_pf[0]
quit
.endc
.end
```

Readings from ngspice-47, build 2026-12-07, on the pinned PDK. At each seed
`rs_xhr = 325`, `rs_uhr = 2000`, `ca_ff_um2 = 2.0` and
`g_zero_nom = 1`. The width-offset column is a separate parameter probe,
and the capacitance comes from AC current through the MIM instance.

| Seed | `g_nonzero_nom` | `dw_nm` (nm) | `rx_ohm` (Ω) | `c_pf[0]` (pF) |
|---|---|---|---|---|
| 101 | 330.385532 | 166.417007 | 3225.555477 | 20.067953 |
| 102 | 321.840062 | 140.959412 | 3226.974921 | 20.052712 |
| 103 | 327.311237 | 168.335467 | 3228.649313 | 20.053805 |
| 104 | 313.326555 | 132.138982 | 3228.181938 | 20.059011 |
| 105 | 320.211001 | 145.478131 | 3221.932199 | 20.058917 |
| 106 | 316.900305 | 112.455703 | 3227.267692 | 20.053943 |
