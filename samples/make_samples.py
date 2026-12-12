#!/usr/bin/env python3
"""Generate the synthetic sample screenshots and their labelled manifest.

Every design is fictional (brand, name, email, website). Each variant adds exactly one
defect to the clean design, so the expected labels follow from how the image was built.

    python samples/make_samples.py        # writes samples/*.png and samples/manifest.xlsx
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

W, H = 2000, 1280                      # screenshot size
BLEED = (40, 80, 1960, 1240)           # outer bleed edge (blue outline)
SAFETY_INSET = 80                      # dashed safety line, inset from the bleed edge
CANVAS_BG = (243, 243, 243)
OUTLINE = (110, 160, 230)
SAFETY = (120, 150, 130)
TEAL = (20, 110, 120)
CREAM = (246, 236, 214)
NAVY = (25, 40, 70)
WHITE = (255, 255, 255)


def font(size: int, bold: bool = False):
    for path in ("/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/Supplemental/Arial.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(path, size, index=1 if bold and path.endswith(".ttc") else 0)
        except OSError:
            continue
    return ImageFont.load_default(size)


def dashed_rect(d: ImageDraw.ImageDraw, box, colour, dash=14, gap=10, width=2):
    x0, y0, x1, y1 = box
    for x in range(x0, x1, dash + gap):
        d.line([(x, y0), (min(x + dash, x1), y0)], fill=colour, width=width)
        d.line([(x, y1), (min(x + dash, x1), y1)], fill=colour, width=width)
    for y in range(y0, y1, dash + gap):
        d.line([(x0, y), (x0, min(y + dash, y1))], fill=colour, width=width)
        d.line([(x1, y), (x1, min(y + dash, y1))], fill=colour, width=width)


def qr_like(d: ImageDraw.ImageDraw, x, y, size, seed=7):
    """A QR-style block pattern (not a real, scannable code)."""
    d.rounded_rectangle([x - 40, y - 40, x + size + 40, y + size + 40], radius=40, fill=WHITE)
    cells = 29
    c = size / cells
    rng = random.Random(seed)
    for i in range(cells):
        for j in range(cells):
            if rng.random() < 0.45:
                d.rectangle([x + i * c, y + j * c, x + (i + 1) * c - 1, y + (j + 1) * c - 1], fill=NAVY)
    for fx, fy in ((0, 0), (cells - 7, 0), (0, cells - 7)):
        X, Y = x + fx * c, y + fy * c
        d.rectangle([X, Y, X + 7 * c, Y + 7 * c], fill=WHITE)
        d.rectangle([X, Y, X + 7 * c - 1, Y + 7 * c - 1], outline=NAVY, width=int(c))
        d.rectangle([X + 2 * c, Y + 2 * c, X + 5 * c - 1, Y + 5 * c - 1], fill=NAVY)


def design(*, white_edges=False, text_outside=False, low_contrast=False, framed=False) -> Image.Image:
    im = Image.new("RGB", (W, H), CANVAS_BG)
    d = ImageDraw.Draw(im)
    x0, y0, x1, y1 = BLEED
    # artwork background: fills the bleed area unless the white-edge defect is added
    inset = 45 if white_edges else 0
    d.rectangle([x0, y0, x1, y1], fill=WHITE)
    d.rectangle([x0 + inset, y0, x1 - inset, y1], fill=TEAL)
    if framed:  # deliberate, even frame that is part of the artwork
        d.rectangle([x0, y0, x1, y1], outline=NAVY, width=60)
    sx0, sy0, sx1, sy1 = x0 + SAFETY_INSET, y0 + SAFETY_INSET, x1 - SAFETY_INSET, y1 - SAFETY_INSET
    # logo + brand
    d.ellipse([220, 250, 400, 430], fill=CREAM)
    d.text((310, 340), "L", fill=TEAL, font=font(110, True), anchor="mm")
    d.text((450, 300), "LUMEN BAKERY", fill=CREAM, font=font(96, True))
    tagline_fill = (40, 128, 138) if low_contrast else CREAM
    d.text((455, 410), "Sourdough · Pastry · Coffee", fill=tagline_fill, font=font(40 if not low_contrast else 26))
    # person
    d.text((220, 640), "Sam Rivera", fill=WHITE, font=font(84, True))
    d.text((222, 750), "HEAD BAKER", fill=CREAM, font=font(40))
    # contact: crosses the safety line (and the trim) when text_outside is set
    if text_outside:
        d.text((220, sy1 - 18), "sam@lumen-bakery.example", fill=WHITE, font=font(50))
        d.text((1550, 118), "lumen-bakery.example", fill=WHITE, font=font(36))
    else:
        d.text((220, 960), "sam@lumen-bakery.example", fill=WHITE, font=font(50))
        d.text((220, 1030), "lumen-bakery.example", fill=CREAM, font=font(44))
    qr_like(d, 1420, 560, 380)
    # editor overlays: dashed safety line and blue bleed outline
    dashed_rect(d, (sx0, sy0, sx1, sy1), SAFETY)
    d.rectangle([x0 - 2, y0 - 2, x1 + 2, y1 + 2], outline=OUTLINE, width=3)
    return im


def main():
    clean = design()
    variants = {
        "clean.png": (clean, set(), set(), "Clean design: no defects"),
        "white_edges.png": (design(white_edges=True), {"unintended_white_lines", "border_intent", "insufficient_bleed"}, set(),
                            "Background stops 45 px short of the bleed edge on the left and right"),
        "blurred.png": (clean.filter(ImageFilter.GaussianBlur(5)), {"visible_blur", "text_readability"}, set(),
                        "Clean design with Gaussian blur, radius 5 px"),
        "pixelated.png": (clean.resize((W // 10, H // 10), Image.BILINEAR).resize((W, H), Image.NEAREST),
                          {"visible_pixelation", "text_readability"}, {"visible_blur"},
                          "Clean design shrunk 10x then enlarged: blocky. Blur left unlabelled (ambiguous)"),
        "text_outside_safety.png": (design(text_outside=True), {"text_outside_safety_area", "content_outside_safety_area"}, set(),
                                    "Email crosses the bottom safety line; website sits outside it at the top right"),
        "low_contrast_text.png": (design(low_contrast=True), {"text_readability"}, set(),
                                  "Tagline is small and teal on teal"),
        "intentional_border.png": (design(framed=True), set(), set(),
                                   "Even navy frame on all four sides, part of the artwork: an intentional border"),
    }
    from openpyxl import load_workbook
    import io
    from pqv.core import load_checks
    from pqv.excel import template_xlsx
    cfg = load_checks()
    ids = [c["id"] for c in cfg["checks"]]
    wb = load_workbook(io.BytesIO(template_xlsx(cfg)))
    ws = wb["Manifest"]
    ws.delete_rows(2)
    for name, (img, flags, blank, note) in variants.items():
        img.save(HERE / name, optimize=True)
        ws.append([name, "Business card", "3.5 x 2 in", note] +
                  [None if c in blank else ("Flag" if c in flags else "Pass") for c in ids])
        print("wrote", name)
    wb.save(HERE / "manifest.xlsx")
    print("wrote manifest.xlsx")


if __name__ == "__main__":
    main()
