"""The timing resistor's temperature coefficient: the PDK resistor survey,
the sized composites and the held-code drift record (issue #74).

BLOCK-SPECIFIC (sky130-rcosc). The oscillator's timing resistor is xhrpoly,
whose modelled body coefficient is +514 ppm/C, and with the code held that
alone moves the RC term about -5.8 % at 125 C against the proposed +-2.5 %
R6 bound (spec Sections 2.4 and 11). This module is the study the spec asks
for before a compensating resistor is chosen:

- :data:`DEVICES` is every resistor the PDK's ``sky130_fd_pr`` family lets a
  schematic place, probed at one bias (:data:`BIAS_V`) over
  :data:`SURVEY_TEMPERATURES_C` on the three resistor corners, and
  :data:`COMPOSITE_SEGMENTS` the series strings sized to the reference
  resistor's 25 C resistance (:func:`size_series`, :func:`segment_length`).
  :data:`DUT_VARIANTS` are the composites that exist as design netlists
  (``design/gen_rcosc.py`` writes them from the same numbers); ``xhuh`` is
  probed at resistor level only, since its modelled drift rests on the
  uhrpoly body's inert coefficient. The deck (:func:`survey_fragment`) also
  carries the exclusion control: the uhrpoly body's own model card on a
  plain resistor, so the report shows what the subcircuit does not apply
  (spec Section 2.5).
- :func:`check_survey` judges a ``klt sim`` report of that deck: every
  reading against its 25 C value per corner (:func:`drift`), the sized
  composites' drift, area, parasitic capacitance (:func:`composite_costs`),
  head share and ratio sensitivity (:func:`head_share`,
  :func:`ratio_sensitivity`, :func:`alternative_head_card`), and the
  composite the two body cards imply but the simulator cannot verify
  (:func:`card_composite`); it writes the append-only record under
  ``sim/resistor-tc/records/``.
- :func:`check_drift` judges the oscillator drift benches: ``CLK_OUT`` at
  the held code (:data:`HELD_CODES`) over the same temperatures for the
  reference DUT and each design netlist (:func:`stage_drift` stages the
  nine requests for one ``--batch-set``), and writes the record under
  ``sim/oscillator-drift/records/``.

Characterization only: no spec row is signed off by either record.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import math
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from . import toolchain as toolchain_mod
from .cornerprobe import engine_banner, report_diagnostics, retain_bytes
from .corners import resolve_corners
from .klt_sim import (
    Capture, build_request, executed_model_digests, fleet_jobs, read_json, read_report, shard_leaves,
)
from .oscrecord import staged_request, verify_execution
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

SURVEY_EXPERIMENT = "resistor-tc"
DRIFT_EXPERIMENT = "oscillator-drift"
REPORT_COPY = "klt-report.json"
REQUEST_COPY = "request.json"

#: Spec Section 2.4's temperatures, with 25 C the reference every drift is
#: taken against (the one-point trim temperature, R5).
SURVEY_TEMPERATURES_C = (-40.0, -20.0, 0.0, 25.0, 125.0)
REFERENCE_TEMP_C = 25.0
#: tt MOS with nominal, fast and slow passives: the resistor corners the
#: oscillator benches use (``sim/README.md``).
RESISTOR_CORNERS = ("tt", "ll", "hh")
#: Deck B's bias across every probed resistor, and the rail the p-type bodies
#: sit on so their junctions stay reverse biased.
BIAS_V = 0.5
BODY_V = 1.8
#: The R6 bound the study measures against (spec Section 4), not changed.
R6_BOUND_PCT = 2.5


# ---- the xhrpoly model's arithmetic (continuous/models_resistors.spice) -----
#: ``res_high_po``: one head of sheet ``rhead_ps`` over ``l = 1`` and width
#: ``weff + 0.1558``; a body of sheet ``sw_sky130_fd_pr__res_high_po_rs``
#: (325 ohm/sq nominal) over ``leff = l + 0.247`` and ``weff = w - 0.001``.
XH_SHEET = 325.0
XH_LEFF_OFFSET = 0.247
XH_WEFF_OFFSET = -0.001
XH_HEAD_SHEET = 345.8312
XH_HEAD_W_OFFSET = 0.1558
#: Each poly resistor carries two parasitic capacitors, one a terminal, each
#: ``cap_p2ps`` over ``weff x (l + 2.08)`` with ``m = 0.5``, ``crpf_precision``
#: 1.06e-4 pF/um^2 at nominal ``sw_fox_poly_cap``.
PARASITIC_PF_PER_UM2 = 1.06e-4
PARASITIC_L_OFFSET = 2.08
#: The uhrpoly body card: ``tc1 = -1.47e-3 - 5e-7 rs``, ``tc2 = 2.7e-6``,
#: ``tnom = 25`` (spec Section 2.1); its deck B body reads 3503.5 ohm at 25 C.
UH_SHEET = 2000.0
UH_CARD_TC1 = -1.47e-3 - 5e-7 * UH_SHEET
UH_CARD_TC2 = 2.7e-6
UH_CARD_BODY_OHM = 3503.5
#: The smallest poly length the PDK's layout generators draw for either poly
#: resistor family (KLayout ``res_poly_klayout_panel.py`` ``L_MIN_PO``, Magic
#: ``sky130A.tcl`` ``lmin``). A candidate segment may not be shorter.
DRAWABLE_MIN_L_UM = 0.50
#: The below-minimum length some probes use: the model accepts it, but it
#: cannot be drawn, so those runs are model experiments and never candidates.
MODEL_PROBE_L_UM = 0.15
#: Model width offsets: ``weff = w + offset`` at nominal.
UH_WEFF_OFFSET = -0.056


def xhrpoly_parts(w: float, l: float) -> tuple[float, float]:
    """``(head, body)`` resistance in ohm of one ``res_high_po`` segment of
    ``w x l`` um at nominal, from the model's own arithmetic."""
    weff = w + XH_WEFF_OFFSET
    head = XH_HEAD_SHEET / (weff + XH_HEAD_W_OFFSET)
    body = XH_SHEET * (l + XH_LEFF_OFFSET) / weff
    return head, body


def segment_length(w: float, r_segment: float) -> float:
    """The ``res_high_po`` length whose head and body sum to ``r_segment``."""
    head, _ = xhrpoly_parts(w, 0.0)
    weff = w + XH_WEFF_OFFSET
    return max(0.0, (r_segment - head) * weff / XH_SHEET - XH_LEFF_OFFSET)


def size_series(total_ohm: float, count: int, w: float, *, places: int = 3) -> float:
    """The length of each of ``count`` equal xhrpoly segments of width ``w``
    whose series sum is ``total_ohm`` at nominal, rounded to ``places``."""
    return round(segment_length(w, total_ohm / count), places)


def poly_area_um2(w: float, l: float) -> float:
    return w * l


def parasitic_fF(w: float, l: float, weff_offset: float) -> float:
    """The parasitic poly capacitance a segment of ``w x l`` um carries, in
    fF, over its two terminal capacitors of ``0.5 x weff x (l + 2.08)`` um^2
    each; ``weff_offset`` is the family's (:data:`XH_WEFF_OFFSET` or
    :data:`UH_WEFF_OFFSET`)."""
    return 2 * 0.5 * (w + weff_offset) * (l + PARASITIC_L_OFFSET) * PARASITIC_PF_PER_UM2 * 1e3


