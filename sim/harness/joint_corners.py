"""The 45 joint (MOS, R, C) process corners of spec Section 6.1 on sky130A.

BLOCK-SPECIFIC. A process corner is ``p = (mos, r, c)``: ``mos`` from
``tt``/``ss``/``ff``/``sf``/``fs`` and ``r`` and ``c`` independently from
``min``/``nom``/``max``. The pinned ``libs.tech/combined/sky130.lib.spice``
names 24 of the 45 corners with its own ``.lib`` sections. The other 21
have no section there: 20 with exactly one nominal passive axis, and
``(sf, min, max)``, whose ``sf_lh`` the library's header lists but does not
define. This module

- registers all 45 as the ``"joint"`` corner set (:data:`JOINT`,
  :func:`register_joint_corners`); a composed corner reads a bench-local
  library the harness writes at run time (:data:`JOINT_LIBRARY`);
- composes that library from the PDK's own sections with exactly the
  Section 6.1 substitutions (:func:`compose_library`), every include
  resolved against the pinned ``libs.tech/combined/``;
- checks a composition against its MOS template -- only the R, C and
  legacy ``rescap`` substitutions may differ (:func:`expected_includes`,
  :func:`include_problems`); and
- judges the Appendix A deck A probe readings of a composed corner against
  their named references within 0.1 % (:func:`compare_probes`), together
  with the NC-21 control -- named ``lh`` presented as ``(sf, min, max)`` --
  whose passive readings agree but whose TT include paths and MOS current
  pair must reject it (:data:`NC21`, :func:`evaluate_probes`).
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from .corners import (
    CORNERS,
    CORNER_SETS,
    CornerLibrary,
    register_corner,
    register_corner_set,
)
from .pdk import Pdk

MOS_SECTIONS: tuple[str, ...] = ("tt", "ss", "ff", "sf", "fs")
PASSIVE_AXES: tuple[str, ...] = ("min", "nom", "max")
JOINT_SET = "joint"

_SUFFIX = {"min": "low", "nom": "nom", "max": "high"}
_LETTER = {"min": "l", "max": "h"}
_COMPOSED_AXES = tuple(
    (r, c) for r in PASSIVE_AXES for c in PASSIVE_AXES if (r, c) != ("nom", "nom")
)

#: Section 6.1 comparison tolerance on the deck A probes, percent of the reference.
COMPARISON_TOLERANCE_PCT = 0.1

#: File name of the bench-local library holding the composed sections.
LIBRARY_FILENAME = "sky130_joint.lib.spice"

#: NC-21: the named section, then the logical corner it is presented as.
NC21 = ("lh", "sf", "min", "max")

#: The deck A readings (Appendix A): two resistances, two capacitances, and
#: the NMOS and PMOS drain-current magnitudes.
RESISTANCE_READINGS: tuple[str, ...] = ("rx", "ru")
CAPACITANCE_READINGS: tuple[str, ...] = ("cx1", "cx2")
CURRENT_READINGS: tuple[str, ...] = ("idn", "idp")
PROBE_READINGS: tuple[str, ...] = RESISTANCE_READINGS + CAPACITANCE_READINGS + CURRENT_READINGS

_RES_PARAMETERS = "continuous/parameters_res_nom.spice"
_CAP_PARAMETERS = "continuous/parameters_cap_nom.spice"
_LEGACY_RESCAP = "rescap/res_typical__cap_typical"


def _check_axes(r: str, c: str) -> None:
    for axis, value in (("r", r), ("c", c)):
        if value not in PASSIVE_AXES:
            raise ValueError(f"{axis} axis {value!r} is not one of {PASSIVE_AXES!r}")


def named_section(mos: str, r: str, c: str) -> str | None:
    """The PDK library's own section for ``(mos, r, c)``, or ``None`` when
    the corner has to be composed.

    Both passives nominal is the MOS name alone. Both at extremes is the
    letter pair for ``tt`` and ``<mos>_<pair>`` otherwise -- except
    ``(sf, min, max)``, which has no ``sf_lh`` section at the Section 2 pin.
    Exactly one nominal axis is never named.
    """
    if mos not in MOS_SECTIONS:
        raise ValueError(f"mos axis {mos!r} is not one of {MOS_SECTIONS!r}")
    _check_axes(r, c)
    if r == "nom" and c == "nom":
        return mos
    if "nom" in (r, c) or (mos, r, c) == NC21[1:]:
        return None
    pair = f"{_LETTER[r]}{_LETTER[c]}"
    return pair if mos == "tt" else f"{mos}_{pair}"


@dataclass(frozen=True)
class JointCorner:
    """One of the 45 logical corners and how its models are selected."""

    mos: str
    r: str
    c: str

    @property
    def name(self) -> str:
        """Corner name, which is also the library section name: the PDK's
        own for a named corner, ``<mos>_<r>_<c>`` for a composed one."""
        named = named_section(self.mos, self.r, self.c)
        return named if named is not None else f"{self.mos}_{self.r}_{self.c}"

    @property
    def composed(self) -> bool:
        return named_section(self.mos, self.r, self.c) is None

    @property
    def logical(self) -> tuple[str, str, str]:
        return (self.mos, self.r, self.c)

    @property
    def template(self) -> str:
        """The nominal-passive MOS section a composition copies, and is
        checked against."""
        return self.mos

    @property
    def description(self) -> str:
        return f"({self.mos}, {self.r}, {self.c})" + (", composed" if self.composed else "")


#: The 45 joint corners by name, MOS-major in the order the axes are declared.
JOINT: dict[str, JointCorner] = {
    corner.name: corner
    for corner in (
        JointCorner(mos, r, c) for mos in MOS_SECTIONS for r in PASSIVE_AXES for c in PASSIVE_AXES
    )
}


def _is(word: str, *spellings: str) -> bool:
    """Does directive ``word`` start with one of ``spellings``, the prefix
    rule ngspice's front end applies, case-insensitively?"""
    return word.lower().startswith(spellings)


