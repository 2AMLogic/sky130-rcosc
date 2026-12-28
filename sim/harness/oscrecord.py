"""Judge an oscillator ``klt sim`` report and write its append-only record.

GENERIC CORE (record keeping, no block content). A code sweep run through
``harness.cli klt-request`` comes back as one ``klt sim`` report whose units
are the trim codes (the supply axis swept the trim sources together by
index).  :func:`sweep_from_report` reads ``f(code)`` out of it and hands the
frequencies to the trim calibration protocol (:mod:`harness.trim`), and
:func:`record` writes the verdict as an append-only record beside the report.

The record is *characterization*: it compares what was measured with the
proposed target numbers it is given and never signs off a spec row.  A
verdict is ``pass`` when every comparison holds, ``fail`` when one does not
and ``error`` when the report could not be read as a code sweep.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from . import klt_sim
from .cornerprobe import executed_model_digests, retain_bytes
from .corners import Corner, CornerLibrary, PvtPoint
from .pdk import SIM_DIR, _load_config
from .report import record_exists
from .targets import DUTY_MAX, DUTY_MIN, STARTUP_MAX_S, TARGET_FREQUENCY_HZ
from .testbench import Testbench, load
from .trim import TrimSweep, NonMonotoneTrim, calibrate, check_monotonicity

#: Proposed target numbers the record compares against (spec Section 4,
#: Status: proposed) beside the shared ``TARGET_FREQUENCY_HZ``: the R2 window,
#: the step bound and the R4 span for the 16 MHz tier.
R2_LO_HZ, R2_HI_HZ = 15.92e6, 16.08e6
R3_MAX_STEP_HZ = 80e3
R4_SPAN_LO_HZ, R4_SPAN_HI_HZ = 12.0e6, 20.64e6
#: Width of the design trim word: a full sweep is every code ``0 .. 2**8 - 1``.
TRIM_BITS = 8
#: The reference sweep of spec Section 6.3 step 2 (tt MOS with nominal
#: passives), the one corner where R4's span and R2's nominal frequency are
#: graded; ``ll`` and ``hh`` (tt MOS, fast and slow passives) are the passive
#: extremes R4's interior-code condition is checked at.
REFERENCE_CORNER = "tt"

_CODE_RE = re.compile(r"vt0=([\d.]+)_vt1=([\d.]+)_vt2=([\d.]+)_vt3=([\d.]+)_vt4=([\d.]+)_vt5=([\d.]+)_vt6=([\d.]+)_vt7=([\d.]+)")


def code_of(corner_id: str) -> int:
    """The trim code a unit's ``corner_id`` encodes in its eight trim sources."""
    found = _CODE_RE.search(corner_id)
    if not found:
        raise ValueError(f"{corner_id!r}: not a trim-code unit (expected vt0..vt7 in the id)")
    bits = [float(v) > 0.9 for v in found.groups()]
    return sum(bit << i for i, bit in enumerate(bits))


def reading(unit: dict, name: str) -> float | None:
    """The numeric value of measurement ``name`` of a report unit, with or
    without a ``<step>.`` prefix; ``None`` when there is none."""
    value = next((m.get("value") for m in unit.get("measurements") or []
                  if str(m.get("name")).split(".")[-1] == name), None)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


_LABEL_RE = re.compile(r"^([^/]+)/.*vvdd=([\d.]+)V.*/(-?[\d.]+)C$")


def provenance_of(report: dict, point: PvtPoint, backend: str | None, *, extra: dict | None = None) -> dict:
    """What a record says about the run, read from the report itself.

    The corner label and the backend are never taken on the caller's word:
    every unit's ``corner_id`` must name ``point``'s process, supply and
    temperature, and ``backend``, when given, must be the one the report
    resolved. Raises ``ValueError`` rather than mislabel a record.
    """
    env = report.get("environment") or {}
    if extra and ("netlist_sha256" in extra or "dut" in extra):
        expected = extra.get("netlist_sha256")
        digests = env.get("netlist_sha256")
        if isinstance(digests, list):
            # `klt sim-merge` writes one digest a shard (nested when a shard is
            # itself a merged report); every shard must have simulated the
            # selected DUT.
            leaves = klt_sim.shard_leaves(digests)
            matched = "merge" in report and bool(leaves) and all(d == expected for d in leaves)
        else:
            matched = expected == digests
        if not expected or not matched:
            raise ValueError("the reported netlist digest does not match the selected testbench")
    resolved = (env.get("backend") or {}).get("resolved")
    if not resolved:
        raise ValueError("the report does not name the backend it ran on")
    if backend is not None and backend != resolved:
        raise ValueError(f"--backend {backend!r}, but the report ran on {resolved!r}")
    for unit in report.get("corners", []):
        label = _LABEL_RE.match(str(unit.get("corner_id")))
        if not (label and label[1] == point.corner.name
                and float(label[2]) == point.vdd and float(label[3]) == point.temp_c):
            raise ValueError(
                f"unit {unit.get('corner_id')!r} is not at the selected corner {point.corner_id}; "
                "give the --corners the report holds"
            )
    provenance = report.get("provenance") or {}
    return {
        **({"extra": extra} if extra else {}),
        "backend": resolved,
        "environment": {k: env.get(k) for k in ("engine", "engine_version", "netlist_sha256", "remote")},
        "provenance": {
            **{k: provenance.get(k) for k in ("klt_version", "klt_git_commit", "pdk")},
            "executed_model_digests": executed_model_digests(report),
        },
    }


def sweep_from_report(report: dict, corner: PvtPoint | None = None) -> dict[int, float]:
    """``{code: CLK_OUT frequency in Hz}`` for every passing unit of ``report``.

    A unit that did not pass, or that carries no ``f_clk`` reading, is left
    out, so a partial sweep stays partial instead of silently repeating a
    neighbour's frequency.
    """
    out: dict[int, float] = {}
    for unit in report.get("corners", []):
        if unit.get("status") != "pass":
            continue
        value = reading(unit, "f_clk")
        if value is not None and value > 0:
            out[code_of(str(unit.get("corner_id")))] = value
    return out


def spot_check(ordered: list[int], frequencies: list[float], *,
               declared_direction: int = -1) -> dict:
    """What a subset of the codes says about R4's interior-code condition.

    A spot check at a passive extreme does not hold every code, so the
    calibration cannot be resolved outright; what it can show is where the
    target falls relative to the codes measured. With the subset strictly
    monotone in the declared direction:

    - the target between two measured codes that are adjacent in code: the
      calibration is exact (``code_opt`` is the closer one, ties at the lower
      code) and ``interior`` says whether it is an end code;
    - the target between two measured codes with a gap: every code in the gap
      is a candidate, so ``interior`` is True when the gap holds no end code
      and None when it does (``code_opt_range`` names the gap);
    - the target beyond the subset's range: a clip at that end when the end
      code itself was measured (False), otherwise None, since codes beyond
      the subset were not seen.

    A subset with no two codes, or not strictly monotone, grades None.
    """
    last = (1 << TRIM_BITS) - 1
    decreasing = declared_direction < 0
    out: dict = {"code_opt_range": None, "clip_end": None, "note": None}
    steps = [b - a for a, b in zip(frequencies, frequencies[1:])]
    if not steps:
        out.update(interior=None, note="one code: nothing to bracket")
        return out
    follows = (all(s < 0 for s in steps) if decreasing else all(s > 0 for s in steps))
    if not follows:
        out.update(interior=None, note="subset is not strictly monotone in the declared direction")
        return out
    exact = [code for code, f in zip(ordered, frequencies) if f == TARGET_FREQUENCY_HZ]
    if exact:
        out.update(code_opt=min(exact), interior=0 < min(exact) < last)
        return out
    above = [i for i, f in enumerate(frequencies) if f > TARGET_FREQUENCY_HZ]
    below = [i for i, f in enumerate(frequencies) if f < TARGET_FREQUENCY_HZ]
    if not above or not below:
        # every measured code is on one side of the target: it lies beyond this subset's range
        too_fast = not below
        toward_low_codes = too_fast != decreasing
        at_end = ordered[0] == 0 if toward_low_codes else ordered[-1] == last
        if not at_end:
            out.update(interior=None, note="target beyond the subset's range, which holds no end code")
        else:
            out.update(interior=False, clip_end="low" if toward_low_codes else "high",
                       note="target beyond the end code: a trim clip")
        return out
    # the last entry below the target's code (higher frequency for s = -1), and the one after it
    low_i = max(i for i in above) if decreasing else max(i for i in below)
    lo, hi = ordered[low_i], ordered[low_i + 1]
    by_code = {lo: frequencies[low_i], hi: frequencies[low_i + 1]}
    if hi == lo + 1:
        code_opt = min((lo, hi), key=lambda c: (abs(by_code[c] - TARGET_FREQUENCY_HZ), c))
        out.update(code_opt=code_opt, interior=0 < code_opt < last,
                   clip_end="low" if code_opt == 0 else "high" if code_opt == last else None)
        return out
    out["code_opt_range"] = [lo, hi]
    out["interior"] = True if lo >= 1 and hi <= last - 1 else None
    return out


