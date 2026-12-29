"""Rectangles for the isolated bit-0 trim cell. All coordinates are in µm."""

LAYERS = {
    "nwell": (64, 20),
    "diff": (65, 20),
    "tap": (65, 44),
    "poly": (66, 20),
    "nsdm": (93, 44),
    "psdm": (94, 20),
    "npc": (95, 20),
    "licon": (66, 44),
    "li": (67, 20),
    "mcon": (67, 44),
    "m1": (68, 20),
    "via1": (68, 44),
    "m2": (69, 20),
    "via2": (69, 44),
    "m3": (70, 20),
    "via3": (70, 44),
    "m4": (71, 20),
    "capm": (89, 44),
}


def cell(plate_width=1.0):
    """Shape request for klt draw. The alternate plate is the DRC control."""
    shapes, labels = [], []

    def rect(layer, left, bottom, right, top):
        coords = [round(v, 3) for v in (left, bottom, right, top)]
        shapes.append({"layer": LAYERS[layer], "rect_um": coords})

    def pad(layer, x, y, width):
        r = width / 2
        rect(layer, x - r, y - r, x + r, y + r)

    def contact(x, y):
        # licon up from diffusion, tap or poly, through li and mcon to M1.
        for layer, width in [("licon", 0.17), ("li", 0.34), ("mcon", 0.17), ("m1", 0.34)]:
            pad(layer, x, y, width)

    def pin(name, x, y):
        labels.append({"layer": [68, 5], "text": name, "at_um": [x, y]})

    # Parallel N/P devices. Both share the CAP (left) and CF0 (right) M1 tracks.
    for y, width, gate_y, gate, implant, tap_implant, rail in [
        (0, 0.42, -0.80, "TRIM0", "nsdm", "psdm", "VSS"),
        (2, 0.84, 2.95, "T0B", "psdm", "nsdm", "VDD"),
    ]:
        rect("diff", 1.085, y - width / 2, 2.115, y + width / 2)
        rect(implant, 0.955, y - width / 2 - 0.13, 2.245, y + width / 2 + 0.13)
        rect(
            "poly",
            1.525,
            min(gate_y, y - width / 2 - 0.15),
            1.675,
            max(gate_y, y + width / 2 + 0.15),
        )
        pad("poly", 1.60, gate_y, 0.34)
        pad("npc", 1.60, gate_y, 0.46)
        contact(1.60, gate_y)
        pin(gate, 1.60, gate_y)
        for x in (1.25, 1.95):
            contact(x, y)
        pad("tap", 0.20, y, 0.42)
        pad(tap_implant, 0.20, y, 0.68)
        contact(0.20, y)
        pin(rail, 0.20, y)

    rect("nwell", -0.35, 1.25, 2.50, 2.75)
    for x in (1.25, 1.95):
        rect("m1", x - 0.15, 0, x + 0.15, 2)
    pin("CAP", 1.25, 1)
    pin("CF0", 1.95, 1)  # Internal net, included in the lateral coupling pass.

    # VSS reaches the M3 bottom plate on M2. The via2 lands outside capm.
    for layer, width in [("m1", 0.40), ("via1", 0.15), ("m2", 0.40)]:
        pad(layer, 0.20, 0, width)
    rect("m2", 0.20, -0.20, 5.25, 0.20)
    pad("via2", 5, 0, 0.20)
    rect("m3", 4.33, -0.25, 5.67, 1.67)

    # CF0 comes up to M4 away from the bottom plate and contacts capm from above.
    for layer, width in [
        ("via1", 0.15),
        ("m2", 0.50),
        ("via2", 0.20),
        ("m3", 0.55),
        ("via3", 0.20),
        ("m4", 0.55),
    ]:
        pad(layer, 1.95, 1, width)
    rect("m4", 1.95, 0.80, 5.25, 1.20)
    pad("via3", 5, 1, 0.20)
    pad("capm", 5, 1, plate_width)
    return {"dbu_um": 0.001, "shapes": shapes, "labels": labels}
