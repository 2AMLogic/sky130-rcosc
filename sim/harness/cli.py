"""Command-line entry point wiring the generic core together.

GENERIC CORE. Three subcommands, each a thin driver over the modules next to
this file:

    list      discover(sim/) and print every experiment with a testbench
    run       load a testbench, select its corners (--corners if given, else
              the manifest's ``corners``, else corners.DEFAULT_CORNER_SET),
              resolve the PDK, check toolchain pins, build the PVT grid, run
              it, and (unless --no-write) write an append-only Markdown
              record. Selection is validated before anything is written, and
              a recorded run that is a subset of the mandated PVT matrix is
              refused unless --subset-reason gives a nonblank reason. A
              recorded run first reserves its record id by creating
              corners/<record-id>/, so each point's raw log and composed deck
              land in a bundle no other run shares; a bundle whose record was
              never written keeps an INCOMPLETE marker instead of being
              deleted
    selftest  run a testbench's selected corners (same selection rule as
              ``run``; needs >= 2 distinct corners) twice -- once normally,
              once sabotaged (corners.sabotage) -- and fail if the sabotaged
              run's per-axis sensitivity does not collapse. This is the
              harness's own negative control; see corners.sabotage's
              docstring for what it catches. Runs the same toolchain pin
              preflight as ``run`` (after corner/PDK resolution, before any
              workspace or grid); --allow-toolchain-drift overrides drift
              with a printed warning but never malformed pins.
    klt-request
              stage the same grid as a ``klt sim`` request instead (see
              klt_sim.py): freezes the testbench, writes any composed corner
              libraries, writes the request file and prints the ``klt sim``
              command that runs it -- on a dispatch worker, on the batch
              fleet. Checks the PDK pin against the local install (the
              composed library and the staged models come from it) and
              nothing else: the simulator runs wherever ``klt sim`` sends it.
    klt-set-request
              stage one request per selected corner of a testbench, named
              after the corner, and print the one ``klt sim --batch-set``
              command that runs them in sequence on the fleet
    probe-check
              judge a corner-probe ``klt sim`` report and write its
              append-only record (see cornerprobe.py); block-specific.
    osc-record
              judge an oscillator code-sweep or timing ``klt sim`` report and
              write its append-only record (see oscrecord.py); block-specific.

Scratch workspaces: every ``run`` / ``selftest`` invocation simulates in its
own freshly created directory under the scratch parent -- ``--workdir`` when
given (relative paths resolve against the caller's cwd), else
``sim/<slug>/_build/`` (run) or ``sim/<slug>/_selftest/`` (selftest). Two
concurrent invocations of the same experiment therefore never share a deck,
log or simulator output file, while per-point filenames inside one
invocation's workspace stay ``<corner-id>.*``. Workspaces are kept after the
run (its location is printed) so failed runs stay diagnosable; nothing a
record links to lives there, so a workspace no run is using can be deleted
at any time.

EXTENSION POINT: a block wanting additional CLI flags (e.g.
``--allow-toolchain-drift``'s sibling for a block-specific override, or a
flag surfacing an extension corner set by name) should add a subparser here
that imports and calls into this module's functions rather than duplicating
them -- see gf180-sar-adc's harness/cli.py, which is this file's fuller,
block-specific descendant.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as _dt
import difflib
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from . import HARNESS_VERSION
from . import toolchain as toolchain_mod
from . import klt_sim
from .corners import (
    Corner,
    CornerSelectionError,
    DuplicateArtifactError,
    build_grid,
    check_unique_artifact_ids,
    parse_corner_list,
    resolve_corners,
    sabotage,
    select_corner_names,
    supply_points,
)
from .pdk import Pdk, PdkConfigError, PdkNotFound, find_pdk
from .report import (
    RECORDS_DIR,
    RecordExists,
    analyze_results,
    axis_sensitivity,
    build_record,
    describe_failure,
    finalize_bundle,
    git_provenance,
    mark_incomplete,
    matrix_conformance,
    reconcile_results,
    record_exists,
    reserve_record_id,
    write_netlist_snapshot,
    write_record,
)
from .runner import NgspiceMissing, absolute_path, ngspice_version, run_grid
from .testbench import discover, freeze, load

SIM_DIR = Path(__file__).resolve().parent.parent


def cmd_list(args: argparse.Namespace) -> int:
    experiments = discover(SIM_DIR)
    if not experiments:
        print("no experiments with a testbench/tb.json under sim/ yet")
        return 0
    for path in experiments:
        print(path.name)
    return 0


def _resolve_pdk() -> Pdk | None:
    try:
        return find_pdk(SIM_DIR)
    except (PdkNotFound, PdkConfigError) as exc:
        print(str(exc), file=sys.stderr)
        return None


def _select_corners(args: argparse.Namespace, tb) -> list[Corner] | None:
    """Resolve the run's corner selection, or print why not and return None.

    ``--corners`` (when given) overrides the manifest; otherwise the
    testbench manifest's ``corners`` is used (which itself defaults to
    corners.DEFAULT_CORNER_SET when the manifest omits it). Called before
    PDK resolution, simulator launch, or any evidence write, so a bad
    selection costs nothing.
    """
    try:
        cli_names = parse_corner_list(args.corners) if args.corners is not None else None
        return resolve_corners(select_corner_names(cli_names, tb.corners))
    except CornerSelectionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return None


def _allocate_workspace(parent: Path | str, kind: str) -> Path | None:
    """Create this invocation's exclusive scratch workspace under ``parent``.

    ``parent`` is ``--workdir`` (or the experiment's default scratch root);
    it is created if missing and made absolute against the caller's cwd.
    The workspace itself is ``<parent>/<kind>-<UTC timestamp>-<random>/``,
    created atomically by :func:`tempfile.mkdtemp`, so concurrent
    invocations sharing a parent each get a directory no other run writes
    to. Called once per invocation, before any record is reserved or
    simulator worker started; returns ``None`` (after printing why) if the
    workspace cannot be created.
    """
    parent = absolute_path(parent)
    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    try:
        parent.mkdir(parents=True, exist_ok=True)
        workspace = Path(tempfile.mkdtemp(prefix=f"{kind}-{stamp}-", dir=parent))
    except OSError as exc:
        print(f"error: could not create a scratch workspace under {parent}: {exc}",
              file=sys.stderr)
        return None
    print(f"scratch workspace: {workspace}")
    return workspace


#: Subdirectory (of the evidence bundle or scratch workspace) holding the
#: run's frozen copy of the manifest and netlist fragment.
FROZEN_DIRNAME = "frozen"


def _freeze_inputs(tb, destination: Path) -> bool:
    """Freeze ``tb``'s captured inputs into ``destination``; False (after
    printing why) if that fails. Nothing has been simulated yet."""
    try:
        freeze(tb, destination)
    except OSError as exc:
        print(f"error: could not freeze testbench inputs into {destination}: {exc}",
              file=sys.stderr)
        return False
    return True


def _subset_reason_ok(tb, points, reason: str) -> bool:
    """May this *recorded* run proceed, given its matrix coverage?

    A run covering the full mandated PVT matrix (report.matrix_conformance)
    needs no justification. A subset is only recorded with a nonblank
    ``--subset-reason``; otherwise print the gaps and return False. Called
    after point selection and before any workspace is allocated, bundle
    reserved, or simulator worker launched. The reason documents an
    intentional limitation -- the record still says "Subset of the mandated
    PVT matrix" with its gaps; it is not upgraded to full-matrix evidence.
    Disposable runs (--no-write / --sabotage) never reach this check.
    """
    matrix = matrix_conformance(tb, points)
    if matrix["full"] or reason.strip():
        return True
    print("error: this run is a subset of the mandated PVT matrix ("
          + "; ".join(matrix["missing"]) + "); a recorded subset needs "
          "--subset-reason \"<why>\" (or explore it with --no-write)", file=sys.stderr)
    return False


def _supersedes_ok(tb, supersedes: str) -> bool:
    """Does a *recorded* run's ``--supersedes`` name a prior record?

    ``supersedes`` is the append-only evidence trail's only link from a
    correction to the record it replaces, and a record cannot be edited
    once written, so a dangling reference would be permanent. Blank means
    "no supersession". Otherwise the (already stripped) value must name a
    finished Markdown record of this same experiment
    (report.record_exists: ``records/<id>.md`` only -- a snapshot or bundle
    alone does not count, and a malformed id never reaches a path join).
    On failure print the nearest existing ids and return False; nothing is
    auto-corrected. Called before any workspace is allocated, bundle
    reserved, or simulator worker launched. Disposable runs (--no-write /
    --sabotage) never reach this check.
    """
    if not supersedes or record_exists(tb.experiment_dir, supersedes):
        return True
    records_dir = tb.experiment_dir / RECORDS_DIR
    known = sorted(p.stem for p in records_dir.glob("*.md")) if records_dir.is_dir() else []
    if not known:
        hint = "this experiment has no records yet"
    else:
        near = difflib.get_close_matches(supersedes, known, n=3)
        hint = ("nearest existing records: " + ", ".join(near)) if near else \
            ("no similar record id; most recent: " + ", ".join(known[-3:]))
    print(f"error: --supersedes {supersedes!r} does not name an existing record in "
          f"{records_dir} ({hint}); nothing was simulated", file=sys.stderr)
    return False


def _toolchain_preflight(
    pdk, allow_drift: bool, warn_on_override: bool = False
) -> "int | tuple[str, dict]":
    """Shared pin preflight for ``run`` and ``selftest``.

    Returns ``(ngspice_version, toolchain_summary)`` when simulation may
    proceed, else the exit code to return (diagnostic already printed).
    Malformed pins are never bypassable; drift is refused unless
    ``allow_drift``. Absent pin files keep the unpinned semantics.
    ``warn_on_override`` prints the drift when it is overridden (for
    commands with no saved Environment section to record it in).
    """
    try:
        ngspice = ngspice_version()
    except NgspiceMissing as exc:
        print(str(exc), file=sys.stderr)
        return 1

    try:  # a malformed pin file must not read as a satisfied toolchain
        pins = toolchain_mod.load_pins(SIM_DIR)
    except toolchain_mod.PinsError as exc:
        print(f"error: invalid toolchain pins: {exc}\n"
              "Fix sim/toolchain.json (or remove the bad key); nothing was simulated.",
              file=sys.stderr)
        return 1
    drifts = toolchain_mod.check(pdk.version, ngspice, sys.version.split()[0], pins)
    if drifts and not allow_drift:
        print(toolchain_mod.format_drifts(drifts), file=sys.stderr)
        return 3
    if drifts and warn_on_override:
        print("warning: --allow-toolchain-drift given; proceeding on a toolchain that "
              "does not match sim/toolchain.json. This result is qualified by the "
              "drift below.", file=sys.stderr)
        for drift in drifts:
            print(f"  - {drift}", file=sys.stderr)
    return ngspice, toolchain_mod.summary(drifts, pins, allowed=allow_drift)


def cmd_run(args: argparse.Namespace) -> int:
    try:
        tb = load(args.experiment)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    corners = _select_corners(args, tb)
    if corners is None:
        return 2

    pdk = _resolve_pdk()
    if pdk is None:
        return 1

    pre = _toolchain_preflight(pdk, args.allow_toolchain_drift)
    if isinstance(pre, int):
        return pre
    ngspice, tc_summary = pre

    if args.sabotage:
        corners = sabotage(corners)
        args.no_write = True  # a sabotaged run must never enter the evidence tree

    temperatures = tb.temperatures_c
    supplies = supply_points(tb.nominal_supply_v, tb.supply_tolerance)
    points = build_grid(corners, temperatures, supplies)
    try:  # before any record/bundle is reserved or worker launched
        check_unique_artifact_ids(points)
    except DuplicateArtifactError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not args.no_write and not _subset_reason_ok(tb, points, getattr(args, "subset_reason", "")):
        return 2
    args.supersedes = (args.supersedes or "").strip()
    if not args.no_write and not _supersedes_ok(tb, args.supersedes):
        return 2

    started = _dt.datetime.now(_dt.timezone.utc)
    git = git_provenance(SIM_DIR.parent)

    # This invocation's own scratch workspace (see the module docstring),
    # allocated before any record is reserved so a failure here leaves
    # nothing behind that looks like evidence.
    workdir = _allocate_workspace(
        args.workdir or tb.experiment_dir / "_build",
        "sabotage" if args.sabotage else "nowrite" if args.no_write else "run",
    )
    if workdir is None:
        return 1
    if args.no_write:
        # Disposable run: decks, logs and the frozen inputs stay in the
        # workspace, nothing is reserved or recorded.
        if not _freeze_inputs(tb, workdir / FROZEN_DIRNAME):
            return 1
        return _simulate_and_record(
            args, tb, pdk, points, workdir, None,
            started, git, ngspice, tc_summary, record_id=None,
        )

    # Recorded run: reserve the record id -- and with it the evidence bundle
    # corners/<record-id>/ -- *before* simulating, so every raw log and deck
    # lands in a directory this run alone owns and no later run overwrites.
    try:
        record_id, bundle = reserve_record_id(SIM_DIR.parent, tb.experiment_dir, started, git)
    except OSError as exc:
        print(f"error: could not reserve an evidence bundle: {exc}", file=sys.stderr)
        return 1
    try:
        # Freeze before any point launches: every deck includes this copy,
        # and the bundle keeps the exact inputs beside the evidence.
        if not _freeze_inputs(tb, bundle / FROZEN_DIRNAME):
            mark_incomplete(bundle, "could not freeze testbench inputs")
            return 1
        rc = _simulate_and_record(
            args, tb, pdk, points, workdir, bundle, started, git, ngspice, tc_summary,
            record_id=record_id,
        )
    except BaseException as exc:
        # Interrupted or crashed: keep the diagnostics, say plainly that this
        # bundle has no finished record, and let the exception propagate.
        mark_incomplete(bundle, f"run aborted: {type(exc).__name__}: {exc}")
        raise
    if rc is None:
        mark_incomplete(bundle, "record could not be written (see stderr of that run)")
        return 1
    finalize_bundle(bundle)
    return rc


def _simulate_and_record(
    args, tb, pdk, points, workdir, log_dir, started, git, ngspice, tc_summary, record_id
) -> int | None:
    """Run the grid and, for a recorded run (``record_id`` set), write its
    snapshot and record. Returns the exit code, or ``None`` if a reserved
    record could not be written."""
    results = run_grid(
        tb, pdk, points, workdir, jobs=args.jobs, log_dir=log_dir, num_threads=args.num_threads
    )

    if record_id is None:
        # Disposable run: the same shared analysis the record builder runs
        # (report.analyze_results) drives the diagnostics directly.
        analysis = analyze_results(tb, points, results)
        _print_diagnostics(
            analysis["n_ok"], len(results), analysis["failures"], analysis["reconciliation"]
        )
        print("--no-write (or --sabotage): nothing recorded")
        print(f"decks and logs: {workdir}")
        ok = (analysis["reconciliation"]["complete"] and not analysis["failures"]
              and analysis["n_ok"] == len(results))
        return 0 if ok else 1

    wall_seconds = (_dt.datetime.now(_dt.timezone.utc) - started).total_seconds()
    record = build_record(
        tb, pdk, points, results, ngspice, SIM_DIR.parent, record_id,
        started.isoformat(), wall_seconds, claim=args.claim or tb.claim,
        supersedes=args.supersedes or "", subset_reason=getattr(args, "subset_reason", ""),
        git=git, toolchain=tc_summary, evidence_dir=log_dir,
    )
    # The record already carries the run's one analysis (build_record ran
    # it); print its failures and reconciliation so the terminal output,
    # exit status and saved evidence cannot disagree.
    _print_diagnostics(
        record["grid"]["points_ok"], len(results),
        record["checks"]["failures"], record["reconciliation"],
    )
    try:
        write_netlist_snapshot(tb, tb.experiment_dir, record_id)
        path = write_record(record, tb.experiment_dir)
    except RecordExists as exc:
        print(f"error: {exc}", file=sys.stderr)
        return None
    print(f"wrote {path}")
    print(f"raw logs and decks: {log_dir}")
    # The exit status is the record's verdict, so the two cannot disagree.
    return 0 if record["status"] in PASSING_STATUSES else 1


#: Record verdicts a recorded `run` exits 0 for (``error`` / ``fail`` exit 1).
PASSING_STATUSES = frozenset({"pass", "characterized"})


def _print_diagnostics(n_ok: int, n_results: int, failures, reconciliation: dict) -> None:
    """A run's terminal diagnostics, printed from one shared analysis: a
    disposable run from its own report.analyze_results call, a recorded run
    from the record that analysis already produced."""
    print(f"{n_ok}/{n_results} points ok")
    for failure in failures:
        print(f"FAIL: {describe_failure(failure)}", file=sys.stderr)
    _print_reconciliation(reconciliation)


def _print_reconciliation(reconciliation: dict) -> None:
    """Explain, on stderr, why a result set does not match its grid."""
    if reconciliation["complete"]:
        return
    print(f"ERROR: results do not reconcile with the requested grid "
          f"({reconciliation['results']} result(s) for "
          f"{reconciliation['requested']} requested point(s))", file=sys.stderr)
    for problem in reconciliation["problems"]:
        print(f"  - {problem}", file=sys.stderr)
    for kind in ("missing", "duplicate", "unexpected"):
        samples = reconciliation.get(f"{kind}_samples") or []
        if samples:
            shown = ", ".join(
                f"{s['corner']}/{s['temp_c']:g}C/{s['vdd']:g}V" for s in samples)
            more = reconciliation[kind] - len(samples)
            print(f"    {kind}: {shown}" + (f" (+{more} more)" if more > 0 else ""),
                  file=sys.stderr)


def _grid_incomplete(results, points, measure_names) -> str | None:
    """Why a selftest grid cannot support a sensitivity verdict, or None.

    A grid is usable only if it returned one result per requested point and
    every result is status ``ok`` with no ``missing`` and every requested
    measurement present (``axis_sensitivity`` silently drops anything else).
    """
    # Identity, not count: a duplicate replacing a missing point preserves
    # the length, so reconcile by PVT identity exactly as `run` does.
    reconciliation = reconcile_results(points, results)
    if not reconciliation["complete"]:
        return "; ".join(reconciliation["problems"])
    bad = [r for r in results if r.status != "ok"]
    if bad:
        return f"{len(bad)}/{len(results)} points did not succeed (status {bad[0].status})"
    for r in results:
        absent = sorted({*r.missing, *(n for n in measure_names if n not in r.measurements)})
        if absent:
            return f"point is missing measurements: {', '.join(absent)}"
    return None


def cmd_selftest(args: argparse.Namespace) -> int:
    """Negative-control self-test: sabotaged corners must fail sensitivity."""
    try:
        tb = load(args.experiment)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    # Same selection contract as `run`: --corners, else the manifest, else
    # the generic default -- so the negative control exercises the corners
    # the testbench actually records evidence with.
    normal = _select_corners(args, tb)
    if normal is None:
        return 2
    if len({(corner.sections, corner.libraries) for corner in normal}) < 2:
        names = ", ".join(corner.name for corner in normal)
        print(f"error: selftest needs at least two corners with different model sections "
              f"to show corner switching takes effect; selection resolves to: {names}",
              file=sys.stderr)
        return 2

    pdk = _resolve_pdk()
    if pdk is None:
        return 1

    # Same pin preflight as `run`, before any workspace or grid launch.
    pre = _toolchain_preflight(pdk, args.allow_toolchain_drift, warn_on_override=True)
    if isinstance(pre, int):
        return pre

    sabotaged = sabotage(normal)
    temperatures = tb.temperatures_c
    supplies = supply_points(tb.nominal_supply_v, tb.supply_tolerance)

    normal_points = build_grid(normal, temperatures, supplies)
    sabotaged_points = build_grid(sabotaged, temperatures, supplies)

    # One exclusive workspace per invocation, with the two grids as children,
    # so concurrent selftests never share a deck.
    workdir = _allocate_workspace(args.workdir or tb.experiment_dir / "_selftest", "selftest")
    if workdir is None:
        return 1
    if not _freeze_inputs(tb, workdir / FROZEN_DIRNAME):
        return 1
    normal_results = run_grid(tb, pdk, normal_points, workdir / "normal", jobs=args.jobs)
    sabotaged_results = run_grid(tb, pdk, sabotaged_points, workdir / "sabotaged", jobs=args.jobs)

    measure_names = list(tb.measure)
    # Simulator failure is not a collapsed sensitivity: both grids must be
    # complete and successful before process movement is judged. Scratch
    # dirs are kept for diagnosis.
    for label, results, points in (
        ("normal", normal_results, normal_points),
        ("sabotaged", sabotaged_results, sabotaged_points),
    ):
        problem = _grid_incomplete(results, points, measure_names)
        if problem:
            print(f"FAIL: {label} grid incomplete or failed — {problem}; "
                  f"diagnostics kept in {workdir}", file=sys.stderr)
            return 1
    normal_sensitivity = axis_sensitivity(normal_results, measure_names)
    sabotaged_sensitivity = axis_sensitivity(sabotaged_results, measure_names)

    process_moved_normally = any(
        (normal_sensitivity.get(name) or {}).get("process", {}).get("max_pct") not in (None, 0)
        for name in measure_names
    )
    process_moved_sabotaged = any(
        (sabotaged_sensitivity.get(name) or {}).get("process", {}).get("max_pct") not in (None, 0)
        for name in measure_names
    )

    # Sabotage keeps corner names, so a verifiable process comparison still
    # shows >= 2 levels; a measure with a zero mean has no defined spread, so
    # at least one measure must yield a measured (possibly zero) spread.
    sab_process = [(sabotaged_sensitivity.get(n) or {}).get("process", {}) for n in measure_names]
    if any(p.get("levels", 0) < 2 for p in sab_process) or all(
        p.get("max_pct") is None for p in sab_process
    ):
        print("FAIL: sabotaged grid has no measurable process comparison "
              "(fewer than two process levels or no defined spread)", file=sys.stderr)
        return 1
    if not process_moved_normally:
        print("FAIL: process corner had no measurable effect even without sabotage — "
              "the corner sweep may not be taking effect at all", file=sys.stderr)
        return 1
    if process_moved_sabotaged:
        print("FAIL: sabotaged run still shows process-corner sensitivity — corner "
              "switching is not taking effect (every corner simulated as typical)",
              file=sys.stderr)
        return 1
    print("ok: corner switching demonstrably changes the simulated result")
    return 0


def _pdk_pin_preflight(pdk, allow_drift: bool) -> "int | dict":
    """Pin preflight for a grid that simulates elsewhere (``klt-request``).

    Returns the validated pins when the local PDK may be used, else the exit
    code to return (diagnostic already printed). Only the PDK pin applies
    here: the composed libraries and the staged model files come from this
    install, while ngspice runs wherever ``klt sim`` sends the grid.
    """
    try:
        pins = toolchain_mod.load_pins(SIM_DIR)
    except toolchain_mod.PinsError as exc:
        print(f"error: invalid toolchain pins: {exc}\n"
              "Fix sim/toolchain.json (or remove the bad key); nothing was staged.",
              file=sys.stderr)
        return 1
    drifts = toolchain_mod.pdk_drift(pdk.version, pins)
    if drifts and not allow_drift:
        print(toolchain_mod.format_drifts(drifts), file=sys.stderr)
        return 3
    return pins


def _supply_axis(text: str) -> dict[str, list[float]]:
    """``vdd=1.62,1.8,1.98[,vsrc=...]`` -> ``{vdd: [1.62, 1.8, 1.98], ...}``:
    one list per swept source, several sources sweeping together by index.
    A bare value belongs to the last source named; repeating the name
    (``vdd=1.62,vdd=1.8``) means the same thing."""
    out: dict[str, list[float]] = {}
    name = ""
    for item in text.split(","):
        head, sep, tail = item.partition("=")
        if sep:
            name, value = head.strip(), tail.strip()
        else:
            value = head.strip()
        if not name or not value:
            raise ValueError(f"expected <source>=v1[,v2...] entries, got {item.strip()!r}")
        out.setdefault(name, []).append(float(value))
    return out


def _code_rows(text: str, rows: int) -> list[int]:
    """``--codes 0-42,172-214`` -> the rows of a supply axis with ``rows`` rows
    that those inclusive ranges name, in order: the trim codes a staged stretch
    of the sweep runs."""
    out: list[int] = []
    for item in text.split(","):
        first, sep, last = item.strip().partition("-")
        try:
            low = int(first)
            high = int(last) if sep else low
        except ValueError:
            raise ValueError(f"expected <first>[-<last>] code ranges, got {item.strip()!r}") from None
        if not 0 <= low <= high < rows:
            raise ValueError(f"code range {item.strip()!r} is outside the sweep's 0..{rows - 1}")
        out.extend(range(low, high + 1))
    return out


def _klt_grid(args: argparse.Namespace):
    """``(testbench, corners, supply axis, code rows)`` of a ``klt sim`` staging
    command, or the exit status after printing why there is none. The rows are
    ``None`` for a whole axis, else the codes ``--codes`` kept of it."""
    try:
        tb = load(args.experiment)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    corners = _select_corners(args, tb)
    if corners is None:
        return 2
    if tb.supply_tolerance and not args.supply:
        print(f"error: {tb.experiment} sweeps supply (supply_tolerance "
              f"{tb.supply_tolerance}); a klt sim request names the swept source: "
              "pass --supply <source>=v1,v2[,v3]", file=sys.stderr)
        return 2
    try:
        supply = _supply_axis(args.supply) if args.supply else None
    except ValueError as exc:
        print(f"error: --supply {args.supply!r}: {exc}", file=sys.stderr)
        return 2
    rows = None
    codes = getattr(args, "codes", None)
    if codes:
        if not supply:
            print(f"error: --codes {codes!r}: needs a supply sweep: pass --supply <source>=v1,v2,...",
                  file=sys.stderr)
            return 2
        try:
            rows = _code_rows(codes, len(next(iter(supply.values()))))
        except ValueError as exc:
            print(f"error: --codes {codes!r}: {exc}", file=sys.stderr)
            return 2
        supply = {name: [values[row] for row in rows] for name, values in supply.items()}
    if tb.experiment == "oscillator-convergence" and args.solver is None:
        args.solver = "default"
    return tb, corners, supply, rows


def cmd_klt_request(args: argparse.Namespace) -> int:
    """Stage a ``klt sim`` request for a testbench's grid; run nothing."""
    grid = _klt_grid(args)
    if isinstance(grid, int):
        return grid
    tb, corners, supply, _ = grid
    pdk = _resolve_pdk()
    if pdk is None:
        return 1
    pins = _pdk_pin_preflight(pdk, args.allow_toolchain_drift)
    if isinstance(pins, int):
        return pins
    if args.out:
        out_dir = absolute_path(args.out)
    else:
        stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%S")
        out_dir = tb.experiment_dir / klt_sim.KLT_DIR / f"{tb.experiment}-{stamp}"
    try:
        request_path, report_path, _ = klt_sim.prepare(
            tb, pdk, corners, out_dir, pdk_revision=pins.get("pdk_version"),
            backend=args.backend, supply_v=supply, timeout_s=args.timeout_s,
            job_timeout_s=args.job_timeout_s, mem_per_worker_mb=args.mem_per_worker_mb,
            threads_per_worker=args.threads_per_worker,
            hosts=args.hosts, capacity_retries=args.capacity_retries, solver=args.solver,
        )
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"request: {request_path}")
    print(f"report will be at: {report_path}")
    return 0


