# SKY130 trimmed 16 MHz CMOS relaxation RC oscillator — target specification

**Status: proposed — not ratified.** This document is drafted per issue #1 and
filed by [DR-0001](decision-records/DR-0001-target-spec.md), also `Status:
proposed`. Per `CLAUDE.md`, ratification is a merged PR: a change to a spec row
or bound needs an EE review and a market review by two distinct reviewers who
authored neither the PR nor the design, then the operator ratifies. No row here
is a commitment until then. The ratifying PR sets a row's status to `RATIFIED`,
or only the rows it ratifies.

Every row states its basis. A basis is one of:

- **PDK** — read from the installed sky130 models or the public SkyWater
  documentation at the pinned revision (Section 2).
- **Literature** — a published paper or a vendor datasheet read on 2026-12-19
  (Sections 3 and 12).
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

- **`EN = 0`** stops the oscillator and holds `CLK_OUT` at logic low. R10 bounds
  the standby current. No shutdown-time bound is proposed (Section 11).
- **`EN` rising** starts the oscillator. R7 bounds the startup time, measured
  from the `EN` 50 % crossing with `VDD` and `TRIM` already stable.
- **`TRIM`** is static. Its effect on frequency must be strictly monotone in
  the code (R3); the code-to-frequency direction is fixed by the design and
  recorded before any calibration evidence is minted. Behaviour while `TRIM`
  changes with the oscillator running is not specified (Section 11).
- **`CLK_OUT`** frequency is written `f`; the period `T = 1/f`; the nominal
  calibrated frequency `f_nom` = 16.0 MHz, `T_nom` = 62.5 ns.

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
coefficient for either resistor or for MIM; those exist only in the models.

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
234.1 fF (−12.7 % / +13.6 %), because the 0.15 µm width offset also shifts by
corner.

### 2.3 Spread the trim must cover

For an RC-timed period the frequency scales as `1/(R·C)` to first order.
Crossing the resistor and capacitor extremes (measured values above):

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

The untrimmed spread is therefore about −21 % / +32 % in frequency, and the
trim must be able to pull by at least −24.5 % and +28.4 % (Derived). The
coverage bound in R4 rounds this to −25 % / +29 % with one code of margin.

### 2.4 Temperature drift the models imply

xhrpoly resistance measured against its 25 °C value (deck B in Appendix A):

| Temperature | −40 °C | −20 °C | 0 °C | 25 °C | 125 °C |
|---|---|---|---|---|---|
| R / R(25 °C) | −2.70 % | −1.98 % | −1.16 % | 0 | +6.14 % |
| Frequency of an xhrpoly-RC oscillator, if `f ∝ 1/R` | +2.78 % | +2.02 % | +1.17 % | 0 | −5.79 % |

The drift is not linear: the body's local coefficient rises from 343 ppm/°C at
−40 °C to 746 ppm/°C at 125 °C. An uncompensated xhrpoly-timed oscillator
therefore misses the ±2.5 % post-trim target (R6) at the hot end by 2.3×, before
any comparator-delay contribution. **Consequence: meeting R6 requires
first-order temperature compensation in the design.** The technique is a design
decision for a later record; Section 3.2 lists what the literature reports.

The model gives uhrpoly a large negative coefficient (body −2470 ppm/°C), which
would let a series xhrpoly / uhrpoly resistor cancel first-order drift at a
resistance ratio of about 4.8 : 1. That option cannot be evaluated in the
fleet's simulator today; see the first finding in Section 2.5.

### 2.5 Two simulator-model findings

Both were reproduced on this host with the installed PDK and ngspice-47.1
(decks C and D in Appendix A). They are recorded here because they change what
future evidence can and cannot show.

