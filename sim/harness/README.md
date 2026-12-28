# sim-harness-core

The generic ~40% of an analog canary's `sim/` harness — PDK resolution, the
classic five-corner MOS sweep, fragment-based ngspice deck composition, and
append-only evidence recording. Scaffolded by `everyblock/scaffold.sh` into
`sim/harness/` for the `analog` and `mixed-signal` variants (block and chip
kind alike), so a new canary starts from working generic mechanics instead
of re-deriving the split between generic and block-specific by hand-reading
an existing canary's `sim/harness/` package end to end.

**Do not fork or vendor a sibling canary's harness wholesale.** Read one for
reference — `2AMLogic/gf180-sar-adc`'s `sim/harness/` is the implementation
this package was distilled from — but this package *is* the generic core
already extracted from that reading. Extend it in place per block; don't
re-derive it.

## What's here

| Module | Generic core covers |
|---|---|
| `pdk.py` | PDK discovery: env var / `PDK_ROOT` / `sim/pdk.local.json` / `sim/pdk.json` / built-in search-root resolution order. PDK name, variant scheme, and model-file paths come from `sim/pdk.json` (block-authored config, not part of this package) rather than being hardcoded. |
| `corners.py` | The classic five MOS process corners (`tt`/`ff`/`ss`/`fs`/`sf`) as the default corner set, plus the PVT-grid arithmetic (`Corner`, `PvtPoint`, `build_grid`, `supply_points`, `resolve_corners`) and the `sabotage()` negative control. |
| `toolchain.py` | Toolchain pin/drift checking against `sim/toolchain.json` (PDK version, ngspice floor, Python floor). Fully generic already — no block-specific content. |
| `testbench.py` | The `tb.json` manifest schema: netlist-fragment discipline (forbidden directives and reserved PVT parameter names the harness owns), `checks` validation, `netlist_provenance` semantics. Fully generic already. |
| `runner.py` | `compose_deck()` — assembles one complete ngspice deck from a testbench fragment, the resolved PDK's models, and one PVT point's corner sections. `run_point()` / `run_grid()` execute it and parse measurements. |
| `evidence.py` | `BaseExtensions` — an open, unstructured evidence-record extension slot (`extra` dict + `notes`), so a fresh block has a working evidence path before it has ratified its own schema. |
| `report.py` | Record-id minting (`<YYYYMMDD>-<HHMMSS>-<short-sha>`) and exclusive reservation of the record's `corners/<record-id>/` evidence bundle (raw per-point logs and composed decks, `INCOMPLETE` until the record is written), grid summaries, per-axis sensitivity, spec-check evaluation, and an append-only Markdown writer. |
| `strict_json.py` | The `object_pairs_hook` both file loaders (`tb.json`, `toolchain.json`) decode through, refusing an object that declares the same key twice — the stdlib decoder would otherwise silently keep only the last value. Fully generic already — no block-specific content. |
| `cli.py` | `list` / `run` / `selftest` subcommands wiring the above together, plus `klt-request` (stage the same grid as a `klt sim` request), `klt-set-request` (one request per corner for one `klt sim --batch-set` submission), `klt-merge-request` (stage the `klt sim-merge` of one corner's single-job members), `probe-check` (the corner-probe record) and `osc-record` (the oscillator code-sweep and timing records). |
| `klt_sim.py` | `klt sim` wiring: a request built from a testbench's `analyses` / `measure` and a corner selection (`analysis_steps[]`, one `corners.process` bundle per corner naming each section's library), with the fleet sharding (`remote.hosts`) and capacity-retry budget a large grid needs; the `klt sim` argv to run one request or a `--batch-set` of several, and a report read back as readings. No block content. |

Every module's docstring opens with a `GENERIC CORE` paragraph (what it is
safe to use unmodified) and, where one exists, an `EXTENSION POINT`
paragraph (what a block is expected to add, and how). Read those before
editing — they say which changes belong in *this* package versus which
belong in a block-specific replacement or subclass.

## Block-specific modules (added by this repository)

These are sky130-rcosc's own layers on the core; each docstring opens with a
`BLOCK-SPECIFIC` paragraph instead of `GENERIC CORE`, and none of them is
part of the scaffold:

| Module | Block-specific content |
|---|---|
| `targets.py` | The draft target numbers every extractor defaults to. |
| `waveform.py` | CLK_OUT period / frequency / duty-cycle / startup / jitter extraction from a sampled trace. |
| `trim.py` | The 1-point digital trim calibration: strict-monotonicity check, bracketed search, trim-clip flag. |
| `vtsweep.py` | Voltage/temperature sweep evaluation at the single nominal trim code. |
| `oscmodel.py` | The synthetic behavioural oscillator the hermetic tests in `sim/tests/` run against. |
| `joint_corners.py` | The 45 joint `(MOS, R, C)` process corners of spec Section 6.1 as the `"joint"` corner set: the 24 the PDK library names and the 21 composed at run time into a bench-local library, the Section 6.1 include comparison against the MOS template, and the deck A probe comparisons with the NC-21 control. |
| `cornerprobe.py` | The deck A corner-probe campaign over the joint corners: judges a `klt sim` report (every corner resolved on the pinned PDK, the report having executed this repository's libraries, every composed corner passing the include check and its six comparisons, NC-21 rejected as specified) and writes the append-only record. |
| `oscrecord.py` | The oscillator records: judges a code-sweep `klt sim` report (the trim calibration protocol of `trim.py` on a full sweep, or R4's interior-code condition from the codes a spot check holds; R4's span and R2 at the reference corner only) or a timing-bench report (startup, duty, currents), against the proposed target numbers, and writes the append-only record with the report's own provenance. A report whose units never ran is recorded `error` with the fleet's own account (`environment.remote`) of what was left unrun, and a `--batch-set` member's envelope beside it. Each report, and each companion a record both checks and keeps (a pair's requests and refined report, the merge manifest, the envelope), is read once (`klt_sim.read_json`): the verdict, the record ID's digest suffix and the retained copy all come from that read. |
| `noisestim.py`, `noisebench.py` | The R11 noise stimulus: generator, estimator and intervals (`noisestim`); bias cycle, per-device `.noise`, linear-load injection check and the record (`noisebench`). |

See `../README.md` for what each extracts and how to run the tests. `joint_corners.py` registers its corner set when the package is imported (`harness/__init__.py` imports it), so `--corners joint` resolves from every entry point.

## Extension points — what a block layers on top

This core deliberately does not know:

- **This PDK's device model section names**, beyond the assumption that a
  `tt`/`ff`/`ss`/`fs`/`sf` sweep is the useful default (`corners.py`). Most
  open PDKs' ngspice model libraries use exactly these section names for the
  MOS family; if this PDK's do not, edit the `sections` tuples on
  `corners.CORNERS`' built-in entries — that is the one PDK-specific edit
  most blocks need before their first run.
- **Block-specific corners.** A capacitor-dominated block (e.g. a SAR ADC's
  CDAC) or a resistor/BJT-dominated one (e.g. a bandgap) needs corners this
  core does not define. Call `corners.register_corner()` /
  `register_corner_set()` to add them without editing the built-in set.
- **Block-specific evidence-schema fields.** Once a block has ratified its
  own evidence convention (which fields every record must carry — FFT
  metadata, linearity methodology, Monte Carlo convention, whatever this
  block's spec doc names), replace `evidence.BaseExtensions` with a subclass
  or a fresh dataclass carrying named, *validated* fields instead of routing
  everything through the generic `extra` bag. See
  `2AMLogic/gf180-sar-adc`'s `sim/harness/evidence.py` for a worked example:
  five named extension groups, each with its own required-field and
  allowed-value validation.
- **Block-specific netlist injection ahead of the testbench.** A block
  needing PDK-variant-bound subckt aliases (the SAR-ADC reference's MIM
  capacitor wrapper is the worked example) passes an `extra_subckts`
  callable to `runner.compose_deck()` / `run_point()` / `run_grid()` rather
  than editing `compose_deck()` itself.
- **A rendered Markdown record layout beyond the plain one in
  `report.render_markdown()`.** `report.build_record()` already returns
  everything a richer renderer needs (grid, summary, sensitivity,
  evidence, environment, and a `reconciliation` block comparing the
  requested PVT points with the supplied results); replace only the rendering function once a
  block's evidence convention wants a specific layout (a toolchain-drift
  banner, a rendered per-axis sensitivity table, etc.).