# ---- the survey deck --------------------------------------------------------
@dataclass(frozen=True)
class Device:
    """One probed resistor: ``key`` names its ammeter (``V<key>0``) and its
    measurement (``r_<key>``); ``model`` is the PDK name; ``body`` is the
    node its body terminal sits on (``None`` for a two-terminal device)."""

    key: str
    label: str
    model: str
    w: float | None
    l: float | None
    body: str | None = None
    family: str = ""

    def instances(self, plus: str, minus: str, name: str | None = None) -> list[str]:
        """The deck line placing it between ``plus`` and ``minus``, as
        ``<name>`` or its own key."""
        size = " ".join(part for part in (
            f"W={self.w:g}" if self.w is not None else "",
            f"L={self.l:g}" if self.l is not None else "") if part)
        pins = f"{plus} {minus}" + (f" {self.body}" if self.body else "")
        primitive = "R" if self.family == "model" else "X"
        return [f"{primitive}{name or self.key} {pins} {self.model} {size}"]


def _xhrpoly(key: str, w: float, l: float, label: str) -> Device:
    return Device(key, label, "sky130_fd_pr__res_high_po", w, l, body="0", family="subckt")


DEVICES: tuple[Device, ...] = (
    _xhrpoly("xhp", 2.85, 65.8, "xhrpoly, the present R_tim (W 2.85, L 65.8 um)"),
    _xhrpoly("xhb", 5.73, 55.73, "xhrpoly, deck B (W 5.73, L 55.73 um)"),
    _xhrpoly("xh015", 2.85, MODEL_PROBE_L_UM,
             "xhrpoly, below-minimum model experiment (W 2.85, L 0.15 um)"),
    Device("uhb", "uhrpoly, deck B (W 5.73, L 10 um)", "sky130_fd_pr__res_xhigh_po", 5.73, 10.0,
           body="0", family="subckt"),
    Device("uh015", "uhrpoly, below-minimum model experiment (W 5.73, L 0.15 um)",
           "sky130_fd_pr__res_xhigh_po", 5.73, MODEL_PROBE_L_UM, body="0", family="subckt"),
    Device("gp", "generic poly, 48 ohm/sq (W 5, L 50 um)", "sky130_fd_pr__res_generic_po", 5.0, 50.0,
           family="subckt"),
    Device("nd", "n+ diffusion, 120 ohm/sq (W 5, L 50 um)", "sky130_fd_pr__res_generic_nd", 5.0, 50.0,
           body="0", family="subckt"),
    Device("pd", "p+ diffusion, 197 ohm/sq (W 5, L 50 um)", "sky130_fd_pr__res_generic_pd", 5.0, 50.0,
           body="vdd", family="subckt"),
    Device("pw", "isolated p-well, 3816 ohm/sq (W 2.65, L 2 um)", "sky130_fd_pr__res_iso_pw", 2.65, 2.0,
           body="vdd", family="subckt"),
    Device("l1", "li1, 12.3 ohm/sq (W 1, L 100 um)", "sky130_fd_pr__res_generic_l1", 1.0, 100.0,
           family="model"),
    Device("m1", "met1, 0.124 ohm/sq (W 1, L 100 um)", "sky130_fd_pr__res_generic_m1", 1.0, 100.0,
           family="model"),
    *(Device(f"m{n}", f"met{n}, {sheet} ohm/sq (W 2, L 200 um)", f"sky130_fd_pr__res_generic_m{n}",
             2.0, 200.0, family="model")
      for n, sheet in ((2, "0.124"), (3, "0.046"), (4, "0.046"), (5, "0.0275"))),
)
DEVICE_KEYS = tuple(device.key for device in DEVICES)
READING_PREFIX = "r_"

#: The exclusion control: the uhrpoly deck B body's 25 C resistance on a
#: plain resistor carrying the body model card's own coefficients.
CARD_KEY = "carduh"
CARD_MODEL = "carduhbody"

#: The reference timing resistor's simulated 25 C resistance at tt (ohm):
#: every composite is sized to it, so the calibration point does not move.
REFERENCE_R25_OHM = 7630.28
REFERENCE_W_UM = 2.85
#: The xhrpoly segment of the ``xhuh`` composite sits at the DRV end and the
#: uhrpoly string at the CAP end.
XHUH_UH_WIDTH_UM = 5.73
XHUH_UH_COUNT = 32


def _composite_segments() -> dict[str, list[Device]]:
    uh = Device("u", "", "sky130_fd_pr__res_xhigh_po", XHUH_UH_WIDTH_UM, MODEL_PROBE_L_UM, body="0",
                family="subckt")
    uh_r = 84.68  # its simulated 25 C resistance (ohm) in a string at deck B's bias
    xh_r = REFERENCE_R25_OHM - XHUH_UH_COUNT * uh_r
    return {
        "seg16": [_xhrpoly("s", REFERENCE_W_UM, size_series(REFERENCE_R25_OHM, 16, REFERENCE_W_UM), "")]
                 * 16,
        "seg38": [_xhrpoly("s", REFERENCE_W_UM, size_series(REFERENCE_R25_OHM, 38, REFERENCE_W_UM), "")]
                 * 38,
        "xhuh": [_xhrpoly("s", REFERENCE_W_UM, round(segment_length(REFERENCE_W_UM, xh_r), 2), "")]
                + [uh] * XHUH_UH_COUNT,
    }


COMPOSITE_SEGMENTS: dict[str, list[Device]] = _composite_segments()
#: The composites that exist as design netlists (``design/gen_rcosc.py``
#: writes ``design/rcosc_<variant>.spice`` from the same table) and so run in
#: the oscillator; ``xhuh`` is probed at resistor level only, since its
#: modelled drift rests on the uhrpoly body's inert coefficient.
DUT_VARIANTS = ("seg16", "seg38")
COMPOSITE_LABELS = {
    "seg16": "16 short xhrpoly segments (zero-TC head dilutes the body)",
    "seg38": "38 shortest-drawable xhrpoly segments (head-dominated)",
    "xhuh": "one xhrpoly plus 32 below-minimum uhrpoly (model experiment, not drawable)",
}
#: The xhrpoly head's coefficient as the PDK source carries it commented out
#: ("to be verified in the future"): the alternative to the active model's
#: none, used for the sensitivity the record reports.
XH_HEAD_ALT_TC1 = -4.3e-4
XH_HEAD_ALT_TC2 = 12e-6


def _prologue(key: str, body: str | None) -> list[str]:
    return [f"V{key}b {key}p 0 {BIAS_V:g}"]


def survey_fragment() -> str:
    """The resistor survey deck: the netlist fragment of ``resistor-tc``.

    Every probed resistor sits between a ``BIAS_V`` source and a 0 V ammeter
    (``V<key>0``), deck B's bias; its reading is ``BIAS_V / i(V<key>0)``.
    The composites are series strings through ``<key>i`` nodes. The control
    is a plain resistor with the uhrpoly body card's coefficients.
    """
    lines = [
        "* resistor temperature survey (issue #74): every sky130_fd_pr resistor",
        "* a schematic can place, at deck B's bias, plus the sized composites and the",
        "* uhrpoly body-card control. Each device sits between a 0.5 V source and a 0 V",
        "* ammeter V<key>0; r_<key> = 0.5/i(V<key>0).",
        f"Vvdd vdd 0 {BODY_V:g}",
    ]
    for device in DEVICES:
        lines += _prologue(device.key, device.body)
        lines += device.instances(f"{device.key}p", f"{device.key}m")
        lines.append(f"V{device.key}0 {device.key}m 0 0")
    for key, segments in COMPOSITE_SEGMENTS.items():
        lines += _prologue(key, None)
        nodes = [f"{key}p"] + [f"{key}{i}" for i in range(len(segments) - 1)] + [f"{key}m"]
        for i, segment in enumerate(segments):
            lines += segment.instances(nodes[i], nodes[i + 1], name=f"{key}{i}")
        lines.append(f"V{key}0 {key}m 0 0")
    lines += [
        f".model {CARD_MODEL} r tc1={UH_CARD_TC1:.6g} tc2={UH_CARD_TC2:.6g} tnom=25",
        * _prologue(CARD_KEY, None),
        f"R{CARD_KEY} {CARD_KEY}p {CARD_KEY}m {CARD_MODEL} {UH_CARD_BODY_OHM:g}",
        f"V{CARD_KEY}0 {CARD_KEY}m 0 0",
        "",
    ]
    return "\n".join(lines)