def library_sections(text: str) -> dict[str, list[str]]:
    """Every ``.lib <name>`` ... ``.endl`` block of a library file, by
    section name, as the lines between the two directives (comments and
    blank lines kept, trailing whitespace dropped).

    A section defined twice, a ``.endl`` that names another section and a
    section left open are each a ``ValueError`` naming the line or section:
    ngspice would read such a file silently and pick a definition itself.
    """
    sections: dict[str, list[str]] = {}
    name: str | None = None
    body: list[str] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        fields = raw.split()
        if name is None:
            if fields and _is(fields[0], ".lib") and len(fields) == 2:
                name, body = fields[1], []
            continue
        if fields and _is(fields[0], ".endl"):
            if len(fields) > 1 and fields[1] != name:
                raise ValueError(f"line {lineno}: .endl {fields[1]} closes section {name!r}")
            if name in sections:
                raise ValueError(f"library section {name!r} is defined twice")
            sections[name] = body
            name, body = None, []
        else:
            body.append(raw.rstrip())
    if name is not None:
        raise ValueError(f"library section {name!r} is not closed with .endl")
    return sections


def _include_fields(line: str) -> list[str] | None:
    """The fields of ``line`` when it is an ``.include``/``.inc`` or a
    file-bearing ``.lib <file> <section>`` directive -- a directive whose
    first field after the keyword names a file -- else ``None``."""
    fields = line.split()
    if not fields:
        return None
    if _is(fields[0], ".include", ".inc"):
        return fields
    if _is(fields[0], ".lib") and len(fields) >= 3:
        return fields
    return None


def _target(field: str) -> str:
    return field.strip("\"'")


