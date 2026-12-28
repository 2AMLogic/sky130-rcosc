"""The deck A corner-probe campaign over the joint corners, and its record.

BLOCK-SPECIFIC. Spec Section 6.1 accepts a composed ``(mos, r, c)`` corner
only after its include list has been compared with the pinned MOS template
and Appendix A deck A has been run on it and on its named references. This
module runs that campaign through ``klt sim`` -- the grid goes to the batch
fleet, not through :func:`runner.run_grid` -- in two steps:

- :func:`klt_sim.prepare` freezes the testbench, writes the composed library
  and the request into a scratch directory, and prints the ``klt sim``
  command to run;
- :func:`check` reads the report that command wrote, proves it ran this
  repository's composed library and the pinned PDK library, resolves all 45
  corners on the pinned PDK, judges the 21 composed corners and the NC-21
  control (:func:`joint_corners.evaluate_probes`), and writes an
  append-only record under ``sim/<experiment>/records/`` with the report,
  the library and every kept deck and log in its bundle under ``corners/``.

A record is written whatever the verdict, so a failed campaign is evidence
too; only a report that cannot be read, or a drifted local PDK, leaves none.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import shutil
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from . import toolchain as toolchain_mod
from .joint_corners import (
    COMPARISON_TOLERANCE_PCT,
    JOINT,
    JOINT_LIBRARY,
    NC21,
    PROBE_READINGS,
    bench_library_text,
    compose_library,
    evaluate_probes,
    library_sections,
    probe_references,
    section_paths,
)
from .klt_sim import executed_model_digests, read_report, report_problems, report_readings
from .pdk import Pdk
from .report import (
    RECORDS_DIR,
    environment,
    finalize_bundle,
    git_provenance,
    mark_incomplete,
    reserve_record_id,
)
from .testbench import Testbench

REPORT_COPY = "klt-report.json"
LIBRARY_COPY = "composed-library.pdk-relative.spice"
#: The composed corner NC-21 presents named ``lh`` as.
NC21_CONTROL = f"{NC21[1]}_{NC21[2]}_{NC21[3]}"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def resolve_corners(pdk: Pdk, bench_library: Path) -> list[dict]:
    """All 45 joint corners on the pinned PDK, in set order: the logical
    corner, the library file and section actually selected, the ordered
    include list (PDK-relative), whether the section exists, and any include
    that does not exist in the PDK.

    ``bench_library`` is the composed library in the form a deck runs
    (absolute includes); its includes are reported relative to the variant
    like the PDK's own.
    """
    pdk_sections = set(library_sections(pdk.model_lib.read_text()))
    bench_sections = set(library_sections(bench_library.read_text()))
    out: list[dict] = []
    for corner in JOINT.values():
        library = bench_library if corner.composed else pdk.model_lib
        found = corner.name in (bench_sections if corner.composed else pdk_sections)
        includes = section_paths(pdk, library, corner.name) if found else []
        missing = [
            rel
            for rel in includes
            if not (Path(rel) if Path(rel).is_absolute() else pdk.path / rel).is_file()
        ]
        out.append(
            {
                "corner": corner.name,
                "logical": list(corner.logical),
                "library": JOINT_LIBRARY.filename if corner.composed else pdk.model_lib_rel,
                "section": corner.name,
                "section_found": found,
                "composed": corner.composed,
                "includes": includes,
                "missing_includes": missing,
            }
        )
    return out


def engine_banner(report: Mapping) -> str:
    """The ngspice version line a report's engine build recorded, else its
    bare ``engine_version`` as ``ngspice-<version>``; ``""`` when neither."""
    env = report.get("environment") or {}
    build = env.get("engine_build")
    banner = str(build.get("version_banner") or "") if isinstance(build, Mapping) else ""
    for line in banner.splitlines():
        if "ngspice-" in line:
            return line.strip().lstrip("* ").strip()
    version = str(env.get("engine_version") or "")
    return f"ngspice-{version}" if version else ""


def _remote_summary(remote) -> dict | None:
    if not isinstance(remote, Mapping):
        return None
    keep = (
        "job_id",
        "region",
        "launched_at",
        "capacity",
        "capacity_wait",
        "job_ceiling",
        "runner_klt_version",
        "unfinished_shards",
    )
    return {key: remote[key] for key in keep if key in remote}


def provenance_problems(
    report: Mapping, pdk: Pdk, bench_library_text: str
) -> tuple[list[str], dict]:
    """Why the report's run is not this repository's pinned one, and the
    provenance a record keeps from it.

    The report must name the pinned PDK revision and have executed both the
    pinned model library and this repository's composed library -- by the
    source digest of the staged files on ``batch``, by the resolved
    per-section library digest on a local run -- and, when it asserted a PDK
    revision, the worker's stamp must not have disagreed.
    """
    env = report.get("environment") or {}
    provenance = report.get("provenance") or {}
    problems: list[str] = []
    reported_pdk = str((provenance.get("pdk") or {}).get("version") or "")
    if reported_pdk != pdk.version:
        problems.append(f"report ran PDK {reported_pdk!r}; the pinned install is {pdk.version!r}")
    model_lib = _sha256(pdk.model_lib.read_bytes())
    bench = _sha256(bench_library_text.encode("utf-8"))
    digests = executed_model_digests(report)
    section_libs = digests.get("corner_section_libs", [])
    if model_lib not in digests.get("models.lib", []) and model_lib not in section_libs:
        problems.append("the report did not execute the pinned PDK model library")
    staged_bench = [
        digest
        for field, values in digests.items()
        if field.startswith("corners.process[")
        for digest in values
    ]
    if bench not in staged_bench and bench not in section_libs:
        problems.append(
            "the report did not execute this repository's composed library "
            f"({JOINT_LIBRARY.filename})"
        )
    comparison = env.get("pdk_revision_comparison")
    if isinstance(comparison, Mapping) and comparison.get("status") == "mismatch":
        problems.append(f"worker PDK stamp differs from the asserted revision: {comparison}")
    summary = {
        "klt_version": provenance.get("klt_version"),
        "backend": env.get("backend"),
        "remote": _remote_summary(env.get("remote")),
        "reported_pdk_version": reported_pdk,
        "engine_banner": engine_banner(report),
        "pdk_revision_comparison": comparison,
        "models_lib_sha256": model_lib,
        "composed_library_sha256": bench,
        "executed_model_digests": digests,
    }
    return problems, summary


def redact_home(text: str) -> str:
    """``text`` with the user's home directory replaced by the literal
    ``$HOME``."""
    home = str(Path.home())
    return text.replace(home + "/", "$HOME/").replace(json.dumps(home)[1:-1], "$HOME")


def retain_report(report_path: Path, target: Path, *, staging_dir: Path | None = None) -> bool:
    """Copy the report into the bundle from disk, redacted as
    :func:`retain_bytes` keeps the bytes a record read; returns whether
    anything was replaced. The raw report stays in place."""
    return retain_bytes(report_path.read_bytes(), target, staging_dir=staging_dir)


def retain_bytes(raw: bytes, target: Path, *, staging_dir: Path | None = None) -> bool:
    """Keep the report ``raw``, the bytes it was read as, in ``target`` with
    its home directory redacted (:func:`redact_home`); returns whether
    anything was replaced.

    ``klt sim --portable-paths`` keeps the client's binary path out of a
    batch report but not a local one, and a committed report must not name
    the machine it ran on. A supplied staging directory is replaced by
    ``$REQUEST_DIR`` in local artifact paths.
    """
    text = raw.decode("utf-8")
    portable = text
    if staging_dir is not None:
        portable = text.replace(str(staging_dir.resolve()) + "/", "$REQUEST_DIR/")
    redacted = redact_home(portable)
    target.write_text(redacted)
    return redacted != text


def report_diagnostics(report: Mapping) -> list[dict]:
    """The report's top-level ``diagnostics[]`` as the record keeps it: every
    entry in full, with the home directory redacted as the retained report
    has it; ``[]`` when the block is absent, ``null``, empty or not a list.

    Advisory: ``klt sim`` writes the block only when it has something to
    report, and nothing in it enters ``problems`` or changes ``status``.
    """
    block = report.get("diagnostics")
    if not isinstance(block, list):
        return []
    return json.loads(redact_home(json.dumps(block, ensure_ascii=False)))


def diagnostic_fields(entry: Mapping) -> tuple[str, str, str]:
    """``(severity, code, message)`` of a report diagnostic, each as text."""
    return (
        str(entry.get("severity") or ""),
        str(entry.get("code") or ""),
        str(entry.get("message") or ""),
    )


def copy_artifacts(report: Mapping, bundle: Path) -> list[dict]:
    """Copy every kept deck and engine log the report points at into ``bundle``."""
    copied: list[dict] = []
    for corner in report.get("corners", []):
        name = str(corner.get("process"))
        artifacts = corner.get("artifacts") or {}
        for kind, suffix in (("deck", ".cir"), ("log", ".log")):
            source = artifacts.get(kind)
            if not source or not Path(source).is_file():
                continue
            target = bundle / f"{name}{suffix}"
            shutil.copyfile(source, target)
            copied.append({"corner": name, "kind": kind, "file": target.name})
    return copied


def render_markdown(record: dict) -> str:
    """The human-readable record; ``<record-id>.json`` beside it holds every
    include list, reading and report diagnostic in full."""
    status = record["status"]
    env = record["environment"]
    klt = record["klt"]
    toolchain = env.get("toolchain") or {}
    backend = (klt.get("backend") or {}).get("resolved")
    lines = [
        f"# {record['record_id']}",
        "",
        f"**Status**: {status}",
        f"**Experiment**: {record['experiment']}",
        f"**Written (UTC)**: {record['written_utc']}",
        "",
        f"**Claim**: {record['claim'] or '(none stated)'}",
        "",
        "## Provenance",
        "",
        f"- Run through `klt sim` (klt {klt.get('klt_version')}, backend {backend}); "
        f"the report is kept as `{REPORT_COPY}` in the bundle"
        + (
            " with home-directory paths replaced by `$HOME`"
            if record.get("report_redacted")
            else ""
        ),
        f"- ngspice: {env['ngspice']}",
        f"- PDK: {env['pdk'].get('name')} {env['pdk'].get('variant')} "
        f"({env['pdk'].get('version')}, via {env['pdk'].get('discovered_via')})",
        f"- PDK model library `{record['pdk_model_lib']}`, sha256 `{klt['models_lib_sha256']}`",
        f"- Composed library `{JOINT_LIBRARY.filename}`, sha256 `{klt['composed_library_sha256']}` "
        f"(PDK-relative form kept as `{LIBRARY_COPY}`)",
        f"- git: {env['git'].get('short')} on {env['git'].get('branch')}"
        + (" (dirty)" if env["git"].get("dirty") else ""),
    ]
    if toolchain.get("pinned"):
        lines.append(
            f"- Toolchain pins: **{'satisfied' if toolchain.get('conforms') else 'DRIFTED'}**"
        )
    lines.append("")
    if not record.get("complete", True):
        lines += [
            f"**Partial selection** (`{' '.join(record['selection'])}`): "
            f"{len(record['composed'])} of 21 composed corners judged. This is not the "
            "Section 6.1 campaign, which judges all 21.",
            "",
        ]
    if record["problems"]:
        lines += ["## Problems", "", *[f"- {problem}" for problem in record["problems"]], ""]
    advisories = [
        fields
        for fields in map(diagnostic_fields, record.get("diagnostics") or [])
        if fields[0] != "info"
    ]
    if advisories:
        lines += [
            "## Advisories",
            "",
            "The report's non-`info` `diagnostics[]`, as `klt sim` wrote them. They are "
            "carried for the record and do not enter the verdict; every entry, `info` "
            "included, is in the JSON.",
            "",
            *[f"- `{severity}` `{code}`: {message}" for severity, code, message in advisories],
            "",
        ]

    corners = record["corners"]
    unresolved = [c for c in corners if not c["section_found"] or c["missing_includes"]]
    lines += [
        "## Corner resolution",
        "",
        (
            f"All {len(corners)} corners resolve on the pinned PDK: every library section "
            "found and every include present."
            if not unresolved
            else f"**{len(unresolved)} of {len(corners)} corners do not resolve**: "
            + ", ".join(c["corner"] for c in unresolved)
        ),
        "",
        f"- Named, read from `{record['pdk_model_lib']}`: "
        + ", ".join(c["corner"] for c in corners if not c["composed"]),
        f"- Composed, read from `{JOINT_LIBRARY.filename}`: "
        + ", ".join(c["corner"] for c in corners if c["composed"]),
        f"- The per-corner ordered include lists and every reading are in "
        f"`{record['record_id']}.json`.",
        "",
        "## Composed corners",
        "",
        "Six deck A comparisons each against their named references "
        f"(tolerance {record['tolerance_pct']} % of the reference):",
        "",
        "| Corner | (mos, r, c) | Template | Substitutions | Include check | Max abs diff | Verdict |",
        "|---|---|---|---|---|---|---|",
    ]
    for corner in record["composed"]:
        subs = ", ".join(s["to"].rsplit("/", 1)[-1] for s in corner["substitutions"])
        worst = max(abs(c["difference_pct"]) for c in corner["comparisons"])
        include_ok = "ok" if not corner["include_problems"] else "**FAILED**"
        lines.append(
            f"| `{corner['corner']}` | ({', '.join(corner['logical'])}) | `{corner['template']}` "
            f"| {subs} | {include_ok} | {worst:.3e} % | "
            f"{'pass' if corner['passed'] else '**FAIL**'} |"
        )
    nc21 = record["nc21"]
    if nc21:
        lines += [
            "",
            "## NC-21 (wrong MOS, correct passives)",
            "",
            f"Named `{nc21['presented']}` presented as ({', '.join(nc21['as'])}):",
            "",
            "- four passive readings agree with the references: "
            + ("yes" if nc21["passives_agree"] else "**no**"),
            "- include check rejects on the FET parameters and both MOS corner paths: "
            + ("yes" if nc21["include_check_rejects"] else "**no**"),
            "- MOS current pair rejects: " + ("yes" if nc21["current_pair_rejects"] else "**no**"),
            f"- substitution rejected: {'yes' if nc21['rejected'] else '**no**'}; control "
            + ("passed" if nc21["control_passed"] else "**FAILED**"),
            "",
            *[f"    - {problem}" for problem in nc21["include_problems"]],
        ]
    lines += ["", "## Result", ""]
    if status == "error":
        lines.append(
            "**ERROR** — the report is incomplete or does not match this repository; "
            "no pass is claimed."
        )
    elif status == "pass" and record.get("complete", True):
        lines.append(
            f"**PASS** — all {len(record['composed'])} composed corners pass the include check "
            "and all six probe comparisons; NC-21 is rejected as specified."
        )
    elif status == "pass":
        lines.append(
            f"**PASS (partial)** — the {len(record['composed'])} judged composed corner(s) pass "
            "the include check and all six probe comparisons, and NC-21 is rejected as specified; "
            f"{21 - len(record['composed'])} composed corner(s) are not judged by this record."
        )
    else:
        lines.append("**FAIL** — see above.")
    lines += [
        "",
        "## Raw evidence",
        "",
        f"Bundle `corners/{record['record_id']}/` under `sim/{record['experiment']}/`: "
        f"`{REPORT_COPY}`, `{LIBRARY_COPY}`, and per corner a kept deck (`<corner>.cir`) "
        "and engine log (`<corner>.log`) when the run kept them.",
        "",
    ]
    return "\n".join(lines)


def probe_matrix(selection: Sequence[str] | None) -> tuple[list[str], list[str]]:
    """``(selected, required)`` corner names: what a selection judges, and
    the corners the report must hold for that -- the selection, the named
    references of each selected composed corner, and (whenever one is
    selected) the NC-21 sections. ``None`` selects all 45."""
    if selection is None:
        return list(JOINT), list(JOINT)
    unknown = [name for name in selection if name not in JOINT]
    if unknown:
        raise ValueError(f"unknown joint corner(s): {', '.join(map(str, unknown))}")
    names = list(dict.fromkeys(selection))
    required = set(names)
    if any(JOINT[name].composed for name in names):
        required.add(NC21[0])
        required.update(probe_references(JOINT[NC21_CONTROL]).values())
    for name in names:
        if JOINT[name].composed:
            required.update(probe_references(JOINT[name]).values())
    return names, [name for name in JOINT if name in required]


def _write_exclusive(path: Path, text: str) -> None:
    with open(path, "x", encoding="utf-8") as fh:
        fh.write(text)


def check(
    tb: Testbench,
    pdk: Pdk,
    report_path: Path,
    *,
    repo_root: Path,
    allow_toolchain_drift: bool = False,
    out=None,
    selection: Sequence[str] | None = None,
) -> tuple[int, str]:
    """Judge the probe report at ``report_path`` and write its record.

    Returns ``(exit code, message)``; 0 only for a ``pass`` record. The
    toolchain pins are checked without a local ngspice -- the simulator ran
    in the report -- so the PDK pin is held to the local install and the
    ngspice floor to the report's engine. The report's own ``diagnostics[]``
    are carried into the record as advisories, whatever their severity.
    Diagnostics of the check go to ``out``.

    ``selection`` narrows what is judged to the named corners (all 45 by
    default); the report must then hold exactly those, the named references
    of every selected composed corner and the NC-21 sections. The record
    says ``complete: false`` for a selection, so a partial pass is never
    read as the Section 6.1 campaign.
    """
    out = sys.stderr if out is None else out
    names, required = probe_matrix(selection)
    composed_selection = (
        None if selection is None else [name for name in names if JOINT[name].composed]
    )
    report = read_report(report_path).body
    banner = engine_banner(report)
    pins = toolchain_mod.load_pins()
    drifts = toolchain_mod.check(pdk.version, banner, sys.version.split()[0], pins)
    pdk_drift = [drift for drift in drifts if drift.tool == "pdk"]
    if pdk_drift and not allow_toolchain_drift:
        for line in toolchain_mod.format_drifts(pdk_drift).splitlines():
            print(line, file=out)
        return 3, "toolchain drift"
    tc_summary = toolchain_mod.summary(drifts, pins, allowed=allow_toolchain_drift)

    bench_text = bench_library_text(pdk)
    provenance, klt = provenance_problems(report, pdk, bench_text)
    report_issues = report_problems(report, {name: PROBE_READINGS for name in required})
    problems = report_issues + provenance
    if not allow_toolchain_drift:
        problems += [f"toolchain drift: {drift}" for drift in drifts if drift.tool != "pdk"]

    with tempfile.TemporaryDirectory() as tmp:
        run_library = Path(tmp) / JOINT_LIBRARY.filename
        run_library.write_text(bench_text)
        resolution = resolve_corners(pdk, run_library)
        for corner in resolution:
            if not corner["section_found"]:
                problems.append(f"corner {corner['corner']!r}: section not found in its library")
            for rel in corner["missing_includes"]:
                problems.append(
                    f"corner {corner['corner']!r}: include {rel} does not exist in the PDK"
                )
        readings = report_readings(report)
        judged = not report_issues and all(corner["section_found"] for corner in resolution)
        verdict = (
            evaluate_probes(readings, pdk, run_library, composed_selection)
            if judged
            else {"composed": [], "nc21": {}, "passed": False}
        )
    status = "error" if problems else "pass" if verdict["passed"] else "fail"
    complete = set(names) == set(JOINT)

    when = _dt.datetime.now(_dt.timezone.utc)
    git = git_provenance(repo_root)
    record_id, bundle = reserve_record_id(repo_root, tb.experiment_dir, when, git)
    try:
        (bundle / LIBRARY_COPY).write_text(compose_library(pdk))
        redacted = retain_report(report_path, bundle / REPORT_COPY)
        copied = copy_artifacts(report, bundle)
        env = environment(pdk, banner or "unknown", repo_root, git, tc_summary)
        env["pdk"].pop("path", None)
        record = {
            "record_id": record_id,
            "experiment": tb.experiment,
            "status": status,
            "written_utc": when.isoformat(),
            "claim": tb.claim,
            "selection": names,
            "complete": complete,
            "report_redacted": redacted,
            "tolerance_pct": COMPARISON_TOLERANCE_PCT,
            "problems": problems,
            "diagnostics": report_diagnostics(report),
            "pdk_model_lib": pdk.model_lib_rel,
            "klt": klt,
            "environment": env,
            "corners": resolution,
            "readings": readings,
            "composed": verdict["composed"],
            "nc21": verdict["nc21"],
            "passed": verdict["passed"],
            "artifacts_copied": copied,
        }
        records_dir = tb.experiment_dir / RECORDS_DIR
        records_dir.mkdir(parents=True, exist_ok=True)
        _write_exclusive(
            records_dir / f"{record_id}.json", json.dumps(record, indent=2, sort_keys=True) + "\n"
        )
        _write_exclusive(records_dir / f"{record_id}.md", render_markdown(record))
    except BaseException as exc:
        mark_incomplete(bundle, f"probe check aborted: {type(exc).__name__}: {exc}")
        raise
    finalize_bundle(bundle)
    rejected = (verdict["nc21"] or {}).get("rejected")
    scope = (
        ""
        if complete
        else f" (partial: {len(selection) if selection else 0} of 45 corners selected)"
    )
    message = (
        f"{status.upper()}{scope}: record {record_id}; "
        f"{sum(c['passed'] for c in verdict['composed'])} of {len(verdict['composed'])} "
        "composed corners pass the include check and all six comparisons; NC-21 "
        f"{'rejected' if rejected else 'NOT rejected'}"
    )
    print(message)
    print(f"record: {tb.experiment_dir / RECORDS_DIR / (record_id + '.md')}")
    print(f"raw evidence: {bundle}")
    for problem in problems:
        print(f"  - {problem}", file=out)
    return (0 if status == "pass" else 1), message