1. **uhrpoly's body temperature coefficient is not applied by ngspice.** The
   uhrpoly body is a voltage-dependent expression resistor. In ngspice-47.1 a
   resistor model's `tc1`/`tc2` is applied to a numeric or constant-expression
   resistor but not to one whose expression reads a node voltage. Measured on
   the real subcircuit, `R(125 °C) / R(25 °C)` is 0.9974 and
   `R(−40 °C) / R(25 °C)` is 0.9996: the head's coefficient only. The body's
   own model card would give −22.0 % and +17.2 %. The mechanism was not
   root-caused beyond that deck.
2. **The process Monte Carlo of all three timing devices is absent in the
   installed models.** Each sheet or area parameter is written
   `{nominal} + ... GAUSS(0, sigma, 1)`. ngspice's three-argument `gauss()`
   scales its variation by its first argument, so a first argument of zero
   yields no variation at all. Under the `mc` section the xhrpoly sheet
   parameter read exactly 325 Ω/sq on every run, and six `mc` samples of the
   xhrpoly subcircuit and a 100 µm × 100 µm MIM spread only ±0.08 % and ±0.06 %
   (through the poly-CD term for the resistor and the width-offset term for the
   MIM), against the documented 3.5 % and 2.7 %.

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

The period of a two-phase relaxation oscillator is
`T = 2·R·C·ln(...) + 2·t_comp`, where `t_comp` is the comparator propagation
delay. Three families of technique address the comparator's share:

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

All values were read from the datasheet text fetched on 2026-12-19.

| Device | Oscillator | Nominal | Accuracy | Drift | Trim | Start-up | Current | Duty | Source |
|---|---|---|---|---|---|---|---|---|---|
| ST STM32G031 | HSI16 RC | 16 MHz | 15.88–16.08 MHz at 3.0 V, 30 °C (−0.75 % / +0.50 %) | temperature ±1 % (0..85 °C), −2 % / +1.5 % (−40..125 °C); supply −0.1 % / +0.05 % (1.62–3.6 V) | user trim, 0.2 / 0.3 / 0.4 % per code (min / typ / max), with three larger steps at segment boundaries (−6 % and −3.8 % typical) | 0.8 µs typ, 1.2 µs max; stabilisation 3 µs typ, 5 µs max | 155 µA typ, 190 µA max | 45–55 % | [R25] |
| TI TM4C123 | PIOSC RC | 16 MHz | recalibrated ±1 %, only at the voltage and temperature of recalibration | factory calibration ±3 % over the range | 7-bit | 1 µs | — | — | [R26] |
| TI CC2652R | RCOSC_HF | 48 MHz | uncalibrated ±1 %; calibrated ±0.25 % against a crystal | — | yes | 5 µs | — | — | [R27] |
| TI MSPM0G3507 | SYSOSC with correction loop | 32 MHz | −0.60 % / +0.68 % at 25 °C | −40..125 °C: −0.80 % / +1.3 % with an ideal external resistor; −2.1 % / +1.6 % with the internal resistor | — | — | — | — | [R28] |
| TI MSP430FR2433 | REFO RC | 32768 Hz | −3.5 % / +3.5 %, −40..85 °C, 1.8–3.6 V | 0.01 %/°C; 1 %/V | — | 50 µs | 15 µA | 40 / 50 / 60 % | [R29] |
| Renesas RA2L1 | HOCO | 24–64 MHz | ±1 % at production test | — | 8-bit | 1.9 µs typ | — | — | [R30] |
| Silicon Labs CP2102N | internal oscillator | 48 MHz | 47.3–48.7 MHz over the full range | 45 ppm/°C; 0.02 %/V | — | — | — | — | [R31] |
| ADI (Maxim) MAX7375 | standalone silicon oscillator | 0.6–9.99 MHz | −2 % / +2 % at 3.0 V, 25 °C; −4 % / +4 % at 2.7–5.5 V, 25 °C | ±50 ppm/°C typ, ±325 ppm/°C max | none | — | 0.55–3.2 mA | 45 / 52 / 57 %; 160 ps peak-to-peak at 8 MHz | [R32] |