def _step_summary(codes: Mapping[int, float], declared_direction: int) -> dict:
    """Grade every measured adjacent pair at one solver setting (§6.3)."""
    steps = [codes[c + 1] - hz for c, hz in codes.items() if c + 1 in codes]
    observed = None
    if steps:
        observed = -1 if all(s < 0 for s in steps) else (1 if all(s > 0 for s in steps) else 0)
    largest = max(map(abs, steps), default=None)
    return {
        "observed_direction": observed,
        "strictly_monotone": None if observed is None else observed != 0,
        "max_abs_step_hz": largest,
        "comparisons": {
            "R3_direction": None if observed is None else observed == declared_direction,
            "R3_step_le_80k": None if largest is None else largest <= R3_MAX_STEP_HZ,
        },
    }


def judge(codes: dict[int, float], point: PvtPoint, *, full: bool, declared_direction: int = -1,
          reference: bool = True) -> dict:
    """The schematic-stage verdict on one corner's code sweep.

    ``full`` says the report claims every code ``0 .. 2**TRIM_BITS - 1``.
    Only a sweep that really holds them all is calibrated with
    :func:`harness.trim.calibrate`; a gapped one fails ``sweep_complete``.
    A subset (``full`` false) is graded by :func:`spot_check` instead. Steps
    and direction are judged between adjacent codes only, and are ``None``
    when no two codes are adjacent. Direction: ``-1`` means frequency
    decreases with the code, as the design declares before any sweep.
    ``reference`` says this is the reference sweep (tt with nominal
    passives), where R4's span and R2's nominal frequency apply; at the
    passive extremes only the interior-code condition is asked.
    """
    ordered = sorted(codes)
    frequencies = [codes[k] for k in ordered]
    f_min, f_max = min(frequencies), max(frequencies)
    result: dict = {
        "corner_id": point.corner_id,
        "codes_measured": len(ordered),
        "full_sweep": full,
        "reference_sweep": reference,
        "f_min_hz": f_min,
        "f_max_hz": f_max,
        "code_at_f_min": ordered[frequencies.index(f_min)],
        "code_at_f_max": ordered[frequencies.index(f_max)],
        "headroom_low_hz": R4_SPAN_LO_HZ - f_min,
        "declared_direction": declared_direction,
        **_step_summary(codes, declared_direction),
    }
    comparisons = result["comparisons"]
    complete = ordered == list(range(1 << TRIM_BITS))
    if full:
        comparisons["sweep_complete"] = complete
        if reference:
            comparisons["R4_span_reaches_12.0_to_20.64_MHz"] = f_min <= R4_SPAN_LO_HZ and f_max >= R4_SPAN_HI_HZ
        if complete:
            sweep = TrimSweep(point, tuple(frequencies))
            mono = check_monotonicity(sweep)
            result["strictly_monotone"] = mono.strict
            try:
                cal = calibrate(sweep, TARGET_FREQUENCY_HZ, temp_c=point.temp_c, vdd=point.vdd)
            except NonMonotoneTrim as exc:
                result["calibration_error"] = str(exc)
                return result
            result["calibration"] = cal.as_dict()
            code_opt = cal.code
            result["code_opt"] = code_opt
            result["unused_codes_low_end"] = code_opt
            result["unused_codes_high_end"] = len(ordered) - 1 - code_opt
            comparisons["R4_interior_code"] = 0 < code_opt < len(ordered) - 1
            residual = abs(codes[code_opt] / TARGET_FREQUENCY_HZ - 1)
            result["residual"] = residual
            comparisons["R5_within_0.5pct"] = residual <= 0.005
            if reference:
                comparisons["R2_15.92_to_16.08_MHz"] = R2_LO_HZ <= codes[code_opt] <= R2_HI_HZ
    else:
        spot = spot_check(ordered, frequencies, declared_direction=declared_direction)
        result["spot_check"] = spot
        comparisons["R4_interior_code"] = spot["interior"]
        if spot.get("code_opt") is not None:
            residual = abs(codes[spot["code_opt"]] / TARGET_FREQUENCY_HZ - 1)
            result["code_opt"] = spot["code_opt"]
            result["residual"] = residual
            comparisons["R5_within_0.5pct"] = residual <= 0.005
    return result


#: The solver-convergence bound of spec Section 7.1: the mean period may
#: move less than this between a run and its refined rerun.
MAX_PERIOD_CHANGE = 5e-4
#: Spec Section 7.1: each cycle's frequency stays this close to the window mean.
RUNNING_BAND = 0.05


def solver_settings(request: Mapping) -> dict:
    """The tolerances and maximum timestep a staged ``klt sim`` request runs
    with; one it does not name is ngspice's own default
    (:func:`harness.klt_sim.parse_tran` for the timestep). ``ValueError``
    when the request is not a single transient ``analysis``."""
    options = (request.get("options") or {}).get("ngspice_options") or {}
    analysis = request.get("analysis") or {}
    if analysis.get("kind") != "tran" or "analysis_steps" in request:
        raise ValueError("a solver-convergence request needs a single transient 'analysis'")
    args = str(analysis.get("args") or "")
    settings = klt_sim.effective_tolerances(options)
    settings["tmax_s"] = klt_sim.parse_tran(args).tmax
    settings["analysis"] = f"tran {args}".strip()
    return settings


def check_refinement(default: Mapping, refined: Mapping, *, solver: str = "refined") -> dict:
    """Check the §7.1 convergence rerun or the §7.3 current rerun.

    Section 7.1 allows a tighter ceiling and reltol. Section 7.3 prescribes
    the exact changes staged by refined-currents, including unchanged vntol.
    """
    before, after = solver_settings(default), solver_settings(refined)
    currents = solver == "refined-currents"
    section = "7.3" if currents else "7.1"
    original = klt_sim.parse_tran(default["analysis"]["args"])
    rerun = klt_sim.parse_tran(refined["analysis"]["args"])
    half_step = original.tmax / 2
    if (original != dataclasses.replace(rerun, tmax=original.tmax)
            or rerun.tmax > half_step * (1 + 1e-9)
            or (currents and not math.isclose(rerun.tmax, half_step))):
        raise ValueError(
            f"the refined run is not the Section {section} rerun of the default one: "
            f"{before['analysis']!r} against {after['analysis']!r}"
        )
    divisors = klt_sim.REFINEMENTS[solver]
    for key in klt_sim.NGSPICE_DEFAULTS:
        target = before[key] / divisors.get(key, 1)
        if (currents and not math.isclose(after[key], target)) or (
                key == "reltol" and after[key] > target * (1 + 1e-9)):
            raise ValueError(f"Section {section} requires {key} {target:g}, got {after[key]:g}")
    original_options, refined_options = default.get("options") or {}, refined.get("options") or {}
    pins = (original_options.get("threads_per_worker"), refined_options.get("threads_per_worker"))
    if (original_options.get("ngspice_init") != refined_options.get("ngspice_init")
            or (pins[0] != pins[1] and (currents or None not in pins))):
        raise ValueError("the solver runs use different initialization or thread settings")
    default_opts = original_options.get("ngspice_options", {})
    refined_opts = refined_options.get("ngspice_options", {})
    for key in default_opts.keys() | refined_opts.keys():
        if key not in klt_sim.NGSPICE_DEFAULTS and default_opts.get(key) != refined_opts.get(key):
            raise ValueError(f"refinement changed solver option {key}")
    if any(after[k] > before[k] for k in klt_sim.NGSPICE_DEFAULTS):
        raise ValueError("refinement loosened a solver tolerance")
    return {"default": before, "refined": after}


def _grid_parts(corners: Mapping | None) -> tuple[dict, set] | None:
    """Separate fixed corner settings from the named, index-zipped supply rows."""
    if not isinstance(corners, Mapping):
        return None
    fixed = dict(corners)
    if "units" in fixed:
        # Explicit points have their own process, temperature and named rails.
        # Keep this form intact. Only the crossed supply axis supports subsets.
        units = fixed["units"]
        if fixed.keys() - {"units", "supply_waveforms"} or not isinstance(units, list) or not units:
            return None
        if not all(isinstance(unit, Mapping) for unit in units):
            return None
        return fixed, {()}
    supplies = fixed.pop("supply_v", {})
    for axis in ("process", "temperature_c"):
        if axis in fixed:
            if not isinstance(fixed[axis], list):
                return None
            fixed[axis] = sorted(fixed[axis], key=lambda entry: json.dumps(entry, sort_keys=True))
    if not isinstance(supplies, Mapping):
        return None
    if not supplies:
        return fixed, {()}
    names = sorted(supplies)
    columns = [supplies[name] for name in names]
    if any(not isinstance(col, list) or not col for col in columns):
        return None
    if len({len(col) for col in columns}) != 1:
        return None
    if any(type(v) not in (int, float) or not math.isfinite(v) for col in columns for v in col):
        return None
    return fixed, {tuple(zip(names, row)) for row in zip(*columns)}


def same_grid(default: Mapping | None, refined: Mapping | None) -> bool:
    """Allow a subset of a crossed supply axis while preserving every other
    corner setting. Explicit unit lists must match in full."""
    before, after = _grid_parts(default), _grid_parts(refined)
    if before is None or after is None:
        return False
    fixed, rows = before
    other_fixed, other_rows = after
    return fixed == other_fixed and (rows <= other_rows or other_rows <= rows)


def _reported_stimuli(report: Mapping) -> dict:
    """Keep the executed corner and the unrounded supply voltages for each passing code."""
    return {code_of(unit["corner_id"]): (unit["corner_id"], unit.get("supply_v"))
            for unit in report["corners"] if unit.get("status") == "pass"}


