# sim

Testbenches and PVT corner results (ngspice). harness/ carries the generic sim-harness-core scaffold (see harness/README.md) plus this block's own modules; pdk.json and toolchain.json pin the sky130A install (open_pdks `f6eeac7…`, the spec Section 2 pin) and the simulator floor every record under sim/ is taken against.

## Oscillator extractors (`harness/`)

| Module | Extracts |
|---|---|
| `waveform.py` | Complete periods between like-direction CLK_OUT crossings at half the point's VDD, mean frequency, duty cycle, startup time from the EN rising edge, and RMS period / cycle-to-cycle jitter (`measure_waveform`), judged against a `WaveformLimits` (`evaluate_waveform`). |
| `trim.py` | The 1-point digital trim calibration at 25 °C / 1.80 V: every adjacent code pair is checked for strict monotonicity (`check_monotonicity`) before the bracketed binary search (`calibrate`), and an end code is flagged as a trim clip. |
| `vtsweep.py` | The voltage/temperature sweep at that one nominal trim code: signed percent error per point and the worst absolute error (`evaluate_vt_sweep`); a point measured at any other code is refused. |
| `phasetime.py` | Core phase times (spec Section 6.3 step 3): per phase the ramp start voltage, trip crossing, comparator decision, latch and drive-switch events, the delay share `d` of Section 5, and the ramp-law sum against the measured core period. |
| `oscmodel.py` | The synthetic behavioural RC oscillator the hermetic tests run against, with planted faults (startup transient, deterministic period jitter, asymmetric duty cycle, stalled output). |
| `noisestim.py` / `noisebench.py` | The R11 transient-noise stimulus (spec Section 7.4): per-device bias bounds, the replayable multi-rate generator, the ngspice injection check, and the density and coherency estimator. See [noise-stimulus/README.md](noise-stimulus/README.md); needs numpy (`requirements-noise.txt`). |
| `jitter.py` / `jitterbench.py` | The R11 fixed-window period jitter (spec Section 7.4): crossing enclosures, the period and RMS interval, the clock checks (gaps, period count, output levels, one falling crossing a period), the composed grade and the NC-5 and NC-17 controls; the bench runs the oscillator with the qualified sources injected. See [oscillator-jitter/README.md](oscillator-jitter/README.md); needs numpy (`requirements-noise.txt`). |
| `targets.py` | The draft target numbers the extractors default to; every extractor takes them as keyword overrides. |
| `joint_corners.py` | The 45 joint `(MOS, R, C)` process corners of spec Section 6.1 as the `joint` corner set: 24 named by the PDK library, 21 composed at run time into a bench-local library with exactly the Section 6.1 substitutions; the include comparison against the pinned MOS template, the deck A probe comparisons within 0.1 %, and the NC-21 control. |
| `klt_sim.py` | `klt sim` wiring: a request built from a testbench and its corners, the command that runs it on the batch fleet, and the report read back as readings. |
| `cornerprobe.py` | Judges a `klt sim` corner-probe report against the pinned PDK and writes the append-only record. |
| `resistor_tc.py` | The timing resistor's temperature coefficient (issue #74): the PDK resistor survey deck and its composite sizing, the record of a `klt sim` survey report (`rtc-record`: every resistor's drift against 25 °C, the uhrpoly body-card control, the composites' area, parasitic and ratio sensitivity), and the held-code drift record of the oscillator benches (`drift-request`, `drift-record`). See [resistor-tc/README.md](resistor-tc/README.md) and [oscillator-drift/README.md](oscillator-drift/README.md). |

## Experiment: `pdk-corner-probes/`

Spec Appendix A deck A on all 45 joint corners at 25 °C, with its records under
pdk-corner-probes/records/ and each record's bundle (report, composed
library, kept decks and logs) under pdk-corner-probes/corners/. See
[pdk-corner-probes/README.md](pdk-corner-probes/README.md); the grid runs
through `klt sim` (`harness.cli klt-request`, then `harness.cli probe-check`),
not through the harness's local `run_grid`.

## Experiments: `oscillator-jitter/`

The oscillator at one code with the qualified noise sources injected, one
local unit of each kind (`noise-on`, `noise-off` and their half-step twins), read
against the `[5, 261]` us window of spec Section 7.4 over whatever interval
the units reached; a shorter run is an incomplete window and R11 stays
`unresolved`. Commands and the measured cost are in
[oscillator-jitter/README.md](oscillator-jitter/README.md).

## Experiments: `resistor-tc/` and `oscillator-drift/`

The timing resistor's temperature coefficient (issue #74). `resistor-tc/`
probes every `sky130_fd_pr` resistor a schematic can place, three series
composites sized to the present timing resistor and the uhrpoly body-card
control at deck B's bias over −40 to 125 °C on `tt`, `ll` and `hh` (one `op`
a unit). `oscillator-drift/`, `oscillator-drift-seg16/` and
`oscillator-drift-seg38/` read `CLK_OUT` at the held code over the same
temperatures for the reference DUT and the two composite netlists. Both are
characterization; commands are in their READMEs:

```sh
python3 -m harness.cli klt-request resistor-tc --corners tt,ll,hh --timeout-s 120 \
    --out "$PWD/resistor-tc/_klt/survey"
# run the printed `klt sim` command, then:
python3 -m harness.cli rtc-record resistor-tc resistor-tc/_klt/survey/report.json

python3 -m harness.cli drift-request --out "$PWD/oscillator-drift/_klt/drift" --timeout-s 600
# run the printed `klt sim --batch-set` command, then:
python3 -m harness.cli drift-record --set-out "$PWD/oscillator-drift/_klt/drift/out"
```

The survey record is
[20261229-181948-58fcc20](resistor-tc/records/20261229-181948-58fcc20.md),
status `pass`, batch fleet: every modelled body coefficient is positive and
xhrpoly's is the smallest; the uhrpoly body's card (−22.0 % at 125 °C) is
not applied. The record's 47-segment string (−0.80 % / +1.82 %) is shorter
than the PDK can draw; the drawable candidate is 38 segments, +2.67 % at
125 °C in a local probe, against the reference's +6.16 %. See the corrections
in [resistor-tc/README.md](resistor-tc/README.md).

The corrected survey is
[20261229-231859-9e7e594](resistor-tc/records/20261229-231859-9e7e594.md)
(`pass`). The drift record
[20261230-053511-8ec4833](oscillator-drift/records/20261230-053511-8ec4833.md)
is `pass` with all 45 points; it supersedes the partial
[20261230-025147-d49558b](oscillator-drift/records/20261230-025147-d49558b.md)
(7 of 9 runs). The worst sampled drift is 6.95 % (reference), 6.00 %
(16 segments) and 4.58 % (38 segments), all at `ll`, 125 °C, so none stays
within +-2.5 %; see
[oscillator-drift/README.md](oscillator-drift/README.md).

## Experiments: `oscillator/` and `oscillator-timing/`