Two lessons carry into Section 4. First, a one-point trim holds its accuracy at
its trim point and widens elsewhere: TI guarantees ±1 % "only at the specific
voltage/temperature condition where the recalibration occurs" against ±3 %
overall [R26], and ST's HSI16 reads −2 % / +1.5 % over −40..125 °C against its
calibrated value [R25]. The split between R5 (at the trim point) and R6 (held
code, swept) follows that precedent. Second, the trim step and start-up time of
a shipping 16 MHz RC oscillator are 0.3 % per code and 0.8 µs typical [R25],
which is where the 0.5 % and 2.0 µs bounds sit.

## 4. Target specification

Grids used in the "Graded on" column are defined in Section 6.2. All bounds
apply to the post-layout extracted netlist at signoff; schematic-stage results
are reported as such and are not a claim.

| # | Parameter | Target | Stretch | Graded on | Basis | Status |
|---|---|---|---|---|---|---|
| R1 | Supply and temperature range | `VDD` 1.8 V ± 10 % (1.62–1.98 V), −40..125 °C | — | every row | README; sky130 1.8 V core domain | proposed |
| R2 | Nominal calibrated output frequency | 16.0 MHz on `CLK_OUT`, 20 fF load | 32.0 MHz | G_cal | README; 16 MHz ships in [R25], [R26], [R22] | proposed |
| R3 | Trim word and step | `TRIM[N-1:0]`, strictly monotone in the code; adjacent-code step at most 0.5 % of `f_nom` at every code | at most 0.25 % per code | G_cal | README; ST trims at 0.3 % per code typical [R25] | proposed |
| R4 | Trim coverage, no clipping | on every process corner the calibration code satisfies `0 < code_opt < 2^N - 1`; at the reference point the reachable set spans at least 12.0–20.64 MHz (−25 % / +29 % of `f_nom`) | at least 10 unused codes at each end on every corner (engineering choice) | G_cal | Derived, Section 2.3 | proposed |
| R5 | Calibration accuracy, one-point trim | `abs(f(code_opt) / f_nom - 1)` at most 0.5 % at 25 °C, 1.80 V, on every process corner | at most 0.25 % | G_cal | Issue #1; quantisation 0.25 % (0.125 % stretch), Section 4.1 | proposed |
| R6 | Post-trim drift, code held | with `code_opt` held, `abs(f / f_nom - 1)` at most 2.5 % at every temperature and supply point | at most 1.2 % | G_vt | README; [R25] −2 % / +1.5 %, [R28] −2.1 % / +1.6 % with its internal resistor (−0.8 % / +1.3 % assumes an ideal external resistor); Section 5 | proposed |
| R7 | Startup time | at most 2.0 µs from `EN` rising to the end of the first steady-state cycle (Section 7.2) | at most 0.8 µs | G_vt | README; [R25] 0.8 µs typ, [R26] 1 µs, [R17] sub-1 µs at 32 MHz | proposed |
| R8 | Output duty cycle | 48–52 %, high time over period at 50 % `VDD`, 20 fF load | 49–51 % | G_vt | README; divide-by-2 or symmetric core; [R25] 45–55 %, [R32] 45–57 % | proposed |
| R9 | Active supply current | at most 120 µA at the reference point, `EN` = 1, `code_opt`, 20 fF load | at most 60 µA | G_ref | README; [R25] 155 µA typ; 216 µW is 13.5 µW/MHz against 2.8–3.75 µW/MHz published [R21], [R22] | proposed |
| R10 | Standby supply current | at most 200 nA with `EN` = 0 at the reference point | at most 50 nA | G_ref | README; engineering choice | proposed |
| R11 | RMS period jitter | at most 0.1 % of `T` (62.5 ps), the RMS deviation of at least 256 steady-state periods about their mean, from the device-noise stimulus of Section 7.4 | at most 0.04 % (25 ps) | G_ref; worst grid point recorded | Engineering choice; published 63–390 ppm [R12], [R16], [R9], [R24]; Section 7.4 | proposed |
| R12 | Area | at most 0.025 mm² (25 000 µm²), composed bounding box of the DRC-clean, LVS-matched layout | at most 0.015 mm² | layout | README; published 0.007–0.048 mm², Section 3.1 | proposed |
| R13 | Area-Eff | `klt economy`: `bbox_tightness` = 1.0; dead margin at most 10 µm on any edge; largest empty region at most 20 % of the bounding box | additionally utilization at least 0.30, once an economy-review verdict supports a floor | layout | Fleet AREA-EFF convention; `klt economy --area-eff-*` (klayout-tools issue 1086); limits are an engineering choice | proposed |