def _set_members(args: argparse.Namespace, corners: list, supply: dict | None,
                 rows: Sequence[int] | None = None) -> list:
    """``(name, corner, supply axis)`` of each member of a set: one a
    corner, or with ``--member-units N`` one per N rows of the supply axis, a
    fleet job each, named ``<corner>-<first row>-<last row>``. ``rows`` are the
    codes ``--codes`` kept of the axis, so a stretch is named by the codes it
    holds rather than by its place in the selection."""
    size = args.member_units
    if size is None:
        return [(corner.name, corner, supply) for corner in corners]
    if not supply:
        raise ValueError("--member-units needs a supply sweep: pass --supply <source>=v1,v2,...")
    if args.hosts not in (None, 1):
        raise ValueError("--member-units stages single-job members: leave --hosts out or pass 1")
    count = len(next(iter(supply.values())))
    rows = list(range(count)) if rows is None else list(rows)
    return [
        (f"{corner.name}-{rows[first]:03d}-{rows[min(first + size, count) - 1]:03d}", corner,
         {name: values[first:first + size] for name, values in supply.items()})
        for corner in corners for first in range(0, count, size)
    ]


def cmd_klt_set_request(args: argparse.Namespace) -> int:
    """Stage one ``klt sim`` request per selected corner of a testbench, for
    one ``--batch-set`` submission; run nothing.

    Each corner's request is staged under ``--out/<corner>/`` and named after
    the corner, so the member directory ``klt sim --batch-set`` writes under
    its ``-o`` is that corner's name and ``osc-record`` finds the report at
    ``<out>/out/<corner>/report.json``. With ``--member-units N`` a corner
    that sweeps supply is staged as one single-job member per N rows of the
    axis instead (``klt_sim.merge_manifest`` merges their reports back), and
    ``--codes`` keeps only those rows of the axis.
    """
    grid = _klt_grid(args)
    if isinstance(grid, int):
        return grid
    tb, corners, supply, rows = grid
    pdk = _resolve_pdk()
    if pdk is None:
        return 1
    pins = _pdk_pin_preflight(pdk, args.allow_toolchain_drift)
    if isinstance(pins, int):
        return pins
    out_root = absolute_path(args.out)
    staged = []
    try:
        members = _set_members(args, corners, supply, rows)
        out_root.mkdir(parents=True, exist_ok=False)
        for name, corner, axis in members:
            staged.append(klt_sim.prepare(
                tb, pdk, [corner], out_root / name, pdk_revision=pins.get("pdk_version"),
                request_name=name, supply_v=axis, timeout_s=args.timeout_s,
                job_timeout_s=args.job_timeout_s, mem_per_worker_mb=args.mem_per_worker_mb,
                threads_per_worker=args.threads_per_worker,
                hosts=1 if args.member_units is not None else args.hosts,
                capacity_retries=args.capacity_retries, announce=False,
                solver=args.solver,
            ))
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print("run:")
    print("  " + " ".join(klt_sim.set_command(
        [request for request, _, _ in staged], out_root / "out", out_root / "set-report.json",
        max_in_flight=args.max_in_flight)))
    for request, _, _ in staged:
        print(f"request {request.parent.name}: {request}")
        print(f"report will be at: {klt_sim.member_report(out_root / 'out', request)}")
    return 0


