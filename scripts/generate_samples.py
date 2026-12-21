"""Generate sample invoice images for the hackathon demo.

Produces PNG invoices in data/sample_invoices/ covering every demo scenario:
  1. exact_match     - PO number present, amount matches PO exactly
  2. within_tol      - amount within tolerance of the PO
  3. amount_mismatch - PO matches but amount differs
  4. vendor_variant  - vendor name spelled differently (fuzzy match)
  5. missing_po      - no PO number, vendor fuzzy match
  6. no_match        - vendor not in the PO store at all
  7. duplicate       - same invoice number + vendor as #1 (triggers Possible Duplicate)

Run:  python scripts/generate_samples.py
"""

from __future__ import annotations

import csv
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = PROJECT_ROOT / "data" / "sample_invoices"
OUT_DIR.mkdir(parents=True, exist_ok=True)

W, H = 800, 1000
MARGIN = 50

# Each invoice: (filename, vendor_name, invoice_number, po_number, line_items, total, note)
INVOICES = [
    (
        "01_exact_match.png",
        "Dangote Cement Plc",
        "INV-9001",
        "PO-2041",
        [("Cement (42.5N) x 500 bags", 500, 2500, 1250000)],
        1250000,
        "Exact match with PO-2041",
    ),
    (
        "02_within_tolerance.png",
        "TotalEnergies Marketing Nigeria Plc",
        "INV-9007",
        "PO-2046",
        [("AGO Diesel x 2,000 litres", 2000, 1374, 2748000)],
        2748000,
        "Within 1% tolerance of PO-2046 (2,750,000)",
    ),
    (
        "03_amount_mismatch.png",
        "Julius Berger Nigeria Plc",
        "INV-9002",
        "PO-2042",
        [("Phase 2 construction works", 1, 4800000, 4800000)],
        4800000,
        "Amount mismatch vs PO-2042 (4,500,000)",
    ),
    (
        "04_vendor_variant.png",
        "MTN Nig. Communications Ltd",
        "INV-9003",
        "PO-2043",
        [("Annual data bundle", 1, 890000, 890000)],
        890000,
        "Vendor name variant of MTN Nigeria Communications Ltd",
    ),
    (
        "05_missing_po_number.png",
        "Jumia Technologies Limited",
        "INV-9004",
        "",
        [("Q4 digital ads campaign", 1, 345000, 345000)],
        345000,
        "No PO number on invoice; vendor fuzzy match to PO-2044",
    ),
    (
        "06_no_matching_vendor.png",
        "Nonexistent Vendor Co",
        "INV-9005",
        "",
        [("Mystery consulting", 1, 999000, 999000)],
        999000,
        "Vendor not in PO store -> No Matching PO Found",
    ),
    (
        "07_duplicate.png",
        "Dangote Cement Plc",
        "INV-9001",
        "PO-2041",
        [("Cement (42.5N) x 500 bags", 500, 2500, 1250000)],
        1250000,
        "Same invoice number + vendor as #1 -> Possible Duplicate (after #1 is logged)",
    ),
    (
        "08_partial_delivery.png",
        "BUA Cement Plc",
        "INV-9008",
        "PO-2048",
        [("Cement x 500 bags", 500, 6400, 3200000)],
        3200000,
        "Billed in full, but GRN shows only 313 bags delivered -> 3-way short delivery",
    ),
]


def _font(size: int) -> ImageFont.FreeTypeFont:
    for name in ("arial.ttf", "DejaVuSans.ttf", "Arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _fmt_ngn(amount: float) -> str:
    return f"NGN {amount:,.2f}"


def render_invoice(inv) -> Image.Image:
    filename, vendor, inv_no, po_no, items, total, _note = inv
    img = Image.new("RGB", (W, H), "white")
    draw = ImageDraw.Draw(img)

    f_title = _font(26)
    f_h = _font(15)
    f_b = _font(13)
    f_small = _font(11)

    y = MARGIN
    draw.text((MARGIN, y), vendor, font=f_title, fill="black")
    y += 36
    draw.text((MARGIN, y), "INVOICE", font=f_h, fill="#555")
    y += 30

    meta = [
        ("Invoice No:", inv_no),
        ("PO Number:", po_no or "—"),
        ("Invoice Date:", "2026-12-01"),
        ("Due Date:", "2026-12-31"),
    ]
    for label, val in meta:
        draw.text((MARGIN, y), label, font=f_b, fill="#888")
        draw.text((MARGIN + 110, y), val, font=f_b, fill="black")
        y += 22

    y += 16
    # line items table header
    cols = [(MARGIN, 360), (MARGIN + 360, 130), (MARGIN + 490, 110), (MARGIN + 600, 130)]
    headers = ["Description", "Qty", "Unit Price", "Line Total"]
    draw.line([(MARGIN, y), (W - MARGIN, y)], fill="#ccc", width=1)
    y += 8
    for (x, _w), h in zip(cols, headers):
        draw.text((x, y), h, font=f_small, fill="#888")
    y += 18
    draw.line([(MARGIN, y), (W - MARGIN, y)], fill="#ccc", width=1)
    y += 8

    for desc, qty, unit, line_total in items:
        vals = [desc, str(qty), _fmt_ngn(unit), _fmt_ngn(line_total)]
        for (x, _w), v in zip(cols, vals):
            draw.text((x, y), v, font=f_b, fill="black")
        y += 24

    y += 16
    draw.line([(MARGIN, y), (W - MARGIN, y)], fill="#333", width=2)
    y += 12
    draw.text((cols[3][0] - 90, y), "TOTAL", font=f_h, fill="black")
    draw.text((cols[3][0], y), _fmt_ngn(total), font=f_h, fill="black")

    return img


def main() -> None:
    for inv in INVOICES:
        img = render_invoice(inv)
        path = OUT_DIR / inv[0]
        img.save(path)
        print(f"  wrote {path.name}  ({inv[6]})")
    print(f"\n{len(INVOICES)} sample invoices written to {OUT_DIR}")


if __name__ == "__main__":
    main()
