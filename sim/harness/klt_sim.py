"""`klt sim` wiring: a request built from a testbench and its corners, and a
report read back as readings.

GENERIC CORE (wiring, with no block content). A corner grid on a dispatch
worker does not run through :func:`runner.run_grid`; it runs through
``klt sim``, which sends it to the batch fleet (``--backend batch
--wait-for-capacity 600``). This module is the one translation between the
harness's description of a run -- a ``tb.json`` and a corner selection --
and the ``klt sim`` request contract:

- ``analyses`` become ``analysis_steps[]``, one named solve per analysis in
  order. The harness runs every analysis and only then evaluates each
  ``measure`` expression, so an expression names the plot it reads by
  ngspice's own plot name (``op1.vm#branch``, ``ac1.frequency``); here that
  qualifier says which step a measurement belongs to, and is stripped to
  give the step-local expression ``klt sim`` evaluates in that step's own
  plot.
- each corner becomes a ``corners.process`` bundle naming, for every
  section, the library it is read from: PDK-relative for the PDK's own
  libraries (the runner resolves them against its own PDK), or the absolute
  path of a composed library the harness wrote
  (:class:`corners.CornerLibrary`). A composed library is not in the runner
  image, so a request that selects one stages its model inputs
  (``options.stage_model_inputs``): ``klt sim`` uploads the library and its
  whole include closure, and the run executes this host's pinned PDK bytes.
  Express that with ``options.pdk_revision``, asserted in the form ``klt
  sim`` compares with the worker's stamp (:func:`asserted_revision`), and
  the report records whether that stamp agrees.

Nothing here runs ``klt``: :func:`prepare` writes the request file and
prints the ``klt sim`` argv (:func:`command`), so a caller decides the
backend and owns the capacity wait.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .corners import Corner, CornerLibrary
from .pdk import Pdk
from .runner import NUMDGT
from .testbench import RESERVED_PVT_PARAMS, Testbench, freeze

#: Seconds to wait for fleet capacity on a batch submission (2am#6872).
CAPACITY_WAIT_S = 600

#: Scratch directory, under an experiment, that a staged request lives in
#: until ``klt sim`` has staged it (git-ignored with the other scratch).
KLT_DIR = "_klt"

#: The solver settings a request can be staged with. ``default`` is the
#: testbench's own; ``refined`` is the solver-convergence rerun of spec
#: Section 7.1: ``reltol`` tenfold tighter and the maximum timestep halved,
#: with tighter ``vntol`` and ``chgtol`` and the original ``abstol``.
#: ``refined-currents`` is the numerical rerun of the current transients of
#: Section 7.3: ``reltol``, ``abstol`` and ``chgtol`` tenfold tighter and the
#: maximum timestep halved, ``vntol`` as it was.
SOLVERS = ("default", "refined", "refined-currents")
#: The tolerances each refinement divides by ten (``chgtol`` by a thousand
#: in the Section 7.1 one), the maximum timestep halved in both.
REFINEMENTS = {
    "refined": {"reltol": 10, "vntol": 10, "chgtol": 1000},
    "refined-currents": {"reltol": 10, "abstol": 10, "chgtol": 10},
}
#: ngspice's own defaults, what a request that names no option runs with.
NGSPICE_DEFAULTS = {"reltol": 1e-3, "abstol": 1e-12, "vntol": 1e-6, "chgtol": 1e-14}

_NUMBER_RE = re.compile(r"\A([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)([a-zA-Z]*)\Z")
_SUFFIXES = {"": 1.0, "f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "meg": 1e6,
             "g": 1e9, "t": 1e12}


def _scale_number(text: str, factor: float) -> str:
    """``0.2n`` scaled by ``factor``, in the same SPICE suffix and a plain
    decimal mantissa: ``0.1n``. A number written without a suffix comes
    back without one."""
    found = _NUMBER_RE.match(text.strip())
    if not found:
        raise ValueError(f"{text!r} is not a SPICE number")
    mantissa, suffix = found.groups()
    value = float(mantissa) * factor
    if suffix in ("", "meg"):
        return f"{value:.10g}{suffix}"
    if "e" in mantissa.lower():
        return f"{value:.10g}{suffix}"
    digits = len(mantissa.partition(".")[2])
    return f"{value:.{digits + 1}f}".rstrip("0").rstrip(".") + suffix


def spice_number(text: str | float) -> float:
    """A SPICE number with its suffix (``0.2n``) as a plain float; the SI
    letters ``f p n u m k`` and ``meg``."""
    found = _NUMBER_RE.match(str(text).strip())
    if not found or found.group(2).lower() not in _SUFFIXES:
        raise ValueError(f"{text!r} is not a SPICE number")
    return float(found.group(1)) * _SUFFIXES[found.group(2).lower()]


@dataclass(frozen=True)
class Tran:
    """The arguments of ``.tran tstep tstop [tstart [tmax]] [uic]``, in
    seconds. ``tmax`` is the ceiling the run really has: the deck's own, or,
    when it names none (or 0), ngspice's default
    ``min(tstep, (tstop - tstart) / 50)``."""

    tstep: float
    tstop: float
    tstart: float
    tmax: float
    uic: bool


def parse_tran(args: str) -> Tran:
    """``args`` of a transient as a :class:`Tran`, or ``ValueError``."""
    if not isinstance(args, str):
        raise ValueError("missing transient analysis arguments")
    parts = args.split()
    uic = bool(parts) and parts[-1].lower() == "uic"
    values = [spice_number(part) for part in (parts[:-1] if uic else parts)]
    if not 2 <= len(values) <= 4:
        raise ValueError(f"{args!r} is not '.tran tstep tstop [tstart [tmax]] [uic]'")
    tstep, tstop = values[:2]
    tstart = values[2] if len(values) > 2 else 0.0
    tmax = values[3] if len(values) > 3 else 0.0
    if not all(math.isfinite(v) for v in values) or tstep <= 0 or not 0 <= tstart < tstop or tmax < 0:
        raise ValueError(f"invalid transient time range or timestep: {args!r}")
    return Tran(tstep, tstop, tstart, tmax or min(tstep, (tstop - tstart) / 50), uic)


def refined_analysis(kind: str, args: str) -> dict:
    """The Section 7.1 rerun of analysis ``kind args``: a transient's maximum
    timestep halved. It is written in the fourth slot, after a ``tstart`` of
    0 when the deck gave none, and is half of ngspice's default ceiling when
    the deck named no ``tmax`` (:func:`parse_tran`). Any other analysis is
    returned as it is."""
    if kind != "tran":
        return {"kind": kind, "args": args}
    tran = parse_tran(args)
    parts = args.split()
    if tran.uic:
        parts.pop()
    if len(parts) == 2:
        parts.append("0")
    if len(parts) == 3:
        parts.append("0")
    if spice_number(parts[3]):
        parts[3] = _scale_number(parts[3], 0.5)
    elif tran.tmax == tran.tstep:
        parts[3] = _scale_number(parts[0], 0.5)
    else:
        parts[3] = f"{tran.tmax / 2:.10g}"
    return {"kind": kind, "args": " ".join(parts + ["uic"] * tran.uic)}


_NAME_RE = re.compile(r"[a-z][a-z0-9_]*\Z")
_SOURCES_REVISION_RE = re.compile(r"^open_pdks[ \t]+(\S{4,64})[ \t]*$", re.MULTILINE)


def asserted_revision(pdk_revision: str) -> str:
    """``options.pdk_revision`` for an install revision as this harness
    records it: a PDK's ``SOURCES`` first line, ``open_pdks <token>``.

    On ``batch``, ``klt sim`` compares the asserted value with the worker's
    ``stamp_sha256`` or its ``SOURCES`` revision token -- exactly, so the
    line with its ``open_pdks`` prefix never compares equal to a worker at
    that very revision. The token alone does. A revision that names no
    token (a stamp digest, another PDK's marker) is asserted as written.
    """
    if not isinstance(pdk_revision, str) or not pdk_revision.strip():
        raise ValueError(
            f"pdk_revision must be a non-blank revision string, got {pdk_revision!r}"
        )
    found = _SOURCES_REVISION_RE.search(pdk_revision)
    return found.group(1) if found else pdk_revision


@dataclass(frozen=True)
class Step:
    """One ``analysis_steps[]`` entry: a named solve and the measurements
    evaluated in its own plot, as ``(name, expression)`` pairs."""

    name: str
    kind: str
    args: str
    measurements: tuple[tuple[str, str], ...]


def _qualifier(kind: str) -> re.Pattern[str]:
    """``<kind><n>.`` -- ngspice's plot name for an analysis of ``kind``
    (``op1.``, ``ac1.``), wherever it occurs in an expression."""
    return re.compile(rf"(?<![\w.]){kind}\d+\.")


def analysis_steps(analyses: Sequence[str], measure: Mapping[str, str]) -> list[Step]:
    """The ``analyses`` and ``measure`` of a testbench as ordered steps.

    Each analysis is ``<kind> [args]`` and defines one step named after its
    kind; a kind declared twice is refused, since the harness deck would
    then hold two plots of that name and a measurement could not say which
    it reads. Every measurement expression must read exactly one step's plot
    through ngspice's own plot name ``<kind><n>`` (``op1.``, ``ac1.``: the
    name the harness deck holds for that analysis); the qualifier is removed
    to give the step-local expression.
    """
    steps: dict[str, dict] = {}
    order: list[str] = []
    for analysis in analyses:
        kind, _, args = analysis.strip().partition(" ")
        if not _NAME_RE.fullmatch(kind):
            raise ValueError(f"analysis {analysis!r}: expected '<kind> [args]'")
        if kind in steps:
            raise ValueError(f"analysis kind {kind!r} is declared twice; one step per kind")
        steps[kind] = {"args": args.strip(), "measurements": []}
        order.append(kind)
    for name, expression in measure.items():
        owners = [kind for kind in order if _qualifier(kind).search(expression)]
        if len(owners) != 1:
            raise ValueError(
                f"measurement {name!r} must read exactly one analysis plot through its "
                f"ngspice plot name (one of {', '.join(kind + '<n>.' for kind in order)}); "
                f"it reads {sorted(owners) or 'none'}"
            )
        owner = owners[0]
        steps[owner]["measurements"].append((name, _qualifier(owner).sub("", expression)))
    return [
        Step(kind, kind, steps[kind]["args"], tuple(steps[kind]["measurements"])) for kind in order
    ]


def ngspice_options(options: Sequence[str]) -> dict:
    """``.options`` lines of a testbench as klt's ``options.ngspice_options`` map."""
    out: dict = {}
    for line in options:
        for item in line.split():
            key, sep, value = item.partition("=")
            if not sep or not key:
                raise ValueError(
                    f"options {line!r}: klt sim takes solver options as name=value pairs"
                )
            out[key.lower()] = float(value) if re.fullmatch(r"[-+0-9.eE]+", value) else value
    return out