The README draft table and this table carry the same target and stretch numbers
for the rows both have. R4, R5, R11 and R13 are new here; the README table keeps
no row for them.

### 4.1 Trim arithmetic

- **Required pull** from the passive corners is −24.5 % / +28.4 % (Section 2.3).
  R4 rounds this to a span of 54 % of `f_nom`. With steps of at most 0.5 % of
  `f_nom`, the span takes at least 108 intervals (109 codes including both
  endpoints). At 0.25 % it takes at least 216 intervals (217 codes).
- **Word length.** R3 and R4 require at least 7 bits for the target tier and
  8 bits for the stretch tier. At the maximum step, 128 codes span 63.5 % of
  `f_nom` (127 × 0.5 %) and 256 codes span 63.75 % (255 × 0.25 %).
- **Quantisation.** A 0.5 % step puts every frequency within 0.25 % of a code;
  a 0.25 % step within 0.125 %. That is the whole residual at the trim point,
  which is why R5 is twice the half-step.
- **Margin.** The comparator delay differs between MOS corners and adds to the
  required pull at the slow and fast corners. It is not quantified until a
  design exists. The difference between R4's −25 % / +29 % and the required pull
  is what absorbs it; a design that uses up that margin is reported, not
  re-centred silently.

## 5. Post-trim error budget

Worst-case linear sum. Every line except the first is an engineering assumption
to be replaced by measured attribution; none is a result.

| Contributor | Target tier | Stretch tier | Note |
|---|---|---|---|
| Residual at the trim point (R5) | 0.50 % | 0.25 % | the calibration bound, already including quantisation |
| Temperature drift, −40..125 °C, after a one-point trim | 1.50 % | 0.70 % | raw xhrpoly term is −5.79 % / +2.78 % (Section 2.4), so compensation must cut the hot drift by about 4× |
| Supply drift, 1.62–1.98 V | 0.30 % | 0.25 % | precedents: [R25] −0.1 % / +0.05 %, [R10] ±0.3 % over the same supply range |
| **Sum** | **2.30 %** of 2.5 % | **1.20 %** of 1.2 % | 0.20 % unallocated at target |

The comparator delay sits inside the temperature line. With `T = A + B`, where
`A` is the RC term and `B = 2·t_comp`, and with delay share `d = B / T_core`,

```
df/f  =  -(1 - d) · dA/A  -  d · dB/B
```

where the share is taken at the oscillator core, not at `CLK_OUT`: `T_core`
is the period of the core's own charge-discharge cycle and `B` is the sum of the
comparator propagation delays of every comparator event in one core period
(both polarities counted separately when their delays differ; `2·t_comp` only
when they are equal). A 32 MHz core divided by two to 16 MHz with two 1 ns
comparator delays has `d = 2 ns / 31.25 ns = 6.4 %`; dividing by the 62.5 ns output
period would report 3.2 %. The harness record states `T_core` and the divide
ratio next to `d`.

So a delay share `d` whose delay changes by a factor `k` over the range contributes
`d · (k - 1)` of drift. A share of 2 % with a twofold change already costs 2 %,
more than the temperature line allows. The design must keep the share small,
cancel it, or both; Section 6.3 requires the evidence to show which.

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