def pdk_config() -> dict:
    """``sim/pdk.json`` (and its local override); no PDK install is needed."""
    return _load_config(SIM_DIR)


def verify_corner_models(request: Mapping, corner: Corner) -> None:
    """The request must read ``corner``'s own model sections: its name alone
    does not say what ran. The PDK's library and variant are ``sim/pdk.json``'s."""
    config = pdk_config()
    library = config["model_lib"]
    models = request.get("models") or {}
    if (models.get("lib") != library
            or models.get("pdk") != (config.get("variant") or config.get("default_variant"))):
        raise ValueError(f"the request's model library is not the configured {library}")
    entries = (request.get("corners") or {}).get("process") or []
    expected = list(zip(corner.sections, corner.libraries or (None,) * len(corner.sections)))
    sections = entries[0].get("sections") if len(entries) == 1 and isinstance(entries[0], Mapping) else None
    matches = (sections is not None and entries[0].get("name") == corner.name
               and len(sections) == len(expected))
    for got, (section, source) in zip(sections or [], expected):
        lib = str(got.get("lib"))
        if isinstance(source, CornerLibrary):
            # written beside the request, wherever that was staged
            same = Path(lib).name == source.filename
        else:
            same = lib == (source or library)
        matches = matches and got.get("section") == section and same
    if not matches:
        raise ValueError(f"the request's model sections and libraries are not corner {corner.name!r}'s")


def verify_execution(report: Mapping, request: Mapping, *, verified: bool = False) -> set[tuple]:
    """Check the execution evidence and return the builds and thread counts used."""
    env = report["environment"]
    if env.get("engine") != "ngspice":
        raise ValueError("convergence requires ngspice execution evidence")
    requested = request["options"].get("ngspice_options", {})
    if env.get("ngspice_options", {}) != requested:
        raise ValueError("executed ngspice options differ from the staged request")

    args = klt_sim.parse_tran(request["analysis"]["args"])
    for unit in report["corners"]:
        if unit.get("status") != "pass":
            continue
        if not unit.get("analysis_args") or klt_sim.parse_tran(unit["analysis_args"]) != args:
            raise ValueError(f"executed transient differs from the request for {unit['corner_id']}")

    # In a batch report the client's init is only a placeholder. Read the
    # observed init of each job that supplied a passing unit.
    batch = env["backend"]["resolved"] == "batch"
    identities = klt_sim.execution_identities(report, request["options"].get("threads_per_worker"),
                                              verified=verified)
    if batch:
        jobs = klt_sim.unit_jobs(report)
        inits = [(job.get("worker_environment") or {}).get("ngspice_init") or {} for _, job in jobs]
        # The fleet can also supply the worker's own model digests. Require
        # those to agree with the report before comparing the two runs.
        models = executed_model_digests(report)
        for corner_id, job in jobs:
            sections = job.get("runner_corner_section_libs")
            if (sections and "corner_section_libs" in models
                    and [lib.get("sha256") for lib in sections] != models["corner_section_libs"]):
                raise ValueError(f"{corner_id}: worker model digests differ from the report")
    else:
        inits = [env.get("ngspice_init") or {}]
    expected_init = request["options"].get("ngspice_init", [])
    stamp = klt_sim.measurement_stamp(request["measurements"])
    # klt may prepend its worker thread-count pin to the requested lines.
    if stamp not in expected_init or not all(
            init.get("source") == "request" and (init.get("lines") or [])[-len(expected_init):] == expected_init
            for init in inits):
        raise ValueError("executed measurement definitions or grading window cannot be verified")
    return identities


def verify_pair(tb: Testbench, report: Mapping, refined_report: Mapping,
                default_request: Mapping, refined_request: Mapping, *, solver: str,
                corner: Corner) -> dict:
    """Bind both settings to one bench, operating point and execution environment.

    Each request must select ``corner``'s models, and each report must hold
    its own request's rows in order; the two grids may differ in coverage."""
    if default_request["measurements"] != refined_request["measurements"]:
        raise ValueError("the measurement definitions or grading window differ between settings")
    settings = check_refinement(default_request, refined_request, solver=solver)
    if default_request["measurements"] != klt_sim.scalar_measurements(tb):
        raise ValueError("the measured window or measurement definitions differ from the selected testbench")
    kind, _, args = tb.analyses[0].strip().partition(" ")
    if kind != "tran" or klt_sim.parse_tran(default_request["analysis"]["args"]) != klt_sim.parse_tran(args):
        raise ValueError("the default transient differs from the selected testbench")
    if default_request["options"].get("ngspice_options", {}) != klt_sim.ngspice_options(tb.options):
        raise ValueError("the default solver options differ from the selected testbench")
    models = executed_model_digests(report)
    if solver == "refined-currents" and (not models or any(
            not re.fullmatch(r"[0-9a-f]{64}", digest) for values in models.values() for digest in values)):
        raise ValueError("the timing report needs executed model digests")
    if (models != executed_model_digests(refined_report)
            or not same_grid(default_request.get("corners"), refined_request.get("corners"))
            or default_request.get("exclude") != refined_request.get("exclude")
            or default_request.get("models") != refined_request.get("models")):
        raise ValueError("the two solver settings did not use the same corners and models")
    before, after = _reported_stimuli(report), _reported_stimuli(refined_report)
    for code in before.keys() & after.keys():
        if before[code] != after[code]:
            raise ValueError(f"code {code}: different executed stimuli at the two solver settings")
    if report["environment"].get("engine_version") != refined_report["environment"].get("engine_version"):
        raise ValueError("the two solver settings ran different simulator builds")
    for setting, body, request in (("default", report, default_request),
                                   ("refined", refined_report, refined_request)):
        verify_corner_models(request, corner)
        klt_sim.verify_supply_rows(request, body, name=setting)
    verified = solver == "refined-currents"
    identities = (verify_execution(report, default_request, verified=verified)
                  | verify_execution(refined_report, refined_request, verified=verified))
    if len(identities) > 1:
        raise ValueError("the workers that ran the two solver settings differ in simulator build or threads")
    return settings


def running_clock(times: list[float], start: float, stop: float) -> dict:
    """The Section 7.1 steadiness check of one code's rising crossings: both
    window boundary gaps within ``T_max`` and every complete cycle's frequency
    within 5 % of the window's mean frequency."""
    mean = (len(times) - 1) / (times[-1] - times[0])
    t_max = 1 / ((1 - RUNNING_BAND) * mean)
    ratios = [1 / (b - a) / mean for a, b in zip(times, times[1:])]
    out = {"start_gap_s": times[0] - start, "end_gap_s": stop - times[-1], "t_max_s": t_max,
           "cycle_over_mean_min": min(ratios), "cycle_over_mean_max": max(ratios),
           "cycles_outside_band": sum(abs(r - 1) > RUNNING_BAND for r in ratios)}
    out["running"] = max(out["start_gap_s"], out["end_gap_s"]) <= t_max and not out["cycles_outside_band"]
    return out


def window_readings(report: Mapping, request: Mapping,
                    running: dict | None = None) -> tuple[dict[int, float], dict[int, int], list[str]]:
    """Use a frequency only when the reduction covers every complete window
    period and the clock runs through the whole window (:func:`running_clock`,
    kept per code in ``running`` when given)."""
    forms = {m["name"]: m for m in request["measurements"]}
    frequency = forms["f_clk"]["crossings"]
    count = forms["n_rise"]["crossings"]
    if (any(frequency.get(key) != count.get(key) for key in ("signal", "level", "edge", "from", "to"))
            or frequency.get("edge") != "rise" or frequency.get("value_from") != "frequency"
            or count.get("value_from") is not None):
        raise ValueError("f_clk and n_rise must measure the same rising crossings")
    start, stop = (klt_sim.spice_number(frequency[key]) for key in ("from", "to"))
    tran = klt_sim.parse_tran(request["analysis"]["args"])
    if not tran.tstart <= start < stop <= tran.tstop:
        raise ValueError("the transient does not cover the full grading window")
    frequencies, counts, problems = {}, {}, []
    seen = set()
    for unit in report["corners"]:
        code = code_of(unit["corner_id"])
        if code in seen:
            raise ValueError(f"duplicate unit for trim code {code}")
        seen.add(code)
        if unit.get("status") != "pass":
            continue
        measures = {m["name"]: m for m in unit.get("measurements", [])}
        f = measures.get("f_clk", {})
        n = measures.get("n_rise", {})
        series, counted = f.get("crossings") or {}, n.get("crossings") or {}
        times = series.get("times") or []
        periods = (series.get("reductions") or {}).get("period") or {}
        rises, hz = reading(unit, "n_rise"), reading(unit, "f_clk")
        complete = (f.get("status") == n.get("status") == "pass"
                    and series.get("truncated") is False and counted.get("truncated") is False
                    and rises == len(times) and periods.get("n") == len(times) - 1 and len(times) >= 65)
        same_edges = (counted.get("times") == times
                      and series.get("edges") == counted.get("edges") == ["rise"] * len(times))
        in_window = (all(isinstance(t, (int, float)) and start <= t <= stop for t in times)
                     and all(a < b for a, b in zip(times, times[1:])))
        if not (complete and same_edges and in_window and hz is not None
                and math.isclose(hz, (len(times) - 1) / (times[-1] - times[0]), rel_tol=1e-8)):
            problems.append(f"code {code}: incomplete or inconsistent frequency reduction "
                            f"({rises} rising edges, {periods.get('n')} reduced periods)")
            continue
        check = running_clock(times, start, stop)
        if running is not None:
            running[code] = check
        if not check["running"]:
            problems.append(
                f"code {code}: fails the running-clock check (boundary gaps {check['start_gap_s'] * 1e9:.1f} / "
                f"{check['end_gap_s'] * 1e9:.1f} ns against {check['t_max_s'] * 1e9:.1f} ns, "
                f"{check['cycles_outside_band']} cycle(s) outside the 5 % band)")
            continue
        frequencies[code], counts[code] = hz, len(times)
    return frequencies, counts, problems