def _library_ref(library: str | CornerLibrary | None, pdk: Pdk, library_dir: Path | None) -> str:
    if library is None:
        return pdk.model_lib_rel
    if isinstance(library, CornerLibrary):
        if library_dir is None:
            raise ValueError(f"composed library {library.filename!r} selected; give library_dir")
        return str(Path(library_dir) / library.filename)
    return library


def scalar_measurements(tb: Testbench) -> list[dict]:
    """The exact measurement definitions staged for a single-analysis request."""
    if len(tb.analyses) != 1:
        raise ValueError(f"{tb.name}: 'measure_forms' need exactly one analysis")
    step, = analysis_steps(tb.analyses, tb.measure)
    qualifier = _qualifier(step.kind)
    forms = [{key: (qualifier.sub("", value) if key == "expr" else value) for key, value in form.items()}
             for form in tb.measure_forms]
    forms.extend({"name": name, "expr": expr} for name, expr in step.measurements)
    if len({form.get("name") for form in forms}) != len(forms):
        raise ValueError(f"{tb.name}: 'measure_forms' and 'measure' names must be unique")
    return forms


def measurement_stamp(measurements: Sequence[Mapping]) -> str:
    """Comment in the run's .spiceinit binding its report to the staged measurement definitions."""
    payload = json.dumps(measurements, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "* measurements sha256=" + hashlib.sha256(payload.encode()).hexdigest()


def effective_tolerances(options: Mapping) -> dict[str, float]:
    tolerances = {}
    for key, default in NGSPICE_DEFAULTS.items():
        value = spice_number(options.get(key, default))
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{key} must be a finite positive tolerance")
        tolerances[key] = value
    return tolerances


def build_request(
    tb: Testbench,
    pdk: Pdk,
    corners: Sequence[Corner],
    *,
    netlist: Path,
    library_dir: Path | None = None,
    supply_v: Mapping[str, Sequence[float]] | None = None,
    stage_model_inputs: bool | None = None,
    pdk_revision: str | None = None,
    keep_artifacts: bool = False,
    timeout_s: float | None = None,
    job_timeout_s: float | None = None,
    mem_per_worker_mb: float | None = None,
    threads_per_worker: int | None = None,
    hosts: int | None = None,
    capacity_retries: int | None = None,
    capture: Sequence[str] | None = None,
    solver: str | None = None,
) -> dict:
    """The ``klt sim`` request for ``corners`` of testbench ``tb`` on ``pdk``.

    ``netlist`` is the circuit body the request points at (a frozen copy of
    the fragment; klt's netlist convention is the harness's own) and
    ``library_dir`` the directory :func:`runner.write_corner_libraries`
    wrote the composed libraries into. Temperature is the manifest's axis;
    ``supply_v`` names the swept sources, since the harness's supply axis
    does not say which source carries it. ``stage_model_inputs`` defaults to
    whether any selected corner reads a composed library. ``pdk_revision``
    is the install revision as the harness records it (the PDK's ``SOURCES``
    first line); the request asserts :func:`asserted_revision` of it, the
    form ``klt sim`` compares with the worker's stamp on ``batch``.
    ``timeout_s`` is each unit's engine budget;
    ``klt sim`` sizes a job's serial bound as ``timeout_s`` times the unit
    count, so a large grid needs a small per-unit budget (or sharding).
    ``hosts`` shards the units across that many fleet jobs (``remote.hosts``),
    so each job's bound is ``timeout_s`` times its own unit count; a shard
    refused for capacity is re-launched in up to ``capacity_retries`` further
    passes (``batch.capacity_retries``; ``klt sim``'s sharded default is 3).
    ``job_timeout_s`` states a job's whole-job wall bound
    (``batch.job_timeout_s``) in place of that serial bound: a job's units
    share its instance's worker pool, so a grid may run as fewer, longer
    jobs -- one fleet launch each -- while ``timeout_s`` stays the per-unit
    budget.
    ``mem_per_worker_mb`` declares each unit's peak memory (MiB,
    ``options.mem_per_worker_mb``) so the worker pool is narrowed to what
    the instance holds; without it a wide pool of memory-heavy units is
    OOM-killed on a small instance.
    ``threads_per_worker`` pins every unit's OpenMP thread count
    (``options.threads_per_worker``, ``set num_threads=<N>``). Left unset, klt
    pins only the units that would share their host and a lone worker keeps
    the ambient setting, so the worker reports no pin and a record cannot
    verify the thread setting a one-unit run executed with.
    ``capture`` names node vectors whose waveforms the run brings home
    (``options.waveforms`` / ``waveform_vectors``); ``klt sim`` refuses
    waveforms for ``analysis_steps[]``, so such a request is scalar and the
    testbench must have exactly one analysis.
    ``solver`` is ``"default"`` (the testbench's own settings), ``"refined"``,
    the solver-convergence rerun of spec Section 7.1 (the manifest's effective
    relative tolerance divided by ten and the maximum timestep of every
    transient halved, :func:`refined_analysis`), or ``"refined-currents"``,
    the numerical rerun of the current transients of spec Section 7.3
    (:data:`REFINEMENTS`).
    Manifest ``params``, and a fragment that reads the harness-owned PVT
    parameters, have no request equivalent and are refused rather than
    dropped.
    """
    for name, value in (("timeout_s", timeout_s), ("job_timeout_s", job_timeout_s)):
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
        ):
            raise ValueError(f"{name} must be a positive number of seconds, got {value!r}")
    if mem_per_worker_mb is not None and (
        isinstance(mem_per_worker_mb, bool)
        or not isinstance(mem_per_worker_mb, (int, float))
        or not math.isfinite(mem_per_worker_mb)
        or mem_per_worker_mb <= 0
    ):
        raise ValueError(f"mem_per_worker_mb must be a positive number of MiB, got {mem_per_worker_mb!r}")
    if threads_per_worker is not None and (
        isinstance(threads_per_worker, bool) or not isinstance(threads_per_worker, int) or threads_per_worker < 1
    ):
        raise ValueError(f"threads_per_worker must be a positive integer or None, got {threads_per_worker!r}")
    for name, value, least in (("hosts", hosts, 1), ("capacity_retries", capacity_retries, 0)):
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < least):
            raise ValueError(f"{name} must be an integer >= {least} or None, got {value!r}")
    if solver is not None and solver not in SOLVERS:
        raise ValueError(f"solver must be one of {', '.join(SOLVERS)}, got {solver!r}")
    if tb.params:
        raise ValueError(
            f"{tb.name}: manifest 'params' have no klt sim equivalent; put them in the "
            "netlist fragment or select them with a klt corner axis"
        )
    fragment = tb.captured_netlist().decode("utf-8")
    owned = [
        name
        for name in RESERVED_PVT_PARAMS
        if re.search(rf"(?<![\w.]){name}(?![\w.])", fragment, re.IGNORECASE)
    ]
    if owned:
        raise ValueError(
            f"{tb.name}: the netlist fragment reads the harness-owned parameter(s) "
            f"{', '.join(owned)}, which a composed deck defines per point and a klt sim "
            "request does not; sweep the supply source (--supply) instead, and take the "
            "temperature from the manifest"
        )
    if tb.measure_forms or capture:
        measurements = scalar_measurements(tb)
        kind, _, args = tb.analyses[0].strip().partition(" ")
        steps = None
        analysis = {"kind": kind, "args": args.strip()}
        if solver in REFINEMENTS:
            analysis = refined_analysis(**analysis)
    else:
        steps = analysis_steps(tb.analyses, tb.measure)
        analysis = None
    process = []
    for corner in corners:
        libraries = corner.libraries or (None,) * len(corner.sections)
        process.append(
            {
                "name": corner.name,
                "sections": [
                    {"lib": _library_ref(library, pdk, library_dir), "section": section}
                    for section, library in zip(corner.sections, libraries)
                ],
            }
        )
    composed = any(corner.composed_libraries for corner in corners)
    options: dict = {
        "stage_model_inputs": composed if stage_model_inputs is None else stage_model_inputs,
        "ngspice_init": [f"set numdgt={NUMDGT}"],
        "keep_artifacts": keep_artifacts,
        "portable_artifacts": keep_artifacts,
    }
    if capture:
        # save_vectors replaces "save all": only the captured nodes stay resident
        options.update(waveforms=True, waveform_vectors=list(capture), save_vectors=list(capture),
                       keep_artifacts=True)
    if tb.options:
        options["ngspice_options"] = ngspice_options(tb.options)
    if solver in REFINEMENTS:
        original = options.get("ngspice_options", {})
        refined = effective_tolerances(original)
        for key, divisor in REFINEMENTS[solver].items():
            refined[key] /= divisor
        if min(refined.values()) <= 0:
            raise ValueError("refined solver tolerance underflowed")
        options["ngspice_options"] = {**original, **refined}
    if pdk_revision is not None:
        options["pdk_revision"] = asserted_revision(pdk_revision)
    if timeout_s is not None:
        options["timeout_s"] = timeout_s
    if mem_per_worker_mb is not None:
        options["mem_per_worker_mb"] = mem_per_worker_mb
    if threads_per_worker is not None:
        options["threads_per_worker"] = threads_per_worker
    models = {"pdk": pdk.variant, "lib": pdk.model_lib_rel}
    if pdk.design_include_rel:
        models["param_file"] = pdk.design_include_rel
    request: dict = {
        "netlist": str(netlist),
        "models": models,
        "corners": {"process": process, "temperature_c": list(tb.temperatures_c)},
        "options": options,
    }
    if analysis is not None:
        # scalar request: the klt measurement forms (crossings, cycle_mean,
        # energy, windowed) are refused inside analysis_steps[]
        request["analysis"] = analysis
        request["measurements"] = measurements
        if analysis["kind"] == "tran" and solver is not None:
            # klt echoes the effective override per executed unit, and the init
            # lines in its environment. Both survive portable and fleet reports.
            request["analysis_overrides"] = [{"match": {}, "args": analysis["args"]}]
            options["ngspice_init"].append(measurement_stamp(request["measurements"]))
    else:
        request["analysis_steps"] = [
            {
                "name": step.name,
                "analysis": (refined_analysis(step.kind, step.args) if solver in REFINEMENTS
                             else {"kind": step.kind, "args": step.args}),
                "measurements": [{"name": name, "expr": expr} for name, expr in step.measurements],
            }
            for step in steps
        ]
    if supply_v:
        request["corners"]["supply_v"] = {name: list(values) for name, values in supply_v.items()}
    if hosts is not None:
        request["remote"] = {"hosts": hosts}
    if capacity_retries is not None or job_timeout_s is not None:
        request["batch"] = {
            **({"capacity_retries": capacity_retries} if capacity_retries is not None else {}),
            **({"job_timeout_s": job_timeout_s} if job_timeout_s is not None else {}),
        }
    return request


