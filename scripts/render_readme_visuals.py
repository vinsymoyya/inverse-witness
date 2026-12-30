"""Render the GitHub workflow overview and replay animations from checked examples."""

from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import matplotlib
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from inverse_witness.llm_tool import MirroredCatalog, ask, expected_claim, retrieve_evidence
from inverse_witness.solver import choose_sensor, interval

WIDTH = 1080
BG = "#111c2d"
PANEL = "#1a2940"
INK = "#f0f5fc"
MUTED = "#b0c3da"
LINE = "#344d69"
TEAL = "#7ee6d1"
BLUE = "#a1bcff"
GOLD = "#ffcf83"


def font(size, weight=""):
    name = "DejaVuSans" + ("-" + weight if weight else "") + ".ttf"
    return ImageFont.truetype(str(Path(matplotlib.get_data_path()) / "fonts" / "ttf" / name), size)


def text(draw, x, y, value, size=23, fill=INK, bold=False, anchor=None):
    draw.text((x, y), value, font=font(size, "Bold" if bold else ""), fill=fill, anchor=anchor)


def card(draw, box, outline=LINE, fill=PANEL):
    draw.rounded_rectangle(box, radius=14, fill=fill, outline=outline, width=2)


def arrow(draw, x1, y, x2, color=MUTED):
    draw.line((x1, y, x2, y), fill=color, width=3)
    draw.polygon(((x2, y), (x2 - 8, y - 6), (x2 - 8, y + 6)), fill=color)


def canvas(height, category, title):
    image = Image.new("RGB", (WIDTH, height), BG)
    draw = ImageDraw.Draw(image)
    text(draw, 38, 24, category, 18, TEAL, True)
    text(draw, 38, 51, title, 33, bold=True)
    return image, draw


def overview():
    image, d = canvas(382, "INVERSE WITNESS", "From sensor readings to a checkable result")
    blocks = [
        ("01", "Encode measurements", "Readings + calibration", "Bound the feasible sources"),
        ("02", "Build certificates", "Search for worst cases", "Verify by exact arithmetic"),
        ("03", "Use the result", "Query interval or", "proved inconsistency"),
    ]
    for i, (n, title, a, b) in enumerate(blocks):
        x = 38 + i * 344
        card(d, (x, 110, x + 316, 248))
        text(d, x + 18, 124, n, 18, BLUE, True)
        text(d, x + 18, 154, title, 24, bold=True)
        text(d, x + 18, 192, a, 19, MUTED)
        text(d, x + 18, 218, b, 19, MUTED)
        if i < 2:
            arrow(d, x + 319, 178, x + 341)
    card(d, (38, 267, 524, 347), TEAL)
    text(d, 56, 278, "Next measurement", 21, TEAL, True)
    text(d, 56, 312, "Rank candidates by worst-case remaining width.", 18)
    card(d, (552, 267, 1042, 347), BLUE)
    text(d, 570, 278, "LLM tool", 21, BLUE, True)
    text(d, 570, 312, "Retrieve proof and return the scoped result.", 18)
    return image


def gif(path, frames, durations):
    # Adaptive palettes per independently legible frame. One restart keeps motion bounded.
    images = [frame.quantize(colors=128) for frame in frames]
    images[0].save(path, save_all=True, append_images=images[1:],
                   duration=durations, loop=1, optimize=True, disposal=2)