Check a composed `(mos, r, c)` with Appendix A deck A. Compare its two resistor
readings to the named `(mos, r, r)` corner and its two MIM readings to the
named `(mos, c, c)` corner. For `(sf, min, max)`, deck A matches `sf_ll`
on xhrpoly (2751.064 Ω) and uhrpoly (3023.319 Ω), and `sf_hh` on both MIM
capacitors (22.4094 pF each). Bench-local section generation is a harness
gap (Section 11).

### 6.2 Grids

| Grid | Definition | Points |
|---|---|---|
| G_ref | tt, r nom, c nom, 25 °C, 1.80 V, 20 fF load, `code_opt` | 1 |
| G_cal | every process corner at 25 °C, 1.80 V | 45 |
| G_vt | every process corner at −40, 0, 25, 85, 125 °C and 1.62, 1.80, 1.98 V, `code_opt` held | 675 |

Five temperatures rather than three is an engineering choice: the resistor
drift is quadratic (Section 2.4) and a compensated design can put an interior
extremum between the endpoints. A claim on a subset of G_vt is not a claim on
the row. The selectors `ll`, `tt`, `hh`, `ss` and `ff` (logical corners tt/min/min,
tt/nom/nom, tt/max/max, ss/nom/nom, ff/nom/nom) make a smoke set only. The
README's "all 45 PVT corners" (five MOS corners at three temperatures and three
supplies) is the MOS-only grid; G_vt replaces it for every row.

### 6.3 Protocol

The mechanics are on `main` as `sim/harness/trim.py`, `vtsweep.py` and
`waveform.py`, with the draft numbers in `targets.py`. This section states what
they must show; the gaps between the two are listed in Section 11.

1. **Code sweep.** At 25 °C and 1.80 V, measure `f(code)` at every one of the
   `2^N` codes on every process corner. Record whether `f(code)` is strictly
   monotone (a flat or reversed adjacent step is a violation) and the largest
   adjacent-code step (R3).
