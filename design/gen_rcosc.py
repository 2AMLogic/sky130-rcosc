#!/usr/bin/env python3
"""Generate design/rcosc.sch, the xschem schematic of the trimmed relaxation
RC oscillator (issue #15).

The schematic is written rather than drawn because it is regular: every
device pin carries an `devices/lab_pin.sym` label at the pin's own
coordinate, so no wire routing is needed and the netlist is exactly the
net table below. Re-run after changing the sizing table and commit both:

    python3 design/gen_rcosc.py && ./design/netlist.sh

Pin coordinates are read from the sky130_fd_pr symbols (xschem units,
relative to the instance origin).  Everything the DUT instantiates is a
`sky130_fd_pr` primitive: nfet_01v8, pfet_01v8, res_high_po and
cap_mim_m3_1.
There are no behavioural sources, ideal switches or standard cells inside
the DUT.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path

HEADER = """v {xschem version=3.4.7 file_version=1.2}
G {}
K {}
V {}
S {}
E {}
"""

#: Pin coordinates per sky130_fd_pr symbol (dx, dy) in xschem units.
PINS = {
    "nfet": {"D": (20, -30), "G": (-20, 0), "S": (20, 30), "B": (20, 0)},
    "pfet": {"D": (20, 30), "G": (-20, 0), "S": (20, -30), "B": (20, 0)},
    "res": {"P": (0, -30), "M": (0, 30), "B": (-20, 0)},
    "cap": {"c0": (0, -30), "c1": (0, 30)},
}

SYMBOL = {
    "nfet": "sky130_fd_pr/nfet_01v8.sym",
    "pfet": "sky130_fd_pr/pfet_01v8.sym",
    "res": "sky130_fd_pr/res_high_po.sym",
    "cap": "sky130_fd_pr/cap_mim_m3_1.sym",
}

#: Logic gate sizing (um): minimum-length 1.8 V core devices.
LN = 0.15
WN = 0.42
WP = 0.84


@dataclass
class Sch:
    lines: list[str] = field(default_factory=list)
    x: int = 0
    y: int = 0

    def place(self, kind: str, name: str, params: str, nets: dict[str, str]) -> None:
        """One primitive with a label on every pin, laid out in a grid."""
        x, y = self.x, self.y
        self.lines.append(f"C {{{SYMBOL[kind]}}} {x} {y} 0 0 {{name={name} {params}}}")
        for pin, net in nets.items():
            dx, dy = PINS[kind][pin]
            self.lines.append(
                f"C {{devices/lab_pin.sym}} {x + dx} {y + dy} 0 1 {{name=p{name}_{pin} lab={net}}}"
            )
        self.x += 200
        if self.x > 1800:
            self.x = 0
            self.y += 200

    def fet(self, kind: str, name: str, w: float, l: float, d: str, g: str, s: str, b: str,
            mult: int = 1) -> None:
        params = f"L={l:g} W={w:g} nf=1 mult={mult} model={'nfet_01v8' if kind == 'nfet' else 'pfet_01v8'}"
        self.place(kind, name, params, {"D": d, "G": g, "S": s, "B": b})

    def res(self, name: str, w: float, l: float, plus: str, minus: str) -> None:
        self.place("res", name, f"W={w:g} L={l:g} model=res_high_po",
                   {"P": plus, "M": minus, "B": "VSS"})

    def cap(self, name: str, w: float, l: float, top: str, bot: str, mf: int = 1) -> None:
        self.place("cap", name, f"W={w:g} L={l:g} MF={mf} model=cap_mim_m3_1",
                   {"c0": top, "c1": bot})

    # -- logic gates -----------------------------------------------------
    def inv(self, name: str, a: str, y: str, wn: float = WN, wp: float = WP) -> None:
        self.fet("nfet", f"M_{name}_n", wn, LN, y, a, "VSS", "VSS")
        self.fet("pfet", f"M_{name}_p", wp, LN, y, a, "VDD", "VDD")

    def nand2(self, name: str, a: str, b: str, y: str, wn: float = WN, wp: float = WP) -> None:
        self.fet("pfet", f"M_{name}_pa", wp, LN, y, a, "VDD", "VDD")
        self.fet("pfet", f"M_{name}_pb", wp, LN, y, b, "VDD", "VDD")
        self.fet("nfet", f"M_{name}_na", wn, LN, y, a, f"{name}_mid", "VSS")
        self.fet("nfet", f"M_{name}_nb", wn, LN, f"{name}_mid", b, "VSS", "VSS")

    def nand3(self, name: str, a: str, b: str, c: str, y: str, wn: float = WN, wp: float = WP) -> None:
        for tag, g in (("a", a), ("b", b), ("c", c)):
            self.fet("pfet", f"M_{name}_p{tag}", wp, LN, y, g, "VDD", "VDD")
        self.fet("nfet", f"M_{name}_na", wn, LN, y, a, f"{name}_m1", "VSS")
        self.fet("nfet", f"M_{name}_nb", wn, LN, f"{name}_m1", b, f"{name}_m2", "VSS")
        self.fet("nfet", f"M_{name}_nc", wn, LN, f"{name}_m2", c, "VSS", "VSS")

    def tg(self, name: str, n: str, p: str, a: str, b: str, mult: int = 1) -> None:
        """Transmission gate: on when n is high and p is low."""
        self.fet("nfet", f"M_{name}_n", WN, LN, a, n, b, "VSS", mult)
        self.fet("pfet", f"M_{name}_p", WP, LN, a, p, b, "VDD", mult)


def build(sizing: dict, timing_resistor: str = "reference") -> str:
    sch = Sch()
    # ---- enable and bias --------------------------------------------------
    sch.inv("enb", "EN", "ENB")
    sch.fet("pfet", "M_bias_sw", 2.0, 0.5, "bias_top", "ENB", "VDD", "VDD")
    sch.res("R_bias", sizing["res_w"], sizing["r_bias_l"], "bias_top", "BIAS")
    sch.fet("nfet", "M_bias", 3.0, 1.0, "BIAS", "BIAS", "VSS", "VSS")
    sch.fet("pfet", "M_biasp", 3.0, 1.0, "BIASP", "BIASP", "VDD", "VDD")
    sch.fet("nfet", "M_biasm", 3.0, 1.0, "BIASP", "BIAS", "VSS", "VSS")
    # disabled: the diode nodes would otherwise decay only through
    # subthreshold leakage, keeping the comparator tails on for tens of us
    sch.fet("nfet", "M_bias_off", 1.0, 0.15, "BIAS", "ENB", "VSS", "VSS")
    sch.fet("pfet", "M_biasp_off", 1.0, 0.15, "BIASP", "EN", "VDD", "VDD")
    # ---- ratiometric reference divider (2/3, 1/3 of VDD) -------------------
    sch.fet("pfet", "M_ref_sw", 1.0, 0.5, "ref_top", "ENB", "VDD", "VDD")
    # three equal xhrpoly segments: REFP = 2/3 VDD, REFN = 1/3 VDD
    sch.res("R_ref1", sizing["res_w"], sizing["r_ref_unit_l"], "ref_top", "REFP")
    sch.res("R_ref2", sizing["res_w"], sizing["r_ref_unit_l"], "REFP", "REFN")
    sch.res("R_ref3", sizing["res_w"], sizing["r_ref_unit_l"], "REFN", "VSS")
    sch.cap("C_refp", sizing["c_ref_w"], sizing["c_ref_w"], "REFP", "VSS")
    sch.cap("C_refn", sizing["c_ref_w"], sizing["c_ref_w"], "REFN", "VSS")
    # ---- comparators: mirror-loaded pair, two inverters.  NMOS inputs for the
    # 2/3 VDD threshold (common mode near VDD), PMOS inputs for the 1/3 VDD
    # threshold (common mode near ground).  Each stage's output rails between
    # decisions and recovers slowly from that rail; the first inverter's trip
    # point is placed near the rail the output recovers from (low for the
    # NMOS-input stage, high for the PMOS-input stage). ----
    def comparator(n: str, kind: str, left: str, right: str, i1_wn: float, i1_wp: float) -> None:
        out, dl, src = f"{n}_out", f"{n}_dl", f"{n}_src"
        if kind == "n":
            sch.fet("nfet", f"M_{n}_in_l", 2.0, 1.0, dl, left, src, "VSS")
            sch.fet("nfet", f"M_{n}_in_r", 2.0, 1.0, out, right, src, "VSS")
            sch.fet("nfet", f"M_{n}_tail", 3.0, 1.0, src, "BIAS", "VSS", "VSS")
            sch.fet("pfet", f"M_{n}_mir_l", 4.0, 1.0, dl, dl, "VDD", "VDD")
            sch.fet("pfet", f"M_{n}_mir_r", 4.0, 1.0, out, dl, "VDD", "VDD")
            for node in (out, dl):
                sch.fet("pfet", f"M_{node}_keep", 0.5, 0.15, node, "EN", "VDD", "VDD")
        else:
            sch.fet("pfet", f"M_{n}_in_l", 5.0, 1.0, dl, left, src, "VDD")
            sch.fet("pfet", f"M_{n}_in_r", 5.0, 1.0, out, right, src, "VDD")
            sch.fet("pfet", f"M_{n}_tail", 3.0, 1.0, src, "BIASP", "VDD", "VDD")
            sch.fet("nfet", f"M_{n}_mir_l", 2.0, 1.0, dl, dl, "VSS", "VSS")
            sch.fet("nfet", f"M_{n}_mir_r", 2.0, 1.0, out, dl, "VSS", "VSS")
            # disabled: the NMOS mirror's gate has no pull-up once the tail
            # is off, so both outputs would drift through the first
            # inverter's trip region and keep it partly on (uA, R10)
            for node in (out, dl):
                sch.fet("nfet", f"M_{node}_keep", 0.5, 0.15, node, "ENB", "VSS", "VSS")
        sch.inv(f"{n}_i1", out, f"{n}_b1", wn=i1_wn, wp=i1_wp)
        sch.inv(f"{n}_i2", f"{n}_b1", f"CMP{n[-1].upper()}")

    # CMPH = CAP above 2/3 VDD (out high when CAP is high); CMPL = CAP below
    # 1/3 VDD (out high when CAP is low).
    comparator("cmp_h", "n", "CAP", "REFP", 1.26, 0.42)
    comparator("cmp_l", "p", "REFN", "CAP", 0.42, 1.26)
    # ---- enable-gated NAND SR latch: CHG = 1 charges the timing node ------
    sch.nand2("lat_sn", "CMPL", "EN", "SN")            # active-low set
    sch.nand2("lat_rn", "CMPH", "EN", "RN")            # active-low reset: CMPH and EN
    sch.nand2("lat_q", "SN", "CHGB", "CHG")
    sch.nand3("lat_qb", "RN", "CHG", "EN", "CHGB")     # EN=0 -> CHGB=1 -> CHG=0 (discharge)
    # ---- timing resistor drive buffer -------------------------------------
    sch.inv("drv_i1", "CHG", "drv_b1")
    sch.inv("drv_i2", "drv_b1", "DRV", wn=2.0, wp=4.0)
    if timing_resistor == "reference":
        sch.res("R_tim", sizing["r_tim_w"], sizing["r_tim_l"], "DRV", "CAP")
    else:
        # a series string from DRV to CAP, sized to the reference resistor's
        # 25 C resistance (TIMING_RESISTORS); each segment keeps its own name
        chain = TIMING_RESISTORS[timing_resistor]
        nodes = ["DRV"] + [f"RT{i}" for i in range(len(chain) - 1)] + ["CAP"]
        for i, (model, w, l) in enumerate(chain):
            sch.res(f"R_t{i}", w, l, nodes[i], nodes[i + 1])
    # ---- timing capacitor bank -------------------------------------------
    sch.cap("C_tim0", sizing["c0_w"], sizing["c0_w"], "CAP", "VSS")
    for i in range(7):
        sch.inv(f"t{i}_b", f"TRIM{i}", f"T{i}B")
        # fine unit branch: on when bit i is set
        sch.tg(f"tg_f{i}", f"TRIM{i}", f"T{i}B", "CAP", f"CF{i}", mult=2 ** i)
        sch.cap(f"C_f{i}", sizing["u_w"], sizing["u_w"], f"CF{i}", "VSS", mf=2 ** i)
        # second unit branch: a replica of the fine branch, on when bit i is
        # set and the range bit is set, so the step doubles above code 128
        sch.nand2(f"t{i}_nd", f"TRIM{i}", "TRIM7", f"T{i}DN")
        sch.tg(f"tg_d{i}", f"T{i}DA", f"T{i}DN", "CAP", f"CD{i}", mult=2 ** i)
        sch.inv(f"t{i}_di", f"T{i}DN", f"T{i}DA")
        sch.cap(f"C_d{i}", sizing["u_w"], sizing["u_w"], f"CD{i}", "VSS", mf=2 ** i)
    sch.inv("t7_b", "TRIM7", "T7B")
    # the range branch is the bit-7 fine branch: 128 fine units through one gate
    sch.tg("tg_rng", "TRIM7", "T7B", "CAP", "CRNG", mult=128)
    sch.cap("C_rng_f", sizing["u_w"], sizing["u_w"], "CRNG", "VSS", mf=127)
    sch.cap("C_rng_c", sizing["u_w"], sizing["u_w"], "CRNG", "VSS")
    # ---- divide-by-two master-slave flip-flop, T-connected -----------------
    sch.tg("ff_m1", "CHGB", "CHG", "FF_G1", "FF_M")
    sch.nand2("ff_mn", "FF_M", "EN", "FF_MB")
    sch.inv("ff_m2i", "FF_MB", "FF_M2")
    sch.tg("ff_m2", "CHG", "CHGB", "FF_M2", "FF_M")
    sch.tg("ff_s1", "CHG", "CHGB", "FF_M2", "FF_S")
    sch.nand2("ff_sn", "FF_S", "EN", "FF_G1")
    sch.inv("ff_si", "FF_G1", "FF_Q")
    sch.tg("ff_s2", "CHGB", "CHG", "FF_Q", "FF_S")
    # ---- output buffer ----------------------------------------------------
    sch.inv("out_i1", "FF_Q", "out_b1")
    sch.inv("out_i2", "out_b1", "CLK_OUT", wn=3.0, wp=6.0)

    ports = [("ipin", "VDD"), ("ipin", "VSS"), ("ipin", "EN")] + [
        ("ipin", f"TRIM{i}") for i in range(8)
    ] + [("opin", "CLK_OUT")]
    out = [HEADER,
           "T {sky130-rcosc design/rcosc.sch -- generated by design/gen_rcosc.py (issue #15)} "
           "-1400 -700 0 0 0.5 0.5 {layer=7}"]
    for k, (kind, net) in enumerate(ports):
        out.append(f"C {{devices/{kind}.sym}} {-400 - 100 * k} -600 0 0 {{name=p_{net} lab={net}}}")
    out += sch.lines
    out.append("")
    return "\n".join(out)


#: Sizing table (issue #15 design notes).  Resistors are xhrpoly
#: (`res_high_po`, 325 ohm/sq nominal) and capacitors are `cap_mim_m3_1`
#: (2 fF/um^2 nominal).
SIZING = {
    "res_w": 1.41,      # um, every non-timing resistor
    "r_bias_l": 468.0,  # um -> ~108 kOhm bias resistor (bias current ~10 uA)
    "r_ref_unit_l": 1300.0,  # um -> ~300 kOhm each; the divider draws ~2 uA
    "c_ref_w": 15.8,    # um square MIM, ~0.5 pF reference decoupling
    "r_tim_w": 2.85,    # um timing resistor width (wide part, low non-linearity)
    "r_tim_l": 65.8,    # um at W=2.85 -> ~7.5 kOhm timing resistor
    "c0_w": 22.5,       # um square fixed timing MIM, ~1.01 pF
    "u_w": 0.89,        # um square trim unit, ~2.2 fF (one unit per step to 127)
}

#: Timing-resistor variants (issue #74), each a series string from DRV to CAP
#: of short xhrpoly segments sized to the reference resistor's simulated 25 C
#: resistance at tt (7630.28 ohm, sim/resistor-tc): the model gives the
#: xhrpoly head no coefficient, so the more heads a string carries the more
#: the body's +514 ppm/C is diluted (sim/harness/resistor_tc.py sizes them).
#: Each is its own schematic and netlist (rcosc_<variant>.{sch,spice}); the
#: reference DUT and its records do not move.
TIMING_RESISTORS = {
    "seg16": [("res_high_po", 2.85, 2.925)] * 16,
    "seg47": [("res_high_po", 2.85, 0.167)] * 47,
}

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default="", help="output path (default: design/rcosc.sch, or "
                        "design/rcosc_<variant>.sch with --timing-resistor)")
    ap.add_argument("--timing-resistor", default="reference", choices=["reference", *TIMING_RESISTORS],
                    help="the timing resistor the schematic carries (issue #74)")
    args = ap.parse_args()
    out = args.out or str(Path(__file__).with_name(
        "rcosc.sch" if args.timing_resistor == "reference" else f"rcosc_{args.timing_resistor}.sch"))
    Path(out).write_text(build(SIZING, args.timing_resistor))
    print(f"wrote {out}")