## A corner's own library (composed corners)

By default every section of a corner is read from the one model library
`sim/pdk.json` names. A corner whose section the PDK does not have — a
*composition* of the PDK's own sections — names the library each of its
sections is read from instead (`Corner.libraries`, one entry per section):
`None` for the PDK's model library again, a string for a library relative to
the PDK variant directory, or a `CornerLibrary(filename, compose)` that the
harness writes beside the deck out of the PDK's own sections.

- `runner.write_corner_libraries(corner, pdk, directory)` writes each
  composed library the corner reads into `directory` (atomically; the text is
  a pure function of the PDK install, so the points of a concurrent grid all
  leave the same bytes) and returns the files — nothing for a corner read
  wholly from the PDK's own libraries.
- `runner.compose_deck(..., lib_dir=directory)` emits one `.lib` line per
  section naming that library by absolute path; a composed corner without
  its `lib_dir`, or with the file missing there, is a `ValueError` naming
  the corner. `run_point` passes its own workdir and, for a recorded run,
  retains a copy of the library beside the retained deck.
- `Corner.libraries` is part of the corner's identity: `selftest` counts two
  corners as distinct only when their sections *or* libraries differ, and a
  record names each corner's libraries (`grid.corners[].libraries`,
  `points[].corner_libraries`) by PDK-relative path or file name, never by a
  host path. `sabotage` still forces every corner to the PDK's `tt`.
- A `klt sim` request names the same libraries per section
  (`klt_sim.build_request`); a composed library is uploaded with the job
  (`options.stage_model_inputs`), since it is not in the runner image.

## The joint `(MOS, R, C)` corner set (`joint_corners.py`)

A process corner `p = (mos, r, c)` takes `mos` from `tt`/`ss`/`ff`/`sf`/`fs`
and `r`, `c` independently from `min`/`nom`/`max` (spec Section 6.1). The
pinned `libs.tech/combined/sky130.lib.spice` names 24 of the 45; the other
21 are composed:

| Passive axes | PDK section | Composed section |
|---|---|---|
| both nominal | the MOS name (`tt`, `ss`, `ff`, `sf`, `fs`) | none |
| both at extremes | `ll`/`lh`/`hl`/`hh` for `tt`, `<mos>_<ll,lh,hl,hh>` otherwise | `(sf, min, max)` only: `sf_min_max` (the library header lists `sf_lh` but defines no such section) |
| exactly one nominal | none | `<mos>_<r>_<c>`, e.g. `tt_min_nom`, `ss_nom_max` (20) |

Select all 45 with `--corners joint` (or `"corners": ["joint"]` in a
manifest); the generic default stays the five MOS corners. A composed
section is the body of its MOS's nominal-passive section with exactly the
Section 6.1 substitutions applied: `continuous/parameters_res_<low|nom|high>`
and `continuous/parameters_cap_<low|nom|high>` follow their own axis, and
the two legacy `rescap` files follow both — only when both axes are at an
extreme, since the PDK ships no legacy pair with one nominal axis. The
includes are written absolute, resolved against the pinned
`libs.tech/combined/`.

`include_problems(pdk, library, section, mos, r, c)` compares a presented
section's resolved include list, entry for entry and in order, with what the
Section 6.1 recipe makes of the pinned MOS template, so the FET parameters,
the shared models and both MOS corner paths are verified as well as the
substitutions. `compare_probes` holds each of a composed corner's six deck A
readings (two resistances, two capacitances, two drain currents) to its
named references — `(mos, r, r)`, `(mos, c, c)` and the nominal-passive
`mos` section — within 0.1 %, and `evaluate_probes` adds the NC-21 control:
named `lh` presented as `(sf, min, max)` agrees on all four passive readings
and must be rejected by its TT include paths and its MOS current pair.

## Running a grid through `klt sim` (`klt_sim.py`)

On a dispatch worker a grid does not run through `run_grid`; it goes to the
batch fleet. `klt-request` stages the same grid as a `klt sim` request:

```
python3 -m harness.cli klt-request <experiment-slug> [--corners ...] [--timeout-s N] [--hosts N]
klt sim ...                             # the command klt-request prints
python3 -m harness.cli probe-check <experiment-slug> <report.json>

# several corners as one fleet submission: one request each, run in sequence
python3 -m harness.cli klt-set-request <experiment-slug> --corners tt,ll,hh --out <dir> [...]
klt sim --batch-set ...                 # the command klt-set-request prints

# one corner's grid submitted as several single-job members (so the set's
# queue, not one member's shards, waits for capacity): merge their reports
python3 -m harness.cli klt-merge-request <experiment-slug> <member report.json> ... --out <dir>
klt sim-merge ...                       # the command klt-merge-request prints
```

- The request is written to a new `sim/<slug>/_klt/<slug>-<UTC>/`
  (git-ignored; `--out` chooses another directory) with a frozen copy of the
  manifest and fragment, which the request points at, and every composed
  library the selection reads, which it names by absolute path — leave the
  directory in place until `klt sim` has staged the files. The staged
  directory, its request and the run's artifacts are scratch; the record's
  bundle under `corners/<record-id>/` is the evidence.
- `analyses` become `analysis_steps[]`, one named solve per analysis in
  order. The harness runs every analysis before evaluating any `measure`
  expression, so an expression names the plot it reads by ngspice's own plot
  name (`op1.vm#branch`, `ac1.frequency`); here that qualifier says which
  step a measurement belongs to and is stripped to the step-local
  expression. A kind declared twice, or a measurement reading no plot or
  two, is refused.
- Each corner becomes a `corners.process` bundle naming, for every section,
  `{"lib", "section"}`: PDK-relative for the PDK's own libraries (the
  runner resolves them against its own PDK), the absolute path for a
  composed one. A request with a composed corner sets
  `options.stage_model_inputs`, so `klt sim` uploads the library and its
  whole include closure and the run executes this host's pinned PDK bytes;
  `options.pdk_revision` is the `pdk_version` pin's `open_pdks` token
  (`klt_sim.asserted_revision`), the form `klt sim` compares with the
  worker's `SOURCES` stamp — the whole `open_pdks <commit>` line never
  compares equal — and the report records whether the worker's stamp
  agreed. `probe-check` refuses a report
  that did not execute the pinned model library and this repository's
  composed library, by source digest.
- `probe-check` is block-specific: it holds the report to the `joint` set,
  resolves all 45 corners on the pinned PDK, runs `evaluate_probes`, and
  writes `records/<record-id>.{md,json}` with the report, the PDK-relative
  composed library and every kept deck and log in the bundle. A record is
  written whatever the verdict — `pass`, `fail`, or `error` for an
  incomplete or foreign report — and only a `pass` record exits 0. The
  report's own top-level `diagnostics[]` is kept in the record's
  `diagnostics` (home directory redacted as in the retained report; `[]`
  when the report has none) and its non-`info` entries are listed under
  `## Advisories`, advisory to the verdict. The
  toolchain pins are checked without a local ngspice: the PDK against the
  local install, the ngspice floor against the report's engine.
