# Work Log

Chronological record of completed work in this repository, maintained by the Guide role.

Entries are grouped by date, newest first. Each entry references the merged PR or closed issue.

<!-- Maintained automatically by the Guide triage agent. Manual edits are fine but may be overwritten. -->

## Archives

## Entries

### 2026-12-31

- **PR #86**: perf(sim): resolve fleet job ownership once per report
- **PR #85**: fix(sim): archive the report probe-check judged
- **Issue #83** (closed): Resolve fleet job ownership once per simulation report
- **Issue #81** (closed): Remove the second report read from probe-check

### 2026-12-30

- **PR #82**: sim: complete the held-code drift study of the timing resistor (#74)
- **PR #80**: sim: resistor-tc record and partial oscillator-drift record (7 of 9 runs)
- **Issue #74** (closed): Study a temperature-compensated timing resistor for the frequency drift row

### 2026-12-29

- **PR #79**: feat(layout): characterize an extracted SKY130 fine-trim cell
- **PR #78**: sim: study a temperature-compensated timing resistor for the R6 drift row (#74)
- **PR #77**: sim: converged core phase-time record at tt on the Section 7.1 window (#75)
- **PR #73**: Use the PDK comparison directly when staging simulation requests
- **PR #70**: sim: refined tt Section 7.1 sweep extended to 250 of 256 codes (part of #15)
- **Issue #76** (closed): Draw one fine-trim cell and extract its real step size
- **Issue #75** (closed): Re-run the comparator delay and phase-time record with converged solver settings, then add corners
- **Issue #71** (closed): Use the PDK comparison directly when staging simulation requests

### 2026-12-28

- **PR #68**: sim: refined Section 7.1 sweeps extended a ninth time at tt, hh and ll (part of #15)
- **PR #67**: sim: refined Section 7.1 sweeps extended an eighth time at tt, hh and ll (part of #15)
- **PR #66**: sim: refined Section 7.1 sweeps extended a seventh time at tt, hh and ll; the morning set's six finished members attached (part of #15)
- **PR #65**: sim: read each report once when writing oscillator and phase records (issue #64)
- **PR #63**: sim: refined Section 7.1 sweeps extended a sixth time at tt, hh and ll; the morning set's seven finished members attached (part of #15)
- **PR #62**: sim: refined Section 7.1 sweeps extended a fifth time at tt, hh and ll; the night set's finished members attached (part of #15)
- **PR #61**: sim: first noise-on jitter reading for R11 at code 139 (#56)
- **PR #60**: sim: core-stopped probes on the timing bench, three local paired records, and refined Section 7.1 sweeps extended a fourth time (part of #15)
- **PR #59**: sim: core phase-time record at tt, code 125 (d = 17.9 %, timing check fails)
- **PR #58**: sim: stage klt merges from one read of each member (issue #53)
- **PR #57**: sim: refined Section 7.1 sweeps extended a third time as two-code members at tt, hh and ll (part of #15)
- **Issue #64** (closed): Read each simulation report once when writing oscillator evidence
- **Issue #56** (closed): Run the oscillator with qualified device noise and take a first jitter reading for row R11
- **Issue #55** (closed): Run and commit the comparator-delay and phase-time record that issue #30 closed without
- **Issue #53** (closed): Stage klt merges from one read of each shard

### 2026-12-27

- **PR #54**: sim: refined Section 7.1 stretches as two-code members at tt, hh and ll; schematic header record fixed (part of #15)
- **PR #51**: sim: Section 7.3 numerical check at the three codes, refined five-code members at tt/hh/ll, --threads-per-worker (part of #15)
- **PR #50**: sim: complete default sweeps at tt, ll and hh at the declared settings; 30 us standby check (part of #15)
- **PR #49**: sim: default Section 7.1 sweeps as single-job members, merged per corner; tt 86-171 and hh 0-171 at the declared default (part of #15)
- **PR #48**: sim: declare a converged default for the Section 7.1 bench and record the first paired runs at those settings (part of #15)
- **PR #47**: sim: Section 7.1 default sweeps and refined subsets at tt, ll and hh on the fleet; pair a default sweep with a refined subset (part of #15)
- **PR #46**: design: halve the trim bank's upper-band step and place the range inside R4; Section 7.1 key pairs at ll (part of #15)