def pair_verdict(step: float, u: float, max_step: float = R3_MAX_STEP_HZ) -> str:
    """Classify a signed step interval. Zero is excluded and max_step is included."""
    low, high = step - u, step + u
    if low > 0 and high <= max_step:
        return "pass"
    if high <= 0 or low > max_step:
        return "fail"
    return "unresolved"


def convergence(default: dict[int, float], refined: dict[int, float], *, declared_direction: int = -1,
                default_counts: Mapping | None = None, refined_counts: Mapping | None = None) -> dict:
    """Compare full-window readings. The solver difference is only term (ii)
    of §7.1. Formal R3 stays unresolved until independent bounds exist."""
    common = sorted(set(default) & set(refined))
    codes = []
    for code in common:
        before, after = default[code], refined[code]
        change = (before - after) / after
        codes.append({"code": code, "f_default_hz": before, "f_refined_hz": after,
                      "n_rise_default": (default_counts or {}).get(code),
                      "n_rise_refined": (refined_counts or {}).get(code),
                      "period_change": change, "converged": abs(change) < MAX_PERIOD_CHANGE})
    pairs = []
    for first, second in zip(codes, codes[1:]):
        a, b = first["code"], second["code"]
        if b != a + 1:
            continue
        step = declared_direction * (default[b] - default[a])
        refined_step = declared_direction * (refined[b] - refined[a])
        delta = abs(refined[a] - default[a]) + abs(refined[b] - default[b])
        diagnostic = pair_verdict(refined_step, delta)
        if (diagnostic != pair_verdict(step, 0) or not all(
                c["converged"] and c["n_rise_default"] is not None and c["n_rise_default"] == c["n_rise_refined"]
                for c in (first, second))):
            diagnostic = "unresolved"
        pairs.append({"codes": [a, b], "step_default_hz": step, "step_refined_hz": refined_step,
                      "solver_delta_hz": delta, "solver_verdict": diagnostic,
                      "u_hz": None, "verdict": "unresolved"})

    comparisons = {
        "same_codes_both_settings": default.keys() == refined.keys(),
        "solver_converged_le_0.05pct": all(c["converged"] for c in codes) if codes else None,
        "R3_pairs_pass": None,  # no independent frequency enclosures
    }
    for setting, readings in (("default", default), ("refined", refined)):
        for name, holds in _step_summary(readings, declared_direction)["comparisons"].items():
            comparisons[f"{name}_{setting}"] = holds
    return {
        "codes_measured": len(common),
        "codes_missing_from_default": sorted(set(refined) - set(default)),
        "codes_missing_from_refined": sorted(set(default) - set(refined)),
        "max_abs_period_change": max((abs(c["period_change"]) for c in codes), default=None),
        "codes": codes,
        "pairs": pairs,
        "pair_verdicts": [p["verdict"] for p in pairs],
        "comparisons": comparisons,
    }


def worst_levels(units: list[dict]) -> tuple[float | None, float | None]:
    """The lowest VOH and the highest VOL of any unit, so one collapsed code
    cannot be masked by a healthy neighbour."""
    highs = [v for u in units if (v := reading(u, "voh")) is not None]
    lows = [v for u in units if (v := reading(u, "vol")) is not None]
    return min(highs, default=None), max(lows, default=None)


def _khz(step_hz: float | None) -> str:
    return "n/a" if step_hz is None else f"{step_hz / 1e3:.1f} kHz"


def _ranges(codes: Sequence[int]) -> str:
    """``0-8, 10, 12-137``: the codes of a sorted list as inclusive ranges."""
    out: list[list[int]] = []
    for code in codes:
        if out and out[-1][1] == code - 1:
            out[-1][1] = code
        else:
            out.append([code, code])
    return ", ".join(f"{a}" if a == b else f"{a}-{b}" for a, b in out) or "none"


def _stem(report: klt_sim.Capture) -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + hashlib.sha256(
        report.raw).hexdigest()[:6]


def _store(report: klt_sim.Capture, experiment_dir: Path, rec: dict,
           companions: Mapping[str, klt_sim.Capture] | None = None, portable_paths: bool = False) -> Path:
    """Keep the report under ``runs/``, its home directory redacted
    (:func:`harness.cornerprobe.retain_bytes`), each ``companions`` file
    (name to capture) beside it the same way, and ``rec`` under ``records/``;
    returns the records directory. Every file is written from the bytes its
    capture read, so a retained copy is the file the record was judged on
    whatever replaces it on disk after that read."""
    stem = rec["record_id"]
    records = experiment_dir / "records"
    runs = experiment_dir / "runs"
    records.mkdir(parents=True, exist_ok=True)
    runs.mkdir(parents=True, exist_ok=True)
    (runs / stem).mkdir()
    for name, captured in {"klt-report.json": report, **(companions or {})}.items():
        redacted = retain_bytes(captured.raw, runs / stem / name,
                                staging_dir=captured.path.parent if portable_paths else None)
        if name == "klt-report.json":
            rec["report_redacted"] = redacted
    (records / f"{stem}.json").write_text(json.dumps(rec, indent=2) + "\n")
    return records


def set_summary(envelope: Mapping) -> dict:
    """The ``klt sim --batch-set`` envelope of a set submission, as a record
    keeps it: the set's counts and, per member, its status, error code and
    job ids, with each request named by its file name only."""
    members = []
    for member in envelope.get("requests") or []:
        members.append({
            "index": member.get("index"),
            "request": Path(str(member.get("request", ""))).name,
            "status": member.get("status"),
            "exit_code": member.get("exit_code"),
            "error_code": member.get("error", {}).get("code") if isinstance(member.get("error"), Mapping) else None,
            "job_ids": list(member.get("job_ids") or []),
        })
    return {
        "request_count": envelope.get("request_count"),
        "max_in_flight": envelope.get("max_in_flight"),
        "submitted": envelope.get("submitted"),
        "refused": envelope.get("refused"),
        "refused_codes": list(envelope.get("refused_codes") or []),
        "members": members,
    }


#: ``EN`` 50 % rise of the timing bench, and the proposed active-current and
#: standby-current bounds (spec R9, R10); the startup and duty bounds are the
#: shared ``STARTUP_MAX_S``, ``DUTY_MIN`` and ``DUTY_MAX``.
EN_RISE_S = 15e-9
R9_MAX_ACTIVE_A = 120e-6
R10_MAX_STANDBY_A = 200e-9


def _times(unit: dict, name: str) -> list[float]:
    found = next((m for m in unit.get("measurements") or []
                  if str(m.get("name")).split(".")[-1] == name), {})
    return list((found.get("crossings") or {}).get("times") or [])


def duty_cycles(rises: list[float], falls: list[float]) -> list[float]:
    """High time over period for every complete rise-to-rise cycle."""
    out = []
    for start, stop in zip(rises, rises[1:]):
        inside = [t for t in falls if start < t < stop]
        if len(inside) == 1:
            out.append((inside[0] - start) / (stop - start))
    return out


def standby_windows(unit: dict) -> list[float]:
    """The DUT's draw (positive into the DUT) in each 1 µs standby window a
    timing-bench unit carries, in the bench's order: every ``i_standby_<n>``
    reading (``i_standby_peak`` is the interval's peak, not a window). A
    window the unit does not carry ends the list there."""
    out = []
    names = [str(m.get("name")).split(".")[-1] for m in unit.get("measurements") or []]
    for name in names:
        if name.startswith("i_standby_") and name != "i_standby_peak":
            value = reading(unit, name)
            if value is None:
                break
            out.append(-value)
    return out


#: The latch command, the timing-resistor drive and the timing node: upstream
#: of the divider, so their standby maxima witness the core's cycles (spec
#: Section 7.3's stopped-core check). CHG low under EN low holds DRV low, and
#: DRV low discharges CAP through the timing resistor.
CORE_PROBES = ("chg_standby_max", "drv_standby_max", "cap_standby_max")


def core_standby_max(unit: dict) -> float | None:
    """The largest voltage over the three core probes in the standby
    interval, or ``None`` when the unit does not carry all three."""
    levels = [reading(unit, name) for name in CORE_PROBES]
    return None if None in levels else max(levels)


