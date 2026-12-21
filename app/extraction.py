from __future__ import annotations

import json
from pathlib import Path

from app.config import settings
from app.jsonutil import strip_json
from app.models import Confidence, Invoice, LineItem
from app.providers.base import LLMProvider


def _render_pdf_pages(pdf_bytes: bytes) -> list[tuple[bytes, str]]:
    """Render each page of a PDF to a PNG image using PyMuPDF."""
    import fitz  # type: ignore

    images: list[tuple[bytes, str]] = []
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    for page in doc:
        pix = page.get_pixmap(dpi=settings.PDF_RENDER_DPI)
        images.append((pix.tobytes("png"), "image/png"))
    doc.close()
    return images


def _coerce_invoice(data: dict) -> Invoice:
    items = []
    for li in data.get("line_items") or []:
        try:
            items.append(
                LineItem(
                    description=str(li.get("description", "")),
                    quantity=float(li.get("quantity", 0) or 0),
                    unit_price=float(li.get("unit_price", 0) or 0),
                    line_total=float(li.get("line_total", 0) or 0),
                )
            )
        except Exception:
            continue

    total = data.get("total_amount")
    try:
        total = float(total) if total is not None else 0.0
    except (TypeError, ValueError):
        total = 0.0

    conf_raw = (data.get("extraction_confidence") or "medium").lower()
    try:
        confidence = Confidence(conf_raw)
    except ValueError:
        confidence = Confidence.medium

    return Invoice(
        vendor_name=str(data.get("vendor_name", "") or ""),
        invoice_number=str(data.get("invoice_number", "") or ""),
        invoice_date=data.get("invoice_date") or None,
        due_date=data.get("due_date") or None,
        po_number=data.get("po_number") or None,
        currency=str(data.get("currency", "NGN") or "NGN"),
        total_amount=total,
        line_items=items,
        extraction_confidence=confidence,
    )


def extract_invoice(
    file_bytes: bytes,
    filename: str,
    provider: LLMProvider,
) -> Invoice:
    """Extract structured invoice data from a PDF or image file."""
    ext = Path(filename).suffix.lower()
    raw_json = ""

    if ext == ".pdf":
        pages = _render_pdf_pages(file_bytes)
        if not pages:
            raise ValueError("Could not render any pages from the PDF.")
        # Send the first page (covers the vast majority of invoices).
        image_bytes, mime = pages[0]
        raw_json = provider.extract_invoice(image_bytes, mime)
    else:
        mime = "image/png" if ext == ".png" else "image/jpeg"
        raw_json = provider.extract_invoice(file_bytes, mime)

    data = json.loads(strip_json(raw_json))
    return _coerce_invoice(data)
