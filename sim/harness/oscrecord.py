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

import datetime as dt
import hashlib
import json
import re
import shutil
from pathlib import Path

from .corners import PvtPoint
from .trim import TrimSweep, NonMonotoneTrim, calibrate, check_monotonicity

#: Proposed target numbers the record compares against (spec Section 4,
#: Status: proposed): frequency and step bounds for the 16 MHz tier.
F_NOM_HZ = 16.0e6
R2_LO_HZ, R2_HI_HZ = 15.92e6, 16.08e6
R3_MAX_STEP_HZ = 80e3
R4_SPAN_LO_HZ, R4_SPAN_HI_HZ = 12.0e6, 20.64e6

_CODE_RE = re.compile(r"vt0=([\d.]+)_vt1=([\d.]+)_vt2=([\d.]+)_vt3=([\d.]+)_vt4=([\d.]+)_vt5=([\d.]+)_vt6=([\d.]+)_vt7=([\d.]+)")


def code_of(corner_id: str) -> int:
    """The trim code a unit's ``corner_id`` encodes in its eight trim sources."""
    found = _CODE_RE.search(corner_id)
    if not found:
        raise ValueError(f"{corner_id!r}: not a trim-code unit (expected vt0..vt7 in the id)")
    bits = [float(v) > 0.9 for v in found.groups()]
    return sum(bit << i for i, bit in enumerate(bits))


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
        value = next((m.get("value") for m in unit.get("measurements") or []
                      if str(m.get("name")).split(".")[-1] == "f_clk"), None)
        if isinstance(value, (int, float)) and value > 0:
            out[code_of(str(unit.get("corner_id")))] = float(value)
    return out


def judge(codes: dict[int, float], point: PvtPoint, *, full: bool, declared_direction: int = -1) -> dict:
    """The schematic-stage verdict on one corner's code sweep.

    ``full`` says whether every code ``0 .. 2**N - 1`` is present (a
    complete sweep is calibrated with :func:`harness.trim.calibrate`; a
    subset is only reported).  Direction: ``-1`` means frequency decreases
    with the code, as the design declares before any sweep.
    """
    ordered = sorted(codes)
    frequencies = [codes[k] for k in ordered]
    f_min, f_max = min(frequencies), max(frequencies)
    result: dict = {
        "corner_id": point.corner_id,
        "codes_measured": len(ordered),
        "full_sweep": full,
        "f_min_hz": f_min,
        "f_max_hz": f_max,
        "code_at_f_min": ordered[frequencies.index(f_min)],
        "code_at_f_max": ordered[frequencies.index(f_max)],
        "headroom_low_hz": F_NOM_HZ - R4_SPAN_LO_HZ - max(0.0, F_NOM_HZ - f_min - (F_NOM_HZ - R4_SPAN_LO_HZ)),
        "declared_direction": declared_direction,
        "comparisons": {},
    }
    steps = [b - a for a, b in zip(frequencies, frequencies[1:])]
    observed = -1 if all(s < 0 for s in steps) else (1 if all(s > 0 for s in steps) else 0)
    result["observed_direction"] = observed
    result["strictly_monotone"] = observed != 0
    result["max_abs_step_hz"] = max(abs(s) for s in steps) if steps else None
    comparisons = result["comparisons"]
    comparisons["R3_direction"] = observed == declared_direction
    comparisons["R3_step_le_80k"] = bool(steps) and result["max_abs_step_hz"] <= R3_MAX_STEP_HZ
    comparisons["R4_span_reaches_12.0_to_20.64_MHz"] = f_min <= R4_SPAN_LO_HZ and f_max >= R4_SPAN_HI_HZ
    comparisons["levels_0.1VDD_to_0.9VDD"] = None
    if full and len(ordered) == len(frequencies) and (len(ordered) & (len(ordered) - 1)) == 0:
        sweep = TrimSweep(point, tuple(frequencies))
        mono = check_monotonicity(sweep)
        result["strictly_monotone"] = mono.strict
        try:
            cal = calibrate(sweep, F_NOM_HZ, temp_c=point.temp_c, vdd=point.vdd)
        except NonMonotoneTrim as exc:
            result["calibration_error"] = str(exc)
            return result
        result["calibration"] = cal.as_dict()
        code_opt = cal.code
        result["code_opt"] = code_opt
        result["unused_codes_low_end"] = code_opt
        result["unused_codes_high_end"] = len(ordered) - 1 - code_opt
        comparisons["R4_interior_code"] = 0 < code_opt < len(ordered) - 1
        residual = abs(codes[code_opt] / F_NOM_HZ - 1)
        result["residual"] = residual
        comparisons["R5_within_0.5pct"] = residual <= 0.005
        comparisons["R2_15.92_to_16.08_MHz"] = R2_LO_HZ <= codes[code_opt] <= R2_HI_HZ
    return result