def section_includes(body: Sequence[str], *, base: Path, variant: Path) -> list[str]:
    """Every file ``body`` includes, in order.

    A relative target resolves against ``base`` -- the directory of the
    library file holding ``body``, which is ngspice's own rule -- and the
    result is written relative to ``variant`` (the PDK variant directory)
    when it lies under it, as an absolute path otherwise. An include that
    names no file is a ``ValueError``.
    """
    out: list[str] = []
    root = Path(os.path.normpath(variant))
    for lineno, line in enumerate(body, start=1):
        fields = _include_fields(line)
        if fields is None:
            continue
        if len(fields) < 2 or not _target(fields[1]):
            raise ValueError(f"line {lineno}: {fields[0]} names no file")
        target = Path(_target(fields[1]))
        path = Path(os.path.normpath(target if target.is_absolute() else base / target))
        try:
            out.append(path.relative_to(root).as_posix())
        except ValueError:
            out.append(str(path))
    return out


def combined_dir(pdk: Pdk) -> Path:
    """The directory the PDK library's own includes resolve against."""
    return pdk.model_lib.parent


def combined_rel(pdk: Pdk) -> str:
    """That directory, relative to the PDK variant directory (POSIX form)."""
    return Path(pdk.model_lib_rel).parent.as_posix()


def _section_body(library: Path, section: str) -> list[str]:
    sections = library_sections(library.read_text())
    try:
        return sections[section]
    except KeyError:
        known = ", ".join(sorted(sections))
        raise ValueError(f"{library}: no .lib section {section!r} (has: {known})") from None


def section_paths(pdk: Pdk, library: Path, section: str) -> list[str]:
    """The ordered include list of ``section`` of ``library``, PDK-relative
    (see :func:`section_includes`)."""
    return section_includes(_section_body(library, section), base=library.parent, variant=pdk.path)


def substitute(rel: str, r: str, c: str) -> str:
    """The Section 6.1 substitution for one template include, ``rel`` being
    written as the PDK library writes it: relative to ``libs.tech/combined/``.

    The resistor and capacitor parameter files follow their own axis. The
    two legacy ``rescap`` files follow both, and only when both axes are at
    extremes: with one nominal axis the PDK supplies no legacy pair, so the
    template's typical pair stays. Everything else is returned unchanged.
    """
    _check_axes(r, c)
    if (r, c) not in _COMPOSED_AXES:
        raise ValueError(f"(r, c) = {(r, c)!r} is a named corner; nothing to compose")
    if rel == _RES_PARAMETERS:
        return f"continuous/parameters_res_{_SUFFIX[r]}.spice"
    if rel == _CAP_PARAMETERS:
        return f"continuous/parameters_cap_{_SUFFIX[c]}.spice"
    if r != "nom" and c != "nom" and rel.startswith(_LEGACY_RESCAP):
        return f"rescap/res_{_SUFFIX[r]}__cap_{_SUFFIX[c]}{rel[len(_LEGACY_RESCAP) :]}"
    return rel


def expected_includes(template: Sequence[str], r: str, c: str, combined: str) -> list[str]:
    """What a correct composition of ``(mos, r, c)`` includes, in order:
    the MOS template's list with :func:`substitute` applied to each entry.

    ``template`` is PDK-variant-relative, as :func:`section_paths` returns
    it, and ``combined`` is the library directory's own path under the
    variant (:func:`combined_rel`); an entry outside that directory cannot
    be one of the substituted files and is carried over unchanged.
    """
    out: list[str] = []
    for rel in template:
        if rel.startswith(combined + "/"):
            rel = f"{combined}/{substitute(rel[len(combined) + 1 :], r, c)}"
        out.append(rel)
    return out


def include_differences(
    expected: Sequence[str], actual: Sequence[str]
) -> list[tuple[int, str | None, str | None]]:
    """``(index, expected, found)`` for every position at which two include
    lists differ, a missing or an extra entry included."""
    out: list[tuple[int, str | None, str | None]] = []
    for index in range(max(len(expected), len(actual))):
        want = expected[index] if index < len(expected) else None
        got = actual[index] if index < len(actual) else None
        if want != got:
            out.append((index, want, got))
    return out


def _describe(differences: Sequence[tuple[int, str | None, str | None]]) -> list[str]:
    return [
        f"include[{index}]: expected {want!r}, found {got!r}" for index, want, got in differences
    ]