def timing_of(unit: dict, vdd: float, *, standby_probes: bool = True) -> dict:
    """Startup, duty, current and level readings of one timing-bench unit.
    A reading the unit does not carry is ``None``, as is its comparison.

    ``standby_probes`` is the bench's: a bench that reads the core probes
    (``CORE_PROBES``, since 2026-12-28) also takes the standby's monotone
    approach as a reading and grades ``R10_core_stopped``, so a unit of such
    a bench that lacks a probe is ungraded there; a bench without the probes
    carries neither reading, as the records before them were written."""
    starts = _times(unit, "t_start")
    duty = duty_cycles(_times(unit, "f_clk"), _times(unit, "n_fall"))
    # ngspice reports a supply source's current as negative when it delivers.
    active = reading(unit, "i_active")
    standby = standby_windows(unit)
    peak = reading(unit, "i_standby_peak")
    out: dict = {
        "code": code_of(str(unit.get("corner_id"))),
        "status": unit.get("status"),
        "f_clk_hz": reading(unit, "f_clk"),
        "startup_s": starts[0] - EN_RISE_S if starts else None,
        "duty_min": min(duty, default=None),
        "duty_max": max(duty, default=None),
        "i_active_a": None if active is None else -active,
        "i_standby_max_a": max(standby, default=None),
        "i_standby_first_a": standby[0] if standby else None,
        "i_standby_last_a": standby[-1] if standby else None,
        "i_standby_windows": len(standby),
        "i_standby_peak_a": None if peak is None else -peak,
        "clk_standby_max_v": reading(unit, "clk_standby_max"),
    }
    if standby_probes:
        # every window mean at or below the one before it: the standby
        # approaches its DC value without a late peak (None with fewer than
        # two windows)
        out["i_standby_monotone"] = None if len(standby) < 2 else all(
            b <= a for a, b in zip(standby, standby[1:]))
        for name in CORE_PROBES:
            out[name] = reading(unit, name)
        out["core_standby_max_v"] = core_standby_max(unit)
    out["voh_v"], out["vol_v"] = worst_levels([unit])

    def holds(keys, test):
        values = [out[k] for k in keys]
        return None if None in values else bool(test(*values))

    out["comparisons"] = {
        # first rise only: R7's sustained-cycle definition is not graded here
        "R7_first_rise_le_2us": holds(["startup_s"], lambda t: t <= STARTUP_MAX_S),
        "R8_duty_48_to_52pct": holds(["duty_min", "duty_max"],
                                     lambda lo, hi: lo >= DUTY_MIN and hi <= DUTY_MAX),
        "R9_active_le_120uA": holds(["i_active_a"], lambda i: i <= R9_MAX_ACTIVE_A),
        # every sliding window's mean is at most the standby peak, so the peak
        # bounds the windows the bench does not measure
        "R10_standby_le_200nA": holds(["i_standby_max_a"], lambda i: i <= R10_MAX_STANDBY_A),
        "R10_peak_le_200nA": holds(["i_standby_peak_a"], lambda i: i <= R10_MAX_STANDBY_A),
        "R10_clk_below_0.1VDD": holds(["clk_standby_max_v"], lambda v: v < 0.1 * vdd),
        "levels_0.1VDD_to_0.9VDD": holds(["voh_v", "vol_v"],
                                         lambda h, l: h >= 0.9 * vdd and l <= 0.1 * vdd),
    }
    if standby_probes:
        # CHG, DRV and CAP all below 0.1 VDD over the standby interval: no
        # charging command, drive or timing-node excursion, so the core is
        # stopped there (a low CLK_OUT alone does not show it)
        out["comparisons"]["R10_core_stopped"] = holds(["core_standby_max_v"], lambda v: v < 0.1 * vdd)
    return out


def reads_core_probes(tb: Testbench) -> bool:
    """Whether the bench declares the core-stopped probes of ``CORE_PROBES``."""
    names = {form.get("name") for form in tb.measure_forms}
    return any(name in names for name in CORE_PROBES)


def timing_readings(report: Mapping, request: Mapping, point: PvtPoint,
                    setting: str) -> dict[int, dict[str, float]]:
    """Require one passing unit per requested code and all its bench readings."""
    if report.get("status") != "pass":
        raise ValueError(f"{setting}: report status {report.get('status')!r}")
    klt_sim.verify_supply_rows(request, report, name=setting)
    expected = {m["name"] for m in request["measurements"]}
    codes = {}
    for unit in report["corners"]:
        code = code_of(unit["corner_id"])
        label = f"{setting} code {code}"
        if unit.get("status") != "pass":
            raise ValueError(f"{label}: unit status {unit.get('status')!r}")
        if code in codes:
            raise ValueError(f"{label}: duplicate code")
        rails = unit["supply_v"]
        if (unit["process"] != point.corner.name or unit["temperature_c"] != point.temp_c
                or rails.get("vvdd") != point.vdd):
            raise ValueError(f"{label}: operating point differs from {point.corner_id}")
        if any(rails.get(f"vt{bit}") != (point.vdd if code >> bit & 1 else 0.0)
               for bit in range(TRIM_BITS)):
            raise ValueError(f"{label}: trim rails differ from the code")
        readings = {}
        for measurement in unit.get("measurements") or []:
            name = str(measurement.get("name")).split(".")[-1]
            if name not in expected:
                continue
            value = measurement.get("value")
            if (name in readings or measurement.get("status") != "pass"
                    or type(value) not in (int, float) or not math.isfinite(value)):
                raise ValueError(f"{label}: invalid or duplicate {name} reading")
            readings[name] = value
        missing = expected - readings.keys()
        if missing:
            raise ValueError(f"{label}: missing readings {', '.join(sorted(missing))}")
        if readings["f_clk"] <= 0:
            raise ValueError(f"{label}: invalid f_clk reading")
        codes[code] = readings
    return codes


def numerical_check(previous: Mapping, rerun: Mapping, settings: Mapping, *,
                    core_probes: bool = False) -> dict:
    """Compare complete §7.3 pairs. Without the charge bound q, u stays unresolved.

    ``core_probes`` (the bench's) keeps the refined run's core-stopped probes
    beside the default run's, so a record carries both settings' readings."""
    if previous.keys() != rerun.keys():
        raise ValueError("the timing runs must cover the same codes")
    codes = {}
    for code in sorted(previous):
        old, new = previous[code], rerun[code]
        windows = {}
        for name in old:
            if name == "i_active" or name.startswith("i_standby_"):
                # The source delivers negative current. Record positive DUT draw.
                windows[name] = {"previous_a": -old[name], "refined_a": -new[name],
                                 "dI_a": abs(new[name] - old[name])}
        codes[code] = {
            "windows": windows,
            "f_previous_hz": old["f_clk"], "f_refined_hz": new["f_clk"],
            "dF_hz": abs(new["f_clk"] - old["f_clk"]),
            "max_standby_window_dI_a": max(w["dI_a"] for n, w in windows.items()
                                           if n.startswith("i_standby_") and n != "i_standby_peak"),
            "standby_peak_dI_a": windows["i_standby_peak"]["dI_a"],
        }
        if core_probes:
            codes[code]["refined_core_probes_v"] = {name: new[name] for name in CORE_PROBES}
            codes[code]["refined_core_standby_max_v"] = max(new[name] for name in CORE_PROBES)
    return {
        "solver_settings": settings,
        "codes": codes,
        "codes_missing_from_refined": [],
        "codes_missing_from_default": [],
        "charge_bound_q_c": None,
        "margin_u_a": None,
        "status": "unresolved",
        "reason": "the charge bound q on each refined window's net charge is not derived, so the "
                  "margin u = dI + q/D and the Section 7.3 grade stay unresolved",
    }


def _timing_markdown(stem: str, status: str, backend: str, point: PvtPoint, units: list[dict],
                     numerical: dict | None) -> str:
    rows = "\n".join(f"| {u['code']} | {key} | {value} |" for u in units
                     for key, value in u.items() if key not in ("code", "comparisons"))
    held = "\n".join(f"| {u['code']} | {k} | {v} |" for u in units
                     for k, v in u["comparisons"].items())
    text = (
        f"# Oscillator timing record {stem}\n\n"
        f"Schematic-stage characterization of design/rcosc.spice; it claims no spec-row signoff.\n\n"
        f"- Status: **{status}** ({backend})\n- Corner: `{point.corner_id}`\n\n"
        f"| Code | Reading | Value |\n|---|---|---|\n{rows}\n\n"
        f"| Code | Comparison (proposed target) | Holds |\n|---|---|---|\n{held}\n"
    )
    if numerical is None:
        return text
    settings = numerical["solver_settings"]
    text += (
        f"\n## Numerical check of the current integrals (spec Section 7.3)\n\n"
        f"- Status: **{numerical['status']}**: {numerical['reason']}.\n"
        f"- Previous setting: reltol {settings['default']['reltol']:g}, abstol {settings['default']['abstol']:g}, "
        f"chgtol {settings['default']['chgtol']:g}, maximum timestep {settings['default']['tmax_s'] * 1e9:.3g} ns; "
        f"refined: reltol {settings['refined']['reltol']:g}, abstol {settings['refined']['abstol']:g}, "
        f"chgtol {settings['refined']['chgtol']:g}, maximum timestep {settings['refined']['tmax_s'] * 1e9:.3g} ns\n"
    )
    for code, entry in numerical["codes"].items():
        text += (f"\nCode {code}: `CLK_OUT` {entry['f_previous_hz'] / 1e6:.4f} MHz previous, "
                 f"{entry['f_refined_hz'] / 1e6:.4f} MHz refined ({entry['dF_hz'] / 1e3:.2f} kHz); "
                 f"largest standby window `dI` {entry['max_standby_window_dI_a'] * 1e12:.3f} pA; "
                 f"standby peak `dI` {entry['standby_peak_dI_a'] * 1e12:.3f} pA\n\n"
                 "| Reading | Previous DUT draw | Refined DUT draw | dI |\n|---|---:|---:|---:|\n")
        text += "\n".join(
            f"| {name} | {w['previous_a'] * 1e12:.4f} pA | {w['refined_a'] * 1e12:.4f} pA | {w['dI_a'] * 1e12:.4f} pA |"
            for name, w in entry["windows"].items()) + "\n"
        if "refined_core_probes_v" in entry:
            text += (f"\nRefined core probes, 13.03 to 33.03 us: " + ", ".join(
                f"{name.replace('_standby_max', '').upper()} at most {value * 1e6:.3f} uV"
                for name, value in entry["refined_core_probes_v"].items()) + "\n")
    return text