`oscillator/` is the trim code sweep of `design/rcosc.spice` (one unit per
code). `oscillator-timing/` measures startup, duty cycle, active and standby
current at the codes given. `oscillator-convergence/` is the same sweep on
spec Section 7.1's window at two solver settings (below). Run from `sim/`; the staging command prints the
`klt sim` command to run, then `osc-record` writes the record from the report.
A request holds one corner: `tt` (the reference sweep, tt MOS with nominal
passives) and `ll` / `hh` (tt MOS, fast and slow passives: the passive
extremes of R4's interior-code condition).

The timing example uses code 139, the code the Section 7.1 sweeps place
nearest 16 MHz at `tt` at both solver settings; the records below also hold
the earlier readings at 142, 140, 218 and 54.
The reference sweep produced no `code_opt` because one step reversed direction.
The revised bank (2026-12-26) has timing readings at the codes its
arithmetic locates nearest 16 MHz, 140 at `tt`, 218 at `ll` and 54 at `hh`
(`oscillator-timing/records/20261226-235135-792e34`,
`20261227-000214-479505`, `20261227-000214-08153d`), and its Section 7.1
key pairs at `ll` at both settings in
`oscillator-convergence/records/20261227-001822-4d1fe3`. Its complete
default-setting Section 7.1 sweeps and refined subsets at all three corners
(2026-12-27, batch fleet, at ngspice's default tolerances; the bench has
since declared tighter ones) are in the [convergence records below](#experiments-oscillator-convergence).
Among the codes measured at the refined setting, 139, 218 and 48 are nearest
16 MHz at `tt`, `ll` and `hh`, respectively.

```sh
# the three corners in one fleet submission, each a full 256-code sweep in
# two jobs, the three members waiting for capacity together (batch fleet)
python3 -m harness.cli klt-set-request oscillator --corners tt,ll,hh \
    --timeout-s 60 --hosts 2 --job-timeout-s 3000 --max-in-flight 3 \
    --capacity-retries 3 \
    --supply "$(cat oscillator/testbench/supply_codes.txt)" \
    --out "$PWD/oscillator/_klt/sweep-3corners"
# run the printed `klt sim --batch-set ... --wait-for-capacity 600`, then, per member:
python3 -m harness.cli osc-record oscillator oscillator/_klt/sweep-3corners/out/tt/report.json \
    --corners tt --set-report oscillator/_klt/sweep-3corners/set-report.json
python3 -m harness.cli osc-record oscillator oscillator/_klt/sweep-3corners/out/ll/report.json --corners ll
python3 -m harness.cli osc-record oscillator oscillator/_klt/sweep-3corners/out/hh/report.json --corners hh

# one corner alone (batch fleet)
python3 -m harness.cli klt-request oscillator --corners tt --timeout-s 60 --hosts 2 \
    --job-timeout-s 3000 --capacity-retries 3 \
    --supply "$(cat oscillator/testbench/supply_codes.txt)" --out "$PWD/oscillator/_klt/tt"

# a spot check of a few codes at one extreme: pass --subset to osc-record,
# which then grades R4's interior-code condition from the codes measured
python3 -m harness.cli klt-request oscillator --corners ll --timeout-s 60 \
    --supply vvdd=1.8,...,vt7=... --out "$PWD/oscillator/_klt/ll-spot"
python3 -m harness.cli osc-record oscillator oscillator/_klt/ll-spot/report.json --corners ll --subset

# timing readings at code 139, the Section 7.1 sweep's code nearest 16 MHz at tt
# (single unit, may run locally; --codes picks the trim code's supply row)
python3 -m harness.cli klt-request oscillator-timing --backend local --timeout-s 1800 \
    --supply "$(cat oscillator/testbench/supply_codes.txt)" --codes 139 \
    --out "$PWD/oscillator-timing/_klt/code139"
# run the printed `klt sim` command, then:
python3 -m harness.cli osc-record oscillator-timing \
    oscillator-timing/_klt/code139/report.json --timing --backend local
```

The timing bench's standby check (2026-12-27) reads 30 µs after disable.
`EN` falls at 3 µs; 39 one-microsecond windows of the supply current start at
13.03 µs (10 µs after the `EN` 50 % crossing) every 0.5 µs, the last ending at
33.03 µs, so every instant of the standby lies in two windows. The record
keeps the largest, first and last window mean, the window count and the
standby peak (the most negative `i(vvdd)` over the interval, whose negative
is the peak DUT draw). Every sliding window's mean is at most that peak, and
a window starting between two measured starts differs from the measured one
at the earlier start by at most 0.5 µs times the standby peak-to-peak current,
so the two readings bound the windows the bench does not measure. `CLK_OUT`
is read over the whole interval. The record also says whether the window
means fall from one window to the next (`i_standby_monotone`): a standby
that approaches its DC value from above has no late peak in the measured
standby. The records are characterization at
ngspice's default tolerances; Section 7.3's charge bound is not derived.

The core-stopped probes (2026-12-28). A low `CLK_OUT` and a low supply
current do not show that the timing core stopped: the divider's `EN`-gated
stages hold the pin whatever the core does. The bench therefore also reads
the largest `CHG` (the latch's charging command), `DRV` (the timing
resistor's drive) and `CAP` (the timing node) over the same 13.03 to 33.03 µs
interval. With `EN` low, `CHG` low holds `DRV` low and `DRV` low discharges
`CAP` through the timing resistor, so a maximum below 0.1·VDD at all three
(`R10_core_stopped`) shows no charging command, drive or timing-node
excursion in the interval; one probe above it fails the record, and a unit
that lacks one of the three leaves the comparison ungraded, which also fails
it. The three fleet pairs of 2026-12-27 predate the probes and replay against
the retained copy of that bench, `tests/fixtures/timing-bench-20261227`
(the DUT and deck are unchanged), without the reading and the comparison.

Section 7.3's numerical check of the current integrals (2026-12-27) reruns
the bench with `--solver refined-currents`: `reltol`, `abstol` and `chgtol`
tenfold tighter (1e-4, 1e-13, 1e-15) and the maximum timestep halved
(0.1 ns), `vntol` as it was. `osc-record --timing --refined-report <report>`
checks the default transient, measurements and options against the selected
bench. It verifies the three tolerance reductions and half-step, the model
digests, each supply row and the simulator build. Both runs must have one
passing unit per requested code with all readings present and finite. The
recorder refuses an incomplete pair before writing any files. It keeps both
reports and portable requests and records each current reading and its
`dI`. The largest standby window difference covers the 1 µs means only.
The instantaneous standby peak has its own difference. Both
runs are staged with a `--solver`, so the transient and the measurement
stamp are echoed per unit and the record can verify them. Both are also
staged with `--threads-per-worker 1`: klt pins a unit's OpenMP thread count
only for the units that would share their host, and the one unit of a
timing job keeps the worker's ambient setting, so its report carries no
pin. The recorder checks each worker against the requested pin and refuses
a fleet pair with missing or conflicting thread counts. The charge bound
`q` that turns `dI` into the margin `u = dI + q/D` is not derived, so the
check is recorded `unresolved` whatever `dI` reads.

```sh
# the three Section 7.1 codes at both settings, one fleet job a unit
python3 -m harness.cli klt-set-request oscillator-timing --corners tt --codes 139 \
    --solver default --threads-per-worker 1 --timeout-s 1800 --capacity-retries 3 \
    --supply "$(cat oscillator/testbench/supply_codes.txt)" --out "$PWD/oscillator-timing/_klt/s73b/default/tt-139"
python3 -m harness.cli klt-set-request oscillator-timing --corners tt --codes 139 \
    --solver refined-currents --threads-per-worker 1 --timeout-s 1800 --capacity-retries 3 \
    --supply "$(cat oscillator/testbench/supply_codes.txt)" --out "$PWD/oscillator-timing/_klt/s73b/currents/tt-139"
# run the printed commands, then:
python3 -m harness.cli osc-record oscillator-timing oscillator-timing/_klt/s73b/default/tt-139/out/tt/report.json \
    --timing --corners tt --refined-report oscillator-timing/_klt/s73b/currents/tt-139/out/tt/report.json
```

For the three paired timing bundles from 2026-12-27 (tt 139, hh 48 and ll
218), the original recorder omitted the default request. The retained
`default-request.json` files were reconstructed by staging the commands
above for each code. The restaged refined requests matched the originals
after path normalization. Replaying the six fleet reports checked the
default settings, netlist digests, measurements, supply rows and thread
counts against the reconstructed requests.

With the core probes (2026-12-28), the same three pairs ran locally, one
unit at a time and both settings, and were recorded the same way:

```sh
# one code, both settings, one local unit each (the single-unit form of
# the fleet commands above); then the paired record
python3 -m harness.cli klt-request oscillator-timing --corners tt --backend local --solver default \
    --threads-per-worker 1 --timeout-s 3600 --supply "$(cat oscillator/testbench/supply_codes.txt)" \
    --codes 139 --out "$PWD/oscillator-timing/_klt/core/default-tt139"
python3 -m harness.cli klt-request oscillator-timing --corners tt --backend local --solver refined-currents \
    --threads-per-worker 1 --timeout-s 3600 --supply "$(cat oscillator/testbench/supply_codes.txt)" \
    --codes 139 --out "$PWD/oscillator-timing/_klt/core/refined-tt139"
# run the two printed `klt sim` commands, then:
python3 -m harness.cli osc-record oscillator-timing oscillator-timing/_klt/core/default-tt139/report.json \
    --timing --corners tt --backend local \
    --refined-report oscillator-timing/_klt/core/refined-tt139/report.json
```

| Corner | Code | Setting | `CHG` max | `DRV` max | `CAP` max | Standby first / last window | Record |
|---|---|---|---:|---:|---:|---|---|
| tt | 139 | default / refined-currents | 2.36 / 2.36 uV | 0.76 / 0.76 uV | 10.4 / 10.4 uV | 6.757 / 6.748 nA; 6.760 / 6.748 nA | [20261228-012049-69fe74](oscillator-timing/records/20261228-012049-69fe74.md) |
| hh | 48 | default / refined-currents | 2.36 / 2.36 uV | 0.74 / 0.74 uV | 11.3 / 11.3 uV | 5.745 / 5.733 nA; 5.745 / 5.733 nA | [20261228-012049-388a0c](oscillator-timing/records/20261228-012049-388a0c.md) |
| ll | 218 | default / refined-currents | 2.36 / 2.36 uV | 0.80 / 0.80 uV | 9.5 / 9.5 uV | 7.120 / 7.108 nA; 7.120 / 7.108 nA | [20261228-012611-8c55af](oscillator-timing/records/20261228-012611-8c55af.md) |

Each record is `pass` with `R10_core_stopped` graded and `i_standby_monotone`
true; the Section 7.3 check stays `unresolved` as before.

`--timeout-s 60` is about three times the 17 to 19 s a code-sweep unit took
on the fleet's ngspice 47 (22 s on a local run). A job's units run together
on its instance's worker pool, eight wide on the fleet's 16-vCPU instances,
so a 128-unit job takes about 5 min; `--job-timeout-s 3000` states that
whole-job bound in place of the serial one (`--timeout-s` times the unit
count, 7680 s for 128 units, over the fleet's 3600 s ceiling), and
`klt sim --dry-run` raises no warning. Two jobs per corner need two fleet
launches where the serial bound needs five (`--hosts 5`, about 52 units
each), and launches are what the fleet's shared vCPU budget rations: on
2026-12-26 five shards submitted at once were never admitted in ten minutes
of `--wait-for-capacity 600` (two at a time, in eleven more), while in the
two-job form the first launch was admitted after 2.5 minutes and five of
the six jobs within about 20 (the sixth was refused through four passes
and resumed on its own).
`--capacity-retries 3` (klt's default) gives a job the fleet refuses three
further passes, each with its own 600 s wait, and `--max-in-flight 3`
keeps the other members in that wait meanwhile. A member the fleet never
launches ends `not_launched` with its shard jobs left `pending` in S3, and
the set then does not submit the members behind it while those jobs hold
fleet capacity: cancel them (`klt sim --cancel <job id>`, one per job id
in the envelope) and submit the request again when `klt sim --list-jobs`
shows vCPU headroom.
For a single `oscillator` code-sweep member, pass `--set-report` to retain
its batch-set envelope beside the report and its summary under `fleet.set`.
Timing and paired convergence records reject this option.

`osc-record` checks the report's deck digest against the selected testbench
with its embedded DUT. It reads the backend from the report and checks each
unit's process, supply and temperature against the selected corner. The retained
report has the home directory redacted to `$HOME`. Each report, and each
companion a record both checks and keeps (a timing or convergence pair's
requests and refined report, the merge manifest, the batch-set envelope), is
read once: the verdict, the record ID's digest suffix and the retained copy
all come from that read, so a file replaced on disk afterwards cannot split
one from the others. `phase-record` keeps its three reports the same way. A
report whose units never ran (a
refused launch, a lost shard) is recorded `error` with `report_problems`
grouped by cause and a `fleet` block holding the run's own account of what
was left unrun. What a record is asked depends on the corner and the sweep:
the reference sweep (`tt`, every code) is graded for R3's direction and step,
R4's span, interior code and R5's residual, and R2's nominal frequency; a
full sweep at `ll` / `hh` for R3, the interior code and R5 (R4's span and R2
belong to the reference corner); a `--subset` spot check for R3 between the
adjacent codes present and the interior-code condition, which it resolves
when the target falls between adjacent codes (`code_opt`), locates in a gap
(`code_opt_range`) when it does not, calls a clip when the target lies
beyond a measured end code, and leaves ungraded (`None`, so the record
fails) when the subset cannot tell.

## Experiments: `oscillator-convergence/`

The bench counts rising 0.9 V crossings from 5.015 to 21.015 µs. This is
the §7.1 window from 5 to 21 µs after the `EN` 50 % crossing. Each report
retains up to 1024 rising edges per code. The recorder checks the retained
edge times against the counter and checks that the frequency uses every
complete period in the window, with at least 64 periods. An incomplete
reduction leaves that code and its adjacent steps ungraded.
So does a failed §7.1 running-clock check: both window boundary gaps must be
within `T_max = 1/(0.95·f_mean)` and every cycle's frequency within 5 % of the
window mean. The record keeps the gaps and the deadline at each setting.
On the batch backend, each code that supplied a reading must name the fleet
job that ran it, and all those workers must report one simulator build and
thread setting across both runs. Units of an unlaunched shard stay unrun and
their pairs ungraded.

Stage the same sweep twice. `--solver default` uses the manifest settings:
since 2026-12-27 the bench declares `reltol=1e-4 vntol=1e-7 chgtol=1e-17`
(`options` in `testbench/tb.json`) at the deck's 0.2 ns maximum timestep,
because ngspice's own tolerances do not converge on this bench (below).
`--solver refined` divides the effective `reltol` and `vntol` by ten, divides
`chgtol` by a thousand, and halves the maximum timestep: `reltol` 1e-5,
`vntol` 1e-8, `chgtol` 1e-20 at 0.1 ns. `abstol` keeps its baseline
value. `osc-record --refined-report` checks the options reported by ngspice's
runner, the transient arguments echoed for each unit, and the measurement
definitions identified in the runner's init file. Both runs must use the
same grading window and measurements as the selected testbench. The default
run must match the manifest's transient and options, and both transients must
cover the entire grading window. The convergence experiment requires both reports.
The two requests need not hold the same codes: the refined run may cover a
subset of the default sweep's (the fleet admits the cheaper default shards
more readily than the refined ones). For the crossed supply axis, each
named source and voltage in a row of the smaller request must match a row
of the larger request. All other corner settings, models and exclusions
must match. Explicit `corners.units` lists are compared in full. Shared
codes must also have matching executed corners and supply voltages. Each
setting's R3 direction and magnitude flags cover every adjacent pair it
measured. The solver comparison uses only pairs measured at both settings.
Codes present at one setting only appear on the record's `Coverage` line and under
`convergence.codes_missing_from_*`. Each setting is graded by the codes it
really holds: one with every code is a full sweep whatever `--subset` says,
one without is graded as a spot check, and a record asked for a full sweep
states per setting whether the sweep is complete. The status is `fail` while
either setting lacks codes, so an unrun shard stays visible.

Read the pair table for a subset. Its solver interval is the refined signed
step plus or minus the sum of the two absolute frequency changes. A solver
pass requires both steps and that entire interval to lie in (0, 80] kHz.
A stable interval wholly outside that range on one side gives a solver
failure. A straddling interval, changed edge count, or period change of
0.05 % or more for either code leaves the comparison unresolved. Formal R3
also requires independent frequency enclosures for each code. Until those
exist, the formal pair verdict is `unresolved` and `R3_pairs_pass` is null.
Under `judge.point_estimates`, each setting with measurements records
`nearest_measured_code` and `nearest_measured_hz`, with ties going to the
lower code. The separate `code_opt` field appears only when the sweep or
spot check can select a calibration estimate. Even matching estimates
need independent frequency enclosures before §7.1 can establish the
winner, its code margins and the R2/R5 grades.
The record's overall status is `fail` when a required comparison is ungraded.

The committed records are two pairs, each one local unit per code and
setting, on the netlist with the low comparator's keepers:

```sh
TT48_49="vvdd=1.8,1.8,vt0=0,1.8,vt1=0,0,vt2=0,0,vt3=0,0,vt4=1.8,1.8,vt5=1.8,1.8,vt6=0,0,vt7=0,0"
python3 -m harness.cli klt-request oscillator-convergence --corners tt --backend local --timeout-s 1800 \
    --supply "$TT48_49" --out "$PWD/oscillator-convergence/_klt/tt-48-49-default"
python3 -m harness.cli klt-request oscillator-convergence --corners tt --backend local --solver refined \
    --timeout-s 1800 --supply "$TT48_49" --out "$PWD/oscillator-convergence/_klt/tt-48-49-refined"
# run the two printed `klt sim` commands, then:
python3 -m harness.cli osc-record oscillator-convergence \
    oscillator-convergence/_klt/tt-48-49-default/report.json --corners tt --subset \
    --refined-report oscillator-convergence/_klt/tt-48-49-refined/report.json
```

The retakes use every complete period in the window. The signed step in
the table is positive when the frequency decreases as the code increases.

| Corner | Codes | Default step | Refined step | Largest period change | Solver verdict | Formal R3 | Record |
|---|---|---:|---:|---:|---|---|---|
| tt | 48–49 | 79.2 kHz | 45.1 kHz | 0.2453% | unresolved | unresolved | [20261226-213934-1af240](oscillator-convergence/records/20261226-213934-1af240.md) |
| ll | 1–2 | 63.4 kHz | 62.1 kHz | 0.0078% | pass | unresolved | [20261226-214227-976c3c](oscillator-convergence/records/20261226-214227-976c3c.md) |

The new `ll` record supersedes `20261226-204950-22ae8a`, whose
400-edge cap reduced only 399 periods per code. The complete reductions
use 442 periods for code 1 and 441 for code 2 at each setting. The new
`tt` record supersedes `20261226-204950-361f74` with the executed
transient and edge counts. A second refinement and independent frequency
bounds are still outstanding.

The revised bank's Section 7.1 records (2026-12-27, batch fleet) pair a
complete default-setting sweep with a refined subset of its codes: the key
codes and the codes bracketing 16 MHz, 19 at `tt` and `ll` and 23 at `hh`.
Each is `fail` because the refined setting holds a subset and the default
sweep is not converged (`design/design-notes.md`).

| Corner | Codes default / refined | Nearest measured code to 16 MHz, default / refined | Largest refined step measured | Regraded record |
|---|---|---|---|---|
| tt | 256 / 19 | 139 (15.9704 MHz) / 139 (15.9870 MHz) | 57.4 kHz | [20261227-031341-679412](oscillator-convergence/records/20261227-031341-679412.md) |
| ll | 256 / 19 | 218 (16.0187 MHz) / 218 (16.0184 MHz) | 66.6 kHz | [20261227-031342-eeccab](oscillator-convergence/records/20261227-031342-eeccab.md) |
| hh | 256 / 23 | 47 (16.0039 MHz) / 48 (15.9958 MHz) | 50.6 kHz | [20261227-031342-1d5f78](oscillator-convergence/records/20261227-031342-1d5f78.md) |

These records replay the original fleet requests and reports. Default
reversals at `tt` and `ll` withhold single-setting calibration estimates.
At `hh` the default sweep selects 47 and the refined subset selects 48.
All three corners still need full refined coverage and independent
frequency enclosures for formal calibration.

They were taken at the bench's earlier default, ngspice's own tolerances
(`reltol` 1e-3, `vntol` 1e-6, `chgtol` 1e-14), and remain the records of
that setting. The committed bench now declares tighter ones, so `osc-record`
replays them only against the retained copy of the earlier bench,
`tests/fixtures/ngspice-default-bench/sim/oscillator-convergence` (the DUT
is unchanged, sha256 `adc604e0…`).

At the declared settings the first three paired records (2026-12-27,
batch fleet) pair each corner's declared-default subset with the
`reltol` 1e-5 run of the codes bracketing 16 MHz. Each is `fail`:
neither setting holds a complete sweep, and the refined jobs lost units
to OOM kills. Every code measured at both settings moved 22 to 32 ppm
under refinement. Four distinct adjacent pairs pass the solver comparison
at the declared settings.

| Corner | Codes, default / refined | Pairs at both settings | Step, default / refined | Nearest measured code to 16 MHz, default / refined | Record |
|---|---|---|---|---|---|
| tt | 19 / 6 | 138–139, 141–142, 142–143 | all `pass` (52 to 54 kHz) | 139 (15.9877 MHz) / 139 (15.9874 MHz) | [20261227-055547-f45f72](oscillator-convergence/records/20261227-055547-f45f72.md) |
| ll | 19 / 3 | 218–219 | `pass` (39.4 / 39.3 kHz) | 218 (16.0193 MHz) / 218 (16.0188 MHz) | [20261227-055153-af1357](oscillator-convergence/records/20261227-055153-af1357.md) |
| hh | 23 / 3 | none (codes 47, 49, 51) | — | 48 (15.9966 MHz) / 47 (16.0318 MHz) | [20261227-055100-7bca69](oscillator-convergence/records/20261227-055100-7bca69.md) |
| tt, shard 129–171 | 43 / 6 | 138–139, 141–142, 142–143 | all `pass`; 42 default pairs strictly decreasing, largest 57.1 kHz | 139 (15.9877 MHz) / 139 | [20261227-063527-53590f](oscillator-convergence/records/20261227-063527-53590f.md) |
| hh, shard 43–85 | 43 / 3 | none (codes 47, 49, 51) | 42 default pairs strictly decreasing, largest 36.4 kHz | 48 (15.9966 MHz) / 47 | [20261227-063829-3ed64b](oscillator-convergence/records/20261227-063829-3ed64b.md) |
| tt, members 86–171 | 86 / 6 | 138–139, 141–142, 142–143 | all `pass`; 85 default pairs strictly decreasing, largest 57.5 kHz (128 to 129) | 139 / 139 | [20261227-094755-bbc908](oscillator-convergence/records/20261227-094755-bbc908.md) |
| hh, members 0–171 | 172 / 7 | 45–46, 46–47, 49–50, 50–51, 51–52 | all `pass` (35.0 to 36.0 kHz); 171 default pairs strictly decreasing, largest 50.5 kHz (128 to 129) | 48 (15.9966 MHz) / 47 (48 OOM-killed) | [20261227-094722-907ee7](oscillator-convergence/records/20261227-094722-907ee7.md) |
| tt, complete | 256 / 6 | 138–139, 141–142, 142–143 | all `pass`; 255 default pairs strictly decreasing, largest 57.5 kHz (128 to 129) | 139 (15.9877 MHz) / 139 | [20261227-134224-fef058](oscillator-convergence/records/20261227-134224-fef058.md) |
| ll, complete | 256 / 3 | 218–219 | `pass` (39.4 / 39.3 kHz); 255 default pairs strictly decreasing, largest 66.7 kHz (128 to 129) | 218 (16.0193 MHz) / 218 | [20261227-124950-a9fc7f](oscillator-convergence/records/20261227-124950-a9fc7f.md) |
| hh, complete | 256 / 7 | 45–46, 46–47, 49–50, 50–51, 51–52 | all `pass` (35.0 to 36.0 kHz); 255 default pairs strictly decreasing, largest 50.5 kHz (128 to 129) | 48 (15.9966 MHz) / 47 (48 OOM-killed) | [20261227-125012-97eee4](oscillator-convergence/records/20261227-125012-97eee4.md) |

The three complete rows are the single-job members of the next section merged
with each corner's earlier record (for `tt` and `hh`, that record's merged
report as one shard); the two rows before them are the previous set's
members merged with each corner's earlier shard. The `hh` refined report of the last row is the
job `klt-sim-24161d193423` the fleet had failed at the job ceiling, collected
with `--attach`: 7 of its 8 codes ran.

```sh
# the complete default sweeps at the declared default: six shards of about
# 43 units a corner (a default unit takes 350 to 550 s on the fleet)
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt,ll,hh \
    --hosts 6 --timeout-s 1200 --job-timeout-s 3600 --capacity-retries 3 \
    --supply "$(cat oscillator/testbench/supply_codes.txt)" \
    --out "$PWD/oscillator-convergence/_klt/sweep-3corners"
# the eight refined codes bracketing 16 MHz at tt, split 3, 3, 2 so each
# shard fits one round even on a 32 GiB instance
TT136_143=$(jq -r '.corners.supply_v | to_entries | map("\(.key)=\(.value | join(","))") | join(",")' \
    oscillator-convergence/runs/20261227-055547-f45f72/refined-request.json)
python3 -m harness.cli klt-request oscillator-convergence --corners tt --solver refined --hosts 3 \
    --timeout-s 3500 --job-timeout-s 3600 --mem-per-worker-mb 8000 \
    --supply "$TT136_143" \
    --out "$PWD/oscillator-convergence/_klt/refined-tt"
# run the printed commands, then one record a corner (no --subset: the record names what is missing)
python3 -m harness.cli osc-record oscillator-convergence \
    oscillator-convergence/_klt/sweep-3corners/out/tt/report.json --corners tt \
    --refined-report oscillator-convergence/_klt/refined-tt/report.json
```

At the declared default (2026-12-27, c7i.4xlarge, ngspice 47, 8 workers)
a default unit took a median 362 s at `tt`, 374 s at `ll` and 348 s at
`hh`, the longest 552 s (`ll`); the periods scatter 0.12 to 0.27 ps rms a
code. At ngspice's defaults, on m6i.4xlarge the same day, the medians
were 107 to 115 s and the refined units (the three tolerances at the 0.1
ns step) 495 to 525 s. At `reltol` 1e-5 the first two `tt` units took
1417 and 1441 s (`klt-sim-1e382f7ecfdb`). In the later eight-code brackets
the hosts OOM-killed five units each at `ll` and `hh` on 32 GiB and two
at `tt` on 64 GiB. The six surviving `tt`
units took 1858 to 1893 s each. Two rounds at that pace exceed the fleet's
3600 s job limit before overhead.

No report records a unit's peak memory, so the 8000 MiB used here is a
planning assumption drawn from those OOM kills, not a per-process
measurement. Use `--mem-per-worker-mb 8000` to limit concurrency and size each refined
shard for a single round. Allow at most three codes per job when the fleet
can assign a 32 GiB instance, or seven if every job is guaranteed 64 GiB.
A 256-code refined sweep then takes 86 or 37 shards per corner, respectively.
Each of the six 43-unit default shards runs in six rounds, about 35 min,
against the fleet's 3600 s ceiling. The 3 µs sweep takes 17 to 24 s per unit.

Capacity is rationed per launch, and a `--batch-set` member whose shard the
fleet never launches is left pending in S3, holding a reservation, while the
set does not start the members behind it. Cancelling those jobs
(`klt sim --cancel <job id>`) releases the hold at once. A set stopped after
some of its shards launched is collected per member: `klt sim <member
request> --backend batch --attach <out>/<member>/batch-shards.json` waits for
the launched shards and merges them into a `batch` report, and `--resume` on
the member's own `-o` directory harvests the finished shards and submits only
the units that never ran. Record those reports, not the shard or member
report the set writes itself: that one can label fleet-run units
`local-parallel` (klayout-tools#11407), and `osc-record` reads the backend
from the report.

### The default sweeps as single-job members (`--member-units`)

A 43-unit shard re-launched only once its request's other shards have
finished (`klt sim`'s `--capacity-retries`), so a six-shard corner idles
while the fleet is full. The complete default sweeps at the declared
settings were therefore staged as single-job members of one set
(`klt-set-request --member-units 43`, 2026-12-27): the set keeps
`--max-in-flight` members in flight and starts the next as one finishes,
re-submits a member the fleet refuses and resumes one whose Spot instance is
reclaimed. Each member is named `<corner>-<first>-<last>` and its report
lands at `<out>/out/<member>/report.json` (labelled `batch`).

```sh
# the three corners' default sweeps at the declared default, 43 codes a member
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt,ll,hh \
    --member-units 43 --timeout-s 1200 --job-timeout-s 3600 --capacity-retries 3 \
    --supply "$(cat oscillator/testbench/supply_codes.txt)" \
    --max-in-flight 6 --out "$PWD/oscillator-convergence/_klt/members"
# run the printed `klt sim --batch-set ... --wait-for-capacity 600`, adding
# --retry-interrupted 2; then one corner: merge the members the fleet ran
# (and any shard record committed earlier) into the report one request would
# have written, and record it against the corner's refined report
python3 -m harness.cli klt-merge-request oscillator-convergence \
    oscillator-convergence/_klt/members/out/tt-000-042/report.json \
    oscillator-convergence/_klt/members/out/tt-043-085/report.json ... \
    --out "$PWD/oscillator-convergence/_klt/members/merged-tt"
klt sim-merge ...                       # the command klt-merge-request prints
python3 -m harness.cli osc-record oscillator-convergence \
    oscillator-convergence/_klt/members/merged-tt/klt-report.json --corners tt \
    --refined-report <the corner's refined report>
```

`--codes <first>[-<last>][,...]` keeps only those rows of the supply sweep, so
a corner's open stretches are staged without re-running the codes a record
already holds, and each member is named by the codes it holds
(`--codes 0-85,172-255 --member-units 43` stages `tt-000-042`, `tt-043-085`,
`tt-172-214` and `tt-215-255`). The member size is a `klt-set-request`
argument, so a set that mixes sizes is staged one call a size and submitted
as one `--batch-set` over the staged requests; a member's request then sits
under `<out>/<corner>/<member>/`, where `klt-merge-request` and `osc-record`
find it beside the one `out/` tree.

`klt-merge-request` writes the merge manifest (`merge-manifest.json`: a
shard a member, named after its request, pinned by its SHA-256 and carrying
its report's ordered `corner_id` list) and, as `default-request.json`, the
request over the members' union; it refuses a report that is not exactly its
request's units, or two members holding a code. An earlier merged report
stands as one shard of a later merge: give it that record's `klt-report.json`
with its `default-request.json` beside it. The members must still agree on
everything but their supply rows, their `remote` sharding and their capacity
retries. `klt sim-merge` nests such a shard's job blocks and digests one
list deep, and the recorder reads them leaf by leaf, so `merge.shards[]`
shows the earlier merge as one shard and every code still names its job. `klt sim-merge` recomputes
the rollups over the union and writes `environment.remote` and
`environment.netlist_sha256` as lists, one entry a shard, plus a `merge`
block; the recorder reads them shard by shard, so every code still names the
fleet job and worker that ran it. A shard of a member the fleet never ran is
absent from the merged report and shows on the record's `Coverage` line.

Size a member for the instance it may land on. A 43-unit member is six
rounds of eight workers: 2262 s on c7i.4xlarge and 2544 s on c6i.4xlarge
(370 s a unit), but on m6i.4xlarge, where an `ll` unit takes 450 to 550 s,
the `ll` 0–42 member hit the fleet's 3600 s ceiling (`batch_job_timeout`,
`klt-sim-70e8b363cf06`) and retained no unit, and the set does not retry a
timed-out member. Stage the `ll` stretches as 22-unit members (three rounds)
and expect 43 units to hold only on the faster instance types.

The 2026-12-27 set (submitted 07:42Z, 18 members) ran four members to a
finish, `hh` 0–42, 86–128 and 129–171 and `tt` 86–128, recorded with each
corner's earlier shard as the last two rows of the table above. The `ll`
0–42 member is the ceiling loss; `tt` 0–42 and `ll` 43–85 were reclaimed by
Spot twice and their relaunches, with the two 22-unit members `ll` 0–42 was
re-staged as, were cancelled through `klt sim --cancel` seconds after they
started executing; the members launched after 09:30Z were still running
when the records were written (`design/design-notes.md`). That worktree's
staging directory went with it, so the six members still running then were
never collected: a member is recoverable only through its request and its
`batch-receipt.json`.

The second set (submitted 11:11Z, 18 members staged with `--codes`: `ll`
0–255 as twelve 22-unit members, `tt` 0–85 and 172–255 and `hh` 172–255 as
43-unit members) landed every `ll` and `hh` code and all of `tt` but 43–85
(`design/design-notes.md`). One Spot reclamation took four `ll` members at
11:48Z; the set holds each interrupted member's slot through klt's 1800 s
`interrupted` grace before `--retry-interrupted` resumes it, so the set was
stopped and the four re-staged in a second `--batch-set` with the five
members it had not launched. Two members still running were collected on
their own jobs: `klt sim <request> --backend batch --attach <job id>`
needs the request as the set submitted it, which is the staged request with
`batch.capacity_retries` added (the set injects it, and it is not one of the
submission-only fields klt strips from the receipt digest), and the request
must sit inside the checkout, or the collected report records its deck as a
`repo` path where the set's reports record the gitignored deck as
`external`, and `klt sim-merge` refuses the mixed shards. `--resume` on a
member's directory does not follow a set's receipt: it submitted the two
members again, and those duplicate jobs were cancelled.

### The refined sweeps as single-job members (`--solver refined`)

A refined unit takes 1400 to 1900 s and about 10 GiB (the eight-code
brackets were OOM-killed above), so the refined sweeps are staged as
single-job members with `--mem-per-worker-mb 10000`. That narrows the
worker pool to five on the m6i.4xlarge the fleet assigns (64 GiB; the
`tt` 148–153 member reports `worker_max_workers` 5), so a five-code member
is one round of five workers, about 1900 s. A six-code member runs its
sixth code alone in a second round: `tt` 148–153 took 3499 s for six codes
of 1727 to 1796 s each, 100 s under the fleet's 3600 s ceiling, and a
member of nine or more codes runs past it and is lost. Stage five codes a
member, then; a member the fleet places on a 32 GiB instance runs two
rounds and is lost too.
`--codes` keeps its ranges in the order given and pairs consecutive codes
into a member (`--codes 118-135,171-182,104-107,136 --member-units 2`
stages `tt-118-119` to `tt-134-135`, `tt-171-172` to `tt-181-182`,
`tt-104-105`, `tt-106-107` and the singleton `tt-136-136`; a singleton is
placed last so no member pairs two stretches). The set launches its members
in the order their requests stand on the `--batch-set` command line, so
that line, not `--codes`, is where the codes nearest 16 MHz at each corner
go first (interleaved corner by corner), then outward.
The members are merged per corner as the default ones are, with
`klt-merge-request --as refined`, which writes the merged report and request
under the refined names `osc-record --refined-report` reads; an earlier
merged refined report stands as one shard of a later merge like a default
one. Both merges are staged in separate directories, each with its own
`merge-manifest.json`. For each merged report the recorder checks the
shard IDs, request paths and digests, and ordered corner coverage against
the report. It retains the refined manifest as `refined-merge-manifest.json`.

```sh
# tt's refined sweep, five codes a member, the codes nearest 16 MHz first
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt --solver refined \
    --member-units 5 --mem-per-worker-mb 10000 --timeout-s 3500 --job-timeout-s 3600 \
    --capacity-retries 3 --supply "$(cat oscillator/testbench/supply_codes.txt)" \
    --codes 137-141,135-136,142-143,132-134,144-146,... --out "$PWD/oscillator-convergence/_klt/refined-members/tt"
# run the printed `klt sim --batch-set ... --wait-for-capacity 600` over the
# members in priority order (corner by corner in turn), then per corner:
python3 -m harness.cli klt-merge-request oscillator-convergence \
    oscillator-convergence/_klt/refined-members/out2/tt-154-159/report.json ... \
    --as refined --out "$PWD/oscillator-convergence/_klt/refined-members/merged-tt"
klt sim-merge ...                       # the command klt-merge-request prints
python3 -m harness.cli osc-record oscillator-convergence \
    <the corner's merged default klt-report.json> --corners tt \
    --refined-report oscillator-convergence/_klt/refined-members/merged-tt/refined-klt-report.json
```

To extend the existing refined sweep with a singleton, pin it to one
thread. The merge checks that every unit in both reports passed and that
every worker, including those in the earlier merge, reported one thread.
The merged request carries that pin. For `ll` code 215 use the same commands
with `ll`, `215` and bundle `20261227-182754-eb57ba`.

```sh
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt --codes 136 \
    --solver refined --threads-per-worker 1 --mem-per-worker-mb 10000 \
    --timeout-s 3500 --job-timeout-s 3600 --capacity-retries 3 \
    --supply "$(cat oscillator/testbench/supply_codes.txt)" --out "$PWD/oscillator-convergence/_klt/tt-136"
# Run the printed batch command, then stage the merge.
python3 -m harness.cli klt-merge-request oscillator-convergence \
    oscillator-convergence/runs/20261227-182753-b3d4b9/refined-klt-report.json \
    oscillator-convergence/_klt/tt-136/out/tt/report.json \
    --as refined --out "$PWD/oscillator-convergence/_klt/merged-tt-136"
```

Stage the members under one root (`<root>/<corner>/<member>/`) and submit
with `-o <root>/out` (or `out2` for a second set over the same members), so
`klt-merge-request` finds each member's request beside the `out/` tree. A
set may mark a member `not_launched` whose job the fleet then launches
(`klt-sim-db430f9d6351`, 2026-12-27: `allocation_confirmed` in its
`batch-receipt.json`, `running` by `--job-status`); collect such a member
with `klt sim <request> --backend batch --attach <job id>` and include its
report in the merge like any member's. Collect a job whose client is gone
the same way, into the tree `klt sim` would have written (`-o <root>/out/
<member>` for a set member, the request's own directory for a single
request): `osc-record` and `klt-merge-request` find a report's request
beside its `out/` tree or beside the report, and refuse one collected
elsewhere (`no staged request beside`). A submission the client abandoned
before the fleet launched it stays `pending` in S3 and holds a launch
reservation; cancel it (`klt sim --cancel <job id>`) before staging it
again.

A six-code member was a coin flip at the ceiling on 2026-12-27: of the
fifteen the earlier session submitted, five came home (3389 to 3582 s) and
nine were killed at 3600 to 3624 s with every unit lost and nothing
recovered, the tenth never launched. The five-code members that replaced
them ran 1921 to 2002 s, one round.

The fleet chooses the instance type, not the request. On 2026-12-27
(evening) the three five-code members of the first set all landed on
32 GiB `c6i`/`c7i.4xlarge` instances, where a 10000 MiB hint gives a pool
of two and five codes take three rounds; they were cancelled 41 min in
with no unit retained, and the open stretches were restaged two codes a
member (`--member-units 2`, every member `--threads-per-worker 1`, so its
workers report the pin the earlier merges are checked against). A
two-code member is one round on any instance: 1288 to 1438 s a unit on
`c7i.4xlarge`, 1846 to 1933 s on `c6i.4xlarge` and 1829 to 1856 s on
`m6i.4xlarge`. The two singletons of that set (`tt` 159, `ll` 215) carry
`peak_rss_bytes`, which only a unit running in isolation reports: 9.27 GiB
at `tt` 159 and 10.04 GiB at `ll` 215, against the 10000 MiB hint and the
8000 MiB planning assumption above. Three such units do not fit a 32 GiB
instance, and the `ll` unit's 1945 s on an `m6i.4xlarge` of its own shows
a lone pinned worker takes as long as a pooled one.

The twelve two-code members of that set were merged per corner with each
corner's earlier refined report and recorded against its complete default
sweep (2026-12-27, batch fleet):

```sh
# two codes a member, every member pinned to one thread; one klt-set-request
# a corner under one root, then one --batch-set over the staged requests
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt \
    --solver refined --member-units 2 --mem-per-worker-mb 10000 --threads-per-worker 1 \
    --timeout-s 3500 --job-timeout-s 3600 --capacity-retries 3 \
    --supply "$(cat oscillator/testbench/supply_codes.txt)" --codes 154-155,156-157,158 \
    --out "$PWD/oscillator-convergence/_klt/refined7/tt"
# per corner: the earlier merged refined report stands as one shard
python3 -m harness.cli klt-merge-request oscillator-convergence \
    oscillator-convergence/runs/20261227-182753-b3d4b9/refined-klt-report.json \
    oscillator-convergence/_klt/refined6/out/tt-159-159/report.json \
    oscillator-convergence/_klt/refined7/out/tt-154-155/report.json ... \
    --as refined --out "$PWD/oscillator-convergence/_klt/merged/tt"
klt sim-merge ...                       # the command klt-merge-request prints
python3 -m harness.cli osc-record oscillator-convergence \
    oscillator-convergence/runs/20261227-182753-b3d4b9/klt-report.json --corners tt \
    --refined-report oscillator-convergence/_klt/merged/tt/refined-klt-report.json
```

| Corner | Codes, default / refined | Refined pairs | Pairs added at both settings | Nearest measured code to 16 MHz, default / refined | Record |
|---|---|---|---|---|---|
| tt | 256 / 44 | 42: 40 `pass`, 2 `unresolved`; all strictly decreasing, largest 53.9 kHz | 153–160: 7 `pass` (45.6 to 48.4 kHz) | 139 (15.9877 MHz) / 139 (15.9874 MHz) | [20261227-215505-b3d4b9](oscillator-convergence/records/20261227-215505-b3d4b9.md) |
| hh | 256 / 41 | 40: all `pass`; all strictly decreasing, largest 39.1 kHz | 32–45: 13 `pass` (36.1 to 38.3 kHz) | 48 (15.9966 MHz) / 48 (15.9962 MHz) | [20261227-220506-9e9cdd](oscillator-convergence/records/20261227-220506-9e9cdd.md) |
| ll | 256 / 20 | 19: 17 `pass`, 2 `unresolved`; all strictly decreasing, largest 42.1 kHz | 209–216: 7 `pass` (39.5 to 41.1 kHz) | 218 (16.0193 MHz) / 218 (16.0188 MHz) | [20261227-215506-eb57ba](oscillator-convergence/records/20261227-215506-eb57ba.md) |

The refined setting now holds `tt` 108–117 and 137–170, `hh` 28–68 and
`ll` 205–224 without a gap inside each stretch. All three records are
`fail` only because the refined setting holds a subset; the complete
refined sweeps and the independent enclosures remain open.

### The refined sweeps extended a third time (`--codes`, 2026-12-27, night)

`tt`'s gap between its two refined stretches (118 to 136, the unpinned
singleton 136 rerun pinned) and the codes next to each corner's stretch
were staged two codes a member under one root
(`oscillator-convergence/_klt/refined8/<corner>/`), every member pinned to
one thread, and submitted as one `--batch-set` in the order the `tt` gap,
then `ll` and `hh` outward from 16 MHz:

```sh
SUP="$(cat oscillator/testbench/supply_codes.txt)"
# tt: nine members over 118–135, six over 171–182, two over 104–107 and the
# singleton 136 last; hh: --codes 69-80,22-27,81-86; ll: --codes 225-236,195-204,237-242
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt \
    --solver refined --member-units 2 --mem-per-worker-mb 10000 --threads-per-worker 1 \
    --timeout-s 3500 --job-timeout-s 3600 --capacity-retries 3 --supply "$SUP" \
    --codes 118-135,171-182,104-107,136 --out "$PWD/oscillator-convergence/_klt/refined8/tt"
# one --batch-set over the staged requests in that order; the 600 s wait
# stalled (below), so the unlaunched members were resubmitted with a longer one
klt sim --batch-set <requests, nearest 16 MHz first> --max-in-flight 10 \
    --capacity-retries 2 --retry-interrupted 2 --format json --portable-paths \
    --wait-for-capacity 1800 -o "$PWD/oscillator-convergence/_klt/refined8/out2" \
    --report-out "$PWD/oscillator-convergence/_klt/refined8/set-report2.json"
# per corner: the earlier merged refined report stands as one shard
python3 -m harness.cli klt-merge-request oscillator-convergence \
    oscillator-convergence/runs/20261227-215505-b3d4b9/refined-klt-report.json \
    oscillator-convergence/_klt/refined8/out/tt-136-136/report.json \
    oscillator-convergence/_klt/refined8/out2/tt-118-119/report.json ... \
    --as refined --out "$PWD/oscillator-convergence/_klt/refined8/merged/tt"
klt sim-merge ...                       # the command klt-merge-request prints
python3 -m harness.cli osc-record oscillator-convergence \
    oscillator-convergence/runs/20261227-215505-b3d4b9/klt-report.json --corners tt \
    --refined-report oscillator-convergence/_klt/refined8/merged/tt/refined-klt-report.json
```

| Corner | Codes, default / refined | Refined pairs | Pairs added at both settings | Nearest measured code to 16 MHz, default / refined | Record |
|---|---|---|---|---|---|
| tt | 256 / 65 | 64: 62 `pass`, 2 `unresolved`; all strictly decreasing, largest 57.4 kHz (128→129) | 118–137 and 170–172: 22 `pass` (23.0 to 57.4 kHz) | 139 (15.9877 MHz) / 139 (15.9874 MHz) | [20261228-002554-b3d4b9](oscillator-convergence/records/20261228-002554-b3d4b9.md) |
| hh | 256 / 61 | 60: all `pass`; all strictly decreasing, largest 40.2 kHz (22→23) | 22–28 and 68–82: 20 `pass` (30.7 to 40.2 kHz) | 48 (15.9966 MHz) / 48 (15.9962 MHz) | [20261228-002555-9e9cdd](oscillator-convergence/records/20261228-002555-9e9cdd.md) |
| ll | 256 / 42 | 41: 39 `pass`, 2 `unresolved`; all strictly decreasing, largest 44.4 kHz (195→196) | 195–205 and 224–236: 22 `pass` (36.1 to 44.4 kHz) | 218 (16.0193 MHz) / 218 (16.0188 MHz) | [20261228-002556-eb57ba](oscillator-convergence/records/20261228-002556-eb57ba.md) |

The refined setting now holds `tt` 108–172, `hh` 22–82 and `ll` 195–236,
each one stretch. A unit took 1260 to 1527 s on `c7i.4xlarge` (49 units),
1888 to 1958 s on `c6i.4xlarge` and 1664 to 1930 s on `m6i.4xlarge`; the
pinned singleton `tt` 136 took 1382 s and
reports a 9.85 GiB peak. The members staged for `tt` 173–182 and 104–107,
`hh` 83–86 and `ll` 237–242 were not submitted.

### The refined sweeps extended a fourth time (`--codes`, 2026-12-28, night)

The same open stretches were staged again under one root
(`oscillator-convergence/_klt/refined9/<corner>/`), two codes a member and
pinned to one thread, and submitted as one `--batch-set` of 55 members in
the order `tt` 173–182, 104–107, 183–192 and 94–103, `hh` 83–92, 12–21,
93–98 and 2–11, and `ll` 237–246, 185–194, 247–254, 175–184 and 255,
interleaved corner by corner outward from 16 MHz:

```sh
SUP="$(cat oscillator/testbench/supply_codes.txt)"
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt \
    --solver refined --member-units 2 --mem-per-worker-mb 10000 --threads-per-worker 1 \
    --timeout-s 3500 --job-timeout-s 3600 --capacity-retries 3 --supply "$SUP" \
    --codes 173-182,104-107,183-192,94-103 --out "$PWD/oscillator-convergence/_klt/refined9/tt"
# hh: --codes 83-92,12-21,93-98,2-11; ll: --codes 237-246,185-194,247-254,175-184,255
#   (a singleton must close the list: 175-184,255 pairs 255 with 175 otherwise)
klt sim --batch-set <the 55 requests in priority order> --max-in-flight 10 \
    --capacity-retries 2 --retry-interrupted 2 --format json --portable-paths \
    --wait-for-capacity 1800 -o "$PWD/oscillator-convergence/_klt/refined9/out" \
    --report-out "$PWD/oscillator-convergence/_klt/refined9/set-report.json"
# per corner: the earlier merged refined report stands as one shard
python3 -m harness.cli klt-merge-request oscillator-convergence \
    oscillator-convergence/runs/20261228-002554-b3d4b9/refined-klt-report.json \
    oscillator-convergence/_klt/refined9/out/tt-175-176/report.json ... \
    --as refined --out "$PWD/oscillator-convergence/_klt/refined9/merged/tt-final"
klt sim-merge ...                       # the command klt-merge-request prints
python3 -m harness.cli osc-record oscillator-convergence \
    oscillator-convergence/runs/20261228-002554-b3d4b9/klt-report.json --corners tt \
    --refined-report oscillator-convergence/_klt/refined9/merged/tt-final/refined-klt-report.json
```

| Corner | Codes, default / refined | Refined pairs | Pairs added at both settings | Nearest measured code to 16 MHz, default / refined | Record |
|---|---|---|---|---|---|
| tt | 256 / 73 | 71: 69 `pass`, 2 `unresolved`; all strictly decreasing, largest 57.4 kHz (128→129) | 175–182: 7 `pass` (40.5 to 41.8 kHz) | 139 (15.9877 MHz) / 139 (15.9874 MHz) | [20261228-030510-b3d4b9](oscillator-convergence/records/20261228-030510-b3d4b9.md) |
| hh | 256 / 69 | 68: all `pass`; all strictly decreasing, largest 40.2 kHz (22→23) | 82–90: 8 `pass` (29.6 to 30.5 kHz) | 48 (15.9966 MHz) / 48 (15.9962 MHz) | [20261228-030617-9e9cdd](oscillator-convergence/records/20261228-030617-9e9cdd.md) |
| ll | 256 / 48 | 47: 45 `pass`, 2 `unresolved`; all strictly decreasing, largest 44.4 kHz (195→196) | 236–242: 6 `pass` (35.1 to 35.9 kHz) | 218 (16.0193 MHz) / 218 (16.0188 MHz) | [20261228-030513-eb57ba](oscillator-convergence/records/20261228-030513-eb57ba.md) |

The refined setting now holds `tt` 108–172 and 175–182, `hh` 22–90 and
`ll` 195–242, 22 codes more than the night before; every added pair passes
the solver comparison, and the three codes nearest 16 MHz are unchanged at
both settings. The fleet was at its instance cap (50) and 400 to 700 vCPU
oversubscribed for the whole submission: of the ten members the set kept in
flight, eight waited through most of the 1800 s capacity window and were
resubmitted, and eleven of the 55 came home in the two hours of the session
(`tt` 175–182, `hh` 83–90, `ll` 237–242, every unit `pass`, up to 1697 s a
member on `m6i.4xlarge`). The members the fleet had launched and not
finished, and the ones it had not yet launched when the records were
written, are listed on the issue for the next session to `--attach` or
cancel before staging the stretch again.

Under an oversubscribed fleet (2026-12-27, 22:20Z: 640 vCPU budget at
-96, 15 launch reservations) the set's 600 s wait stalls it. Two of its
first eight members launched; the other six exhausted their wait in four
launch attempts each, the set wrote them `not_launched`, and their jobs
stayed `pending` in S3 with no client retrying their launch, so the set
started none of the 36 members behind them. Nothing in the log says so:
`<out>/set-manifest.json` shows the `error` / `not_launched` entries. The
remedy: stop the client (its launched jobs keep running), cancel each
pending job (`klt sim --cancel <job id>`), collect the launched members
with `--attach`, and resubmit the rest with `--wait-for-capacity 1800` and
set-level `--capacity-retries 2`; ten members then launched within three
minutes. A set with `--capacity-retries N` submits each member's request
with `batch.capacity_retries` N in place of the staged value, so `--attach`
on a member it launched needs the staged request rewritten to that value
(`resume_fingerprint_mismatch` otherwise); check it with
`klayout_tools.sim_batch_shards.receipt_request_sha256` against the
member's `batch-receipt.json`.

### The refined sweeps extended a fifth time (`--codes`, 2026-12-28, morning)

The night session's client was stopped with nine of its members launched
and none collected. Their staged requests had gone with that worktree, so
the eight whose jobs the fleet finished were staged again under the same
root (`oscillator-convergence/_klt/refined9/<corner>/`) and attached to
their jobs into the set's own `out/` tree; the ninth (`ll` 193–194) was
reclaimed by Spot and rerun with the next stretches. Those were staged two
codes a member under `oscillator-convergence/_klt/refined10/<corner>/`
(`tt` 183–192, 94–103, 193–202 and 84–93; `hh` 93–102, 12–17, 103–108 and
2–11; `ll` 193–194, 247–254, 185–190 and 175–184) and submitted as one
`--batch-set` of 49 members, interleaved corner by corner outward from
16 MHz:

```sh
SUP="$(cat oscillator/testbench/supply_codes.txt)"
# a member the fleet ran for an earlier client: stage its request where the
# set staged it and attach the job into <root>/out/<member>
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt \
    --solver refined --member-units 2 --mem-per-worker-mb 10000 --threads-per-worker 1 \
    --timeout-s 3500 --job-timeout-s 3600 --capacity-retries 2 --supply "$SUP" \
    --codes 104-107 --out "$PWD/oscillator-convergence/_klt/refined9/tt"
klt sim oscillator-convergence/_klt/refined9/tt/tt-104-105/tt-104-105.request.json \
    --backend batch --attach klt-sim-a8ebac971d22 --format json --portable-paths \
    -o "$PWD/oscillator-convergence/_klt/refined9/out/tt-104-105"
# hh: --codes 18-21,91-92, jobs 9442bd3e16ee, c7b8acd7d29d and 47cecf22a7f2;
#   ll: --codes 191-192,243-246, jobs 3d9fd463e258, 951d3adc3162 and 612c3491ce91
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt \
    --solver refined --member-units 2 --mem-per-worker-mb 10000 --threads-per-worker 1 \
    --timeout-s 3500 --job-timeout-s 3600 --capacity-retries 3 --supply "$SUP" \
    --codes 183-192,94-103,193-202,84-93 --out "$PWD/oscillator-convergence/_klt/refined10/tt"
klt sim --batch-set <the 49 requests, nearest 16 MHz first> --max-in-flight 10 \
    --capacity-retries 2 --retry-interrupted 2 --format json --portable-paths \
    --wait-for-capacity 1800 -o "$PWD/oscillator-convergence/_klt/refined10/out" \
    --report-out "$PWD/oscillator-convergence/_klt/refined10/set-report.json"
# per corner: the earlier merged refined report stands as one shard beside
# the attached members and the new members that came home
python3 -m harness.cli klt-merge-request oscillator-convergence \
    oscillator-convergence/runs/20261228-030510-b3d4b9/refined-klt-report.json \
    oscillator-convergence/_klt/refined9/out/tt-104-105/report.json ... \
    oscillator-convergence/_klt/refined10/out/tt-183-184/report.json ... \
    --as refined --out "$PWD/oscillator-convergence/_klt/refined10/merged/tt"
klt sim-merge ...                       # the command klt-merge-request prints
python3 -m harness.cli osc-record oscillator-convergence \
    oscillator-convergence/runs/20261228-030510-b3d4b9/klt-report.json --corners tt \
    --refined-report oscillator-convergence/_klt/refined10/merged/tt/refined-klt-report.json
```

| Corner | Codes, default / refined | Refined pairs | Pairs added at both settings | Nearest measured code to 16 MHz, default / refined | Record |
|---|---|---|---|---|---|
| tt | 256 / 91 | 88: 86 `pass`, 2 `unresolved`; all strictly decreasing, largest 57.4 kHz (128→129) | 94–97, 104–108 and 182–192: 17 `pass` (31.1 to 40.3 kHz) | 139 (15.9877 MHz) / 139 (15.9874 MHz) | [20261228-071026-b3d4b9](oscillator-convergence/records/20261228-071026-b3d4b9.md) |
| hh | 256 / 89 | 87: all `pass`; all strictly decreasing, largest 42.3 kHz (12→13) | 12–15, 18–22 and 90–102: 19 `pass` (28.2 to 42.3 kHz) | 48 (15.9966 MHz) / 48 (15.9962 MHz) | [20261228-071026-9e9cdd](oscillator-convergence/records/20261228-071026-9e9cdd.md) |
| ll | 256 / 64 | 63: 61 `pass`, 2 `unresolved`; all strictly decreasing, largest 45.2 kHz (192→193) | 191–195 and 242–254: 16 `pass` (33.1 to 45.2 kHz) | 218 (16.0193 MHz) / 218 (16.0188 MHz) | [20261228-071027-eb57ba](oscillator-convergence/records/20261228-071027-eb57ba.md) |

The refined setting now holds `tt` 94–97, 104–172 and 175–192, `hh` 12–15
and 18–102, and `ll` 191–254 in one stretch, 54 codes more than the night
before; every added pair passes the solver comparison, and the three codes
nearest 16 MHz are unchanged at both settings.

A job whose receipt went with its worktree is attached on the re-staged
request as it is: `--attach` verifies the request only against a
`batch-receipt.json` for the same job id, and with none it proceeds
(klayout-tools#4971), so `batch.capacity_retries` need not be rewritten.
The set's first ten members launched within three minutes of the 05:27Z
submission and came home by 06:03Z, the next ten as the fleet freed
budget; 19 members came home in the session, every unit `pass`, 1212 to
1473 s a unit on `c7i.4xlarge`, 1570 to 1672 s on `c6i.4xlarge` and 1553
to 2041 s on `m6i.4xlarge`. Two members (`ll` 185–186 and 251–252) used up
their 1800 s capacity window under a fleet 80 to 160 vCPU oversubscribed
and were re-submitted by the set, which cannot withdraw the first
submission (klayout-tools#10053): the `pending` job it leaves holds a
launch reservation, so cancel it (`klt sim --cancel <job id>`) or the
fleet counts it against every later launch. Two Spot reclamations took
`hh` 016–017 at 467 s and `ll` 187–188 at 1797 s; a set holds an
interrupted member's slot through the 1800 s grace before
`--retry-interrupted` resumes it, and the client was stopped inside that
grace, so both need a rerun. The members launched and not collected are
listed on the issue for the next session to `--attach`.

### The refined sweeps extended a sixth time (`--codes`, 2026-12-28, morning)

The fifth set's client was stopped with seven members launched and none
collected; all seven finished on the fleet (`tt` 98–103 and 193–194,
`hh` 103–104 and `ll` 185–186 and 189–190; every unit `pass`), so their
requests were staged again where that set had staged them
(`oscillator-convergence/_klt/refined10/<corner>/`) and the jobs attached
into that root's `out/` tree. The two members Spot had reclaimed (`hh`
016–017, `ll` 187–188) were rerun with the next stretches. Every code then
open at the refined setting was staged in one pass under
`oscillator-convergence/_klt/refined11/<corner>/` (`tt` 173–174, 84–93,
195–255 and 0–83; `hh` 16–17, 105–255 and 0–11, in two calls, the second
into `hh2/` because a root must not exist; `ll` 187–188, 175–184, 255 and
0–174, where the singleton 255 pairs with code 0), 256 members, and
submitted as one `--batch-set` in the order `tt` 173–174, `hh` 016–017 and
`ll` 187–188, then outward from 16 MHz, interleaved corner by corner:

```sh
SUP="$(cat oscillator/testbench/supply_codes.txt)"
# a member the 05:27Z set launched for an earlier client: stage its request
# where that set staged it and attach the job into <root>/out/<member>
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt \
    --solver refined --member-units 2 --mem-per-worker-mb 10000 --threads-per-worker 1 \
    --timeout-s 3500 --job-timeout-s 3600 --capacity-retries 2 --supply "$SUP" \
    --codes 98-103,193-194 --out "$PWD/oscillator-convergence/_klt/refined10/tt"
klt sim oscillator-convergence/_klt/refined10/tt/tt-098-099/tt-098-099.request.json \
    --backend batch --attach klt-sim-5c790a04a76c --format json --portable-paths \
    -o "$PWD/oscillator-convergence/_klt/refined10/out/tt-098-099"
# hh: --codes 103-104, job 3a08357d1868; ll: --codes 185-186,189-190, jobs 60ab463c97c8 and 6d67ae083eff
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt \
    --solver refined --member-units 2 --mem-per-worker-mb 10000 --threads-per-worker 1 \
    --timeout-s 3500 --job-timeout-s 3600 --capacity-retries 3 --supply "$SUP" \
    --codes 173-174,84-93,195-255,0-83 --out "$PWD/oscillator-convergence/_klt/refined11/tt"
# hh: --codes 16-17,105-114,2-11,115-125 and --codes 126-255,0-1 (into hh2/);
#   ll: --codes 187-188,175-184,255,0-174
klt sim --batch-set <the 256 requests, nearest 16 MHz first> --max-in-flight 10 \
    --capacity-retries 2 --retry-interrupted 2 --format json --portable-paths \
    --wait-for-capacity 1800 -o "$PWD/oscillator-convergence/_klt/refined11/out" \
    --report-out "$PWD/oscillator-convergence/_klt/refined11/set-report.json"
# Spot reclaimed six of the first ten at about 500 s; the client was stopped,
# its four launched jobs attached by hand into out/ (the staged request's
# batch.capacity_retries rewritten to the set's 2 first), and the set
# resubmitted over the other 252 members, the six first and twelve in flight
klt sim --batch-set <the 252 requests> --max-in-flight 12 \
    --capacity-retries 2 --retry-interrupted 2 --format json --portable-paths \
    --wait-for-capacity 1800 -o "$PWD/oscillator-convergence/_klt/refined11/out2" \
    --report-out "$PWD/oscillator-convergence/_klt/refined11/set-report2.json"
# per corner: the earlier merged refined report stands as one shard beside
# the attached members of both sets and the members the second set collected
python3 -m harness.cli klt-merge-request oscillator-convergence \
    oscillator-convergence/runs/20261228-071026-b3d4b9/refined-klt-report.json \
    oscillator-convergence/_klt/refined10/out/tt-098-099/report.json ... \
    oscillator-convergence/_klt/refined11/out/tt-173-174/report.json ... \
    oscillator-convergence/_klt/refined11/out2/tt-084-085/report.json ... \
    --as refined --out "$PWD/oscillator-convergence/_klt/refined11/merged-final/tt"
klt sim-merge ...                       # the command klt-merge-request prints
python3 -m harness.cli osc-record oscillator-convergence \
    oscillator-convergence/runs/20261228-071026-b3d4b9/klt-report.json --corners tt \
    --refined-report oscillator-convergence/_klt/refined11/merged-final/tt/refined-klt-report.json
```

| Corner | Codes, default / refined | Refined pairs | Pairs added at both settings | Nearest measured code to 16 MHz, default / refined | Record |
|---|---|---|---|---|---|
| tt | 256 / 125 | 123: 119 `pass`, 4 `unresolved`; all strictly decreasing, largest 57.4 kHz (128→129) | 77–82, 84–94, 97–104, 172–175 and 192–202: 35 (33 `pass`, 2 `unresolved`), 31.5 to 42.8 kHz | 139 (15.9877 MHz) / 139 (15.9874 MHz) | [20261228-100526-b3d4b9](oscillator-convergence/records/20261228-100526-b3d4b9.md) |
| hh | 256 / 117 | 116: all `pass`; all strictly decreasing, largest 45.0 kHz (0→1) | 0–12, 15–18 and 102–116: 29 `pass` (26.6 to 45.0 kHz) | 48 (15.9966 MHz) / 48 (15.9962 MHz) | [20261228-100528-9e9cdd](oscillator-convergence/records/20261228-100528-9e9cdd.md) |
| ll | 256 / 94 | 92: 88 `pass`, 4 `unresolved`; all strictly decreasing, largest 53.3 kHz (163→164) | 163–191 and 254–255: 29 (27 `pass`, 2 `unresolved`), 33.0 to 53.3 kHz | 218 (16.0193 MHz) / 218 (16.0188 MHz) | [20261228-100530-eb57ba](oscillator-convergence/records/20261228-100530-eb57ba.md) |

The refined setting now holds `tt` 77–82 and 84–202, `hh` 0–116 in one
stretch and `ll` 0 and 163–255, 92 codes more than the morning's records;
the 93 pairs added are 89 `pass` and 4 `unresolved`, all strictly
decreasing, none over 80 kHz at either setting, and the three codes nearest
16 MHz are unchanged at both settings. The four new `unresolved` pairs
(`tt` 101–102 and 102–103, `ll` 174–175 and 175–176) join the earlier four
on an edge count: a window-boundary crossing that falls inside the window
at one setting and outside it at the other (`tt` code 102, 279 rises at the
default setting and 278 refined; `ll` code 175, 287 and 286), while the two
steps agree within 0.1 kHz.

The first ten members launched within three minutes of the 07:57Z
submission, two of them after a capacity wait on a fleet at its vCPU
budget. Spot then reclaimed six of them between 496 and 573 s (`tt`
084–085 and 086–087, `hh` 010–011, 016–017 and 105–106, `ll` 175–176),
which would have sat out the set's 1800 s grace; the client was stopped
instead, and the set resubmitted at 08:25Z with twelve in flight, which the
fleet launched within 25 minutes without one capacity wait. 39 members came
home in the session and seven were attached, every unit `pass`, 1163 to
2229 s a unit on `c7i.4xlarge`, 1578 to 2088 s on `c6i.4xlarge` and 1521 to
2138 s on `m6i.4xlarge`. Seven members (`ll` 255–000, `hh` 000–001 and
002–003, `ll` 163–164, 165–166 and 167–168, `tt` 077–078) finished between
the set's polls or after the client was stopped and were attached by hand.
No job was lost at the 3600 s ceiling. The five members the fleet was
still running at 10:05Z are listed on the issue for the next session to
`--attach`; no `pending` job was left.

### The refined sweeps extended a seventh time (`--codes`, 2026-12-28, midday)

The sixth set's client was stopped with six members launched and none
collected; all six finished on the fleet (`tt` 075–076 and 203–204, `hh`
117–120, `ll` 159–162; every unit `pass`, `ll` 161–162 on the instance the
fleet gave it after a first Spot reclamation), so their requests were
staged again where that set had staged them
(`oscillator-convergence/_klt/refined11/<corner>/`, `batch.capacity_retries`
2, the second set's value) and the jobs attached into that root's `out/`
tree. Every code then open at the refined setting was staged in one pass
under `oscillator-convergence/_klt/refined12/<corner>/`, two codes a
member and pinned to one thread: `tt` 205–255, 0–74 and 83 in 64 members
(`tt-205-206` to `tt-253-254`, `tt-255-000` over the two ends of the range,
`tt-001-002` to `tt-073-074` and the singleton `tt-083-083`), `hh` 121–255
in 68 (`hh-255-255` last) and `ll` 1–158 in 79, 211 members, submitted as
one `--batch-set` of sixteen in flight at 10:37Z: the `tt` gap singleton
first, then outward from 16 MHz, interleaved corner by corner (`tt` 073–074
and 205–206 alternating below and above the covered stretch, `hh` 121–122
upward, `ll` 157–158 downward):

```sh
SUP="$(cat oscillator/testbench/supply_codes.txt)"
# a member the 07:57Z / 08:25Z sets launched for an earlier client: stage
# its request where that set staged it and attach the job into <root>/out/<member>
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt \
    --solver refined --member-units 2 --mem-per-worker-mb 10000 --threads-per-worker 1 \
    --timeout-s 3500 --job-timeout-s 3600 --capacity-retries 2 --supply "$SUP" \
    --codes 75-76,203-204 --out "$PWD/oscillator-convergence/_klt/refined11/tt"
klt sim oscillator-convergence/_klt/refined11/tt/tt-075-076/tt-075-076.request.json \
    --backend batch --attach klt-sim-04a73a302d62 --format json --portable-paths \
    -o "$PWD/oscillator-convergence/_klt/refined11/out/tt-075-076"
# tt-203-204 klt-sim-dcac3a39d1a7; hh (staged --codes 117-120): hh-117-118
#   klt-sim-94a21c9e0f6f, hh-119-120 klt-sim-9861767ec600; ll (--codes 159-162):
#   ll-159-160 klt-sim-7c2026d8992e, ll-161-162 klt-sim-04f5a932d87a
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt \
    --solver refined --member-units 2 --mem-per-worker-mb 10000 --threads-per-worker 1 \
    --timeout-s 3500 --job-timeout-s 3600 --capacity-retries 2 --supply "$SUP" \
    --codes 205-255,0-74,83 --out "$PWD/oscillator-convergence/_klt/refined12/tt"
# hh: --codes 121-255; ll: --codes 1-158
klt sim --batch-set <the 211 requests, nearest 16 MHz first> --max-in-flight 16 \
    --capacity-retries 2 --retry-interrupted 2 --format json --portable-paths \
    --wait-for-capacity 1800 -o "$PWD/oscillator-convergence/_klt/refined12/out" \
    --report-out "$PWD/oscillator-convergence/_klt/refined12/set-report.json"
# per corner: the earlier merged refined report stands as one shard beside
# the attached members and the members the set collected
python3 -m harness.cli klt-merge-request oscillator-convergence \
    oscillator-convergence/runs/20261228-100526-b3d4b9/refined-klt-report.json \
    oscillator-convergence/_klt/refined11/out/tt-075-076/report.json ... \
    oscillator-convergence/_klt/refined12/out/tt-083-083/report.json ... \
    --as refined --out "$PWD/oscillator-convergence/_klt/refined12/merged-final/tt"
klt sim-merge ...                       # the command klt-merge-request prints
python3 -m harness.cli osc-record oscillator-convergence \
    oscillator-convergence/runs/20261228-100526-b3d4b9/klt-report.json --corners tt \
    --refined-report oscillator-convergence/_klt/refined12/merged-final/tt/refined-klt-report.json
```

| Corner | Codes, default / refined | Refined pairs | Pairs added at both settings | Nearest measured code to 16 MHz, default / refined | Record |
|---|---|---|---|---|---|
| tt | 256 / 172 | 171: 163 `pass`, 8 `unresolved`; all strictly decreasing, largest 57.4 kHz (128→129) | 53–76, 83 and 203–224: 48 (44 `pass`, 4 `unresolved`), 31.5 to 38.5 kHz | 139 (15.9877 MHz) / 139 (15.9874 MHz) | [20261228-130441-b3d4b9](oscillator-convergence/records/20261228-130441-b3d4b9.md) |
| hh | 256 / 165 | 164: all `pass`; all strictly decreasing, largest 50.6 kHz (128→129) | 117–164: 48 `pass` (21.8 to 50.6 kHz) | 48 (15.9966 MHz) / 48 (15.9962 MHz) | [20261228-130442-9e9cdd](oscillator-convergence/records/20261228-130442-9e9cdd.md) |
| ll | 256 / 138 | 134: 126 `pass`, 8 `unresolved`; all strictly decreasing, largest 66.7 kHz (128→129) | 115–116, 119–122 and 125–162: 42 (38 `pass`, 4 `unresolved`), 23.4 to 66.7 kHz | 218 (16.0193 MHz) / 218 (16.0188 MHz) | [20261228-130442-eb57ba](oscillator-convergence/records/20261228-130442-eb57ba.md) |

The refined setting now holds `tt` 53–224 in one stretch, `hh` 0–164 in
one stretch and `ll` 0, 115–116, 119–122 and 125–255, 139 codes more than
the morning's records; the 138 pairs added are 130 `pass` and 8
`unresolved`,
all strictly decreasing, none over 80 kHz at either setting, and the three
codes nearest 16 MHz are unchanged at both settings. The eight new
`unresolved` pairs (`tt` 67–68, 68–69, 71–72 and 72–73; `ll` 119–120,
120–121, 134–135 and 135–136) are of the edge-count kind: one code of the
pair counts one rise fewer at one setting than at the other (`tt` 68, 72;
`ll` 120, 135), while the two steps agree within 0.1 kHz. The largest step at
`ll` is now the 128→129 bank boundary, 66.7 kHz, which the earlier
`ll` records could not reach because they held no code below 163 beside it.

The first sixteen launched within three minutes of the 10:37Z submission on
a fleet with 640 vCPU free. From 11:10Z the fleet filled to 16 to 160 vCPU
over its budget, and the members behind them waited on capacity: 39
launch refusals, each admitted within its 1800 s window. Spot reclaimed
five members at 12:48Z (`ll` 123–124, `tt` 225–226, `hh` 165–166, `ll`
113–114 and `tt` 051–052), which the set would have held through its 1800 s
grace; the client was stopped at 12:53Z instead, after 60 members had come
home, and the four that finished after it (`ll` 119–120 and 121–122, `tt`
053–054, `ll` 115–116) were attached by hand. 70 members (the six attached
and the 64 collected) hold 139 units, every unit `pass`, 1388 to 2373 s a
unit on `m6i.4xlarge`, 1408 to 2199 s on `c6i.4xlarge` and 1058 to 1941 s
on `c7i.4xlarge`; no unit was lost at the 3600 s ceiling and no `pending`
job was left. The seven members the fleet was still running at
13:05Z (`ll` 117–118, `hh` 167–168, `ll` 111–112, `tt` 227–228, `hh`
169–170, `ll` 109–110 and `tt` 049–050) are listed on the issue for the next session to `--attach` on their re-staged requests
under `_klt/refined12/<corner>/<member>/`, and the five Spot reclaimed
need a rerun.

ngspice's default tolerances do not converge on this bench, at `tt` as at
`ll`. In the retained `tt` pair (`runs/20261226-213934-1af240`) its
periods scatter by about 100 ps rms cycle to cycle while the refined
run's agree to under 1 ps, and the two codes' mean periods move by
0.079 % and 0.245 % under refinement. The complete default `tt` sweep of
2026-12-27 has 0.1 to 123.5 ps rms period scatter per code, 12 reversed
steps and 15 steps over 80 kHz. Of those 12 reversals, only code 0 to 1
was measured at both settings. Its frequency change was +38.2 kHz default
and −49.0 kHz refined. From code 1 to 2 the changes were −132.5 and
−48.7 kHz. All 13 refined adjacent pairs decreased and met the 80 kHz
bound. The 19 shared codes' mean periods moved by 0.003 to 0.412 %, and
none of the paired solver comparisons passed.

In the [local probe at `tt`, code 140](oscillator-convergence/runs/20261227-011648-local-probe-tt140/),
halving the maximum timestep alone left 22.8 ps rms period scatter and a
mean period 0.24 % from the fully refined run. At the original 0.2 ns step,
changing `reltol` (1e-3 to 1e-4), `vntol` (1e-6 to 1e-7) and `chgtol`
(1e-14 to 1e-17) together gave 0.17 ps rms scatter and a mean within
47 ppm of the fully refined run at 90 % of its runtime. The
[second probe](oscillator-convergence/runs/20261227-050800-local-probe-tt138-tolerances/),
at code 138, took the three apart: `reltol` 1e-4 alone leaves 19.6 ps rms,
`chgtol` 1e-17 alone 40.3 ps, gear order 2 at ngspice's defaults 84 ps
with the mean 0.85 % off, and the three together 0.22 ps at about half
the runtime of either alone. The bench therefore declares the three
together as its default (`testbench/tb.json`), and its refinement is
`reltol` 1e-5, `vntol` 1e-8, `chgtol` 1e-20 at 0.1 ns; the sweeps are
retaken at those settings.

### The refined sweeps extended an eighth time (`--codes`, 2026-12-28, afternoon)

The seventh set's client was stopped at 12:53Z with seven members launched
and none collected; all seven finished on the fleet (`tt` 049–050 and
227–228, `hh` 167–170, `ll` 109–112 and 117–118; every unit `pass`, 1116 to
2491 s a member on `m6i.4xlarge`, `c6i.4xlarge` and `c7i.4xlarge`), so their
requests were staged again where that set had staged them
(`oscillator-convergence/_klt/refined12/<corner>/`, `batch.capacity_retries`
2) and the jobs attached into that root's `out/` tree. A builder session
that was interrupted at 16:55Z had left eight two-code members running with
no client and no staged request (`tt` 033–038, `ll` 081–088, and one the
fleet reclaimed, `klt-sim-459390a1705c`, whose member is not known).
The report `--attach` collects names its own units, so each was collected
once into a scratch directory with a stand-in request to read its corner and
codes, then attached again on its re-staged request under
`oscillator-convergence/_klt/refined13-orphans/<corner>/` (`tt2/` and
`ll2/` for the second `klt-set-request` call into a corner, since a root
must not exist); the seven are `pass` with the one-thread pin. The stand-in
is not just any request: besides taking the bucket, region and profile from
it, collection checks the worker's report against the request's solver
options and the digests of its netlist and includes, so a two-code request
with default tolerances can fail to collect a refined job. Stage it with
`klt-set-request` from the same frozen bench and solver configuration as the
lost job (same experiment and netlist, `--solver refined`, `--supply`,
thread pin and two codes a member) before attaching; its corner and codes
may differ, as `tt` 225–226 did here for an `ll` job. This set
re-ran those codes as it reached them, and each such job was cancelled
(`klt sim --cancel`) a few seconds after it launched; the set took the
cancellation as that member's failure and went on.

Every refined code then open was staged in one pass under
`oscillator-convergence/_klt/refined13/<corner>/`, two codes a member and
pinned to one thread: `tt` 229–255, 0–48 and 225–226 in 39 members
(`tt-229-230` to `tt-253-254`, `tt-255-000` over the two ends of the range,
`tt-001-002` to `tt-047-048` and `tt-225-226`; `tt` 051–052, a Spot
reclamation of the seventh set, in `tt2/`), `hh` 165–166 and 171–255 in 44
(`hh-255-255` last) and `ll` 123–124, 113–114 and 1–108 in 56, 140 members,
submitted as one `--batch-set` of twenty in flight at 17:27Z, outward from
16 MHz, interleaved corner by corner (`tt` 225–226, `hh` 165–166, `ll`
123–124 first: the three nearest the covered stretches that Spot had
reclaimed). The client was stopped at 18:53Z after 67 launches (38 members
collected by it) so that no member would be left for a later session; the
next fourteen members of the queue (`ll` 069–070 to `hh` 221–222) were
then submitted as a second set into `out2/` whose client was stopped as
soon as it had submitted them, the five Spot reclamations were resubmitted
by hand as single requests, and the members in flight at the stop were
attached by hand as their jobs finished. The fleet did not launch the
second set in the half hour it had (every job `pending` while 14 instances
ran at the budget), so its fourteen jobs were cancelled before the records
were taken, releasing their reservations:

```sh
SUP="$(cat oscillator/testbench/supply_codes.txt)"
# a member of the seventh set launched for an earlier client: stage its
# request where that set staged it and attach the job into <root>/out/<member>
python3 -m harness.cli klt-set-request oscillator-convergence --corners ll \
    --solver refined --member-units 2 --mem-per-worker-mb 10000 --threads-per-worker 1 \
    --timeout-s 3500 --job-timeout-s 3600 --capacity-retries 2 --supply "$SUP" \
    --codes 117-118,111-112,109-110 --out "$PWD/oscillator-convergence/_klt/refined12/ll"
klt sim oscillator-convergence/_klt/refined12/ll/ll-117-118/ll-117-118.request.json \
    --backend batch --attach klt-sim-aaf9ef426238 --format json --portable-paths \
    -o "$PWD/oscillator-convergence/_klt/refined12/out/ll-117-118"
# tt (--codes 227-228,49-50): tt-227-228 klt-sim-accf6ec6fe81, tt-049-050
#   klt-sim-15e57117ca56; hh (--codes 167-168,169-170): hh-167-168
#   klt-sim-ad0367f60698, hh-169-170 klt-sim-9e949dc3aaea; ll-111-112
#   klt-sim-c24ef1481a38, ll-109-110 klt-sim-e7fdea5dc72b
# a job whose client and staged request are gone: stage a stand-in from the
# same frozen bench and solver configuration (here the tt members of this
# set), attach once with it to read the job's units, then stage that
# member's request and attach it again where the merge will look
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt \
    --solver refined --member-units 2 --mem-per-worker-mb 10000 --threads-per-worker 1 \
    --timeout-s 3500 --job-timeout-s 3600 --capacity-retries 2 --supply "$SUP" \
    --codes 229-255,0-48,225-226 --out "$PWD/oscillator-convergence/_klt/refined13/tt"
klt sim oscillator-convergence/_klt/refined13/tt/tt-225-226/tt-225-226.request.json \
    --backend batch --attach klt-sim-a15dc4351f9a --format json --portable-paths \
    -o "$PWD/_scratch/a15dc4351f9a"          # reads ll 087 and 088
python3 -m harness.cli klt-set-request oscillator-convergence --corners ll \
    --solver refined --member-units 2 --mem-per-worker-mb 10000 --threads-per-worker 1 \
    --timeout-s 3500 --job-timeout-s 3600 --capacity-retries 2 --supply "$SUP" \
    --codes 85-88 --out "$PWD/oscillator-convergence/_klt/refined13-orphans/ll"
klt sim oscillator-convergence/_klt/refined13-orphans/ll/ll-087-088/ll-087-088.request.json \
    --backend batch --attach klt-sim-a15dc4351f9a --format json --portable-paths \
    -o "$PWD/oscillator-convergence/_klt/refined13-orphans/out/ll-087-088"
# tt was staged above; tt (--codes 51-52) into refined13/tt2/; hh: --codes 165-166,171-255; ll: --codes 123-124,113-114,1-108
klt sim --batch-set <the 140 requests, nearest 16 MHz first> --max-in-flight 20 \
    --capacity-retries 2 --retry-interrupted 1 --format json --portable-paths \
    --wait-for-capacity 1800 -o "$PWD/oscillator-convergence/_klt/refined13/out" \
    --report-out "$PWD/oscillator-convergence/_klt/refined13/set-report.json"
# after the client is stopped: a member in flight, and a Spot reclamation
klt sim oscillator-convergence/_klt/refined13/hh/hh-211-212/hh-211-212.request.json \
    --backend batch --attach klt-sim-c3f6cf416c17 --format json --portable-paths \
    -o "$PWD/oscillator-convergence/_klt/refined13/out/hh-211-212"
klt sim oscillator-convergence/_klt/refined13/hh/hh-201-202/hh-201-202.request.json \
    --backend batch --format json --portable-paths --wait-for-capacity 600 \
    -o "$PWD/oscillator-convergence/_klt/refined13/out/hh-201-202"
# per corner: the earlier merged refined report stands as one shard beside
# the attached members and the members the set and its reruns collected
python3 -m harness.cli klt-merge-request oscillator-convergence \
    oscillator-convergence/runs/20261228-130441-b3d4b9/refined-klt-report.json \
    oscillator-convergence/_klt/refined12/out/tt-227-228/report.json \
    oscillator-convergence/_klt/refined13-orphans/out/tt-033-034/report.json ... \
    oscillator-convergence/_klt/refined13/out/tt-225-226/report.json ... \
    --as refined --out "$PWD/oscillator-convergence/_klt/refined13/merged-final/tt"
klt sim-merge ...                       # the command klt-merge-request prints
python3 -m harness.cli osc-record oscillator-convergence \
    oscillator-convergence/runs/20261228-130441-b3d4b9/klt-report.json --corners tt \
    --refined-report oscillator-convergence/_klt/refined13/merged-final/tt/refined-klt-report.json
```

| Corner | Codes, default / refined | Refined pairs | Pairs added at both settings | Nearest measured code to 16 MHz, default / refined | Record |
|---|---|---|---|---|---|
| tt | 256 / 220 | 219: 211 `pass`, 8 `unresolved`; all strictly decreasing, largest 57.4 kHz (128→129) | 29–52, 225–248: 48, all `pass`, 28.3 to 42.8 kHz | 139 (15.9877 MHz) / 139 (15.9874 MHz) | [20261228-194117-b3d4b9](oscillator-convergence/records/20261228-194117-b3d4b9.md) |
| hh | 256 / 213 | 212: all `pass`; all strictly decreasing, largest 50.6 kHz (128→129) | 165–212: 48, all `pass`, 29.1 to 39.0 kHz | 48 (15.9966 MHz) / 48 (15.9962 MHz) | [20261228-194119-9e9cdd](oscillator-convergence/records/20261228-194119-9e9cdd.md) |
| ll | 256 / 184 | 181: 173 `pass`, 8 `unresolved`; all strictly decreasing, largest 66.7 kHz (128→129) | 71–102, 105–114, 117–118 and 123–124: 47, all `pass`, 33.8 to 40.9 kHz | 218 (16.0193 MHz) / 218 (16.0188 MHz) | [20261228-194121-eb57ba](oscillator-convergence/records/20261228-194121-eb57ba.md) |

The refined setting now holds `tt` 29–248 in one stretch, `hh` 0–212 in
one stretch and `ll` 0, 71–102 and 105–255, 142 codes more than the
midday's records; the 143 pairs added are all `pass`, all strictly
decreasing, none over 80 kHz at either setting, and the three codes nearest
16 MHz are unchanged at both settings. No pair was left `unresolved` this
time: the eight at `tt` and the eight at `ll` are the edge-count pairs the
earlier records name. 71 members hold the 142 units (the seven attached
from the seventh set, the seven identified from the interrupted session and
57 of this set and its five resubmissions), every unit `pass`; 1188 to
2603 s a unit on `m6i.4xlarge`, 1202 to 2571 s on `c6i.4xlarge` and 912 to
1937 s on `c7i.4xlarge`; no unit was lost at the 3600 s ceiling.

The first twenty launched within three minutes of the 17:27Z submission
and the set had 38 members home when its client was stopped at 18:53Z after
67 launches; one launch waited on capacity at 17:57Z (656 vCPU running and
416 in flight against the 1024 budget) and was admitted inside its window.
Spot reclaimed five members between 1591 and 2223 s (`tt` 039–040, `ll`
079–080, 101–102 and 103–104, `hh` 201–202 and 203–204); the set held its
two through the 1800 s grace and resubmitted them, and the client was
stopped before they finished, so all five were resubmitted by hand at
18:56Z and four came home. `ll` 103–104 (`klt-sim-5f684131f97d`) was still
running when the records were taken, for the next session to `--attach` on
its staged request under `refined13/ll/ll-103-104/` or to rerun. Open at
the refined setting: `tt` 0–28 and 249–255, `hh` 213–255, `ll` 1–70 and
103–104; then the Section 7.1 enclosures. The members never submitted are
staged by the same `klt-set-request` calls above with `--codes` set to the
open stretches (`tt` 0-28,249-255`; `hh` 213-255`; `ll` 1-70,103-104`),
two codes a member, pinned to one thread.

### The refined sweeps extended a ninth time (`--codes`, 2026-12-28, night)

The eighth session left `ll` 103–104 running; it was attached on its
re-staged request under `_klt/refined13/ll/` (`klt-sim-5f684131f97d`, both
units `pass`). Every other code then open was staged under
`oscillator-convergence/_klt/refined14/<corner>/`, two codes a member and
pinned to one thread: `tt` 249–255 and 0–28 in 18 members, `hh` 213–255 in
22 and `ll` 1–70 in 35, 75 members, submitted as one `--batch-set` of
thirty-two in flight at 20:31Z:

```sh
SUP="$(cat oscillator/testbench/supply_codes.txt)"
python3 -m harness.cli klt-set-request oscillator-convergence --corners tt \
    --solver refined --member-units 2 --mem-per-worker-mb 10000 --threads-per-worker 1 \
    --timeout-s 3500 --job-timeout-s 3600 --capacity-retries 2 --supply "$SUP" \
    --codes 249-255,0-28 --out "$PWD/oscillator-convergence/_klt/refined14/tt"
# hh: --codes 213-255; ll: --codes 1-70
klt sim --batch-set <the 75 requests> --max-in-flight 32 \
    --capacity-retries 2 --retry-interrupted 2 --format json --portable-paths \
    --wait-for-capacity 1800 -o "$PWD/oscillator-convergence/_klt/refined14/out" \
    --report-out "$PWD/oscillator-convergence/_klt/refined14/set-report.json"
# after the client is stopped: attach each launched member not yet home
klt sim <member>.request.json --backend batch --attach <job-id> \
    --format json --portable-paths -o "$PWD/oscillator-convergence/_klt/refined14/out/<member>"
# per corner, as before: the earlier merged refined report as one shard
# beside the collected members (ll also takes refined13/out/ll-103-104)
python3 -m harness.cli klt-merge-request oscillator-convergence \
    oscillator-convergence/runs/20261228-194117-b3d4b9/refined-klt-report.json \
    oscillator-convergence/_klt/refined14/out/tt-*/report.json \
    --as refined --out "$PWD/oscillator-convergence/_klt/refined14/merged-final/tt"
klt sim-merge ...                       # the command klt-merge-request prints
python3 -m harness.cli osc-record oscillator-convergence \
    oscillator-convergence/runs/20261228-194117-b3d4b9/klt-report.json --corners tt \
    --refined-report oscillator-convergence/_klt/refined14/merged-final/tt/refined-klt-report.json
```

| Corner | Codes, default / refined | Refined pairs | Pairs added at both settings | Nearest measured code to 16 MHz, default / refined | Record |
|---|---|---|---|---|---|
| tt | 256 / 242 | 240: 230 `pass`, 10 `unresolved`; all strictly decreasing, largest 57.4 kHz (128→129) | 15–29 and 248–255: 21 (19 `pass`, 2 `unresolved`), 27.3 to 45.4 kHz | 139 (15.9877 MHz) / 139 (15.9874 MHz) | [20261228-224502-b3d4b9](oscillator-convergence/records/20261228-224502-b3d4b9.md) |
| hh | 256 / 235 | 231: all `pass`; all strictly decreasing, largest 50.6 kHz (128→129) | 215–232, 235–236 and 239–240: 19, all `pass`, 24.8 to 28.4 kHz | 48 (15.9966 MHz) / 48 (15.9962 MHz) | [20261228-223856-9e9cdd](oscillator-convergence/records/20261228-223856-9e9cdd.md) |
| ll | 256 / 228 | 223: 215 `pass`, 8 `unresolved`; all strictly decreasing, largest 66.7 kHz (128→129) | 21–22, 25–26, 31–34, 37–71 and 102–105: 42, all `pass`, 36.2 to 49.9 kHz | 218 (16.0193 MHz) / 218 (16.0188 MHz) | [20261228-224909-eb57ba](oscillator-convergence/records/20261228-224909-eb57ba.md) |

The two new `unresolved` pairs (`tt` 20–21 and 21–22) are of the
edge-count kind: code 21 counts 327 rises at the default setting and 326 at
the refined one. 44 members (43 of this set and `ll` 103–104) hold the 88
new units, every unit `pass`: 852 to 2179 s a unit on `c7i.4xlarge`, 1113
to 2792 s on `c6i.4xlarge`, 2543 to 2551 s on `m6i.4xlarge`. No unit was
lost to Spot reclamation or the 3600 s ceiling.

The fleet was at its vCPU budget for much of the run (seven launches of the
set were refused for capacity and waited). The client was stopped at about
22:12Z so that no launched member would outlive the session. Its 22 jobs
still `pending` then were cancelled, ten members were never submitted, and a
second set over `tt` 1–14 (seven members, submitted at 22:23Z) was stopped
when the fleet refused it for capacity, and its jobs cancelled. One of
those, `klt-sim-37155575f8ea`, launched as its client was stopped: the job
reads `cancelled`, but `klt sim --cancel` reported that it could not
terminate its instance `i-03d07e319d1684d17`, and this host's role cannot
query or terminate instances. Nothing from that job is used.

Open at the refined setting: `tt` 1–14; `hh` 213–214, 233–234, 237–238 and
241–255; `ll` 1–20, 23–24, 27–30 and 35–36 (63 codes); then the Section 7.1
enclosures. Stage them with the calls above, `--codes` set to those
stretches.

### The refined `tt` sweep extended a tenth time (`--codes`, 2026-12-29)

**`--corners` selects the process corner and must be changed with
`--codes`.** The calls above that show `--corners tt` with a comment such as
`# hh: --codes ...` mean `--corners hh --codes ...`. This pass kept
`--corners tt` for all three roots, so the `hh` and `ll` members it launched
ran at `tt`. `klt-merge-request` refused them against the `hh` and `ll`
reports ("differ in more than their supply rows"), and nothing was recorded
for those corners. Check `corners.process` in a staged request, or the
corner in `corner_id`, before submitting.

`tt` codes 1–6 came from the `tt` root and 7–8 from the mis-staged `ll` root
(`oscillator-convergence/_klt/refined17/`), every unit `pass`, 1769 to
1809 s a unit:

```sh
python3 -m harness.cli klt-merge-request oscillator-convergence \
    oscillator-convergence/runs/20261228-224502-b3d4b9/refined-klt-report.json \
    oscillator-convergence/_klt/refined17/tt/out/tt-003-004/report.json \
    oscillator-convergence/_klt/refined17/tt/out/tt-005-006/report.json \
    oscillator-convergence/_klt/refined17/ll/out/tt-007-008/report.json \
    --as refined --out "$PWD/oscillator-convergence/_klt/refined17/merged/tt"
klt sim-merge ...                       # the command klt-merge-request prints
python3 -m harness.cli osc-record oscillator-convergence \
    oscillator-convergence/runs/20261228-224502-b3d4b9/klt-report.json --corners tt \
    --refined-report oscillator-convergence/_klt/refined17/merged/tt/refined-klt-report.json
```

This wrote
[20261229-033023-b3d4b9](oscillator-convergence/records/20261229-033023-b3d4b9.md)
(248 codes). `tt` 1–2 came home after it and was attached, and the same two
calls with `refined17/tt/out/tt-001-002/report.json` added (into
`merged2/tt`) wrote
[20261229-033427-b3d4b9](oscillator-convergence/records/20261229-033427-b3d4b9.md),
which supersedes it: 250 refined codes at `tt`, 248 pairs, 238 `pass` and 10
`unresolved`.

A stopped or killed client leaves its `pending` jobs holding launch
reservations, and they never launch on their own. After a daemon roll stopped
four clients here, 35 such jobs were cancelled. With four clients running,
launches also hit the 900 s provisioning timeout; use one client.

Also from this pass: `ll` 6 and 12 each had one unit killed for memory
(`engine_killed`, two units on a 32 GiB host), and `tt` 11–12 hit the 3500 s
unit limit twice, in jobs an earlier session launched. Consider
`--member-units 1` for those codes.

Open at the refined setting: `tt` 9–14; `hh` 213–214, 233–234, 237–238 and
241–255; `ll` 1–20, 23–24, 27–30 and 35–36 (55 codes). No job of this pass
was left uncollected or `pending` that is known to this session.

## Experiments: `comparator-delay/` and `comparator-delay-rc/`

The core phase-time check (spec Section 6.3 step 3) at one process corner,
25 C, 1.80 V, TRIM code 125. `comparator-delay/` is the internal-node
transient on the Section 7.1 window, [5, 21] us after `EN`, at the oscillator
benches' two solver settings (`default` and `refined`, the same tolerances and
steps as `oscillator-convergence/`); `comparator-delay-rc/` forces the drive
low and high and ramps `CAP` from a source, which gives the ramp law its `R`,
`V_inf` and `C` without the oscillation period. Three single-unit jobs, run
from `sim/`:

```sh
python3 -m harness.cli phase-request --backend batch --corner tt \
    --out "$PWD/comparator-delay/_klt/tt"
# run the three printed `klt sim --backend batch --wait-for-capacity 600`
# commands (each transient is its own job; the probe takes seconds), then:
python3 -m harness.cli phase-record comparator-delay/_klt/tt --corner tt \
    --supersedes 20261228-013706-0ca09c
```

`phase-record` exits 1 and records `fail` when a check fails. The waveforms
(about 0.1 GB a transient at the default setting) are too large to commit; the
record names them by sha256. Besides the graded ramp law, each record carries
an ungraded breakdown of the ramp error: from later offsets into each ramp, and
with `C(v)/I(v)` integrated over the same probe.

[20261228-013706-0ca09c](comparator-delay/records/20261228-013706-0ca09c.md)
(issue #55) is kept. It ran at looser tolerances on a [1, 3] us window with the
references still settling, and failed both 0.05 % checks.

The current record is
[20261229-180849-e79ab7](comparator-delay/records/20261229-180849-e79ab7.md)
(issue #75; `tt`, batch fleet, `design/rcosc.spice` sha256 `adc604e0...ffe1`;
units 462 s `default`, 1817 s `refined`, 21 s each probe state), status `fail`:
532 core periods at each setting, `T_core` 29.9787 / 29.9796 ns (+0.0031 %,
convergence holds), `d` 17.98 %, ramp-law residual -0.075 % / -0.074 % against
0.05 %. Since the nominal point does not pass, no other corner was run.

### Low-ramp diagnostic

The [#90 record](comparator-delay/records/20270102-165119-ea97ef.md)
is diagnostic and supersedes nothing. It accounts for the #75 offset-zero
L integral error of −12.084 / −11.908 ps (`default` / `refined`). At the
original 40 mV/ns, the selected trim branches contribute −12.65 / −12.68 ps
after the first 0.5 ns. The discrepancy is concentrated 4–8 ns after the
drive falls. The first 0.5 ns contributes +0.81 / +1.09 ps overall, and
omitting the measured held trim current moves the prediction by just
−0.006 ps. The 40 mV/ns sums leave −0.0066 / −0.0004 ps unexplained.

The forced ramp misses the selected bank's rate-dependent current.
At 60 mV/ns, near the running ramp's mean 59 mV/ns, the bank term shrinks
to −0.47 / −0.50 ps. The prediction lengthens by only 5.74 ps because the
comparator input terms shift the other way. This sensitivity matters if
the integral is considered for Section 6.3. The graded `R*C*ln` law and its
0.05 % limit are unchanged.

Repeat the diagnostic from `sim/` at `tt_25c_1.80v`, code 125, with the pinned PDK,
ngspice 47 and a `klt sim` supporting `chgtol` and `--portable-paths`.

```sh
python3 -m harness.low_ramp stage comparator-delay/_klt/low --backend local
# Run each printed klt sim command, one unit at a time, then
python3 -m harness.low_ramp record comparator-delay/_klt/low
```

Each request contains one nominal unit. For fleet runs use `--backend batch`
when staging. The printed batch commands include `--wait-for-capacity 600`.
Use a fresh output directory for each repeat. The record retains the requests
and reports and identifies each waveform by hash.

[`harness/low_ramp.py`](harness/low_ramp.py) inserts zero-volt ammeters into
the staged copies of [phases.spice](comparator-delay/testbench/phases.spice)
and [ramp.spice](comparator-delay-rc/testbench/ramp.spice). `V_high` and
`V_low` sense the two comparator inputs at CAP, `V_on` the selected fine
branches (bits 0 and 2–6), `V_off` all other trim branches, `V_fixed` the
fixed MIM and `V_drive` the timing resistor. Positive current enters CAP.
The summed currents must match `i(Vcap)` on the forced deck and zero on the
running deck within 1 pA at every sample.

- `default` and `refined` run the two full phase transients. Each complete
  cycle supplies its own start (DRV falling through 0.9 V) and trip
  (CAP falling through REFN) on the same Section 7.1 window as #75.
- `original` forces just the low drive state with the original ±40 mV/ns
  sweeps. First increase the midpoint count from 64 to 4096 on the same
  50 mV probe grid, then sample the same waveforms at 1 mV spacing.
- `tight` repeats that probe with refined tolerances and 25 ps maximum step
  instead of 50 ps. `fast` changes only the forced slope to ±60 mV/ns,
  close to the mean L slew. It retains the 5 ns turnaround hold. The
  rate comparison includes the effect of the changed sweep history.
- `held` steps CAP from 1.30 down to 0.55 V by 50 mV, allowing 1 ns per
  transition and 19 ns per hold. Average `V_on` and `V_off` currents over
  the last 5 ns of each hold. For a leakage sensitivity check, subtract
  their interpolated sum from the `tight` current and repeat the integral
  at the mean endpoints. This control stays outside the attribution sum.
- For each rate, measure the first 0.5 ns separately. Subtract 0.5 ns
  from the integral between the two sampled voltages (512 midpoints).
  As a separate control, compare the DRV crossing with the highest
  sampled CAP voltage within ±0.5 ns of it. Changing the start changes
  the error by the signed integral from the original voltage to that
  maximum plus `t_DRV - t_peak` (original minus alternative). This is a
  sampled peak, with no sub-step enclosure.

For each branch j, apply the existing up/down separation to its sensed
current. The model current is `I_j(V) - C_j(V) dV/dt`. These are effective
coefficients of the paired sweeps. The intercept can include history as
well as leakage. With `I` from the total Vcap current and `i_j` measured in
the running oscillator, the signed contribution from 0.5 ns to trip is

```text
integral ((i_j - I_j(V)) dt + C_j(V) dV) / I(V)
```

Interpolate V and current linearly between simulator samples, clipping at
each interval end. Integrate at midpoints no more than 1 mV apart.
Since the running currents sum to zero, the terms sum to the integral
prediction minus elapsed time up to numerical error. This measures how much
each branch departs from its forced response, including any kickback or
charge transfer. It cannot separate mechanisms within a branch. The
individual numbers depend on the probe rate. The record shows two sums
for each solver. One keeps 40 mV/ns throughout. The other includes the
40 minus 60 mV/ns integral difference and uses 60 mV/ns for the edge and
branch comparisons. The unexplained remainder includes any change between
#75 and the instrumented rerun. None of these diagnostics enters the grade.

## Hermetic tests (`tests/`)

`sim/tests/` runs without ngspice, a PDK or the network:

```
npm test                                            # from the repository root
python3 -m unittest discover -s sim/tests -t sim    # the same command directly
```

The corner tests build a sky130A-shaped PDK tree at run time around
`tests/fixtures/sky130.lib.spice`, the 24 named sections of the pinned
library copied verbatim, and run no simulator.

`npm run check:ci` runs those tests, `scripts/reuse-check.py` against `reuse.lock.json`, and the static `layout/toolchain.json` pin check; it is the entry point `.github/workflows/ci.yml` runs.