def sensing_frames():
    A, y, eps, c = [[1, 1]], [1], [F(1, 10)], [1, 0]
    candidates = [[1, 0], [1, 1]]
    old = interval(A, y, eps, c)
    design = choose_sensor(A, y, eps, c, candidates, F(1, 20))
    widths = [F(cert["proof"]["upper"]) for cert in design["certificates"]]
    new = interval(A + [c], y + [F(7, 20)], eps + [F(1, 20)], c)
    assert design["selected"] == 0
    assert widths == [F(1, 10), 1]
    assert (old["lower"], old["upper"]) == (0, 1)
    assert (new["lower"], new["upper"]) == (F(3, 10), F(2, 5))

    details = [
        ("Two sources fit the reading", (
            "Observed x₁ + x₂ = 1 with ±0.10 noise.",
            "Both marked source pairs fit.",
            "Certified x₁ range  [0.00, 1.00]",
        )),
        ("Choose the next measurement", (
            f"Repeating the sum leaves width {float(widths[1]):.2f}.",
            f"Measuring x₁ directly leaves at most {float(widths[0]):.2f}.",
            "Select the direct measurement.",
        )),
        ("Update after a simulated reading", (
            "New reading of x₁  0.35 ± 0.05",
            "The feasible region shrinks to the teal band.",
            f"Certified x₁ range  [{float(new['lower']):.2f}, {float(new['upper']):.2f}]",
        )),
    ]
    for i, (title, lines) in enumerate(details):
        image, d = canvas(545, "SENSOR DESIGN  /  SYNTHETIC EXAMPLE", title)
        card(d, (38, 110, 494, 511))
        x0, y0, size = 108, 455, 304

        def xy(x, y):
            return x0 + x * size, y0 - y * size

        d.rectangle((*xy(0, 1), *xy(1, 0)), fill=BG, outline=LINE, width=2)
        strip = [(0, .9), (0, 1), (.1, 1), (1, .1), (1, 0), (.9, 0)]
        d.polygon([xy(*t) for t in strip], fill="#435b96", outline=BLUE)
        for tick in (0, .5, 1):
            text(d, xy(tick, 0)[0], y0 + 18, f"{tick:g}", 15, MUTED, anchor="mm")
            text(d, x0 - 20, xy(0, tick)[1], f"{tick:g}", 15, MUTED, anchor="mm")
        text(d, x0 - 22, 123, "x₂", 18, MUTED)
        text(d, x0 + size + 17, y0 + 8, "x₁", 18, MUTED)
        if i < 2:
            for x, y_pos in [(0, 1), (1, 0)]:
                u, v = xy(x, y_pos)
                d.ellipse((u - 7, v - 7, u + 7, v + 7), fill=GOLD)
        else:
            band = [(x, s - x) for x, s in ((.3, .9), (.3, 1.1), (.4, 1.1), (.4, .9))]
            d.polygon([xy(*t) for t in band], fill=TEAL)
        card(d, (522, 110, 1042, 511))
        text(d, 548, 138, ("READ", "SELECT", "UPDATE")[i], 18, TEAL, True)
        for j, line in enumerate(lines):
            text(d, 548, 191 + j * 54, line, 20, INK if j == 2 else MUTED, j == 2)
        text(d, 548, 451, f"Step {i + 1} of {len(details)}", 18, BLUE, True)
        yield image


def retrieval_frames():
    name = "second_order_data-0148-dropout-aware"
    catalog = ROOT / "results" / "acquisition" / "cases"
    filename = name + ".json.gz"
    pin = sha256((catalog / filename).read_bytes()).hexdigest()
    with TemporaryDirectory() as tmp:
        mirror = MirroredCatalog(Path(tmp), catalog, {filename: pin})
        evidence, source = retrieve_evidence(mirror, name)
        assert source == "mirror" and evidence["status"] == "bounded"

        def invalid_proposal(request):
            return json.dumps(dict(expected_claim(request), upper="1"))

        result = ask(mirror, name, "What is the certified interval?", invalid_proposal)
    assert result["origin"] == "verified_fallback" and result["model_outcome"] == "mismatch_upper"
    bound = result["claim"]
    bracket = f"[{float(F(bound['lower'])):.3f}, {float(F(bound['upper'])):.3f}]"
    nodes = [
        ("Primary lookup", "Case file missing", GOLD),
        ("Pinned mirror", "Digest + proof match", TEAL),
        ("Claim check", "Proposed upper = 1", GOLD),
        ("Verified result", bracket + "  (rounded)", TEAL),
    ]
    states = [
        ("Primary case file is missing", "Try the mirror using the same case ID."),
        ("Mirror copy checks out", "The pinned digest and exact interval certificates verify."),
        ("The model proposes a different bound", "Reject the mismatch and keep the verified evidence."),
        ("Return the checked interval", "The exact bounds apply to the encoded model assumptions."),
    ]
    for i, (title, line) in enumerate(states):
        image, d = canvas(338, "LLM TOOL  /  MEASURED TCLAB REPLAY", title)
        for j, (label, detail, color) in enumerate(nodes):
            x = 38 + j * 255
            card(d, (x, 112, x + 238, 205), color if i == j else LINE)
            text(d, x + 12, 127, label, 21, bold=True)
            if i >= j:
                text(d, x + 12, 167, detail, 17, color)
            if j < 3:
                arrow(d, x + 239, 159, x + 253)
        text(d, 38, 231, line, 22)
        text(d, 38, 277, f"Step {i + 1} of {len(states)}", 18, BLUE, True)
        yield image


def main():
    assets = ROOT / "assets"
    overview().save(assets / "workflow-overview.png", optimize=True)
    gif(assets / "sensor-design-walkthrough.gif", list(sensing_frames()), [2300, 2300, 4300])
    gif(assets / "llm-recovery-walkthrough.gif", list(retrieval_frames()), [1800, 1900, 2100, 4200])


if __name__ == "__main__":
    main()