def record_timing(report_path: Path, experiment_dir: Path, *, point: PvtPoint,
                  backend: str | None = None, claim: str, extra: dict | None = None,
                  judged_by: dict | None = None,
                  refined_report_path: Path | None = None,
                  tb: Testbench | None = None) -> tuple[Path, dict]:
    """Write the append-only record of a timing-bench report. A unit that did
    not pass or lacks a reading makes the record ``fail``. ``judged_by``, when
    given, is kept as the record's own account of the harness that judged it.

    ``refined_report_path`` is the same bench rerun at a refined solver
    setting (``klt-request --solver refined-currents``): the record then
    carries spec Section 7.3's numerical check for every requested code.
    Both reports and requests are retained. An incomplete pair is refused
    before writing any files. By default the bench is loaded from the experiment."""
    main = klt_sim.read_report(report_path)
    report = main.body
    if refined_report_path is not None:
        tb = tb or load(experiment_dir)
        extra = {**(extra or {}), "dut": tb.dut, "netlist_sha256": tb.netlist_sha256}
    source = provenance_of(report, point, backend, extra=extra)
    backend = source["backend"]
    companions: dict[str, klt_sim.Capture] = {}
    numerical = None
    if refined_report_path is not None:
        refined = klt_sim.read_report(refined_report_path)
        refined_report = refined.body
        provenance_of(refined_report, point, backend, extra=extra)
        default_path = staged_request(report_path)
        refined_path = staged_request(refined_report_path)
        default_request = klt_sim.read_json(default_path)
        refined_request = klt_sim.read_json(refined_path)
        settings = verify_pair(tb, report, refined_report, default_request.body, refined_request.body,
                               solver="refined-currents", corner=point.corner)
        previous = timing_readings(report, default_request.body, point, "default")
        rerun = timing_readings(refined_report, refined_request.body, point, "refined")
        numerical = numerical_check(previous, rerun, settings, core_probes=reads_core_probes(tb))
        companions = {"default-request.json": default_request, "refined-klt-report.json": refined,
                      "refined-request.json": refined_request}
    # Without a bench (a bare report), the record cannot know which probes
    # the run was asked for, and carries neither the core reading nor its grade.
    units = [timing_of(u, point.vdd, standby_probes=tb is not None and reads_core_probes(tb))
             for u in report["corners"]]
    ok = all(u["status"] == "pass" and all(v is True for v in u["comparisons"].values())
             for u in units)
    status = "error" if not units else ("pass" if ok else "fail")
    stem = _stem(main)
    rec = {
        "record_id": stem,
        "stage": "schematic",
        "signoff": "none (spec/target-spec.md is Status: proposed; characterization only)",
        "claim": claim,
        "status": status,
        **source,
        "corner": point.corner_id,
        "units": units,
        **({"numerical_check": numerical} if numerical is not None else {}),
        **({"judged_by": judged_by} if judged_by else {}),
    }
    markdown = _timing_markdown(stem, status, backend, point, units, numerical)
    records = _store(main, experiment_dir, rec, companions=companions, portable_paths=bool(companions))
    (records / f"{stem}.md").write_text(markdown)
    return records / f"{stem}.json", rec


def unit_problems(units: list[dict]) -> list[str]:
    """Why units of a report cannot be read as a sweep, one line per distinct
    reason with its count: a unit that did not pass (by status and diagnostic
    code, with the first one's message), or that lacks a reading."""
    failed: dict[tuple, list] = {}
    for unit in units:
        if unit.get("status") == "pass":
            continue
        codes = sorted({str(d.get("code")) for d in unit.get("diagnostics") or [] if d.get("code")})
        failed.setdefault((str(unit.get("status")), tuple(codes)), []).append(unit)
    out = []
    for (status, codes), group in sorted(failed.items()):
        line = f"{len(group)} unit(s) are '{status}'" + (f" ({', '.join(codes)})" if codes else "")
        first = next((d.get("message") for u in group for d in u.get("diagnostics") or []
                      if d.get("message")), None)
        out.append(f"{line}: {first}" if first else line)
    for name in ("f_clk", "voh", "vol"):
        missing = [u for u in units if reading(u, name) is None]
        if missing:
            out.append(f"{len(missing)} unit(s) carry no {name} reading "
                       f"(first {missing[0].get('corner_id')!r})")
    return out


def fleet_state(report: dict) -> dict | None:
    """The fleet's own account of a batch run that left units unrun (a
    refused launch, a lost or interrupted shard): None when every unit ran or
    the report did not go through the fleet. A report ``klt sim-merge`` wrote
    holds one account a shard under ``shards``, by the shard's index in
    ``merge.shards[]`` (``nested`` when that shard is itself a merged report)."""
    remote = (report.get("environment") or {}).get("remote") or {}
    merged = isinstance(remote, list)
    states = []
    for index, entry in enumerate(remote if merged else [remote]):
        for nested, block in enumerate(klt_sim.shard_leaves([entry])):
            state = _unrun_shards(block)
            if state is not None:
                states.append({"index": index, **({"nested": nested} if isinstance(entry, list) else {}),
                               **state})
    if not states:
        return None
    return {"shards": states} if merged else states[0]


def _unrun_shards(remote: Mapping) -> dict | None:
    if not remote.get("resumable"):
        return None
    out = {k: remote.get(k) for k in ("unlaunched_shards", "unrun_units", "resumable", "shard_map")}
    ceiling = remote.get("job_ceiling") or {}
    out["job_ceiling"] = {k: ceiling.get(k) for k in (
        "unit_count", "job_unit_count", "per_unit_timeout_s", "job_bound_s", "max_job_seconds",
        "max_job_seconds_source", "exceeds_ceiling", "effective_hosts")}
    out["run"] = remote.get("run")
    return out