def include_problems(
    pdk: Pdk,
    presented_library: Path,
    presented_section: str,
    mos: str,
    r: str,
    c: str,
) -> list[str]:
    """Why ``presented_section`` of ``presented_library`` is not a correct
    composition of ``(mos, r, c)``; empty when it is.

    The section's resolved include list must equal
    :func:`expected_includes` of its MOS template -- the nominal-passive
    section ``mos`` of the PDK's own library -- entry for entry and in
    order, so the FET parameters, the shared models and both MOS corner
    paths are verified as well as the substitutions. Each problem names the
    include's position, what was expected and what was found.
    """
    return _describe(
        include_differences(
            expected_includes(section_paths(pdk, pdk.model_lib, mos), r, c, combined_rel(pdk)),
            section_paths(pdk, presented_library, presented_section),
        )
    )


def _classify(pdk: Pdk, rel: str) -> str:
    """Which part of a corner a PDK-relative include belongs to."""
    prefix = combined_rel(pdk) + "/"
    local = rel[len(prefix) :] if rel.startswith(prefix) else rel
    if re.fullmatch(r"continuous/parameters_fet_\w+\.spice", local):
        return "fet parameters"
    if re.fullmatch(r"corners/\w+\.spice", local) or re.fullmatch(
        r"corners/\w+/specialized_cells\.spice", local
    ):
        return "mos corner path"
    if local.startswith("continuous/parameters_res_"):
        return "resistor parameters"
    if local.startswith("continuous/parameters_cap_"):
        return "capacitor parameters"
    if local.startswith("rescap/"):
        return "rescap"
    return "shared models" if local.startswith("continuous/models_") else "other"


def substitutions(pdk: Pdk, mos: str, r: str, c: str) -> list[dict]:
    """The includes a composition of ``(mos, r, c)`` changes relative to its
    MOS template, in order: ``index``, ``from``, ``to`` and ``kind``."""
    template = section_paths(pdk, pdk.model_lib, mos)
    out: list[dict] = []
    for index, (before, after) in enumerate(
        zip(template, expected_includes(template, r, c, combined_rel(pdk)))
    ):
        if before != after:
            out.append({"index": index, "from": before, "to": after, "kind": _classify(pdk, after)})
    return out


def _rewrite(line: str, r: str, c: str, root: Path | None) -> str:
    """``line`` with its include target substituted and, when ``root`` is
    given, made absolute under it. Other lines are returned as they are."""
    fields = _include_fields(line)
    if fields is None:
        return line
    fields[1] = (
        str(root / substitute(_target(fields[1]), r, c))
        if root is not None
        else substitute(_target(fields[1]), r, c)
    )
    return " ".join(fields)


def compose_library(pdk: Pdk, root: Path | None = None) -> str:
    """Text of the bench-local library holding every composed corner's section.

    Each section is the body of its MOS's nominal-passive section with the
    Section 6.1 substitutions applied (:func:`substitute`). Its include
    targets are written under ``root`` when given -- the harness passes the
    PDK's ``libs.tech/combined`` directory, so the file is self-contained
    wherever it is written -- and stay relative to that directory when it is
    not, the form a record keeps. A template that is not a nominal-passive
    MOS section is refused: the recipe would silently compose from the wrong
    body.
    """
    sections = library_sections(pdk.model_lib.read_text())
    lines = [
        f"* {LIBRARY_FILENAME} -- GENERATED by sim/harness/joint_corners.py; do not edit.",
        f"* Composed from {pdk.model_lib_rel} of {pdk.name} {pdk.variant} ({pdk.version})",
        "* per spec/target-spec.md Section 6.1: each section is the nominal-passive",
        "* section of its MOS with the resistor, capacitor and legacy rescap",
        "* substitutions applied.",
    ]
    combined = combined_rel(pdk)
    required = [
        f"{combined}/{rel}"
        for rel in (
            _RES_PARAMETERS,
            _CAP_PARAMETERS,
            _LEGACY_RESCAP + ".spice",
            _LEGACY_RESCAP + "__lin.spice",
        )
    ]
    for corner in JOINT.values():
        if not corner.composed:
            continue
        try:
            body = sections[corner.template]
        except KeyError:
            raise ValueError(
                f"{pdk.model_lib}: no .lib section {corner.template!r} to compose "
                f"{corner.name} from"
            ) from None
        included = section_includes(body, base=pdk.model_lib.parent, variant=pdk.path)
        missing = [rel for rel in required if rel not in included]
        if missing:
            raise ValueError(
                f"{pdk.model_lib}: section {corner.template!r} is not a nominal-passive MOS "
                f"section (it does not include {', '.join(missing)})"
            )
        lines += [
            "",
            f"* {corner.name}: ({corner.mos}, {corner.r}, {corner.c}) composed from "
            f"the {corner.template} section",
            f".lib {corner.name}",
            *(_rewrite(line, corner.r, corner.c, root) for line in body),
            f".endl {corner.name}",
        ]
    return "\n".join(lines) + "\n"