def survey_measurements() -> dict[str, str]:
    """The survey's measurements: one resistance a probed device."""
    keys = DEVICE_KEYS + tuple(COMPOSITE_SEGMENTS) + (CARD_KEY,)
    return {f"{READING_PREFIX}{key}": f"{BIAS_V:g}/abs(op1.v{key}0#branch)" for key in keys}


# ---- judging ----------------------------------------------------------------
def unit_key(unit: Mapping) -> tuple[str, float]:
    return str(unit.get("process")), float(unit.get("temperature_c"))


def unit_readings(report: Mapping) -> dict[tuple[str, float], dict[str, float]]:
    """``(corner, temperature)`` to the unit's readings, measurement names
    without a step prefix; a measurement with no numeric value is left out."""
    out: dict[tuple[str, float], dict[str, float]] = {}
    for unit in report.get("corners", []):
        readings = out.setdefault(unit_key(unit), {})
        for measurement in unit.get("measurements") or []:
            value = measurement.get("value")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                continue
            name = str(measurement.get("name"))
            readings[name.partition(".")[2] if "." in name else name] = float(value)
    return out


def unit_problems(report: Mapping, expected: Mapping[tuple[str, float], Sequence[str]]) -> list[str]:
    """Why ``report`` is not one passing unit with every expected reading for
    each ``(corner, temperature)`` of ``expected``; empty when it is."""
    problems: list[str] = []
    seen: dict[tuple[str, float], int] = {}
    readings = unit_readings(report)
    for unit in report.get("corners", []):
        key = unit_key(unit)
        seen[key] = seen.get(key, 0) + 1
        if key not in expected:
            problems.append(f"unit {unit.get('corner_id')!r} is not part of the expected matrix")
            continue
        if unit.get("status") != "pass":
            problems.append(f"unit {unit.get('corner_id')!r} has status {unit.get('status')!r}")
        for name in expected[key]:
            if name not in readings.get(key, {}):
                problems.append(f"unit {unit.get('corner_id')!r}: no {name!r} reading")
    for key, count in seen.items():
        if key in expected and count > 1:
            problems.append(f"unit {key[0]!r} at {key[1]:g} C appears {count} times")
    for key in expected:
        if key not in seen:
            problems.append(f"unit {key[0]!r} at {key[1]:g} C is missing")
    return problems


def drift(readings: Mapping[float, Mapping[str, float]], keys: Sequence[str],
          reference: float = REFERENCE_TEMP_C) -> dict[str, dict[str, float]]:
    """``key`` to ``{temperature: R(T)/R(reference) - 1}`` in percent, for
    every key read at the reference temperature; a key without a reference
    reading is left out."""
    out: dict[str, dict[str, float]] = {}
    for key in keys:
        name = f"{READING_PREFIX}{key}"
        base = readings.get(reference, {}).get(name)
        if base is None:
            continue
        out[key] = {
            f"{temp:g}": 100.0 * (values[name] / base - 1.0)
            for temp, values in sorted(readings.items()) if name in values
        }
    return out


def first_order_ppm(percents: Mapping[str, float], reference: str = f"{REFERENCE_TEMP_C:g}") -> float | None:
    """The secant coefficient from the reference to the hot end, in ppm/C."""
    hot = percents.get(f"{SURVEY_TEMPERATURES_C[-1]:g}")
    if hot is None or reference not in percents:
        return None
    return 1e4 * hot / (SURVEY_TEMPERATURES_C[-1] - float(reference))


def composite_costs(segments: Sequence[Device]) -> dict:
    """Area, parasitic capacitance and segment count of a composite, from its
    segments' geometries; the reference is one xhrpoly of the same total."""
    area = sum(poly_area_um2(s.w, s.l) for s in segments)
    parasitic = sum(parasitic_fF(s.w, s.l, UH_WEFF_OFFSET if s.model.endswith("xhigh_po")
                                 else XH_WEFF_OFFSET)
                    for s in segments)
    return {
        "segments": len(segments),
        "poly_area_um2": area,
        "parasitic_fF": parasitic,
        "minimum_length_um": min(s.l for s in segments),
    }


def reference_costs() -> dict:
    return composite_costs([_xhrpoly("r", REFERENCE_W_UM, 65.8, "")])


def head_share(segments: Sequence[Device]) -> float:
    """The fraction of a composite's 25 C resistance in its xhrpoly heads,
    from the model's arithmetic; uhrpoly segments count their two heads
    (26.4 ohm each at W 5.73 um)."""
    heads = bodies = 0.0
    for segment in segments:
        if segment.model.endswith("res_high_po"):
            head, body = xhrpoly_parts(segment.w, segment.l)
        else:
            head = 2.0 * 188.2 / (segment.w + UH_WEFF_OFFSET + 1.41)
            body = UH_SHEET * (segment.l - 0.0592) / (segment.w + UH_WEFF_OFFSET)
        heads += head
        bodies += body
    return heads / (heads + bodies)


def ratio_sensitivity(body_drift_pct: float, share: float, error: float = 0.01) -> float:
    """The change in a diluted composite's drift, in percent of R, for a
    fractional ``error`` in its head share (mismatch or corner): the head
    carries no modelled coefficient, so the body's drift scales with the
    body share alone and a share error of ``error x share`` moves it so."""
    return body_drift_pct * error * share


def alternative_head_card(segments: Sequence[Device], temps: Sequence[float] = SURVEY_TEMPERATURES_C,
                          reference: float = REFERENCE_TEMP_C) -> dict:
    """The drift a head-diluted xhrpoly composite would show if the xhrpoly
    head carried the coefficient the PDK source keeps commented out
    (:data:`XH_HEAD_ALT_TC1`, :data:`XH_HEAD_ALT_TC2` at ``tnom = 30 C``)
    instead of none: the composite's gain rests on that omission."""
    heads = bodies = 0.0
    for segment in segments:
        head, body = xhrpoly_parts(segment.w, segment.l)
        heads += head
        bodies += body

    def value(temp):
        return heads * card_factor(temp, XH_CARD_TNOM, XH_HEAD_ALT_TC1, XH_HEAD_ALT_TC2) + \
            bodies * card_factor(temp, XH_CARD_TNOM, XH_CARD_TC1, XH_CARD_TC2)

    base = value(reference)
    return {"head_tc1": XH_HEAD_ALT_TC1, "head_tc2": XH_HEAD_ALT_TC2,
            "drift_pct": {f"{t:g}": 100.0 * (value(t) / base - 1.0) for t in temps}}


def card_factor(temp_c: float, tnom_c: float, tc1: float, tc2: float) -> float:
    """A resistor card's ``1 + tc1 (T - tnom) + tc2 (T - tnom)^2``."""
    delta = temp_c - tnom_c
    return 1.0 + tc1 * delta + tc2 * delta * delta


#: The xhrpoly body card (spec Section 2.1): ``tc1 = 0.514e-3``,
#: ``tc2 = 1.22e-6`` at ``tnom = 30 C``.
XH_CARD_TC1 = 0.514e-3
XH_CARD_TC2 = 1.22e-6
XH_CARD_TNOM = 30.0
UH_CARD_TNOM = 25.0