def record(report_path: Path, experiment_dir: Path, *, full: bool, point: PvtPoint,
           backend: str, claim: str, extra: dict | None = None) -> tuple[Path, dict]:
    """Write the append-only record for ``report_path`` under ``experiment_dir``.

    Returns ``(record stem, record)``; the record's JSON and Markdown land in
    ``records/`` and the report itself in ``runs/`` under the same stem.
    """
    report = json.loads(Path(report_path).read_text())
    units = report.get("corners", [])
    point_of = point
    codes = sweep_from_report(report)
    problems = [f"unit {u.get('corner_id')!r} is {u.get('status')!r}" for u in units if u.get("status") != "pass"]
    problems += [f"unit {u.get('corner_id')!r} carries no f_clk reading" for u in units
                 if not any(m.get("name") == "f_clk" and isinstance(m.get("value"), (int, float))
                            for m in u.get("measurements") or [])]
    verdict = judge(codes, point_of, full=full) if codes else {"comparisons": {}}
    levels = [m.get("value") for u in units for m in u.get("measurements") or [] if m.get("name") in ("voh", "vol")]
    voh = max((v for v in levels if v is not None and v > 0.9), default=None)
    vol = min((v for v in levels if v is not None and v <= 0.9), default=None)
    verdict.setdefault("comparisons", {})["levels_0.1VDD_to_0.9VDD"] = (
        None if voh is None or vol is None else (voh >= 0.9 * point.vdd and vol <= 0.1 * point.vdd)
    )
    verdict["voh_max_v"] = voh
    verdict["vol_min_v"] = vol
    ok = bool(codes) and not problems and all(v for v in verdict["comparisons"].values() if v is not None)
    status = "error" if not codes else ("pass" if ok else "fail")
    stem = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + hashlib.sha256(
        Path(report_path).read_bytes()).hexdigest()[:6]
    rec = {
        "record_id": stem,
        "stage": "schematic",
        "signoff": "none (spec/target-spec.md is Status: proposed; characterization only)",
        "claim": claim,
        "status": status,
        "backend": backend,
        "corner": point.corner_id,
        "report_problems": problems,
        "codes": {str(k): codes[k] for k in sorted(codes)},
        "judge": verdict,
        "environment": {k: (report.get("environment") or {}).get(k) for k in ("engine", "engine_version", "netlist_sha256", "remote")},
        **({"extra": extra} if extra else {}),
    }
    records = experiment_dir / "records"
    runs = experiment_dir / "runs"
    records.mkdir(parents=True, exist_ok=True)
    runs.mkdir(parents=True, exist_ok=True)
    (runs / stem).mkdir()
    shutil.copy2(report_path, (runs / stem) / "klt-report.json")
    (records / f"{stem}.json").write_text(json.dumps(rec, indent=2) + "\n")
    rows = "\n".join(f"| {k} | {codes[int(k)] / 1e6:.4f} |" for k in sorted(codes, key=int))
    comparisons = "\n".join(f"| {k} | {v} |" for k, v in verdict["comparisons"].items())
    (records / f"{stem}.md").write_text(
        f"# Oscillator code-sweep record {stem}\n\n"
        f"Schematic-stage characterization of design/rcosc.spice; it claims no spec-row signoff.\n\n"
        f"- Status: **{status}** ({backend})\n- Corner: `{point.corner_id}`\n- Units: {len(codes)} code(s)\n"
        f"- Declared trim direction: s = {verdict.get('declared_direction')} (observed {verdict.get('observed_direction')})\n"
        f"- Strictly monotone: {verdict.get('strictly_monotone')}; largest adjacent step: "
        f"{(verdict.get('max_abs_step_hz') or 0) / 1e3:.1f} kHz\n"
        f"- Span: {verdict.get('f_min_hz', 0) / 1e6:.3f} MHz (code {verdict.get('code_at_f_min')}) to "
        f"{verdict.get('f_max_hz', 0) / 1e6:.3f} MHz (code {verdict.get('code_at_f_max')})\n"
        f"- code_opt: {verdict.get('code_opt')}; residual {verdict.get('residual', 0) * 100:.3f} %; "
        f"unused codes {verdict.get('unused_codes_low_end')} / {verdict.get('unused_codes_high_end')}\n"
        f"- Levels: VOH max {voh} V, VOL min {vol} V\n\n"
        f"| Comparison (proposed target) | Holds |\n|---|---|\n{comparisons}\n\n"
        f"| Code | f (MHz) |\n|---|---|\n{rows}\n"
    )
    return records / f"{stem}.json", rec