def bench_library_text(pdk: Pdk) -> str:
    """:func:`compose_library` in the form a deck runs: every include absolute."""
    return compose_library(pdk, root=combined_dir(pdk))


#: The bench-local library the 21 composed corners read
#: (:class:`~corners.CornerLibrary`).
JOINT_LIBRARY = CornerLibrary(LIBRARY_FILENAME, bench_library_text)


def register_joint_corners() -> None:
    """Register the 45 joint corners and the ``"joint"`` corner set.

    Idempotent. The five MOS-only corners are the generic core's own
    entries and are left as they are; the other 19 named corners and the 21
    composed ones are added, the latter reading :data:`JOINT_LIBRARY`.
    """
    if JOINT_SET in CORNER_SETS:
        return
    names: list[str] = []
    for corner in JOINT.values():
        names.append(corner.name)
        if corner.name in CORNERS:
            continue
        libraries = (JOINT_LIBRARY,) if corner.composed else ()
        register_corner(corner.name, (corner.name,), corner.description, libraries=libraries)
    register_corner_set(JOINT_SET, tuple(names))


register_joint_corners()


def probe_references(corner: JointCorner) -> dict[str, str]:
    """The named section each deck A reading of ``corner`` is compared with
    (Section 6.1): both resistances with ``(mos, r, r)``, both capacitances
    with ``(mos, c, c)``, and both drain currents with the nominal-passive
    ``mos`` section."""
    resistance = named_section(corner.mos, corner.r, corner.r)
    capacitance = named_section(corner.mos, corner.c, corner.c)
    if resistance is None or capacitance is None:
        raise ValueError(
            f"({corner.mos}, {corner.r}, {corner.r}) and ({corner.mos}, {corner.c}, {corner.c}) "
            "must both be named sections"
        )
    return {
        **dict.fromkeys(RESISTANCE_READINGS, resistance),
        **dict.fromkeys(CAPACITANCE_READINGS, capacitance),
        **dict.fromkeys(CURRENT_READINGS, corner.mos),
    }


@dataclass(frozen=True)
class Comparison:
    """One probe reading against its named reference."""

    reading: str
    reference: str
    value: float
    reference_value: float
    difference_pct: float

    @property
    def within_tolerance(self) -> bool:
        return abs(self.difference_pct) <= COMPARISON_TOLERANCE_PCT


def compare_probes(
    name: str,
    corner: JointCorner,
    readings: Mapping[str, Mapping[str, float]],
) -> list[Comparison]:
    """``corner``'s six deck A readings -- taken under ``name`` -- against
    their named references, as signed percent differences.

    ``readings`` is keyed by corner name, then reading name
    (:data:`PROBE_READINGS`). A missing reading is a ``KeyError`` naming it:
    a comparison is never silently dropped.
    """
    out: list[Comparison] = []
    for reading, reference in probe_references(corner).items():
        for corner_name in (name, reference):
            if reading not in readings.get(corner_name, {}):
                raise KeyError(f"{corner_name}: no {reading!r} reading")
        value = readings[name][reading]
        reference_value = readings[reference][reading]
        out.append(
            Comparison(
                reading=reading,
                reference=reference,
                value=value,
                reference_value=reference_value,
                difference_pct=(value - reference_value) / reference_value * 100.0,
            )
        )
    return out