def card_composite(total_ohm: float, temps: Sequence[float] = SURVEY_TEMPERATURES_C,
                   reference: float = REFERENCE_TEMP_C) -> dict:
    """The composite the two body cards imply (spec Section 2.4's sizing
    rule): xhrpoly and uhrpoly in series, sized so the slopes in ohm/C
    balance at 25 C. Not a candidate -- the simulator does not apply the
    uhrpoly body's card (spec Section 2.5) -- but the numbers show what the
    exclusion costs. The ratio sensitivity is the drift change at the hot
    end for a 10 % error in the uhrpoly share.
    """
    def slope(tc1, tc2, tnom):
        ref = card_factor(reference, tnom, tc1, tc2)
        return (tc1 + 2.0 * tc2 * (reference - tnom)) / ref

    x_slope, u_slope = slope(XH_CARD_TC1, XH_CARD_TC2, XH_CARD_TNOM), slope(UH_CARD_TC1, UH_CARD_TC2, UH_CARD_TNOM)

    def drifts(ratio):
        r_x = total_ohm / (1.0 + ratio)
        r_u = total_ohm - r_x
        base = r_x * card_factor(reference, XH_CARD_TNOM, XH_CARD_TC1, XH_CARD_TC2) + r_u
        return {f"{t:g}": 100.0 * (r_x * card_factor(t, XH_CARD_TNOM, XH_CARD_TC1, XH_CARD_TC2)
                                  + r_u * card_factor(t, UH_CARD_TNOM, UH_CARD_TC1, UH_CARD_TC2)) / base
                - 100.0 for t in temps}

    ratio = -x_slope / u_slope
    hot = f"{temps[-1]:g}"
    return {
        "uhrpoly_to_xhrpoly_ratio": ratio,
        "xhrpoly_ohm": total_ohm / (1.0 + ratio),
        "uhrpoly_ohm": total_ohm - total_ohm / (1.0 + ratio),
        "drift_pct": drifts(ratio),
        "ratio_error_10pct_drift_change_pct": abs(drifts(ratio * 1.1)[hot] - drifts(ratio)[hot]),
        "applied_by_simulator": False,
    }


def provenance_problems(report: Mapping, pdk: Pdk) -> tuple[list[str], dict]:
    """The pinned-PDK checks a ``klt sim`` report must pass: the PDK revision
    it names, the pinned model library it executed, and no worker stamp
    disagreement; with the provenance a record keeps."""
    env = report.get("environment") or {}
    provenance = report.get("provenance") or {}
    problems: list[str] = []
    reported_pdk = str((provenance.get("pdk") or {}).get("version") or "")
    if reported_pdk != pdk.version:
        problems.append(f"report ran PDK {reported_pdk!r}; the pinned install is {pdk.version!r}")
    model_lib = hashlib.sha256(pdk.model_lib.read_bytes()).hexdigest()
    digests = executed_model_digests(report)
    section_libs = digests.get("corner_section_libs", [])
    if model_lib not in digests.get("models.lib", []) and model_lib not in section_libs:
        problems.append("the report did not execute the pinned PDK model library")
    comparison = env.get("pdk_revision_comparison")
    if isinstance(comparison, Mapping) and comparison.get("status") == "mismatch":
        problems.append(f"worker PDK stamp differs from the asserted revision: {comparison}")
    resolved = (env.get("backend") or {}).get("resolved")
    if not resolved:
        problems.append("the report does not name the backend it ran on")
    summary = {
        "klt_version": provenance.get("klt_version"),
        "backend": resolved,
        "reported_pdk_version": reported_pdk,
        "models_lib_sha256": model_lib,
        "pdk_revision_comparison": comparison,
        "executed_model_digests": digests,
    }
    return problems, summary


def bound_request(report_path: Path, report: Mapping, tb: Testbench, pdk: Pdk,
                  corners: Sequence[str]) -> tuple[Capture | None, list[str]]:
    """The staged request ``report`` came from, held to the bench and to what
    the run says it executed; with the problems found.

    The deck digest covers the circuit only, so the transient, the
    measurement window and the solver settings are checked here: the request
    must state what ``tb`` stages today, and a transient run must show (by
    :func:`~.oscrecord.verify_execution`) that it executed that request.
    """
    try:
        captured = read_json(staged_request(report_path))
    except (OSError, ValueError) as exc:
        return None, [str(exc)]
    request = captured.body
    problems: list[str] = []
    try:
        expected = build_request(
            tb, pdk, resolve_corners(list(corners)), netlist=Path(request["netlist"]),
            library_dir=captured.path.parent, solver="default")
        for name in ("analysis", "analysis_steps", "measurements", "analysis_overrides"):
            if request.get(name) != expected.get(name):
                problems.append(f"the staged request's {name} differ from the bench's")
        options = request["options"]
        for name in ("ngspice_options", "ngspice_init"):
            if options.get(name) != expected["options"].get(name):
                problems.append(f"the staged request's {name} differ from the bench's")
        if request["corners"]["temperature_c"] != list(tb.temperatures_c):
            problems.append("the staged request's temperatures differ from the bench's")
        if "analysis" in request:
            verify_execution(report, request)
        elif (report.get("environment") or {}).get("ngspice_options", {}) != options.get("ngspice_options", {}):
            problems.append("executed ngspice options differ from the staged request")
    except (KeyError, TypeError, ValueError) as exc:
        problems.append(f"the run cannot be tied to its staged request: {exc}")
    return captured, problems


def _toolchain(pdk: Pdk, report: Mapping, allow_drift: bool, out) -> tuple[dict, list[str]] | tuple[int, str]:
    banner = engine_banner(report)
    pins = toolchain_mod.load_pins()
    drifts = toolchain_mod.check(pdk.version, banner, sys.version.split()[0], pins)
    pdk_drift = [drift for drift in drifts if drift.tool == "pdk"]
    if pdk_drift and not allow_drift:
        for line in toolchain_mod.format_drifts(pdk_drift).splitlines():
            print(line, file=out)
        return 3, "toolchain drift"
    summary = toolchain_mod.summary(drifts, pins, allowed=allow_drift)
    problems = [] if allow_drift else [f"toolchain drift: {drift}" for drift in drifts if drift.tool != "pdk"]
    return summary, problems


def _write_exclusive(path: Path, text: str) -> None:
    with open(path, "x", encoding="utf-8") as fh:
        fh.write(text)


def _fmt_pct(value: float | None, places: int = 2) -> str:
    return "n/a" if value is None else f"{value:+.{places}f} %"


def _fmt_ohm(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f} ohm"