def cmd_klt_merge_request(args: argparse.Namespace) -> int:
    """Stage the ``klt sim-merge`` of one corner's single-job members; run
    nothing.

    Writes the merge manifest and, as ``default-request.json``, the request
    over the members' union into ``--out``, both from one read of each
    member (``klt_sim.read_member``), and prints the ``klt sim-merge``
    line that writes the merged report there as ``klt-report.json``, the
    file ``osc-record`` reads with its request and manifest beside it.
    ``--as refined`` names both after the refined setting instead
    (``refined-request.json``, ``refined-klt-report.json``), the form
    ``osc-record --refined-report`` reads, so a corner's refined members
    merge into one report the way its default ones do.
    """
    from . import oscrecord

    out = absolute_path(args.out)
    pairs = []
    for text in args.reports:
        report = absolute_path(text)
        try:
            pairs.append((oscrecord.staged_request(report), report))
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    request_name, report_name = klt_sim.MERGE_NAMES[args.as_setting]
    try:
        members = [klt_sim.read_member(request, report) for request, report in pairs]
        manifest = klt_sim.merge_manifest(members, relative_to=out)
        request = klt_sim.merged_request(members)
        out.mkdir(parents=True, exist_ok=False)
        klt_sim.write_request(manifest, out / klt_sim.MERGE_MANIFEST)
        klt_sim.write_request(request, out / request_name)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    manifest_path = out / klt_sim.MERGE_MANIFEST
    report = out / report_name
    print("run:")
    print("  " + klt_sim.merge_command(manifest_path, [member.report_path for member in members], report))
    print(f"merged report will be at: {report}")
    if args.as_setting == "refined":
        print(f"then: python3 -m harness.cli osc-record {args.experiment} <the corner's default report> "
              f"--corners <corner> --refined-report {report}")
    else:
        print(f"then: python3 -m harness.cli osc-record {args.experiment} {report} --corners <corner> "
              "--refined-report <refined report>")
    return 0