def record(report_path: Path, experiment_dir: Path, *, full: bool, point: PvtPoint,
           backend: str | None = None, claim: str, extra: dict | None = None,
           judged_by: dict | None = None, set_report: Path | None = None) -> tuple[Path, dict]:
    """Write the append-only record for ``report_path`` under ``experiment_dir``.

    Returns ``(record stem, record)``; the record's JSON and Markdown land in
    ``records/`` and the report itself in ``runs/`` under the same stem.
    ``judged_by``, when given, is kept as the record's own account of the
    harness that judged it, so a verdict can be read against the code that
    produced it. ``set_report`` is the ``--batch-set`` envelope the member's
    request ran under: it is kept beside the report (redacted) and its
    per-member outcome is summarised under ``fleet.set``.
    """
    main = klt_sim.read_json(report_path)
    report = main.body
    source = provenance_of(report, point, backend, extra=extra)
    backend = source["backend"]
    units = report.get("corners", [])
    codes = sweep_from_report(report)
    problems = unit_problems(units)
    reference = point.corner.name == REFERENCE_CORNER
    verdict = (judge(codes, point, full=full, reference=reference) if codes
               else {"comparisons": {}})
    voh, vol = worst_levels(units)
    verdict.setdefault("comparisons", {})["levels_0.1VDD_to_0.9VDD"] = (
        None if voh is None or vol is None else (voh >= 0.9 * point.vdd and vol <= 0.1 * point.vdd)
    )
    verdict["voh_min_v"] = voh
    verdict["vol_max_v"] = vol
    # fails closed: a comparison that could not be graded is not a pass
    verdict["ungraded"] = [k for k, v in verdict["comparisons"].items() if v is None]
    ok = bool(codes) and not problems and all(v is True for v in verdict["comparisons"].values())
    status = "error" if not codes else ("pass" if ok else "fail")
    # two separate facts: units the fleet left unrun, and the set this ran under
    unrun = fleet_state(report)
    set_read = None if set_report is None else klt_sim.read_json(set_report)
    envelope = None if set_read is None else set_summary(set_read.body)
    fleet = {**(unrun or {}), **({"set": envelope} if envelope else {})}
    stem = _stem(main)
    rec = {
        "record_id": stem,
        "stage": "schematic",
        "signoff": "none (spec/target-spec.md is Status: proposed; characterization only)",
        "claim": claim,
        "status": status,
        **source,
        "corner": point.corner_id,
        "report_problems": problems,
        **({"fleet": fleet} if fleet else {}),
        "codes": {str(k): codes[k] for k in sorted(codes)},
        "judge": verdict,
        **({"judged_by": judged_by} if judged_by else {}),
    }
    records = _store(main, experiment_dir, rec,
                     companions={"set-report.json": set_read} if set_read is not None else None)
    rows = "\n".join(f"| {k} | {codes[int(k)] / 1e6:.4f} |" for k in sorted(codes, key=int))
    comparisons = "\n".join(f"| {k} | {v} |" for k, v in verdict["comparisons"].items())
    if not codes:
        kind = "nothing graded"
    elif not full:
        kind = "subset spot check"
    else:
        kind = "full sweep, reference corner (R4 span and R2 graded)" if reference else \
               "full sweep, passive extreme (interior code graded; R4 span and R2 apply at the reference corner only)"
    # a record with no readings states no span, direction or code
    readings_md = ""
    if codes:
        spot = verdict.get("spot_check") or {}
        residual = verdict.get("residual")
        readings_md = (
            f"- Declared trim direction: s = {verdict.get('declared_direction')} (observed {verdict.get('observed_direction')})\n"
            f"- Strictly monotone: {verdict.get('strictly_monotone')}; largest adjacent step: "
            f"{_khz(verdict.get('max_abs_step_hz'))}\n"
            f"- Span: {verdict['f_min_hz'] / 1e6:.3f} MHz (code {verdict['code_at_f_min']}) to "
            f"{verdict['f_max_hz'] / 1e6:.3f} MHz (code {verdict['code_at_f_max']})\n"
            f"- code_opt: {verdict.get('code_opt')}; residual "
            f"{'n/a' if residual is None else f'{residual * 100:.3f} %'}; "
            f"unused codes {verdict.get('unused_codes_low_end')} / {verdict.get('unused_codes_high_end')}\n"
            + (f"- Spot check: code_opt in {spot.get('code_opt_range')}; interior {spot.get('interior')} "
               f"({spot.get('note') or 'bracketed'})\n" if spot else "")
        )
    problems_md = "\n".join(f"- {line}" for line in problems)
    unrun_md = ""
    if unrun:
        unrun_md = (
            f"\n## Fleet\n\n{unrun.get('unrun_units')} of {unrun['job_ceiling'].get('unit_count')} "
            f"unit(s) never ran: {unrun.get('unlaunched_shards')} shard(s) left submitted, not launched; "
            f"resumable with `klt sim <request> --resume --wait-for-capacity 600`\n"
        )
    set_md = ""
    if envelope:
        set_md = "\nSet submission (`set-report.json`): " + "; ".join(
            f"member {m['index']} `{m['request']}` {m['status']}"
            + (f" ({m['error_code']})" if m.get("error_code") else "")
            + (f", {len(m['job_ids'])} job(s)" if m.get("job_ids") else "")
            for m in envelope["members"]) + "\n"
    (records / f"{stem}.md").write_text(
        f"# Oscillator code-sweep record {stem}\n\n"
        f"Schematic-stage characterization of design/rcosc.spice; it claims no spec-row signoff.\n\n"
        f"- Status: **{status}** ({backend})\n- Corner: `{point.corner_id}`\n- Units: {len(codes)} code(s); {kind}\n"
        + readings_md
        + f"- Levels (worst unit): VOH min {voh} V, VOL max {vol} V\n"
        + (f"\n## Report problems\n\n{problems_md}\n" if problems else "")
        + unrun_md
        + set_md
        + f"\n| Comparison (proposed target) | Holds |\n|---|---|\n{comparisons}\n\n"
        f"| Code | f (MHz) |\n|---|---|\n{rows}\n"
    )
    return records / f"{stem}.json", rec


def merged_manifest(report_path: Path, setting: str = "default") -> Path | None:
    """The ``klt sim-merge`` manifest beside a merged report of ``setting``,
    or ``None`` when none is there: the one a fresh merge stages
    (``merge-manifest.json``) or, for the refined setting, the retained copy
    a record keeps under its own name (``refined-merge-manifest.json``), so
    a bundle replays with each setting's own manifest."""
    here = Path(report_path).parent
    names = ("refined-" + klt_sim.MERGE_MANIFEST, klt_sim.MERGE_MANIFEST) if setting == "refined" \
        else (klt_sim.MERGE_MANIFEST,)
    return next((here / name for name in names if (here / name).is_file()), None)


def verify_manifest(captured: klt_sim.Capture, report: Mapping) -> None:
    """Match the ordered shard pins and corner lists emitted by klt sim-merge
    against the manifest as read, the copy the record retains."""
    path, manifest = captured.path, captured.body
    merge = report["merge"]
    shards = manifest.get("shards")
    if (manifest.get("schema_version") != 1 or merge.get("schema_version") != 1
            or not isinstance(shards, list) or not shards or len(shards) != merge.get("shard_count")
            or len(shards) != len(merge.get("shards", []))):
        raise ValueError(f"{path}: manifest does not match the merged report's shards")
    ids = set()
    corners = []
    for shard, recorded in zip(shards, merge["shards"]):
        expected = shard.get("corners")
        digest = shard.get("request_sha256")
        if (not shard.get("id") or shard["id"] in ids or not shard.get("request")
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or not isinstance(expected, list) or not expected
                or any(shard.get(key) != recorded.get(key) for key in ("id", "request", "request_sha256"))
                or len(expected) != recorded.get("corner_count")):
            raise ValueError(f"{path}: manifest shard {shard.get('id')!r} differs from the merged report")
        ids.add(shard["id"])
        corners.extend(expected)
    if len(set(corners)) != len(corners) or corners != [u["corner_id"] for u in report["corners"]]:
        raise ValueError(f"{path}: manifest corner coverage differs from the merged report")


def staged_request(report_path: Path) -> Path:
    """The ``klt sim`` request a report came from: the one staged beside it
    (a single request writes ``<name>.request.json`` next to its report), or
    for a member of a set submission, the one in the member's own request
    directory beside the ``out/`` tree. ``ValueError`` when none is there."""
    here = Path(report_path).parent
    retained = {"klt-report.json": "default-request.json", "refined-klt-report.json": "refined-request.json"}
    if report_path.name in retained and (here / retained[report_path.name]).is_file():
        return here / retained[report_path.name]
    beside = sorted(here.glob("*.request.json"))
    if len(beside) == 1:
        return beside[0]
    # the member's own request directory beside the ``out/`` tree, at the set
    # root or in the corner's subdirectory of a set staged corner by corner
    # (each --member-units its own klt-set-request)
    member = sorted(here.parent.parent.glob(f"{here.name}/*.request.json")) + sorted(
        here.parent.parent.glob(f"*/{here.name}/*.request.json"))
    if len(member) == 1:
        return member[0]
    raise ValueError(f"no staged request beside {report_path}; pass the report where klt sim wrote it")


def _paired_sweep_verdict(default_codes: dict[int, float], refined_codes: dict[int, float], check: dict,
                          units: list[dict], point: PvtPoint, *, full: bool) -> dict:
    """Record each solver's estimate while grading only what the pair establishes."""
    reference = point.corner.name == REFERENCE_CORNER

    def estimate(codes):
        """One setting's point estimate, graded by the codes it really holds: a
        setting that holds every code is a full sweep whatever --subset says,
        one that lacks some is graded as a subset, and a run asked for a full
        sweep records that it is incomplete."""
        if not codes:
            return {}
        complete = sorted(codes) == list(range(1 << TRIM_BITS))
        result = judge(codes, point, full=complete, reference=reference)
        nearest = min(codes, key=lambda c: (abs(codes[c] - TARGET_FREQUENCY_HZ), c))
        result.update(nearest_measured_code=nearest, nearest_measured_hz=codes[nearest])
        if full:
            result["comparisons"]["sweep_complete"] = complete
        return result

    estimates = {setting: estimate(codes) for setting, codes in (("default", default_codes), ("refined", refined_codes))}
    # §7.1 requires both the same winner and independently bounded frequencies.
    # A single-setting calibration, residual or end-code margin belongs only in estimates.
    winners = [estimates[setting].get("code_opt") for setting in ("default", "refined")]
    if None in winners:
        reason = "at least one setting has no eligible single-setting calibration code"
    elif winners[0] != winners[1]:
        reason = "the solver settings select different codes"
    else:
        reason = "the point estimates agree but independent frequency enclosures are missing"
    comparisons = {**check["comparisons"], "R4_interior_code": None, "R5_within_0.5pct": None}
    if full:
        comparisons["sweep_complete"] = all(
            estimate.get("comparisons", {}).get("sweep_complete", False) for estimate in estimates.values())
        if reference:
            comparisons["R2_15.92_to_16.08_MHz"] = None
            comparisons["R4_span_reaches_12.0_to_20.64_MHz"] = None
    voh, vol = worst_levels(units)
    comparisons["levels_0.1VDD_to_0.9VDD"] = (
        None if voh is None or vol is None else (voh >= 0.9 * point.vdd and vol <= 0.1 * point.vdd)
    )
    return {
        "point_estimates": estimates,
        "calibration_status": "unresolved",
        "calibration_reason": reason,
        "comparisons": comparisons,
        "ungraded": [key for key, value in comparisons.items() if value is None],
        "voh_min_v": voh,
        "vol_max_v": vol,
    }