def check_survey(tb: Testbench, pdk: Pdk, report_path: Path, *, repo_root: Path,
                 allow_toolchain_drift: bool = False, out=None) -> tuple[int, str]:
    """Judge the resistor survey report at ``report_path`` and write its record.

    Returns ``(exit code, message)``; 0 only for a ``pass`` record, which
    needs every unit to have run with every reading finite and the control to
    show the gap it exists to show (the uhrpoly subcircuit's hot drift within
    1 % of zero while its body card's is below -20 %). A record is written
    whatever the verdict; diagnostics of the check go to ``out``.
    """
    out = sys.stderr if out is None else out
    captured = read_report(report_path)
    report = captured.body
    toolchain = _toolchain(pdk, report, allow_toolchain_drift, out)
    if isinstance(toolchain, tuple) and isinstance(toolchain[0], int):
        return toolchain
    tc_summary, tc_problems = toolchain
    provenance, klt = provenance_problems(report, pdk)
    names = list(tb.measure)
    expected = {(corner, temp): names for corner in RESISTOR_CORNERS for temp in tb.temperatures_c}
    problems = unit_problems(report, expected) + provenance + tc_problems
    if tb.netlist_sha256 != (report.get("environment") or {}).get("netlist_sha256"):
        problems.append("the reported netlist digest does not match the selected testbench")
    request, request_problems = bound_request(report_path, report, tb, pdk, RESISTOR_CORNERS)
    problems += request_problems

    readings = unit_readings(report)
    per_corner = {corner: {temp: readings.get((corner, temp), {}) for temp in tb.temperatures_c}
                  for corner in RESISTOR_CORNERS}
    keys = DEVICE_KEYS + tuple(COMPOSITE_SEGMENTS) + (CARD_KEY,)
    drifts = {corner: drift(values, keys) for corner, values in per_corner.items()}
    ohm_25 = {corner: {key: values.get(REFERENCE_TEMP_C, {}).get(f"{READING_PREFIX}{key}") for key in keys}
              for corner, values in per_corner.items()}

    judged = not problems
    sub, card = drifts["tt"].get("uhb", {}), drifts["tt"].get(CARD_KEY, {})
    hot = f"{SURVEY_TEMPERATURES_C[-1]:g}"
    control_shows_gap = judged and abs(sub.get(hot, 0.0)) < 1.0 and card.get(hot, 0.0) < -20.0

    negative = sorted(key for key, values in drifts["tt"].items()
                      if key in DEVICE_KEYS and values.get(hot, 0.0) < -0.5)
    holds = {key: max(abs(v) for v in drifts["tt"].get(key, {"0": float("nan")}).values()) <= R6_BOUND_PCT
             for key in DUT_VARIANTS}
    alt_card = {key: alternative_head_card(segments, tb.temperatures_c) for key, segments in COMPOSITE_SEGMENTS.items()
                if not any(segment.model.endswith("xhigh_po") for segment in segments)}
    best = min(DUT_VARIANTS, key=lambda key: max(abs(v) for v in drifts["tt"].get(key, {"0": 9e9}).values()))
    when = _dt.datetime.now(_dt.timezone.utc)
    git = git_provenance(repo_root)
    record_id, bundle = reserve_record_id(repo_root, tb.experiment_dir, when, git)
    try:
        redacted = retain_bytes(captured.raw, bundle / REPORT_COPY)
        if request is not None:
            retain_bytes(request.raw, bundle / REQUEST_COPY)
        copied = _copy_artifacts(report, bundle, report_path.parent / "out", problems)
        status = "error" if problems else "pass" if control_shows_gap else "fail"
        env = environment(pdk, engine_banner(report) or "unknown", repo_root, git, tc_summary)
        env["pdk"].pop("path", None)
        record = {
            "record_id": record_id,
            "experiment": tb.experiment,
            "status": status,
            "written_utc": when.isoformat(),
            "claim": tb.claim,
            "report_redacted": redacted,
            "problems": problems,
            "diagnostics": report_diagnostics(report),
            "pdk_model_lib": pdk.model_lib_rel,
            "klt": klt,
            "environment": env,
            "temperatures_c": list(tb.temperatures_c),
            "corners": list(RESISTOR_CORNERS),
            "bias_v": BIAS_V,
            "r25_ohm": ohm_25,
            "drift_pct": drifts,
            "first_order_ppm_per_c": {
                corner: {key: first_order_ppm(values) for key, values in per.items()}
                for corner, per in drifts.items()
            },
            "exclusion_control": {
                "subcircuit_hot_pct": sub.get(hot),
                "body_card_hot_pct": card.get(hot),
                "body_card_tc1": UH_CARD_TC1,
                "body_card_tc2": UH_CARD_TC2,
                "shows_gap": control_shows_gap,
            },
            "negative_drift_devices_tt": negative,
            "composites": {
                key: {
                    "label": COMPOSITE_LABELS[key],
                    "segments": [vars(s) for s in segments],
                    "costs": composite_costs(segments),
                    "head_share": head_share(segments),
                    "drift_pct": {corner: drifts[corner].get(key, {}) for corner in RESISTOR_CORNERS},
                }
                for key, segments in COMPOSITE_SEGMENTS.items()
            },
            "ratio_sensitivity_pct_per_1pct_share": {
                key: ratio_sensitivity(drifts["tt"].get("xhp", {}).get(hot, 0.0), head_share(segments))
                for key, segments in COMPOSITE_SEGMENTS.items()
                if not any(segment.model.endswith("xhigh_po") for segment in segments)
            },
            "holds_r6_on_resistor_term_tt": holds,
            "alternative_head_card": alt_card,
            "card_composite": card_composite(REFERENCE_R25_OHM, tb.temperatures_c),
            "reference_costs": reference_costs(),
            "best_composite_tt": best if status == "pass" else None,
            "r6_bound_pct": R6_BOUND_PCT,
            "artifacts_copied": copied,
        }
        records_dir = tb.experiment_dir / RECORDS_DIR
        records_dir.mkdir(parents=True, exist_ok=True)
        _write_exclusive(records_dir / f"{record_id}.json", json.dumps(record, indent=2, sort_keys=True) + "\n")
        _write_exclusive(records_dir / f"{record_id}.md", render_survey_markdown(record))
    except BaseException as exc:
        mark_incomplete(bundle, f"resistor survey check aborted: {type(exc).__name__}: {exc}")
        raise
    finalize_bundle(bundle)
    message = (f"{status.upper()}: record {record_id}; {len(keys)} resistors x {len(tb.temperatures_c)} "
               f"temperatures x {len(RESISTOR_CORNERS)} corners; best composite at tt: "
               f"{best if judged else 'unjudged'}")
    print(message)
    print(f"record: {tb.experiment_dir / RECORDS_DIR / (record_id + '.md')}")
    print(f"raw evidence: {bundle}")
    for problem in problems:
        print(f"  - {problem}", file=out)
    return (0 if status == "pass" else 1), message