def request_corner_names(request: Mapping) -> list[str]:
    """The ``corners.process`` names of a request, in order."""
    return [
        entry if isinstance(entry, str) else entry["name"]
        for entry in request["corners"]["process"]
    ]


def command(request_path: Path, outdir: Path, report: Path, *, backend: str = "batch") -> list[str]:
    """The ``klt sim`` argv that runs ``request_path``: ``--format json`` so
    the report is the verdict whatever the exit code, ``--portable-paths``
    so the report a batch run hands to the evidence tree names no host path,
    ``--report-out`` naming that copy, and -- on the ``batch`` backend only,
    where ``klt sim`` accepts it -- the capacity wait every fleet submission
    carries."""
    argv = [
        "klt",
        "sim",
        str(request_path),
        "--backend",
        backend,
        "--format",
        "json",
        "--portable-paths",
    ]
    if backend == "batch":
        argv += ["--wait-for-capacity", str(CAPACITY_WAIT_S)]
    return argv + ["-o", str(outdir), "--report-out", str(report)]


def set_command(request_paths: Sequence[Path], outdir: Path, report: Path, *,
                max_in_flight: int = 1) -> list[str]:
    """The ``klt sim --batch-set`` argv that runs several staged requests in
    one invocation: at most ``max_in_flight`` members run at once (the rest
    queue), each with the same capacity wait as a single submission. The
    aggregate envelope lands at ``report``; a member's own report is
    ``<outdir>/<request stem>/report.json`` (``klt sim`` names the member
    directory after the request file's stem)."""
    if isinstance(max_in_flight, bool) or not isinstance(max_in_flight, int) or max_in_flight < 1:
        raise ValueError(f"max_in_flight must be a positive integer, got {max_in_flight!r}")
    return [
        "klt", "sim", "--batch-set", *map(str, request_paths),
        "--max-in-flight", str(max_in_flight),
        "--format", "json", "--portable-paths",
        "--wait-for-capacity", str(CAPACITY_WAIT_S),
        "-o", str(outdir), "--report-out", str(report),
    ]