def cmd_probe_check(args: argparse.Namespace) -> int:
    """Judge a corner-probe ``klt sim`` report and write its record."""
    try:
        tb = load(args.experiment)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    pdk = _resolve_pdk()
    if pdk is None:
        return 1
    selection = _select_corners(args, tb)
    if selection is None:
        return 2
    try:
        from . import cornerprobe

        rc, _ = cornerprobe.check(
            tb, pdk, absolute_path(args.report), repo_root=SIM_DIR.parent,
            allow_toolchain_drift=args.allow_toolchain_drift, out=sys.stderr,
            selection=[corner.name for corner in selection],
        )
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return rc


def cmd_drift_request(args: argparse.Namespace) -> int:
    """Stage the held-code drift benches (issue #74): one request a (variant,
    corner) for one ``--batch-set`` submission; run nothing."""
    from . import resistor_tc

    tbs = {}
    for variant in resistor_tc.DRIFT_VARIANTS:
        try:
            tbs[variant] = load(SIM_DIR / resistor_tc.drift_experiment(variant))
        except (FileNotFoundError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    pdk = _resolve_pdk()
    if pdk is None:
        return 1
    pins = _pdk_pin_preflight(pdk, args.allow_toolchain_drift)
    if isinstance(pins, int):
        return pins
    out_root = absolute_path(args.out)
    try:
        requests, out, report = resistor_tc.stage_drift(
            tbs, pdk, out_root, pdk_revision=pins.get("pdk_version"), timeout_s=args.timeout_s,
            capacity_retries=args.capacity_retries)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print("run:")
    print("  " + " ".join(klt_sim.set_command(requests, out, report, max_in_flight=args.max_in_flight)))
    for request in requests:
        print(f"request {request.parent.name}: {request}")
        print(f"report will be at: {klt_sim.member_report(out, request)}")
    return 0


def cmd_rtc_record(args: argparse.Namespace) -> int:
    """Judge a resistor survey ``klt sim`` report and write its record."""
    from . import resistor_tc

    try:
        tb = load(args.experiment)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    pdk = _resolve_pdk()
    if pdk is None:
        return 1
    try:
        rc, _ = resistor_tc.check_survey(tb, pdk, absolute_path(args.report), repo_root=SIM_DIR.parent,
                                         allow_toolchain_drift=args.allow_toolchain_drift, out=sys.stderr)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return rc


def cmd_drift_record(args: argparse.Namespace) -> int:
    """Judge the drift benches' ``klt sim`` reports and write their record.

    The reports are found from the ``--batch-set`` output root the
    ``drift-request`` command named (``<out>/<variant>-<corner>/report.json``),
    or one a corner with ``--report <variant>=<corner>=<path>``."""
    from . import resistor_tc

    tbs = {}
    for variant in resistor_tc.DRIFT_VARIANTS:
        try:
            tbs[variant] = load(SIM_DIR / resistor_tc.drift_experiment(variant))
        except (FileNotFoundError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    pdk = _resolve_pdk()
    if pdk is None:
        return 1
    reports: dict[str, dict[str, Path]] = {variant: {} for variant in tbs}
    if args.set_out:
        set_out = absolute_path(args.set_out)
        for variant in tbs:
            for corner in resistor_tc.RESISTOR_CORNERS:
                member = resistor_tc.drift_member_name(variant, corner)
                reports[variant][corner] = set_out / member / "report.json"
    for item in args.report or []:
        try:
            variant, corner, path = item.split("=", 2)
        except ValueError:
            print(f"error: --report {item!r}: expected <variant>=<corner>=<path>", file=sys.stderr)
            return 2
        reports[variant][corner] = absolute_path(path)
    try:
        rc, _ = resistor_tc.check_drift(tbs, pdk, reports, repo_root=SIM_DIR.parent,
                                        allow_toolchain_drift=args.allow_toolchain_drift, out=sys.stderr)
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return rc


def cmd_osc_record(args: argparse.Namespace) -> int:
    """Judge an oscillator code-sweep ``klt sim`` report and write its record."""
    try:
        tb = load(args.experiment)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    corners = _select_corners(args, tb)
    if corners is None:
        return 2
    from .corners import PvtPoint
    from . import oscrecord

    if len(corners) != 1:
        print("error: a report holds one process corner; name it with --corners", file=sys.stderr)
        return 2
    try:
        mode = {"oscillator": "sweep", "oscillator-timing": "timing",
                "oscillator-convergence": "convergence"}.get(tb.experiment)
        if mode is None:
            raise ValueError(f"{tb.experiment} has no osc-record mode")
        if args.timing != (mode == "timing"):
            raise ValueError("oscillator-timing requires --timing, which applies only to that experiment")
        if args.refined_report and mode == "sweep":
            raise ValueError("--refined-report applies to the convergence and timing experiments only")
        if args.refined_report is None and mode == "convergence":
            raise ValueError("oscillator-convergence requires --refined-report")
        if args.set_report and mode != "sweep":
            raise ValueError("--set-report is supported only for a single oscillator code-sweep report")
        if args.supersedes and mode != "convergence":
            raise ValueError("--supersedes applies to a convergence record with --refined-report")

        common = dict(
            point=PvtPoint(corners[0], tb.temperatures_c[0], tb.nominal_supply_v),
            backend=args.backend,
            judged_by={"harness_version": HARNESS_VERSION,
                       **git_provenance(SIM_DIR.parent)},
        )
        report = absolute_path(args.report)
        if mode == "convergence":
            path, rec = oscrecord.record_convergence(
                report, absolute_path(args.refined_report), tb, full=not args.subset,
                supersedes=args.supersedes, **common)
        else:
            common.update(claim=tb.claim, extra={"dut": tb.dut, "netlist_sha256": tb.netlist_sha256})
            if mode == "timing":
                path, rec = oscrecord.record_timing(
                    report, tb.experiment_dir, tb=tb, refined_report_path=(
                        absolute_path(args.refined_report) if args.refined_report else None), **common)
            else:
                path, rec = oscrecord.record(report, tb.experiment_dir, full=not args.subset,
                                             set_report=absolute_path(args.set_report) if args.set_report else None,
                                             **common)
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"record: {path} ({rec['status']})")
    return 0 if rec["status"] == "pass" else 1


def cmd_phase_request(args: argparse.Namespace) -> int:
    """Stage the three ``klt sim`` requests of the core phase-time check (both
    solver settings and the timing-node ramp probe); run nothing."""
    from . import phasetime

    pdk = _resolve_pdk()
    if pdk is None:
        return 1
    pins = _pdk_pin_preflight(pdk, args.allow_toolchain_drift)
    if isinstance(pins, int):
        return pins
    out = absolute_path(args.out)
    try:
        tb = load(SIM_DIR / "comparator-delay")
        probe = load(SIM_DIR / "comparator-delay-rc")
        phasetime.check_manifest(tb)
        vdd = tb.nominal_supply_v
        corners = resolve_corners([args.corner])
        runs = [(label, tb, label, phasetime.CAPTURE, phasetime.bench_supply(vdd))
                for label in phasetime.SETTINGS]
        runs.append(("rc", probe, "default", phasetime.PROBE_CAPTURE, phasetime.bench_supply(vdd, [0.0, vdd])))
        for label, bench, solver, capture, supply in runs:
            # one thread a unit: an unpinned lone unit on a busy host spins
            klt_sim.prepare(bench, pdk, corners, out / label,
                            pdk_revision=pins.get("pdk_version"), backend=args.backend,
                            capture=capture, supply_v=supply, timeout_s=args.timeout_s,
                            job_timeout_s=args.job_timeout_s, threads_per_worker=1, solver=solver)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_phase_record(args: argparse.Namespace) -> int:
    """Judge the reports of a ``phase-request`` run and write its record."""
    from . import phasetime
    from .corners import PvtPoint

    try:
        tb = load(SIM_DIR / "comparator-delay")
        point = PvtPoint(resolve_corners([args.corner])[0], tb.temperatures_c[0], tb.nominal_supply_v)
        path, rec = phasetime.record(
            absolute_path(args.run_dir), tb.experiment_dir, point=point, claim=tb.claim,
            extra={"dut": tb.dut, "netlist_sha256": tb.netlist_sha256}, supersedes=args.supersedes,
            judged_by={"harness_version": HARNESS_VERSION, **git_provenance(SIM_DIR.parent)})
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"record: {path} ({rec['status']})")
    return 0 if rec["status"] == "pass" else 1