def render_survey_markdown(record: Mapping) -> str:
    """The human-readable survey record; the JSON beside it holds every reading."""
    status = record["status"]
    env = record["environment"]
    klt = record["klt"]
    toolchain = env.get("toolchain") or {}
    temps = record["temperatures_c"]
    head = " | ".join(f"{t:g} C" for t in temps)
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
        f"- Run through `klt sim` (klt {klt.get('klt_version')}, backend {klt.get('backend')}); "
        f"the report is kept as `{REPORT_COPY}` in the bundle"
        + (" with home-directory paths replaced by `$HOME`" if record.get("report_redacted") else ""),
        f"- ngspice: {env['ngspice']}",
        f"- PDK: {env['pdk'].get('name')} {env['pdk'].get('variant')} "
        f"({env['pdk'].get('version')}, via {env['pdk'].get('discovered_via')})",
        f"- PDK model library `{record['pdk_model_lib']}`, sha256 `{klt['models_lib_sha256']}`",
        f"- git: {env['git'].get('short')} on {env['git'].get('branch')}"
        + (" (dirty)" if env["git"].get("dirty") else ""),
    ]
    if toolchain.get("pinned"):
        lines.append(f"- Toolchain pins: **{'satisfied' if toolchain.get('conforms') else 'DRIFTED'}**")
    lines.append("")
    if record["problems"]:
        lines += ["## Problems", "", *[f"- {problem}" for problem in record["problems"]], ""]
    if status == "fail":
        lines += ["## Fail", "",
                  "The exclusion control does not show the gap it exists for: the uhrpoly "
                  "subcircuit's hot drift is not within 1 % of zero, or its body card's is not "
                  "below -20 %. The survey's other readings stand; the exclusion is not "
                  "demonstrated by this run.", ""]
    labels = {device.key: device.label for device in DEVICES}
    for corner in record["corners"]:
        lines += [f"## {corner}: resistance against temperature", "",
                  "R / R(25 C) - 1 at deck B's bias, per probed resistor:", "",
                  f"| Resistor | R(25 C) | {head} |", "|---|---:|" + "---|" * len(temps)]
        for key, values in record["drift_pct"][corner].items():
            cells = " | ".join(f"{values.get(f'{t:g}', float('nan')):+.3f} %" if f"{t:g}" in values
                               else "n/a" for t in temps)
            name = labels.get(key) or COMPOSITE_LABELS.get(key) or "uhrpoly body card on a plain resistor"
            lines.append(f"| {name} | {_fmt_ohm(record['r25_ohm'][corner].get(key))} | {cells} |")
        lines.append("")
    lines += [
        "## Exclusion control: the uhrpoly body coefficient",
        "",
        "The uhrpoly subcircuit's body is a voltage-expression resistor, and ngspice-47 does not",
        "apply a resistor model's `tc1`/`tc2` to one (spec Section 2.5). The control puts the deck B",
        "body's 25 C resistance on a plain resistor with the body card's own coefficients",
        f"(`tc1 = {UH_CARD_TC1:.4g}/C`, `tc2 = {UH_CARD_TC2:.3g}/C^2`, `tnom = 25 C`):",
        "",
        f"- subcircuit at 125 C: {_fmt_pct(record['exclusion_control']['subcircuit_hot_pct'])}",
        f"- body card at 125 C: {_fmt_pct(record['exclusion_control']['body_card_hot_pct'])}",
        f"- gap shown: {'yes' if record['exclusion_control']['shows_gap'] else '**no**'}",
        "",
        "The uhrpoly body's coefficient is therefore not modelled and the device is excluded as a",
        "compensating element, as the spec rules; only its heads carry a modelled coefficient.",
        "",
        "## Modelled negative drift at tt",
        "",
        "Probed resistors whose modelled resistance falls more than 0.5 % from 25 C to 125 C: "
        + (", ".join(f"`{labels[key]}`" for key in record["negative_drift_devices_tt"]) or "none")
        + ". Every modelled body coefficient is positive (xhrpoly's has the smallest 25 to 125 C "
        "secant; li1 has a slightly smaller worst absolute drift over the whole range, and both "
        "exceed the bound), so no series or parallel combination of bodies can cancel it; the only "
        "negative modelled coefficient belongs to the uhrpoly head, and the xhrpoly head carries "
        "none at all.",
        "",
        "## Sized composites (same 25 C resistance as the reference)",
        "",
        "Poly area is the bodies' W x L (the heads, contacts and spacing a layout adds per",
        "segment are not in the model); parasitic is the poly-to-substrate capacitance the model",
        "attaches to the string's terminals.",
        "",
        "| Composite | Segments | Min L | Poly area | Parasitic | Hot / cold drift at tt | at ll | at hh |",
        "|---|---:|---:|---:|---:|---|---|---|",
    ]
    ref = record["reference_costs"]
    ref_drift = record["drift_pct"]
    hot, cold = f"{temps[-1]:g}", f"{temps[0]:g}"

    def _ends(values):
        return f"{_fmt_pct(values.get(hot))} / {_fmt_pct(values.get(cold))}"

    def _largest(values):
        return f"{max(abs(v) for v in values.values()):.2f} %" if values else "n/a"

    lines.append(f"| reference (one xhrpoly) | 1 | 65.8 um | {ref['poly_area_um2']:.0f} um^2 | "
                 f"{ref['parasitic_fF']:.2f} fF | "
                 + " | ".join(_ends(ref_drift.get(c, {}).get("xhp", {})) for c in ("tt", "ll", "hh")) + " |")
    for key, composite in record["composites"].items():
        costs = composite["costs"]
        lines.append(f"| {composite['label']} | {costs['segments']} | {costs['minimum_length_um']:.3g} um | "
                     f"{costs['poly_area_um2']:.0f} um^2 | {costs['parasitic_fF']:.2f} fF | "
                     f"{_ends(composite['drift_pct']['tt'])} | {_ends(composite['drift_pct']['ll'])} | "
                     f"{_ends(composite['drift_pct']['hh'])} |")
    best = record.get("best_composite_tt")
    lines += [
        "",
        f"Best drawable composite at tt (smallest largest |drift| over -40 to 125 C): "
        + (f"`{COMPOSITE_LABELS[best]}`" if best else "unjudged") + ".",
        "",
        "Head share and ratio sensitivity (the xhrpoly head carries no modelled coefficient, so a",
        "composite's drift is the body's drift scaled by its body share):",
        "",
        "| Composite | Head share | Drift change at 125 C per 1 % head-share error |",
        "|---|---:|---:|",
    ]
    for key, composite in record["composites"].items():
        change = record["ratio_sensitivity_pct_per_1pct_share"].get(key)
        lines.append(f"| {composite['label']} | {100 * composite['head_share']:.1f} % | "
                     f"{'n/a' if change is None else f'{change:.3f} %'} |")
    lines += [
        "",
        "The larger sensitivity is to the head's coefficient itself. The PDK source carries an "
        "alternative head model commented out (\u201cto be verified\u201d: `tc1 = -4.3e-4`, "
        "`tc2 = 12e-6` at `tnom = 30 C`); under it the head-diluted strings would read:",
        "",
        "| Composite | Hot / cold drift at tt, head with no coefficient (as simulated) | with the commented-out head card |",
        "|---|---|---|",
    ]
    for key, alt in record["alternative_head_card"].items():
        lines.append(f"| {COMPOSITE_LABELS[key]} | {_ends(record['composites'][key]['drift_pct']['tt'])} | "
                     f"{_ends(alt['drift_pct'])} |")
    card = record["card_composite"]
    card_ends = " / ".join(f"{card['drift_pct'][k]:+.2f} %" for k in (hot, cold))
    lines += [
        "",
        "## What the exclusion costs (not a candidate)",
        "",
        "The two body cards sized by spec Section 2.4's rule (slopes in ohm/C balanced at 25 C) put "
        f"{card['uhrpoly_ohm']:.0f} ohm of uhrpoly in series with {card['xhrpoly_ohm']:.0f} ohm of xhrpoly "
        f"(uhrpoly/xhrpoly {card['uhrpoly_to_xhrpoly_ratio']:.3f}) and imply {card_ends} at 125 / -40 C, "
        f"with a {card['ratio_error_10pct_drift_change_pct']:.2f} % change at 125 C for a 10 % error in "
        "that ratio. ngspice does not apply the uhrpoly body's card, so this composite cannot be "
        "verified in the simulator (spec Sections 2.5 and 11) and is not a candidate; the numbers are "
        "here for the model or simulator issue that would make it one.",
        "",
        f"## Reading",
        "",
        f"Against the proposed R6 bound of +-{record['r6_bound_pct']:g} % on the resistor term alone, "
        "the drawable composites whose whole -40 to 125 C drift at tt stays inside it are: "
        + (", ".join(f"`{COMPOSITE_LABELS[k]}`" for k, holds in record["holds_r6_on_resistor_term_tt"].items() if holds)
           or "none") + " ("
        + ", ".join(f"`{COMPOSITE_LABELS[k]}` {_largest(record['composites'][k]['drift_pct']['tt'])}"
                    for k in record["composites"]) + " largest |drift|).",
        " Each gain rests on a coefficient the models carry for a head: none for the xhrpoly head",
        " (an omission, not a characterised value, and the commented-out card in the PDK source",
        " would erase it), negative and quadratic for the uhrpoly head beside a body whose card",
        " the simulator does not apply. The resistor term is also only one contribution to the",
        " held-code drift (the drift record under `sim/oscillator-drift/`). Characterization only;",
        " no spec row is signed off.",
        "",
        "## Raw evidence",
        "",
        f"Bundle `corners/{record['record_id']}/` under `sim/{record['experiment']}/`: "
        f"`{REPORT_COPY}`, the staged request, and per unit a kept deck (`<corner>_<temp>.cir`) "
        "and engine log when the run kept them.",
        "",
    ]
    return "\n".join(lines)