def member_report(outdir: Path, request_path: Path) -> Path:
    """Where ``klt sim --batch-set`` puts the report of member
    ``request_path`` under ``outdir``: the request's stem (a trailing
    ``.request.json`` stripped), as ``klt sim`` names the member directory."""
    name = request_path.name
    stem = name[: -len(".request.json")] if name.endswith(".request.json") else request_path.stem
    return Path(outdir) / stem / "report.json"


def write_request(request: Mapping, path: Path) -> Path:
    """Write ``request`` to ``path`` exclusively (never overwriting)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", encoding="utf-8") as fh:
        json.dump(request, fh, indent=2)
        fh.write("\n")
    return path


#: The ``klt sim-merge`` manifest a staged merge keeps beside the merged
#: report, and the merged report's own name (the one a record retains).
MERGE_MANIFEST = "merge-manifest.json"
MERGED_REPORT = "klt-report.json"
#: The staged request and merged report of each solver setting a merge is
#: recorded as: the names ``osc-record`` looks for beside a report.
MERGE_NAMES = {
    "default": ("default-request.json", MERGED_REPORT),
    "refined": ("refined-request.json", "refined-klt-report.json"),
}


def planned_supply(request: Mapping) -> dict[str, list[float]] | None:
    """The ``corners.supply_v`` axis of ``request`` when it sweeps exactly one
    process corner at one temperature, so a report's units line up with its
    rows one to one; ``None`` for any other grid."""
    corners = request.get("corners") or {}
    supply = corners.get("supply_v") or {}
    if (not supply or len(corners.get("process") or []) != 1
            or len(corners.get("temperature_c") or []) != 1):
        return None
    return supply


def shard_leaves(value) -> list:
    """The leaves of a list a report holds a shard deep, as ``klt sim-merge``
    nests them when one shard of a merge is itself a merged report."""
    return [leaf for item in value for leaf in (shard_leaves(item) if isinstance(item, list) else [item])]


def fleet_jobs(report: Mapping) -> list[Mapping | None]:
    """The fleet job blocks of a batch report in shard order, ``None`` for a
    shard that never launched or ran locally: the single-job block, the
    ``fleet[]`` of a sharded run, or the per-shard ``remote`` list ``klt
    sim-merge`` writes (each entry a job block, a shard run's ``fleet[]``,
    ``None``, or the same list of a merged report standing as one shard)."""
    remote = (report.get("environment") or {}).get("remote") or {}
    out = []
    for entry in shard_leaves(remote if isinstance(remote, list) else [remote]):
        if isinstance(entry, Mapping) and "fleet" in entry:
            out.extend(entry["fleet"])
        else:
            out.append(entry)
    return out


def unit_jobs(report: Mapping) -> list[tuple[str, Mapping]]:
    """``(corner_id, job)`` for every passing unit of a batch report: the fleet
    job whose worker produced it. A shard that never launched is a ``null``
    entry of ``remote.fleet``; its units did not pass and need no job."""
    remote = (report.get("environment") or {}).get("remote") or {}
    passing = [u["corner_id"] for u in report["corners"] if u.get("status") == "pass"]
    if not isinstance(remote, list) and "fleet" not in remote:  # the single-job (unsharded) form
        if "corner_ids" in remote and any(c not in remote["corner_ids"] for c in passing):
            raise ValueError("cannot tell which fleet job produced a passing corner")
        return [(corner_id, remote) for corner_id in passing]
    jobs = [job for job in fleet_jobs(report) if job is not None]
    out = []
    for corner_id in passing:
        owners = [job for job in jobs if corner_id in (job.get("corner_ids") or [])]
        if len(owners) != 1:
            raise ValueError(f"cannot tell which fleet job produced {corner_id}")
        out.append((corner_id, owners[0]))
    return out


def worker_identity(corner_id: str, job: Mapping) -> tuple:
    """The simulator build and thread setting of the worker that ran a unit."""
    worker = job.get("worker_environment") or {}
    simulator = worker.get("simulator") or {}
    identity = (simulator.get("binary_sha256"), str(simulator.get("version_banner") or "").strip(),
                worker.get("threads_per_worker"))
    if not all(identity) or type(identity[2]) is not int or identity[2] < 1:
        raise ValueError(f"the simulator build or thread setting of the worker that ran {corner_id} "
                         "cannot be verified")
    # Some versions also echo the worker's thread pin in the init lines.
    for line in (worker.get("ngspice_init") or {}).get("lines") or []:
        if line.startswith("set num_threads=") and line != f"set num_threads={identity[2]}":
            raise ValueError(f"{corner_id}: worker thread count conflicts with ngspice initialization")
    return identity


def execution_identities(
    report: Mapping, pin: int | None, *, verified: bool = False,
) -> tuple[set[tuple], list[tuple[str, Mapping]] | None]:
    """Check any requested thread count against the workers that supplied passing units.

    Return the identities and the passing units' fleet jobs (``None`` for a local run).
    ``verified`` also refuses a local run that does not identify its simulator
    build and thread count, which a fleet worker must do in any case
    (:func:`worker_identity`): two unknown settings are not a matching pair.
    """
    env = report["environment"]
    if env["backend"]["resolved"] == "batch":
        jobs = unit_jobs(report)
        identities = {worker_identity(*pair) for pair in jobs}
    else:
        jobs = None
        build = env.get("engine_build") or {}
        threads = env.get("threads_per_worker")
        if verified and not (env.get("engine_version") and build.get("binary_sha256")
                             and build.get("version_banner") and type(threads) is int and threads >= 1):
            raise ValueError("the simulator build or thread setting of the local run cannot be verified")
        identities = {(env.get("engine_version"), json.dumps(env.get("engine_build"), sort_keys=True), threads)}
    if pin is not None and (type(pin) is not int or pin < 1 or any(
            type(count) is not int or count != pin for _, _, count in identities)):
        raise ValueError(f"executed threads_per_worker differs from the requested pin {pin}")
    return identities, jobs


def verify_supply_rows(request: Mapping, report: Mapping, *, name: str) -> None:
    """Match each unit to its planned process, temperature and unrounded supply row."""
    supply = planned_supply(request)
    if supply is None:
        raise ValueError(f"{name}: expected a single-corner, single-temperature supply sweep")
    rows = len(next(iter(supply.values())))
    if not rows or any(len(values) != rows for values in supply.values()):
        raise ValueError(f"{name}: invalid supply axis")
    units = report["corners"]
    if len(units) != rows:
        raise ValueError(f"{name}: {len(units)} unit(s) for a request planning {rows}")
    process = request["corners"]["process"][0]
    process = process if isinstance(process, str) else process["name"]
    for index, unit in enumerate(units):
        if (unit.get("process") != process
                or unit.get("temperature_c") != request["corners"]["temperature_c"][0]
                or unit.get("supply_v") != {key: values[index] for key, values in supply.items()}):
            raise ValueError(f"{name}: unit {index} is not row {index} of the request")


@dataclass(frozen=True)
class Member:
    """One merge member as read once by :func:`read_member`: the bytes of its
    request (what the manifest's digest pins), the request they parse to
    and its report. The manifest and the union are both built from the one
    capture, so each describes the request the other validated however the
    file changes after the read. The request is kept in its portable form,
    its own staging directory (the directory it was staged in) as
    ``$REQUEST_DIR``, the form a retained request keeps
    (:func:`cornerprobe.retain_report`); a request already in that form, or
    naming nothing in its directory, is unchanged, so a member staged
    elsewhere (or committed earlier) compares equal. A member read for its
    request alone (``report`` is ``None``) can join a union but not a
    manifest."""

    request_path: Path
    raw: bytes
    body: dict
    report_path: Path | None = None
    report: dict | None = None


def read_member(request_path: Path, report_path: Path | None = None) -> Member:
    """The :class:`Member` of the request at ``request_path``, read once,
    and, when ``report_path`` is given, of its report, read once too."""
    request_path = Path(request_path)
    raw = request_path.read_bytes()
    text = raw.decode("utf-8").replace(str(request_path.parent.resolve()) + "/", "$REQUEST_DIR/")
    report_path = None if report_path is None else Path(report_path)
    report = None if report_path is None else read_report(report_path).body
    return Member(request_path, raw, json.loads(text), report_path, report)


def merge_manifest(members: Sequence[Member], *, relative_to: Path) -> dict:
    """The ``klt sim-merge`` manifest of ``members``, each read with its
    report: one grid that was submitted as several requests, each a
    single-job shard, is recorded as one report over their union.

    Each shard is named after its request file, pinned by the SHA-256 of the
    request's bytes as read and carrying the ordered ``corner_id`` list of
    its report, which is how ``klt sim-merge`` matches a report to its
    shard; the request path is written relative to ``relative_to``, the
    directory the manifest lands in. A report is refused rather than merged
    when it does not carry exactly its request's units in order (each
    unit's process, supply row and temperature checked against the request),
    or when two members hold the same corner.
    """
    shards, seen, ids = [], set(), set()
    for member in members:
        request_path, report = member.request_path, member.report
        if report is None:
            raise ValueError(f"{request_path}: a manifest needs the member's report; read the member with it")
        verify_supply_rows(member.body, report, name=str(member.report_path))
        units = report["corners"]
        for unit in units:
            if unit["corner_id"] in seen:
                raise ValueError(f"{member.report_path}: {unit['corner_id']} is held by two members")
            seen.add(unit["corner_id"])
        name = (request_path.name[: -len(".request.json")] if request_path.name.endswith(".request.json")
                else request_path.stem)
        # prior merges all stage their request under one name; ids must differ
        shard_id, number = name, 1
        while shard_id in ids:
            number += 1
            shard_id = f"{name}-{number}"
        ids.add(shard_id)
        shards.append({
            "id": shard_id,
            "request": os.path.relpath(request_path, relative_to),
            "request_sha256": hashlib.sha256(member.raw).hexdigest(),
            "corners": [unit["corner_id"] for unit in units],
        })
    return {"schema_version": 1, "shards": shards}


def merged_request(members: Sequence[Member]) -> dict:
    """The request over the union of the ``members``, in their order: the
    first member's request with the supply rows of every member
    concatenated, submitted as one job a member. Members must agree on
    everything but their supply rows, their ``remote`` sharding, the
    fleet's capacity retries (``batch.capacity_retries``, a submission policy
    that never reaches the deck) and the worker pool's memory sizing
    (``options.mem_per_worker_mb``, a scheduling hint that narrows the pool
    and never reaches the deck either; the merged request keeps the first
    member's); each is compared, and the merged request is written, in the
    portable form of :class:`Member`.

    A pinned member can extend an older, unpinned sweep only with execution
    evidence. Check each worker against the pin before putting that common
    thread count in the union. Members read without their reports must
    carry identical pins.
    """
    bodies = [json.loads(json.dumps(member.body)) for member in members]
    pins = {body.get("options", {}).get("threads_per_worker") for body in bodies} - {None}
    if pins and any(member.report is not None for member in members):
        if len(pins) != 1 or any(member.report is None for member in members):
            raise ValueError("a pinned merge needs one thread count and a report for each member")
        pin, = pins
        for body, member in zip(bodies, members):
            report = member.report
            if not report["corners"] or any(u.get("status") != "pass" for u in report["corners"]):
                raise ValueError(f"{member.report_path}: a pinned merge requires every unit to pass")
            execution_identities(report, pin)
            body["options"]["threads_per_worker"] = pin
    first, *rest = bodies
    if planned_supply(first) is None:
        raise ValueError("a merge takes single-corner, single-temperature requests")

    def apart(item: Mapping, keys: Sequence[str]) -> dict:
        return {k: v for k, v in item.items() if k not in keys}

    def scheduling(body: Mapping) -> dict:
        """The body without what only told the fleet how to run the job."""
        options = apart(body.get("options") or {}, ("mem_per_worker_mb",))
        return {**apart(body, ("corners", "remote", "batch", "options")), **({"options": options} if options else {})}

    def batch(body: Mapping) -> dict:
        return apart(body.get("batch") or {}, ("capacity_retries",))

    def same_grid(a: Mapping, b: Mapping) -> bool:
        return (scheduling(a) == scheduling(b) and batch(a) == batch(b)
                and apart(a["corners"], ("supply_v",)) == apart(b["corners"], ("supply_v",)))

    for body, member in zip(rest, members[1:]):
        path = member.request_path
        if planned_supply(body) is None:
            raise ValueError(f"{path}: a merge takes single-corner, single-temperature requests")
        if not same_grid(body, first):
            raise ValueError(f"{path}: the member requests differ in more than their supply rows")
    merged = first
    supply = first["corners"]["supply_v"]
    merged["corners"]["supply_v"] = {
        name: [value for body in bodies for value in body["corners"]["supply_v"][name]] for name in supply}
    merged["remote"] = {"hosts": sum((body.get("remote") or {}).get("hosts", 1) for body in bodies)}
    return merged


def merge_command(manifest: Path, report_paths: Sequence[Path], report: Path) -> str:
    """The shell line that merges ``report_paths`` per ``manifest`` with
    ``klt sim-merge`` into ``report``: the verb writes the merged report to
    stdout, so the line redirects it there (``--format json`` or the refusal
    is not the report)."""
    return " ".join(["klt", "sim-merge", str(manifest), *map(str, report_paths), "--format", "json", ">",
                     str(report)])


def prepare(
    tb: Testbench,
    pdk: Pdk,
    corners: Sequence[Corner],
    out_dir: Path,
    *,
    pdk_revision: str | None = None,
    backend: str = "batch",
    request_name: str | None = None,
    announce: bool = True,
    **request_options,
) -> tuple[Path, Path, Path]:
    """Stage a ``klt sim`` run of ``corners`` of ``tb`` in a new ``out_dir``.

    Freezes the manifest and fragment into ``out_dir/frozen``, writes every
    composed library the selection reads into ``out_dir`` -- the request
    names those files by absolute path, so the directory must stay in place
    until ``klt sim`` has staged them -- and writes the request beside them,
    as ``<request_name>.request.json`` (default: the experiment's name; a
    set of requests staged side by side is given distinct names so each
    member's report directory under ``-o`` is its own).
    Returns ``(request path, report path, artifacts directory)``, the latter
    two being where :func:`command` puts them. Unless ``announce`` is
    false, prints that single-request command (a set submission prints its
    own ``--batch-set`` command instead).
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=False)
    frozen = freeze(tb, out_dir / "frozen")
    for library in {lib for corner in corners for lib in corner.composed_libraries}:
        (out_dir / library.filename).write_text(library.compose(pdk))
    request = build_request(
        tb,
        pdk,
        corners,
        netlist=frozen / tb.netlist.name,
        library_dir=out_dir,
        pdk_revision=pdk_revision,
        keep_artifacts=True,
        **request_options,
    )
    request_path = write_request(request, out_dir / f"{request_name or tb.experiment}.request.json")
    report_path = out_dir / "report.json"
    artifacts = out_dir / "out"
    if announce:
        print("run:")
        print("  " + " ".join(command(request_path, artifacts, report_path, backend=backend)))
    return request_path, report_path, artifacts


@dataclass(frozen=True)
class Capture:
    """A JSON file as read once by :func:`read_json`: its path, its bytes
    and the object they parse to. A record takes everything it keeps of the
    file from the one capture: the verdict from ``body``, the record ID's
    digest suffix and the redacted retained copy from ``raw``, so each
    describes the file the others were judged on however it changes on disk
    after the read."""

    path: Path
    raw: bytes
    body: dict


def read_json(path: Path) -> Capture:
    """The :class:`Capture` of the JSON file at ``path``, read once."""
    path = Path(path)
    raw = path.read_bytes()
    return Capture(path, raw, json.loads(raw.decode("utf-8")))


def read_report(path: Path) -> Capture:
    """A ``klt sim`` JSON report read once (:class:`Capture`), or
    ``ValueError`` naming what it is not."""
    try:
        captured = read_json(path)
    except ValueError as exc:
        raise ValueError(f"{path}: not a klt sim report: {exc}") from None
    report = captured.body
    if not isinstance(report, dict) or not isinstance(report.get("corners"), list):
        raise ValueError(f"{path}: not a klt sim corner report (no 'corners' list)")
    return captured


def report_readings(report: Mapping) -> dict[str, dict[str, float]]:
    """Per-corner readings of a report: corner name, then the measurement
    name without its ``<step>.`` prefix, then the value. A measurement that
    produced no value is left out, so a missing reading stays missing."""
    out: dict[str, dict[str, float]] = {}
    for corner in report.get("corners", []):
        readings = out.setdefault(str(corner.get("process")), {})
        for measurement in corner.get("measurements") or []:
            value = measurement.get("value")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            readings[str(measurement.get("name")).partition(".")[2]] = float(value)
    return out


def report_problems(report: Mapping, expected: Mapping[str, Sequence[str]]) -> list[str]:
    """Why ``report`` does not hold one passing corner with every expected
    reading for each name in ``expected``; empty when it does.

    A missing, duplicated, failed or errored corner, a step that did not
    complete, a reading without a finite value, and a corner nobody asked
    for are each named.
    """
    problems: list[str] = []
    seen: dict[str, int] = {}
    for corner in report.get("corners", []):
        name = str(corner.get("process"))
        seen[name] = seen.get(name, 0) + 1
        if name not in expected:
            problems.append(f"corner {name!r} is not part of the expected matrix")
            continue
        if corner.get("status") != "pass":
            problems.append(f"corner {name!r} has status {corner.get('status')!r}")
        for step in corner.get("steps") or []:
            if step.get("status") != "ok":
                problems.append(
                    f"corner {name!r}: step {step.get('name')!r} is {step.get('status')!r}"
                )
        readings = report_readings({"corners": [corner]}).get(name, {})
        for reading in expected[name]:
            value = readings.get(reading)
            if value is None:
                problems.append(f"corner {name!r}: no {reading!r} reading")
    for name, count in seen.items():
        if name in expected and count > 1:
            problems.append(f"corner {name!r} appears {count} times")
    for name in expected:
        if name not in seen:
            problems.append(f"corner {name!r} is missing")
    return problems


def _digest_entries(report: Mapping) -> list[tuple[str, str, str, str]]:
    """``(field, kind, source_sha256, sha256)`` per model file the report
    says was staged, else the model library and each per-section library it
    resolved."""
    environment = report.get("environment") or {}
    staged = environment.get("staged_model_inputs")
    if isinstance(staged, list):
        return [
            (
                str(e.get("field")),
                str(e.get("kind")),
                str(e.get("source_sha256")),
                str(e.get("sha256")),
            )
            for e in staged
            if isinstance(e, dict)
        ]
    resolved = [
        ("corner_section_libs", "library", "", str(e.get("sha256")))
        for e in environment.get("corner_section_libs") or []
        if isinstance(e, dict)
    ]
    if isinstance(environment.get("models_lib_sha256"), str):
        resolved.append(("models.lib", "library", "", environment["models_lib_sha256"]))
    return resolved


def executed_model_digests(report: Mapping) -> dict[str, list[str]]:
    """Source digests (``source_sha256``) of the model files a report ran,
    by request field: ``"models.lib"`` and ``"corners.process[i].sections[j].lib"``.
    A local (unstaged) run reports its model library under ``"models.lib"``
    and its per-section libraries under ``"corner_section_libs"``."""
    out: dict[str, list[str]] = {}
    for field, kind, source, digest in _digest_entries(report):
        if field == "corner_section_libs":
            out.setdefault(field, []).append(digest)
        elif kind == "library":
            out.setdefault(field, []).append(source or digest)
    return out