def _int_at_least(minimum: int):
    """argparse type: an integer >= minimum, else a usage error (exit 2)."""
    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"invalid integer value: {text!r}") from None
        if value < minimum:
            raise argparse.ArgumentTypeError(f"must be >= {minimum} (got {value})")
        return value
    return parse


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sim-harness", description=__doc__)
    parser.add_argument("--version", action="version", version=f"sim-harness-core {HARNESS_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="list experiments with a testbench")
    p_list.set_defaults(func=cmd_list)

    p_run = sub.add_parser("run", help="run a testbench's PVT grid")
    p_run.add_argument("experiment", help="sim/<experiment-slug>/ (or its testbench/ dir)")
    p_run.add_argument("--corners", default=None,
                       help="comma-separated corner or corner-set names; overrides the "
                            "manifest's 'corners' (default: the manifest's selection)")
    p_run.add_argument("--jobs", type=_int_at_least(1), default=1)
    p_run.add_argument("--num-threads", type=_int_at_least(0), default=0)
    p_run.add_argument("--workdir", default="",
                       help="parent directory for this run's own scratch workspace "
                            "(default: sim/<slug>/_build/)")
    p_run.add_argument("--claim", default="")
    p_run.add_argument("--supersedes", default="")
    p_run.add_argument("--subset-reason", default="",
                       help="why this recorded run covers only part of the mandated PVT "
                            "matrix; required (nonblank) for a recorded subset, recorded "
                            "verbatim beside the subset warning; not needed for a "
                            "full-matrix, --no-write or --sabotage run")
    p_run.add_argument("--no-write", action="store_true", help="simulate but write no record")
    p_run.add_argument("--sabotage", action="store_true",
                        help="force every corner to typical (implies --no-write)")
    p_run.add_argument("--allow-toolchain-drift", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_selftest = sub.add_parser("selftest", help="negative-control corner-switching self-test")
    p_selftest.add_argument("experiment")
    p_selftest.add_argument("--corners", default=None,
                            help="comma-separated corner or corner-set names; overrides the "
                                 "manifest's 'corners' (default: the manifest's selection)")
    p_selftest.add_argument("--jobs", type=_int_at_least(1), default=1)
    p_selftest.add_argument("--workdir", default="",
                            help="parent directory for this selftest's own scratch "
                                 "workspace (default: sim/<slug>/_selftest/)")
    p_selftest.add_argument("--allow-toolchain-drift", action="store_true",
                            help="proceed despite toolchain drift (printed as a warning; "
                                 "malformed pins still fail)")
    p_selftest.set_defaults(func=cmd_selftest)

    p_klt = sub.add_parser("klt-request",
                           help="stage the grid as a klt sim request (runs nothing)")
    p_klt.add_argument("experiment")
    p_klt.add_argument("--corners", default=None,
                       help="comma-separated corner or corner-set names; overrides the "
                            "manifest's 'corners' (default: the manifest's selection)")
    p_klt.add_argument("--out", default="",
                       help="directory to stage in (default: sim/<slug>/_klt/<slug>-<UTC>; "
                            "it must not exist)")
    p_klt.add_argument("--backend", default="batch",
                       help="backend the printed command names (default: batch)")
    p_klt.add_argument("--supply", default="",
                       help="swept sources as <source>=v1,v2[,v3] when the manifest sweeps "
                            "supply; several sources sweep together by index")
    p_klt.add_argument("--timeout-s", type=float, default=None,
                       help="engine budget per corner in seconds (default: klt sim's 120). "
                            "klt sim sizes a batch job's serial bound as this times the "
                            "corner count, so a large grid needs a small budget or sharding")
    p_klt.add_argument("--job-timeout-s", type=float, default=None,
                       help="stated whole-job wall bound in seconds (batch.job_timeout_s): "
                            "replaces the serial bound (--timeout-s times a job's unit count) "
                            "in the ceiling check and the job's own timeout, so a grid runs as "
                            "fewer, longer jobs while --timeout-s stays the per-unit budget")
    p_klt.add_argument("--mem-per-worker-mb", type=float, default=None,
                       help="each unit's peak memory in MiB (options.mem_per_worker_mb): the "
                            "worker pool is narrowed to what the instance holds, so a wide "
                            "pool of memory-heavy units is not OOM-killed")
    p_klt.add_argument("--threads-per-worker", type=_int_at_least(1), default=None,
                       help="pin every unit's OpenMP thread count (options.threads_per_worker, "
                            "set num_threads=N); unset, a lone worker keeps the ambient setting "
                            "and its report carries no pin to verify")
    p_klt.add_argument("--hosts", type=_int_at_least(1), default=None,
                       help="shard the units across this many fleet jobs (remote.hosts), so "
                            "each job's bound is --timeout-s times its own unit count")
    p_klt.add_argument("--capacity-retries", type=_int_at_least(0), default=None,
                       help="passes a shard refused for capacity is re-launched in after the "
                            "first (batch.capacity_retries; klt sim's sharded default is 3)")
    p_klt.add_argument("--solver", choices=klt_sim.SOLVERS,
                       help="'refined' stages the spec Section 7.1 solver-convergence rerun of the request: "
                            "reltol tenfold tighter and the maximum timestep halved; 'refined-currents' stages "
                            "the Section 7.3 numerical rerun of the current transients: reltol, abstol and "
                            "chgtol tenfold tighter and the maximum timestep halved")
    p_klt.add_argument("--allow-toolchain-drift", action="store_true",
                       help="stage despite PDK drift (the pins are not relaxed for a "
                            "malformed file)")
    p_klt.add_argument("--codes", default=None,
                       help="keep only these rows of the supply sweep, as <first>[-<last>] "
                            "ranges separated by commas (the trim codes a stretch runs)")
    p_klt.set_defaults(func=cmd_klt_request)

    p_merge = sub.add_parser("klt-merge-request",
                             help="stage the klt sim-merge of one corner's single-job members: the "
                                  "manifest and the merged request (runs nothing)")
    p_merge.add_argument("experiment")
    p_merge.add_argument("reports", nargs="+",
                         help="the members' klt sim reports, each beside its staged request")
    p_merge.add_argument("--out", required=True,
                         help="directory to stage in (it must not exist); the merged report "
                              "lands in it as klt-report.json, or as refined-klt-report.json "
                              "with --as refined")
    p_merge.add_argument("--as", dest="as_setting", choices=("default", "refined"), default="default",
                         help="which solver setting the members ran at, so the merged request and "
                              "report take the names osc-record reads for it (default: default)")
    p_merge.set_defaults(func=cmd_klt_merge_request)

    p_set = sub.add_parser("klt-set-request",
                           help="stage one request per corner for one klt sim --batch-set "
                                "submission (runs nothing)")
    p_set.add_argument("experiment")
    p_set.add_argument("--corners", default=None,
                       help="comma-separated corner or corner-set names; one request per "
                            "corner, in this order (default: the manifest's selection)")
    p_set.add_argument("--out", required=True,
                       help="directory to stage in, one subdirectory per corner (it must "
                            "not exist)")
    p_set.add_argument("--supply", default="",
                       help="swept sources as <source>=v1,v2[,v3] when the manifest sweeps "
                            "supply; several sources sweep together by index")
    p_set.add_argument("--timeout-s", type=float, default=None,
                       help="engine budget per corner in seconds (as klt-request)")
    p_set.add_argument("--job-timeout-s", type=float, default=None,
                       help="stated whole-job wall bound in seconds (as klt-request)")
    p_set.add_argument("--mem-per-worker-mb", type=float, default=None,
                       help="each unit's peak memory in MiB (as klt-request)")
    p_set.add_argument("--threads-per-worker", type=_int_at_least(1), default=None,
                       help="pin every unit's OpenMP thread count (as klt-request)")
    p_set.add_argument("--hosts", type=_int_at_least(1), default=None,
                       help="shard each member's units across this many fleet jobs")
    p_set.add_argument("--member-units", type=_int_at_least(1), default=None,
                       help="stage a supply sweep as one single-job member per N rows of the "
                            "axis (named <corner>-<first>-<last>), so a --batch-set queues "
                            "them member by member; klt-merge-request merges their reports")
    p_set.add_argument("--capacity-retries", type=_int_at_least(0), default=None,
                       help="as klt-request")
    p_set.add_argument("--max-in-flight", type=_int_at_least(1), default=1,
                       help="how many members run at once (default: 1, so the first corner's "
                            "shards have the fleet's budget to themselves)")
    p_set.add_argument("--solver", choices=klt_sim.SOLVERS,
                       help="as klt-request's --solver, for every member")
    p_set.add_argument("--allow-toolchain-drift", action="store_true")
    p_set.add_argument("--codes", default=None,
                       help="keep only these rows of the supply sweep, as <first>[-<last>] "
                            "ranges separated by commas; a member is then named by the codes "
                            "it holds")
    p_set.set_defaults(func=cmd_klt_set_request)

    p_osc = sub.add_parser("osc-record",
                           help="judge an oscillator code-sweep klt sim report and write its record")
    p_osc.add_argument("experiment")
    p_osc.add_argument("report", help="the klt sim report (--report-out) to judge")
    p_osc.add_argument("--corners", default=None,
                       help="the corner selection the report holds (default: the manifest's)")
    p_osc.add_argument("--subset", action="store_true",
                       help="the report holds a subset of the codes (spot check), not a full sweep")
    p_osc.add_argument("--backend", default=None,
                       help="check that the report ran on this backend (default: read it from the report)")
    p_osc.add_argument("--timing", action="store_true",
                       help="the report is of the timing bench (startup, duty, currents)")
    p_osc.add_argument("--refined-report", default=None,
                       help="the report of the sweep's refined rerun (klt-request --solver refined) of the "
                            "same corner: judge every adjacent pair at both settings (spec Section 7.1) "
                            "and write one convergence record; with --timing, the report of the bench's "
                            "refined-currents rerun, whose current windows the record compares (Section 7.3)")
    p_osc.add_argument("--supersedes", nargs=2, metavar=("RECORD_ID", "REASON"),
                       help="identify the earlier convergence record this record corrects and explain why")
    p_osc.add_argument("--set-report", default=None,
                       help="for oscillator code sweeps, the klt sim --batch-set envelope; kept "
                            "beside the report and summarised under fleet.set")
    p_drq = sub.add_parser("drift-request", help="stage the held-code drift benches (issue #74) for one --batch-set")
    p_drq.add_argument("--out", required=True, help="root the per-(variant, corner) requests are staged under")
    p_drq.add_argument("--timeout-s", type=float, default=900)
    p_drq.add_argument("--capacity-retries", type=_int_at_least(0), default=3)
    p_drq.add_argument("--max-in-flight", type=_int_at_least(1), default=3)
    p_drq.add_argument("--allow-toolchain-drift", action="store_true")
    p_rtc = sub.add_parser("rtc-record", help="judge a resistor-tc survey report and write its record")
    p_rtc.add_argument("experiment")
    p_rtc.add_argument("report", help="the klt sim report (--report-out) to judge")
    p_rtc.add_argument("--allow-toolchain-drift", action="store_true")
    p_drr = sub.add_parser("drift-record", help="judge the drift benches' reports and write their record")
    p_drr.add_argument("--set-out", default=None,
                       help="the drift-request's --batch-set -o directory (reports at <out>/<variant>-<corner>/)")
    p_drr.add_argument("--report", action="append", metavar="VARIANT=CORNER=PATH",
                       help="one report explicitly (repeatable); overrides --set-out for that run")
    p_drr.add_argument("--allow-toolchain-drift", action="store_true")
    p_phase = sub.add_parser("phase-request",
                             help="stage the core phase-time runs (issue #30); run nothing")
    p_phase.add_argument("--out", required=True)
    p_phase.add_argument("--backend", default="local")
    p_phase.add_argument("--timeout-s", type=float, default=3500)
    p_phase.add_argument("--job-timeout-s", type=float, default=3600)
    p_phase.add_argument("--corner", default="tt", help="process corner, 25 C and 1.80 V")
    p_phase.add_argument("--allow-toolchain-drift", action="store_true")
    p_phase.set_defaults(func=cmd_phase_request)

    p_phrec = sub.add_parser("phase-record", help="judge a phase-request run and write its record")
    p_phrec.add_argument("run_dir")
    p_phrec.add_argument("--corner", default="tt")
    p_phrec.add_argument("--supersedes", help="id of the record this one supersedes")
    p_phrec.set_defaults(func=cmd_phase_record)

    p_probe = sub.add_parser("probe-check",
                             help="judge a corner-probe klt sim report and write its record")
    p_probe.add_argument("experiment")
    p_probe.add_argument("report", help="the klt sim report (--report-out) to judge")
    p_probe.add_argument("--corners", default=None,
                         help="comma-separated corner or corner-set names to judge (default: the "
                              "manifest's selection); a partial selection is recorded as such")
    p_probe.add_argument("--allow-toolchain-drift", action="store_true")
    p_probe.set_defaults(func=cmd_probe_check)
    p_osc.set_defaults(func=cmd_osc_record)
    p_drq.set_defaults(func=cmd_drift_request)
    p_rtc.set_defaults(func=cmd_rtc_record)
    p_drr.set_defaults(func=cmd_drift_record)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