- `klt sim` sizes a batch job's serial bound as `options.timeout_s` times
  the corner count; a large grid needs a smaller per-corner budget
  (`--timeout-s`) than klt's 120 s default, or sharding (`--hosts`, which
  sets `remote.hosts`: one fleet job per shard, each bound by its own unit
  count, merged in unit order). `--capacity-retries` sets
  `batch.capacity_retries`, the further passes a shard refused for capacity
  is re-launched in after the first 600 s wait (klt's sharded default is
  3). `--job-timeout-s` sets `batch.job_timeout_s`, a stated whole-job
  bound that replaces the serial one in the ceiling check and the job's
  own timeout, so a grid may run as fewer, longer jobs (one fleet launch
  each) while `--timeout-s` stays the per-unit budget. `--mem-per-worker-mb`
  sets `options.mem_per_worker_mb`, each unit's peak memory, so the worker
  pool is narrowed to what the instance holds (a wide pool of memory-heavy
  units is otherwise OOM-killed). `klt-set-request`
  stages one request per corner, named after the
  corner, and prints the `--batch-set` command that runs them in sequence
  (`--max-in-flight`, default 1) with the same capacity wait; each member's
  report lands at `<out>/<corner>/report.json` (`klt_sim.member_report`).
  `--member-units N` stages a supply sweep as one single-job member per N
  rows of the axis instead, named `<corner>-<first>-<last>` (`_set_members`):
  a member is one fleet launch, so the set's queue waits for capacity as
  instances free up, re-submits a member the fleet refuses and resumes one
  whose Spot instance is reclaimed, where a single request's shards are
  re-launched only once its other shards have finished.
  Manifest `params` and a supply sweep without `--supply <source>=v1,v2` are
  refused rather than silently dropped. `klt-merge-request` takes the
  members' reports of one single-corner, single-temperature grid, each beside
  its staged request, and writes into `--out` the `klt sim-merge` manifest
  (`klt_sim.merge_manifest`: a shard a member, named after its request and
  pinned by its SHA-256, carrying the ordered `corner_id` list of its report,
  which is how `klt sim-merge` matches reports to shards; a report that is
  not exactly its request's units is refused) and, as
  `default-request.json`, the request over their union
  (`klt_sim.merged_request`: the members' supply rows concatenated, one job a
  member). Each member's request and report are read once for both
  (`klt_sim.read_member`): the manifest's digest and the union's rows and
  thread-pin check describe the one request and report that were verified,
  whatever changes on disk afterwards. The printed `klt sim-merge` line
  writes the merged report, whose rollups `klt` recomputes over the union,
  to `<out>/klt-report.json`, where `osc-record` reads it with the request
  and manifest beside it. In that report `environment.remote` and
  `environment.netlist_sha256` are lists, one entry a shard
  (`merge.shards[]` names them), which the recorder reads shard by shard:
  each code must still name the fleet job that ran it.

## Result reconciliation

`report.build_record()` requires a nonempty requested grid and exactly one
result per requested PVT point, matched on actual (process, temperature,
supply) identity rather than rounded artifact names. Missing, duplicate and
unexpected results, or an empty grid, give `status: "error"` (never `pass`)
with counts and samples under `record["reconciliation"]`; raw results,
error records and completed-point statistics are still recorded. Result
order does not matter.

`run` applies the same reconciliation to its exit code. A recorded run
exits 0 only when its record's status is `pass` or `characterized`, so the
exit code and the record verdict always agree. A `--no-write` run, which
saves no record, also requires complete reconciliation, all points ok and
every limit met. A mismatch prints its problems and sample identities to
stderr and exits 1. A recorded run still writes its error record first.

## Configuration this core reads (block-authored, not shipped here)

- `sim/pdk.json` — required. `{"name": ..., "default_variant": ...,
  "model_lib": "path/relative/to/variant/dir", "design_include": "...",
  "search_roots": [...]}`. See `pdk.py`'s module docstring for the full
  shape. Committed for sky130A: `name` `sky130` (so `SKY130_PDK_PATH` pins a
  variant directory directly), `default_variant` `sky130A` and `model_lib`
  `libs.tech/combined/sky130.lib.spice`, the combined library whose sections
  name the joint corners of spec Section 6.1. Discovered install dirs (env var, `PDK_ROOT`, `search_roots`) are
  anchored to an absolute, lexically normalized path (`os.path.abspath`; no
  symlink resolution) against the cwd at discovery time, so a relative root
  such as `PDK_ROOT=../pdks` keeps working when ngspice runs in its own
  workdir. The `.include`/`.lib` lines in the deck are always absolute.
- `sim/pdk.local.json` — optional, git-ignored, same shape, overrides
  `pdk.json` per-machine.
- `sim/toolchain.json` — optional. `{"pdk_version": "...",
  "ngspice_min_major": N, "python_min": "3.11"}`. Absent means "nothing
  pinned" (reported, not a failure), as does a file holding only
  `_`-prefixed commentary keys. Present keys are validated before any drift
  comparison: unknown non-`_` keys, a blank or non-string `pdk_version`, an
  `ngspice_min_major` that is not a positive integer (null, boolean,
  fractional all rejected) and a `python_min` that is not a dotted numeric
  version are a `PinsError` naming the file and field; `run` exits 1 with
  that diagnostic before simulating or reserving a record. Mappings passed
  to `toolchain.check()`/`summary()` are validated the same way. A file that
  declares the same key twice — `_` commentary keys included — is likewise
  rejected at parse time, naming the file and the duplicate key
  (see `strict_json.py`). The committed file pins `pdk_version` to the
  whole first `SOURCES` line of the pinned install, `open_pdks f6eeac7...`
  (the spec Section 2 pin with its `open_pdks ` prefix, which is what
  `Pdk.version` reports), `ngspice_min_major` to 47 and `python_min` to 3.9.
- `sim/<experiment-slug>/testbench/tb.json` — one per experiment. See
  `testbench.py`'s module docstring for the manifest schema.

  Numeric fields are validated when the manifest loads, with errors naming
  the field: `nominal_supply_v` must be a finite number > 0;
  `supply_tolerance` a finite fraction with 0 <= tol < 1; `temperatures_c` a
  non-empty array of finite numbers; every `checks` limit (`min`, `max`,
  `*_spread_pct`, `*_spread_pct_by_axis` values) a finite number. Booleans,
  strings, `NaN` and `Infinity` are rejected. A measurement that parses to a
  nonfinite value (e.g. `1e999`) fails its simulation point; the log is kept.
  A `tb.json` that declares the same key twice — at the top level, in a
  `checks` entry or inside a `*_by_axis` map, even when both values are
  identical — is rejected when the manifest is parsed, naming the file and
  the duplicate key (see `strict_json.py`); the decoder would otherwise
  silently keep only the last value.

  `analyses` (default `["op"]` when omitted) must be a non-empty array and
  `options` (default none) an array, each of non-blank strings; a bare
  string, object, `null`, non-string or blank entry is rejected at load,
  naming the manifest, field and entry index, before any simulator launch.
  Entries are full ngspice command / option text (e.g. `"tran 1n 100n"`);
  there is no command allowlist.

  Top-level keys are a closed set (`testbench.MANIFEST_KEYS`): an unknown
  key (`temperaturs_c`, `chekcs`, `corner`, ...) is rejected at load, naming
  the manifest, the unknown fields and the supported keys, so a typo cannot
  silently fall back to a default. Block-specific data goes in the `evidence`
  block (`evidence.from_manifest`); a block that deliberately reads extra
  top-level keys passes `testbench.load(dir, extra_keys=("my_key",))`.

  The netlist fragment keeps its own `.param` support under a **scope
  rule** (product#287): a *top-level* assignment to one of the three
  harness-owned names (`vdd_val` / `vdd_nom` / `temp_c` — any letter case,
  several assignments per directive, split across `+` continuation lines)
  is rejected when the manifest loads, before anything is frozen,
  reserved or launched — and again at deck composition, so a hand-built
  Testbench cannot bypass it — naming the fragment path and line, because
  it competes with the definition the harness emits ahead of the fragment
  include and would make the recorded PVT tuple ambiguous. Everything else
  stays supported: ordinary custom parameters, expression or comment
  *uses* of the reserved names (`.param ratio='vdd_val/2'` reads the
  harness's value), and subcircuit-local parameters — a `.param` inside a
  `.subckt` ... `.ends` body, or on the `.subckt` line itself. Move an
  intended supply/temperature choice to `nominal_supply_v` /
  `supply_tolerance` / `temperatures_c`, whose manifest `params` collision
  check this extends.

  A corner-matrix manifest must also carry at least one executable limit in
  `checks`; omitted, empty and description-only checks are rejected at load
  time (before any simulator launch or evidence reservation). A
  measurement-only experiment declares `"evidence": {"record_kind":
  "characterization", "data_provenance": "..."}`; its successful report reads
  `CHARACTERIZED` (status `characterized`), never "all spec checks satisfied".

## Running it

From `sim/`:

```
python3 -m harness.cli list
python3 -m harness.cli run <experiment-slug> --corners mos
python3 -m harness.cli selftest <experiment-slug>
python3 -m harness.cli klt-request <experiment-slug>      # stage it as a klt sim request instead
```

### Which corners a run uses

`run` and `selftest` pick their process corners in this order:

1. `--corners a,b,...` on the command line, when given — an explicit
   override, always authoritative;
2. otherwise the testbench manifest's `corners` array (`tb.json`), e.g.
   `"corners": ["mos"]` or a set the block registered with
   `register_corner_set()`;
3. otherwise, when the manifest has no `corners` key, the generic
   `corners.DEFAULT_CORNER_SET` (the five MOS corners).

An empty selection (`--corners ""`, `"corners": []`, a blank name) or a name
that is neither a registered corner nor a registered corner set is refused
with a one-line `error:` and a nonzero exit (2 for a bad selection, 1 for a
malformed manifest) *before* the PDK is resolved, any simulator worker
starts, or any evidence is written. `selftest` additionally needs at least
two corners with different model sections, since one corner cannot show that
corner switching takes effect.

### Toolchain preflight (`run` and `selftest`)

Both commands run the same pin preflight against `sim/toolchain.json`, after
corner selection and PDK resolution and before any scratch workspace is
allocated or grid launched. Malformed pins exit 1; drift (PDK revision
mismatch or unknown revision, ngspice below the floor or unparseable, Python
below the floor) exits 3, with zero simulator calls. A missing or
comment-only pin file keeps the unpinned semantics. `--allow-toolchain-drift`
(accepted by both) overrides drift only; `selftest` then prints each drift
and a warning on stderr, since it saves no Environment section, and the
verdict is qualified by it. It never bypasses malformed-pin validation.
`selftest` still writes no evidence record.

**Behaviour change.** Earlier versions of this core
ignored the manifest's `corners` on a plain `run`/`selftest` and always
swept the generic default unless `--corners` was passed. A manifest that
sets `corners` now gets exactly the selection it asks for — check existing
manifests' `corners` values before re-running, since a manifest naming a
smaller (or unregistered) set will now produce a different grid (or a
selection error) than it did before.

### Recording a subset of the PVT matrix

The mandated matrix is at least three process corners at -40/27/125 C and
nominal supply +/-10 %, with every process/temperature/supply tuple present
(`report.matrix_conformance`). A **recorded** `run` whose selected points
fall short of that is refused — one-line `error:` naming the gaps, exit 2 —
unless it carries a nonblank justification:

```
python3 -m harness.cli run <experiment-slug> --corners tt,ff \
    --subset-reason "bring-up: slow corners blocked on <issue>"
```

The check runs after corner selection and before the scratch workspace,
evidence bundle or any simulator worker exists, so a refused run leaves
nothing behind. The reason is recorded verbatim as the record's
`Justification:` line; it documents an intentional limitation and does **not**
turn the run into full-matrix evidence — the record still says "Subset of the
mandated PVT matrix" with its gaps, and evidence review judges whether the
reason is adequate. Full-matrix runs need no reason. `--no-write` and
`--sabotage` runs record nothing, so they explore reduced grids freely.

**Behaviour change.** Earlier versions recorded such a subset with
"Justification: (none given)". Scripts that record a reduced matrix must now
pass `--subset-reason` (or `--no-write`, if the run was never meant as
evidence).

**`--supersedes <record-id>`** links a corrected record to the one it
replaces. On a recorded run the value (surrounding whitespace stripped) must
name a finished record of the same experiment, `sim/<slug>/records/<record-id>.md`
— a netlist snapshot or `corners/<record-id>/` bundle alone does not count —
or the run is refused before anything is created (exit 2, error listing the
nearest existing ids). Blank means no supersession; `--no-write` and
`--sabotage` runs skip the check.

### Where a run writes

| Output | Location |
|---|---|
| Recorded run's record, netlist snapshot | `sim/<slug>/records/`, `sim/<slug>/netlist-snapshots/` (append-only) |
| Recorded run's per-point logs and retained decks | `sim/<slug>/corners/<record-id>/` (the evidence bundle; `INCOMPLETE` until the record is written) |
| Frozen inputs of a recorded run (exact `tb.json` and netlist fragment bytes) | `sim/<slug>/corners/<record-id>/frozen/` (read-only where the platform allows) |
| Frozen inputs of a `--no-write` / `--sabotage` run and of `selftest` | `frozen/` inside that invocation's scratch workspace (nothing permanent) |
| Executed decks and simulator scratch (`run`) | `<parent>/run-<UTC>-<random>/`, parent = `--workdir` or `sim/<slug>/_build/` |
| `--no-write` / `--sabotage` decks and logs | `<parent>/nowrite-…/` or `<parent>/sabotage-…/` (nothing under `corners/`) |
| `selftest` grids | `<parent>/selftest-…/normal/` and `…/sabotaged/`, parent = `--workdir` or `sim/<slug>/_selftest/` |

Every `run` / `selftest` invocation creates its **own** scratch workspace
under the parent (atomically, with `tempfile.mkdtemp`) before it reserves a
record or starts any simulator, and prints its location as `scratch
workspace: …`. `--workdir` names that parent, not the workspace itself; a
relative path resolves against your current directory. Two concurrent
invocations of the same experiment — even with the same `--workdir` and the
same point ids — therefore never read each other's deck or overwrite each
other's simulator output, so a recorded bundle's deck is always the deck its
run executed. Inside one workspace, per-point files keep their usual
`<corner-id>.*` names. If the workspace cannot be created, the run exits 1
before anything is launched or reserved.

**Frozen inputs (product#229).** `load()` reads `tb.json` and the netlist
fragment once; parsing, validation, the recorded `netlist_sha256` /
`manifest_sha256` and the `netlist-snapshots/<record-id>.spice` header and
body all derive from those captured bytes. Before any point launches, `run`
and `selftest` write them to a run-owned `frozen/` directory (exclusive
create, verified, read-only best effort) and every composed deck
`.include`s that absolute path, so editing `testbench/` mid-run cannot mix
circuit revisions into a grid or make a record hash later bytes. A recorded
run's retained decks therefore point into its own bundle, not scratch. The
include path is absolute at run time; replaying a retained deck from a
moved checkout needs that path rewritten. Invalid manifests or fragments are
rejected inside `load()`, before a workspace, bundle or simulator exists.

**Retention and cleanup.** Workspaces are never deleted automatically, so a
failed or interrupted run's decks, logs and simulator output stay available
for diagnosis. No record links into them — recorded evidence lives only in
`corners/<record-id>/` — so any workspace not in use by a running invocation
can be removed at any time, e.g. `rm -rf sim/<slug>/_build sim/<slug>/_selftest`
when no run is active. Scaffolded repos git-ignore `sim/*/_build/` and
`sim/*/_selftest/`. (Earlier versions reused one `_build/` / `_selftest/`
directory for every run, and wrote disposable logs to `corners/_scratch/`;
those leftovers can be deleted.)

`harness/` needs no third-party dependencies — everything above is Python
standard library, so it runs the same way in a fresh agent container as on a
developer box, once `sim/pdk.json` points it at an installed PDK and
`ngspice` is on `PATH`. The hermetic tests under `sim/tests/` need neither:
they build a sky130A-shaped PDK tree around the committed library fixture
(`tests/fixtures/sky130.lib.spice`, the 24 named sections of the pinned
library) and run no simulator.

## Why extend in place rather than fork this package per block

The five/eight-corner sweep, the deck-composition mechanics, the
toolchain-drift guard, and the append-only record writer are identical work
across every open-PDK analog canary this scaffold produces. A block that
forks this package and diverges immediately loses the ability to pull a
future core fix (a corrected `sabotage()` self-test, a `toolchain.py` bug
fix) without a manual merge. Extending through the documented extension
points — subclassing, registration functions, injected callables — keeps
that path open.

## Migration: per-point artifact filenames (product#218)

Per-point deck/log names are `<process>_<temp>c_<supply>v.{spice,log}`. The
supply used to be fixed at two decimals, so 1.801 V and 1.804 V both wrote
`tt_27c_1.80v.*` and overwrote each other. The supply now keeps at least two
decimals and as many more (up to six) as the value needs: `1.80`, `1.62`,
`1.98` are unchanged (the default grid's names and order are identical),
while `1.801` becomes `tt_27c_1.801v.*`. Only grids with sub-0.01 V supply
resolution see new filenames. Consumers that rebuild names by hand should
read `corner_id` (or the record's `deck`/`log` links) instead. Already
recorded artifacts are not renamed or rewritten. A grid in which two points
still share an id is rejected up front (`run` exits 2; `run_grid` raises
`corners.DuplicateArtifactError`) before any worker starts.