2. **One-point trim.** `code_opt(p)` is the code whose measured frequency is
   closest to `f_nom`, ties taken at the lower code. R5 passes when the residual is at most 0.5 %. R4 passes when `0 < code_opt < 2^N - 1`
   on every process corner and, in addition, the reference sweep (G_ref, tt
   with nominal passives) has minimum frequency at most 12.0 MHz and maximum
   frequency at least 20.64 MHz. Interior code alone does not grade the span: a
   sweep covering only 15.36–16.63 MHz has an interior `code_opt` and misses
   both endpoints. An end code is a
   trim clip (`TRIM_CLIP`, the harness's `clipped` flag) and fails whether the
   target fell outside the range or merely landed nearest the end.
3. **Code held, sweep.** With `code_opt(p)` fixed, measure `f` at every G_vt
   point of that corner. A point measured at any other code is refused, so a
   re-trimmed sweep cannot be reported as a held-code one. R6 and R8 pass when
   every point is inside its bound. Each point records `f`, its signed error,
   duty cycle, active current, and the comparator delay `t_comp` (each polarity) with its core-period delay share `d` (Section 5), measured on the same netlist at that point by the harness's
   companion probe. The delay term is part of the sweep; it is never assumed
   away.
4. **Startup.** At every G_vt point, with `code_opt(p)` held, run the startup
   bench of Section 7.2 (R7).

Not allowed under any row: re-optimising the code at a temperature or supply
point (a different, laxer claim); trimming at a temperature other than 25 °C;
reporting a re-trimmed sweep as a held-code sweep.

### 6.4 Record fields

Record the logical `(mos, r, c)` and the library file and section actually
loaded. For a composed corner, also record the PDK template section and the
ordered list of resolved component files, including the FET, R and C
parameter files and both legacy `rescap` files. Use paths relative to the
pinned PDK so the section can be reproduced on another host.

Record the PDK revision, simulator version, netlist hash, solver settings
and netlist basis (schematic or extracted). For each code sweep, record the
largest step, monotonicity, `code_opt`, its residual and the unused codes at
each end. Include the reference sweep's minimum and maximum frequency for R4
and the Section 6.3 step 3 measurements for each G_vt point.

## 7. Measurement definitions

### 7.1 Waveform extraction and solver convergence

The definitions are those of `sim/harness/waveform.py`:

- A **crossing** is where `CLK_OUT` passes `VDD / 2`, located by linear
  interpolation between the bracketing samples. A **complete period** runs
  from one rising crossing to the next; only crossings at or after the `EN`
  rising edge count.
- **Steady state** is the longest suffix of complete periods in which every
  period's frequency (its reciprocal) lies within ±5 % of the suffix's mean
  frequency, taken as the reciprocal of the suffix's mean period, holding at
  least 10 periods and reaching the end of the trace. The band is on
  frequency, as in `waveform.py` and the harness README, not on period: a
  period of 59.45 ns against a 62.5 ns mean is 5.1 % fast in frequency and
  outside the band, though only 4.9 % short in period.
- **Frequency** is the reciprocal of the mean steady-state period. **Duty
  cycle** is total high time over total time of the steady-state periods.

Two requirements sit above the harness defaults. A frequency-graded record
holds at least 64 steady-state periods, so its steady-state window is long
enough to average a 62.5 ns period. And the record shows solver convergence:
the sibling `gf180-rcosc` found that default solver settings moved a
relaxation oscillator's mean period by 0.4–2 % when tightened [R33], the same
size as the bounds here. Tightening `reltol` a further tenfold and halving the
maximum step must change the mean period by less than 0.05 %.

### 7.2 Startup time

From the `EN` rising edge to the end of the first steady-state cycle, since a
cycle is known to be in band only once it completes. The band is the ±5 % frequency band of Section 7.1 about the corner's own
steady-state mean frequency, so R7 measures startup and does not double-count R6.
The bench drives `EN` with a 10 ns linear ramp from 0 to `VDD`, with `VDD` and
`TRIM` already stable, and starts from the true DC operating point with no
imposed initial condition on the timing capacitor: a design that needs one to
start fails R7.

`NON-START` is a startup failure and fails the row: no `CLK_OUT` crossing after
the `EN` edge, fewer complete periods than the minimum, no sustained in-band
run, or an output that stalls (no crossing for more than two periods before the
trace ends).

### 7.3 Duty cycle and currents

Duty cycle is as defined in Section 7.1, with the 20 fF load on `CLK_OUT`.
Active current is the mean `VDD` current with `EN` = 1 over the steady-state
window; standby current is the `VDD` current with `EN` = 0 after 10 µs. Both
currents are also recorded at every G_vt point as characterization, without a
bound.

### 7.4 RMS period jitter

Transient noise analysis at the reference point. The pinned combined PDK
carries no `TRNOISE` sources, and in ngspice `TRNOISE` is a source waveform
with a stated amplitude and sampling interval, so the stimulus must be derived,
not chosen by the bench author. The record therefore states, from a device-noise
basis (the thermal and flicker noise the models give the comparator input pair,
bias devices and resistors at the reference point): each injection point; each
source's spectral density and bandwidth; and its `TRNOISE` amplitude, sampling
interval and corner frequency. A verification run before grading injects the same
sources into a linear test load, and its measured spectral density must agree
with the stated density within 20 % over the stated bandwidth; a netlist whose
injected noise is unverified is not graded against R11. The figure is the RMS deviation of the steady-state periods
about their mean, over at least 256 steady-state periods (a 20 µs trace at
16 MHz). Cycle-to-cycle jitter, the RMS of consecutive period differences, is
recorded alongside without a bound. Two checks ride with the figure, and the record states the injection parameters above. A noise-free run on the same netlist
and settings must show a period spread below one tenth of the reported figure.
Halving the maximum step must move it by less than 10 %. Deterministic period
spread is not jitter [R33].

## 8. Negative controls

Each control must fail in the way stated before the corresponding row's
evidence is accepted. A control that passes proves the checker cannot see the
defect, and the evidence is invalid until it is fixed. The hermetic tests
under `sim/tests/` already prove each detector on synthetic traces: a clip at
either end is flagged, a trace that never starts or stalls is reported, an
asymmetric duty cycle fails its window, and a re-trimmed sweep is refused. The
controls below are those detectors applied to the real netlist.

| Control | Injection | Required outcome |
|---|---|---|
| NC-1 trim-range clipping at the RC extremes | Keep the full `2^N`-code domain and all `2^N` measurements, and compress the hardware step instead: scale the trim weights so the `2^N` codes at `tt` span only ±10 % of `f_nom`, still strictly monotone. `TrimSweep` then receives a full-length sweep and `calibrate` must choose an end code wherever the target lies outside the compressed span | `TRIM_CLIP` on the `ll` and `hh` corners of `tt`; `tt` with nominal passives still calibrates |
| NC-2 startup deadlock | Disable the start-up circuit, or bias the timing capacitor to the comparator threshold before `EN` | `NON-START`; the unmodified design then passes R7 on the same bench |
| NC-3 duty-cycle asymmetry | Add delay to one output edge, or bypass a divide-by-2 stage if the raw core is asymmetric | duty cycle outside 48–52 % and reported as a failure |
| NC-4 code-hold self-test | Take the held-code sweep and set the code at one chosen G_vt point to `code_opt + 1` (a deterministic mismatch, never the saved code), measure it there, and feed the sweep to the evaluator; re-trimming everywhere is not used, since it can return the saved code at every point | refused as measured at another code; the mismatched point's frequency differs from the held-code value there |
| NC-5 jitter noise floor | noise injection disabled | period spread below one tenth of the reported jitter |

NC-1 to NC-3 are the three the issue requires. NC-4 and NC-5 are part of the
protocol and jitter definitions.

## 9. Area and area efficiency

R12 is the composed bounding box of the top-level layout, taken from a
DRC-clean, LVS-matched GDSII. R13 is checked with
`klt economy <gds> --content-layers 65/20,65/44,66/20,67/20,68/20,69/20,70/20,71/20`
and the `--area-eff-require-bbox-tightness`, `--area-eff-max-dead-margin-um 10`
and `--area-eff-max-empty-region-fraction 0.2` flags. The content layers keep a
boundary or blanket well layer from saturating the utilization figure. The
utilization floor is deliberately not bound at proposal: the fleet convention
sets no named floor for an analog, isolation-heavy block and asks for a floor
only when the block's own evidence supports one.

## 10. What this specification does not decide

- Topology, and which temperature-compensation, chopping or delay-cancellation
  technique to use.
- The trim word length beyond the minimum of Section 4.1, and the code-to-
  frequency direction.
- The resistor flavor or flavors for the timing network.
- A netlist basis for the 32.0 MHz stretch frequency beyond noting that it is
  the undivided core rate of a divide-by-2 16 MHz design.

## 11. Risks and open items

| Item | Why it matters | Disposition |
|---|---|---|
| Raw xhrpoly drift is −5.79 % / +2.78 % over the range | R6 needs compensation the design has not chosen yet | Carried by the temperature line of Section 5; a design that cannot meet R6 is reported against the bound, and the bound is not relaxed |
| Comparator delay is unquantified | It adds to the hot-side drift at 1.8 V, where MOS delay is expected to rise with temperature | Section 6.3 step 3 requires the share in evidence |
| Harness gaps against this specification | `sim/harness/` has the trim calibration, the held-code sweep and the waveform extractors, but no adjacent-code step check, no composition of the passive corners without a named section, no comparator-delay companion probe, no convergence check and no jitter controls | Each is follow-up harness work; evidence against the row it supports is not accepted until it exists |
| uhrpoly temperature coefficient is inert in ngspice (Section 2.5) | A composite-resistor design cannot be verified | Open; to be raised against the model or simulator before such a design is chosen |
| Process Monte Carlo of the passives is absent in ngspice (Section 2.5) | No Monte Carlo evidence can support R4 as the models stand | Open; a campaign must inject the documented sigmas and prove them with a control |
| MIM has no temperature coefficient in the model or the documentation | An unmodelled drift of a few tens of ppm/°C is under 0.5 % over the range | Accepted as a stated limitation |
| uhrpoly e-test limits are TBD [R1] | Its spread rests on model corner files | Noted; R4 is sized from both flavors |
| `VDD` = 1.98 V is 30 mV above the 1.95 V at which the documentation stops vouching for the 1.8 V FET models [R1] | Evidence at 1.98 V is outside the documented model range | Stated limitation on every 1.98 V point |
| Layout parasitics | `gf180-rcosc` reads 27–32 % slower extracted than schematic [R34] | Bounds apply to the extracted netlist (Section 4) |
| Monte Carlo evidence plan | Not written | Deferred to its own record |
| Hot-temperature standby, shutdown time, live `TRIM` changes | Not bounded here | Deferred |

## 12. References

Paper metadata is from OpenAlex records; quoted figures are from abstracts.
Datasheets were fetched on 2026-12-19; two were read through Internet Archive
snapshots because the vendor refused the request.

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
- [R26] Texas Instruments, TM4C123GH6PM datasheet SPMS251, Table 24-15 "PIOSC
  Clock Characteristics". https://www.ti.com/lit/ds/symlink/tm4c123gh6pm.pdf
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
- [R34] `2AMLogic/gf180-rcosc`, README status block, on the schematic-to-extracted
  frequency shift. https://github.com/2AMLogic/gf180-rcosc

## Appendix A. Probe decks

Four one-corner decks produced the measured values of Sections 2.2, 2.4 and 2.5
on 2026-12-19 with ngspice-47.1. They are supporting probes for this survey, not
evidence records. `PDK` is the installed `sky130A` directory at the pinned
revision; substitute an absolute path, since `.lib` needs one.

**Deck A, corner values at 25 °C** (replace `CORNER` with `tt`, `ll`, `hh`, `hl`
or `lh`):

```
* A: passive-corner values of xhrpoly, uhrpoly and MIM
.lib PDK/libs.tech/combined/sky130.lib.spice CORNER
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
print rx ru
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

**Deck D, process Monte Carlo of the sheet parameter** (run several times;
`RS_XHR` and `RS_UHR` read 325 and 2000 every time, `G_ZERO_NOM` reads 1 every
time and `G_NONZERO_NOM` moves by a few percent):

```
* D: process-MC sheet parameter under the mc section, and gauss() scaling
.lib PDK/libs.tech/combined/sky130.lib.spice mc
V1 1 0 1
Rs1 1 0 {sw_sky130_fd_pr__res_high_po_rs}
V2 2 0 1
Rs2 2 0 {sw_sky130_fd_pr__res_xhigh_po_rs}
V4 4 0 1
Rg0 4 0 {1+gauss(0,0.035,1)}
V5 5 0 1
Rgn 5 0 {1+gauss(325,0.035,1)}
.temp 25
.control
op
let a=-1/i(v1)
let b=-1/i(v2)
let d=-1/i(v4)
let e=-1/i(v5)
echo RS_XHR=$&a RS_UHR=$&b G_ZERO_NOM=$&d G_NONZERO_NOM=$&e
quit
.endc
.end
```

`gauss()` scales its variation by its first argument, so the models'
`GAUSS(0, sigma, 1)` terms contribute nothing.