def _judgement(name: str, problems: list[str], comparisons: Sequence[Comparison]) -> dict:
    within = all(c.within_tolerance for c in comparisons)
    return {
        "corner": name,
        "include_problems": problems,
        "comparisons": [asdict(c) for c in comparisons],
        "within_tolerance": within,
        "passed": not problems and within,
    }


def evaluate_probes(
    readings: Mapping[str, Mapping[str, float]],
    pdk: Pdk,
    bench_library: Path,
    selection: Sequence[str] | None = None,
) -> dict:
    """Judge the composed corners and the NC-21 control.

    ``bench_library`` is the composed library the probes ran against. Its
    sections are checked against the pinned MOS templates
    (:func:`include_problems`), and for every composed corner the ordered
    include list and the substitutions are reported beside the six
    comparisons (:func:`compare_probes`). NC-21 presents the named ``lh``
    section as ``(sf, min, max)``: its four passive readings must agree
    with the references, while its TT include paths -- and only those, the
    passive and legacy lines of the substitution being the valid ones --
    and its MOS current pair reject it. ``passed`` is true only when every
    judged corner passes and the control fails in exactly that way.

    ``selection`` names the corners to judge -- all 21 by default; a name
    that is not a composed corner raises ``ValueError``. The control is
    judged whatever the selection, so it needs the ``lh``, ``sf_ll``,
    ``sf_hh`` and ``sf`` readings.
    """
    judged = [name for name, corner in JOINT.items() if corner.composed]
    if selection is not None:
        unknown = [name for name in selection if name not in judged]
        if unknown:
            raise ValueError(f"not composed corners: {', '.join(map(str, unknown))}")
        wanted = set(selection)
        judged = [name for name in judged if name in wanted]
    composed: list[dict] = []
    for name in judged:
        corner = JOINT[name]
        problems = include_problems(pdk, bench_library, corner.name, *corner.logical)
        composed.append(
            {
                "corner": corner.name,
                "logical": list(corner.logical),
                "template": corner.template,
                "includes": section_paths(pdk, bench_library, corner.name),
                "substitutions": substitutions(pdk, *corner.logical),
                **_judgement(corner.name, problems, compare_probes(corner.name, corner, readings)),
            }
        )

    section, mos, r, c = NC21
    template = section_paths(pdk, pdk.model_lib, mos)
    differences = include_differences(
        expected_includes(template, r, c, combined_rel(pdk)),
        section_paths(pdk, pdk.model_lib, section),
    )
    only_mos = bool(differences) and all(
        _classify(pdk, template[index]) in ("fet parameters", "mos corner path")
        for index, _, _ in differences
    )
    comparisons = compare_probes(section, JOINT[f"{mos}_{r}_{c}"], readings)
    passives = [item for item in comparisons if item.reading not in CURRENT_READINGS]
    currents = [item for item in comparisons if item.reading in CURRENT_READINGS]
    nc21 = {
        "presented": section,
        "as": [mos, r, c],
        "include_problems": _describe(differences),
        "comparisons": [asdict(item) for item in comparisons],
        "passives_agree": all(item.within_tolerance for item in passives),
        "include_check_rejects": only_mos,
        "current_pair_rejects": all(not item.within_tolerance for item in currents),
    }
    nc21["rejected"] = nc21["include_check_rejects"] or nc21["current_pair_rejects"]
    nc21["control_passed"] = (
        nc21["passives_agree"] and nc21["include_check_rejects"] and nc21["current_pair_rejects"]
    )
    return {
        "composed": composed,
        "nc21": nc21,
        "passed": all(item["passed"] for item in composed) and nc21["control_passed"],
    }