def record_convergence(report_path: Path, refined_report_path: Path, tb: Testbench, *, full: bool,
                       point: PvtPoint, backend: str | None = None, judged_by: dict | None = None,
                       supersedes: tuple[str, str] | None = None) -> tuple[Path, dict]:
    """Judge the default and refined runs of the selected convergence bench.

    Both reports must identify its deck, measurements and full transient window.
    The record retains both reports, both requests and each sweep's point estimates.
    """
    experiment_dir = tb.experiment_dir
    extra = {"dut": tb.dut, "netlist_sha256": tb.netlist_sha256}
    if supersedes and (not record_exists(experiment_dir, supersedes[0]) or not supersedes[1].strip()):
        raise ValueError("--supersedes needs an existing record ID and the reason for replacing it")
    main = klt_sim.read_json(report_path)
    report = main.body
    refined = klt_sim.read_json(refined_report_path)
    refined_report = refined.body
    source = provenance_of(report, point, backend, extra=extra)
    provenance_of(refined_report, point, source["backend"], extra=extra)
    requests = {name: klt_sim.read_json(path) for name, path in (
        ("default-request.json", staged_request(report_path)),
        ("refined-request.json", staged_request(refined_report_path)))}
    companions: dict[str, klt_sim.Capture] = {**requests, "refined-klt-report.json": refined}
    manifests = []
    for setting, body, path in (("default", report, report_path),
                                ("refined", refined_report, refined_report_path)):
        if "merge" not in body:
            continue
        manifest_path = merged_manifest(path, setting)
        if manifest_path is None:
            label = "merged refined report" if setting == "refined" else "merged report"
            raise ValueError(f"a {label} needs its {klt_sim.MERGE_MANIFEST} beside it")
        if any(manifest_path.samefile(other.path) for other, _ in manifests):
            raise ValueError("the merged default and refined reports each need their own manifest: "
                             "stage the two merges in separate directories")
        manifest = klt_sim.read_json(manifest_path)
        manifests.append((manifest, body))
        name = klt_sim.MERGE_MANIFEST if setting == "default" else "refined-" + klt_sim.MERGE_MANIFEST
        companions[name] = manifest
    for manifest, body in manifests:
        verify_manifest(manifest, body)
    default_request, refined_request = (request.body for request in requests.values())
    settings = verify_pair(tb, report, refined_report, default_request, refined_request, solver="refined",
                           corner=point.corner)
    units = report.get("corners", [])
    refined_units = refined_report.get("corners", [])
    problems = unit_problems(units) + [f"refined: {line}" for line in unit_problems(refined_units)]
    running = {"default": {}, "refined": {}}
    default_codes, default_counts, issues = window_readings(report, default_request, running["default"])
    refined_codes, refined_counts, refined_issues = window_readings(
        refined_report, refined_request, running["refined"])
    problems.extend(issues)
    problems.extend(f"refined: {line}" for line in refined_issues)
    check = convergence(default_codes, refined_codes, default_counts=default_counts, refined_counts=refined_counts)
    verdict = _paired_sweep_verdict(default_codes, refined_codes, check, units + refined_units, point, full=full)
    checked = [c["running"] for codes in running.values() for c in codes.values()]
    verdict["comparisons"]["running_clock_7_1"] = all(checked) if checked else None
    if not checked:
        verdict["ungraded"].append("running_clock_7_1")
    unrun = {setting: state for setting, body in (("default", report), ("refined", refined_report))
             if (state := fleet_state(body))}
    ok = bool(default_codes) and bool(refined_codes) and not problems and all(
        v is True for v in verdict["comparisons"].values())
    status = "pass" if ok else ("error" if not (default_codes and refined_codes) else "fail")
    stem = _stem(main)
    rec = {
        "record_id": stem,
        "stage": "schematic",
        "signoff": "none (spec/target-spec.md is Status: proposed; characterization only)",
        "claim": tb.claim,
        "status": status,
        **source,
        "corner": point.corner_id,
        "judge": verdict,
        "convergence": check,
        "solver_settings": settings,
        **({"supersedes": supersedes[0], "supersedes_reason": supersedes[1]} if supersedes else {}),
        "running_clock": running,
        "report_problems": problems,
        **({"merge": report["merge"]} if "merge" in report else {}),
        **({"refined_merge": refined_report["merge"]} if "merge" in refined_report else {}),
        **({"fleet": unrun} if unrun else {}),
        **({"judged_by": judged_by} if judged_by else {}),
    }
    records = _store(main, experiment_dir, rec, companions=companions, portable_paths=True)
    change = check["max_abs_period_change"]
    default = verdict["point_estimates"]["default"]
    refined = verdict["point_estimates"]["refined"]
    head = (
        f"- Declared trim direction: s = {refined.get('declared_direction', -1)} (observed {refined.get('observed_direction')} at the refined setting)\n"
        f"- Strictly monotone at the refined setting: {refined.get('strictly_monotone')}; largest adjacent step there: "
        f"{_khz(refined.get('max_abs_step_hz'))}\n"
        f"- Solver settings: default reltol {settings['default']['reltol']:g}, maximum timestep "
        f"{settings['default']['tmax_s'] * 1e9:.3g} ns; refined reltol {settings['refined']['reltol']:g}, "
        f"maximum timestep {settings['refined']['tmax_s'] * 1e9:.3g} ns\n"
        f"- Largest mean-period change under refinement: {'n/a' if change is None else f'{change * 100:.4f} %'} "
        f"(bound {MAX_PERIOD_CHANGE * 100:.2f} %)\n"
    )
    if check["codes_missing_from_default"] or check["codes_missing_from_refined"]:
        head += (f"- Coverage: codes measured at the refined setting only: "
                 f"{_ranges(check['codes_missing_from_default'])}; at the default setting only: "
                 f"{_ranges(check['codes_missing_from_refined'])}\n")
    if supersedes:
        head += f"- Supersedes [{supersedes[0]}]({supersedes[0]}.md). {supersedes[1]}\n"
    head += (f"- Nearest measured codes, default / refined: "
             f"{default.get('nearest_measured_code', 'undetermined')} / "
             f"{refined.get('nearest_measured_code', 'undetermined')}.\n"
             f"- Eligible single-setting calibration estimates, default / refined: "
             f"{default.get('code_opt', 'undetermined')} / {refined.get('code_opt', 'undetermined')}.\n"
             f"- Combined calibration is {verdict['calibration_status']} ({verdict['calibration_reason']}).\n")
    comparisons = "\n".join(f"| {k} | {v} |" for k, v in verdict["comparisons"].items())
    rows = "\n".join(f"| {c['code']} | {c['f_default_hz'] / 1e6:.4f} | {c['f_refined_hz'] / 1e6:.4f} | "
                      f"{c['n_rise_default']} | {c['n_rise_refined']} | {c['period_change'] * 100:+.4f} |" for c in check["codes"])
    pairs = "\n".join(
        f"| {p['codes'][0]} to {p['codes'][1]} | {_khz(p['step_default_hz'])} | {_khz(p['step_refined_hz'])} | "
        f"{_khz(p['solver_delta_hz'])} | {p['solver_verdict']} | {p['verdict']} |" for p in check["pairs"])
    for setting, checks in running.items():
        if checks:
            worst = max(checks.values(), key=lambda c: max(c["start_gap_s"], c["end_gap_s"]) / c["t_max_s"])
            head += (f"- Running clock, {setting} setting: largest boundary gaps "
                     f"{max(c['start_gap_s'] for c in checks.values()) * 1e9:.1f} / "
                     f"{max(c['end_gap_s'] for c in checks.values()) * 1e9:.1f} ns (start / end), "
                     f"T_max {worst['t_max_s'] * 1e9:.1f} ns at the code nearest it; cycle over mean frequency "
                     f"{min(c['cycle_over_mean_min'] for c in checks.values()):.4f} to "
                     f"{max(c['cycle_over_mean_max'] for c in checks.values()):.4f}\n")
    if problems:
        head += "\n## Report problems\n\n" + "\n".join(f"- {line}" for line in problems) + "\n"
    (records / f"{stem}.md").write_text(
        f"# Oscillator code-sweep convergence record {stem}\n\n"
        f"Schematic-stage characterization of design/rcosc.spice; it claims no spec-row signoff. "
        f"The solver interval uses the sum of both codes' absolute frequency changes. "
        f"Formal R3 is unresolved because the independent frequency enclosures required by §7.1 are missing.\n\n"
        f"- Status: **{status}** ({source['backend']})\n- Corner: `{point.corner_id}`\n"
        f"- Units: {len(default_codes)} code(s) at the default setting, {len(refined_codes)} at the refined one; "
        f"{'full sweep' if full else 'subset'} requested"
        + (f"; the default setting is {len(klt_sim.fleet_jobs(report))} fleet job(s) in "
           f"{report['merge']['shard_count']} shard(s) merged by `klt sim-merge`"
           if "merge" in report else "")
        + (f"; the refined setting is {len(klt_sim.fleet_jobs(refined_report))} fleet job(s) in "
           f"{refined_report['merge']['shard_count']} shard(s) merged by `klt sim-merge`"
           if "merge" in refined_report else "") + "\n"
        + head
        + f"\n| Comparison (proposed target) | Holds |\n|---|---|\n{comparisons}\n\n"
        f"| Code | f default (MHz) | f refined (MHz) | rises default | rises refined | period change (%) |\n|---|---|---|---|---|---|\n{rows}\n\n"
        f"| Pair | step default | step refined | solver delta | solver verdict | R3 verdict |\n|---|---|---|---|---|---|\n{pairs}\n"
    )
    return records / f"{stem}.json", rec