# ---- the oscillator drift record --------------------------------------------
#: The code held at each corner: the Section 7.1 sweeps' code nearest 16 MHz
#: at the declared solver settings (design notes, 2026-12-27).
HELD_CODES = {"tt": 139, "ll": 218, "hh": 48}
TRIM_SOURCES = tuple(f"vt{i}" for i in range(8))


def trim_row(code: int, vdd: float = 1.8) -> dict[str, list[float]]:
    """The ``--supply`` row of one trim code: the eight static trim sources."""
    row = {name: [float((code >> bit) & 1) * vdd] for bit, name in enumerate(TRIM_SOURCES)}
    row["vvdd"] = [vdd]
    return row


#: The drift bench's measurement: the mean CLK_OUT frequency over every
#: complete period in its window, as the oscillator benches take it.
F_READING = "f_clk"


def held_code_drift(readings: Mapping[float, Mapping[str, float]], name: str = F_READING,
                    reference: float = REFERENCE_TEMP_C) -> dict[str, float]:
    """``{temperature: f(T)/f(reference) - 1}`` in percent at the held code."""
    base = readings.get(reference, {}).get(name)
    if base is None:
        return {}
    return {f"{temp:g}": 100.0 * (values[name] / base - 1.0)
            for temp, values in sorted(readings.items()) if name in values}


#: The drift benches: ``reference`` is ``sim/oscillator-drift``; each DUT
#: variant's bench is ``sim/oscillator-drift-<variant>``.
def drift_experiment(variant: str) -> str:
    return DRIFT_EXPERIMENT if variant == "reference" else f"{DRIFT_EXPERIMENT}-{variant}"


DRIFT_VARIANTS = ("reference",) + DUT_VARIANTS


def drift_member_name(variant: str, corner: str) -> str:
    """The staged request stem and its batch-set output directory name."""
    return f"{variant}-{corner}"


def stage_drift(tbs: Mapping[str, Testbench], pdk: Pdk, out_root: Path, *, pdk_revision: str | None,
                timeout_s: float | None = None, capacity_retries: int | None = None) -> tuple[list[Path], Path, Path]:
    """Stage one ``klt sim`` request a (variant, corner) of the drift benches
    under ``out_root/<variant>-<corner>/``, each at its corner's held code,
    for one ``--batch-set`` submission whose members are so named. Returns
    the request paths, the batch-set's ``-o`` and its ``--report-out``."""
    from .klt_sim import prepare

    requests: list[Path] = []
    for variant in DRIFT_VARIANTS:
        tb = tbs[variant]
        for corner_name in RESISTOR_CORNERS:
            corner = resolve_corners([corner_name])[0]
            name = drift_member_name(variant, corner_name)
            request, _, _ = prepare(
                tb, pdk, [corner], out_root / name, pdk_revision=pdk_revision, request_name=name,
                supply_v=trim_row(HELD_CODES[corner_name]), timeout_s=timeout_s, solver="default",
                capacity_retries=capacity_retries, announce=False)
            requests.append(request)
    return requests, out_root / "out", out_root / "set-report.json"


def _copy_artifacts(report: Mapping, bundle: Path, base: Path, problems: list[str],
                    prefix: str = "") -> list[dict]:
    """Copy every kept deck and engine log the report points at into
    ``bundle``. A ``--portable-paths`` report names them relative to the
    run's ``-o`` directory, so ``base`` is that directory. The paths are the
    report's own claim: one that resolves (symlinks included) outside
    ``base`` is not copied and is added to ``problems``. Each file is named ``<prefix>-<artifact directory>.<cir|log>``
    so several units or reports can share one bundle."""
    copied: list[dict] = []
    root = base.resolve()
    for corner in report.get("corners", []):
        artifacts = corner.get("artifacts") or {}
        for kind, suffix in (("deck", ".cir"), ("log", ".log")):
            source = artifacts.get(kind)
            if not source:
                continue
            path = Path(source)
            if not path.is_absolute():
                path = base / path
            resolved = path.resolve()
            if not resolved.is_relative_to(root):
                problems.append(f"artifact {source!r} resolves outside the run directory {base.name!r}")
                continue
            if not resolved.is_file():
                continue
            stem = path.parent.name
            target = bundle / (f"{prefix}-{stem}{suffix}" if prefix else f"{stem}{suffix}")
            shutil.copyfile(resolved, target)
            copied.append({"unit": stem, "kind": kind, "file": target.name})
    return copied