### 2026-12-26

- **PR #45**: design: keep the low comparator's outputs in standby; sim: Section 7.1 convergence bench (part of #15)
- **PR #44**: sim: record the full ll code sweep after its resume (issue #15)
- **PR #43**: sim: record the tt, ll and hh trim code sweeps and the code-142 timing readings (issue #15)
- **PR #42**: refactor(sim): grade KLT reports against the shared target constants
- **PR #40**: fix(sim): refuse a non-finite calibration point in trim.calibrate
- **Issue #41** (closed): Use shared oscillator target constants when grading KLT reports
- **Issue #39** (closed): trim.calibrate accepts any sweep when the calibration point is NaN

### 2026-12-25

- **PR #37**: Derive and qualify the R11 transient-noise stimulus (issue #31)
- **PR #36**: docs: bring ROADMAP and README status up to what is on main
- **PR #35**: sim: core phase-time extractor and benches (no record yet, refs #30)
- **PR #34**: fix(harness): stage every corner in klt-set-request when given a set name
- **Issue #31** (closed): Derive and qualify the transient-noise stimulus that the R11 jitter row requires
- **Issue #32** (closed): ROADMAP says there is no spec, schematic or simulation record; all three are on main
- **Issue #30** (closed): Measure the comparator delay share and check the core phase times at the nominal point
- **Issue #33** (closed): Share corner selection in klt-set-request: set names like joint silently stage only one corner
- **Issue #29** (closed): Retire the unused local ngspice grid runner (harness.cli run/selftest)

### 2026-12-24

- **PR #28**: sim: sharded set submission for the code sweeps, R4 interior-code grading at the passive extremes, and the refused tt sweep record (issue #15)
- **PR #27**: design: transistor-level sky130 RC oscillator with trim array, divide-by-two and code-sweep harness (issue #15)
- **PR #26**: fix(sim): carry the klt report's diagnostics[] into the corner-probe record
- **PR #24**: test(sim): record the passing corner-probe campaign over all 21 composed corners
- **PR #23**: fix(sim): assert the bare open_pdks token, record the fleet run
- **PR #22**: feat(sim): compose the joint sky130A corners and wire klt sim
- **PR #21**: docs(spec): mark the TM4C123 start-up figure as a simulated max
- **PR #19**: docs(spec): correct reference R26 to SPMS376E, page 1375
- **PR #17**: docs(spec): mark typical figures in the prior-art survey table
- **PR #7**: docs(spec): add proposed 16 MHz RC oscillator target spec, DR-0001
- **Issue #25** (closed): sim/harness: corner-probe records drop the klt report's diagnostics[] block
- **Issue #14** (closed): sim: compose the 45 joint (MOS, R, C) sky130A corners with reference probes and klt sim wiring
- **Issue #20** (closed): spec: [R26] T_START 1 µs is a simulated figure, cited unqualified in §3.3 and R7
- **Issue #18** (closed): spec: [R26] cites SPMS251 but its URL serves SPMS376E
- **Issue #13** (closed): spec: label the CC2652R survey figures as typical in the prior-art table
- **Issue #1** (closed): Draft SKY130 trimmed 16 MHz CMOS relaxation RC oscillator target specification across MOS and passive RC corners (spec/target-spec.md + DR-0001)

### 2026-12-22

- **PR #12**: refactor: reduce reuse-check.py to the standalone per-repo check
- **Issue #11** (closed): Remove the unrunnable --fleet mode from scripts/reuse-check.py

### 2026-12-21

- **PR #9**: docs: write the roadmap

### 2026-12-19

- **PR #4**: feat: add oscillator trim, waveform and VT-sweep extractors plus CI
- **Issue #2** (closed): Bootstrap 1-point trim calibration, VT drift, startup, and trnoise jitter SPICE harness and CI checks