def check_drift(tbs: Mapping[str, Testbench], pdk: Pdk, reports: Mapping[str, Mapping[str, Path]], *,
                repo_root: Path, allow_toolchain_drift: bool = False, out=None) -> tuple[int, str]:
    """Judge the drift benches' reports and write the record.

    ``tbs`` maps a variant (``reference`` or a composite's) to its bench and
    ``reports`` each variant to its report per resistor corner. Every report
    must have run its variant's netlist (the report's deck digest against the
    bench's embedded DUT) at the corner's held code over the bench's
    temperatures. A variant-corner without a report is listed ``not run`` and
    fails the record, so an unrun member stays visible.
    """
    out = sys.stderr if out is None else out
    when = _dt.datetime.now(_dt.timezone.utc)
    git = git_provenance(repo_root)
    first_tb = next(iter(tbs.values()))
    experiment_dir = first_tb.experiment_dir
    record_id, bundle = reserve_record_id(repo_root, experiment_dir, when, git)
    problems: list[str] = []
    variants: dict[str, dict] = {}
    copied: list[dict] = []
    klt_summary: dict = {}
    tc_summary: dict = {}
    banner = ""
    try:
        for variant, tb in tbs.items():
            entry = {"label": "reference (design/rcosc.spice)" if variant == "reference"
                     else f"{COMPOSITE_LABELS.get(variant, variant)} (design/rcosc_{variant}.spice)",
                     "dut": tb.dut, "corners": {}}
            for corner in RESISTOR_CORNERS:
                path = (reports.get(variant) or {}).get(corner)
                if path is None or not Path(path).is_file():
                    entry["corners"][corner] = {"status": "not run"}
                    problems.append(f"{variant}/{corner}: no report")
                    continue
                captured = read_report(path)
                report = captured.body
                tag = f"{variant}/{corner}"
                toolchain = _toolchain(pdk, report, allow_toolchain_drift, out)
                if isinstance(toolchain, tuple) and isinstance(toolchain[0], int):
                    return toolchain
                tc_summary, tc_problems = toolchain
                banner = banner or engine_banner(report)
                provenance, klt_summary = provenance_problems(report, pdk)
                local = [f"{tag}: {problem}" for problem in provenance + tc_problems]
                temps = list(tb.temperatures_c)
                expected = {(corner, temp): [F_READING, "voh", "vol"] for temp in temps}
                local += [f"{tag}: {problem}" for problem in unit_problems(report, expected)]
                if tb.netlist_sha256 != (report.get("environment") or {}).get("netlist_sha256"):
                    local.append(f"{tag}: the reported netlist digest does not match the bench's DUT")
                readings = unit_readings(report)
                by_temp = {temp: readings.get((corner, temp), {}) for temp in temps}
                row = trim_row(HELD_CODES[corner])
                for unit in report.get("corners", []):
                    supply = unit.get("supply_v") or {}
                    if unit_key(unit) in expected and any(
                            float(supply.get(name, float("nan"))) != value[0] for name, value in row.items()):
                        local.append(f"{tag} {unit_key(unit)[1]:g} C: not at the held code {HELD_CODES[corner]}")
                problems += local
                retain_bytes(captured.raw, bundle / f"{variant}-{corner}-{REPORT_COPY}")
                request, request_problems = bound_request(Path(path), report, tb, pdk, [corner])
                if request is not None:
                    retain_bytes(request.raw, bundle / f"{variant}-{corner}-{REQUEST_COPY}")
                escaped: list[str] = []
                copied += _copy_artifacts(report, bundle, Path(path).parent, escaped, f"{variant}-{corner}")
                extra = [f"{tag}: {problem}" for problem in request_problems + escaped]
                local += extra
                problems += extra
                job_ids = list(dict.fromkeys(job["job_id"] for job in fleet_jobs(report)
                                             if job and job.get("job_id")))
                entry["corners"][corner] = {
                    "status": "error" if local else "pass",
                    "held_code": HELD_CODES[corner],
                    "klt_version": klt_summary.get("klt_version"),
                    "job_ids": job_ids,
                    "job_id": job_ids[0] if len(job_ids) == 1 else None,
                    "f_hz": {f"{temp:g}": values.get(F_READING) for temp, values in by_temp.items()},
                    "drift_pct": held_code_drift(by_temp),
                    "voh_v": {f"{temp:g}": values.get("voh") for temp, values in by_temp.items()},
                    "vol_v": {f"{temp:g}": values.get("vol") for temp, values in by_temp.items()},
                    "report": f"{variant}-{corner}-{REPORT_COPY}",
                    "problems": local,
                }
            variants[variant] = entry
        status = "error" if problems else "pass"
        env = environment(pdk, banner or "unknown", repo_root, git, tc_summary)
        env["pdk"].pop("path", None)
        runs = _drift_runs(variants)
        if runs:
            versions = _klt_versions([run["klt_version"] for _, run in runs])
            klt_summary["klt_versions"] = versions
            klt_summary["klt_version"] = versions[0] if len(versions) == 1 else None
        record = {
            "record_id": record_id,
            "experiment": first_tb.experiment,
            "status": status,
            "written_utc": when.isoformat(),
            "claim": first_tb.claim,
            "problems": problems,
            "pdk_model_lib": pdk.model_lib_rel,
            "klt": klt_summary,
            "environment": env,
            "temperatures_c": list(first_tb.temperatures_c),
            "held_codes": dict(HELD_CODES),
            "r6_bound_pct": R6_BOUND_PCT,
            "variants": variants,
            "artifacts_copied": copied,
        }
        records_dir = experiment_dir / RECORDS_DIR
        records_dir.mkdir(parents=True, exist_ok=True)
        _write_exclusive(records_dir / f"{record_id}.json", json.dumps(record, indent=2, sort_keys=True) + "\n")
        _write_exclusive(records_dir / f"{record_id}.md", render_drift_markdown(record))
    except BaseException as exc:
        mark_incomplete(bundle, f"drift check aborted: {type(exc).__name__}: {exc}")
        raise
    finalize_bundle(bundle)
    message = (f"{status.upper()}: record {record_id}; {len(runs)} of {3 * len(variants)} variant-corner runs; "
               "held-code CLK_OUT drift -40 to 125 C")
    print(message)
    print(f"record: {experiment_dir / RECORDS_DIR / (record_id + '.md')}")
    print(f"raw evidence: {bundle}")
    for problem in problems:
        print(f"  - {problem}", file=out)
    return (0 if status == "pass" else 1), message


def _drift_runs(variants: Mapping) -> list[tuple[str, Mapping]]:
    """``(<variant>/<corner>, run)`` for every run that has a report."""
    return [(f"{variant}/{corner}", run) for variant, entry in variants.items()
            for corner, run in entry["corners"].items() if run["status"] != "not run"]


def _klt_versions(stamps: list) -> list[str | None]:
    """Distinct clients across reports, including merged shards and unknown stamps."""
    versions = {version or None for version in shard_leaves(stamps)}
    return sorted(versions, key=lambda version: (version is None, version))


def _format_klt_versions(stamps: list) -> str:
    return ", ".join(version or "n/a" for version in _klt_versions(stamps)) or "n/a"


def render_drift_markdown(record: Mapping) -> str:
    status = record["status"]
    env = record["environment"]
    klt = record["klt"]
    stamps = []
    run_rows = []
    for name, run in _drift_runs(record["variants"]):
        # Only legacy records omit the per-run field. An explicit null is unknown.
        stamp = run.get("klt_version", klt.get("klt_version"))
        stamps.append(stamp)
        jobs = ", ".join(run.get("job_ids", [])) or run.get("job_id") or "n/a"
        run_rows.append(f"| {name} | {jobs} | {_format_klt_versions([stamp])} |")
    temps = record["temperatures_c"]
    head = " | ".join(f"{t:g} C" for t in temps)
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
        "- Run through `klt sim` (klt "
        f"{_format_klt_versions(stamps)}, "
        f"backend {klt.get('backend')}); "
        "every report is kept in the bundle with home-directory paths replaced by `$HOME`",
        f"- ngspice: {env['ngspice']}",
        f"- PDK: {env['pdk'].get('name')} {env['pdk'].get('variant')} "
        f"({env['pdk'].get('version')}, via {env['pdk'].get('discovered_via')})",
        f"- git: {env['git'].get('short')} on {env['git'].get('branch')}"
        + (" (dirty)" if env["git"].get("dirty") else ""),
        "",
    ]
    if record["problems"]:
        lines += ["## Problems", "", *[f"- {problem}" for problem in record["problems"]], ""]
    lines += ["## Held-code frequency drift", "",
              f"CLK_OUT frequency with the code held, f(T) / f(25 C) - 1, at 1.80 V, per corner "
              f"(code tt {record['held_codes']['tt']}, ll {record['held_codes']['ll']}, "
              f"hh {record['held_codes']['hh']}):", "",
              f"| Timing resistor | Corner | f(25 C) | {head} |", "|---|---|---:|" + "---|" * len(temps)]
    for variant, entry in record["variants"].items():
        for corner, run in entry["corners"].items():
            if run["status"] == "not run":
                lines.append(f"| {entry['label']} | {corner} | not run |" + " n/a |" * len(temps))
                continue
            drift = run["drift_pct"]
            cells = " | ".join(f"{drift[f'{t:g}']:+.3f} %" if f"{t:g}" in drift else "n/a" for t in temps)
            f25 = run["f_hz"].get("25")
            lines.append(f"| {entry['label']} | {corner} | "
                         f"{'n/a' if f25 is None else f'{f25 / 1e6:.4f} MHz'} | {cells} |")
    lines += ["", "## Runs", "", "| Run | Fleet job | Client klt |", "|---|---|---|", *run_rows]
    lines += [
        "",
        "## Reading",
        "",
        f"Against the proposed R6 bound of +-{record['r6_bound_pct']:g} %, the resistor term alone "
        "(the survey record under `sim/resistor-tc/`) is only one contribution: the comparator",
        "delay's own temperature dependence and the bias current's (R_bias is xhrpoly too) move the",
        "same period. Characterization at schematic level; no spec row is signed off.",
        "",
        "## Raw evidence",
        "",
        f"Bundle `corners/{record['record_id']}/` under `sim/{record['experiment']}/`: one "
        f"`<variant>-<corner>-{REPORT_COPY}` a run, the staged requests, and per corner a kept deck "
        "and engine log when the run kept them.",
        "",
    ]
    return "\n".join(lines)
