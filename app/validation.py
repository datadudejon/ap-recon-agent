from __future__ import annotations

from app.models import Invoice


def _parse_date_ok(a: str | None, b: str | None) -> bool:
    """Return True if both parse and a <= b. Returns True when either is missing/na."""
    if not a or not b:
        return True
    try:
        from dateutil import parser as dparser

        da = dparser.parse(a, fuzzy=True).date()
        db = dparser.parse(b, fuzzy=True).date()
        return da <= db
    except Exception:
        return True


def validate_extraction(invoice: Invoice) -> list[str]:
    """Deterministic, pre-LLM sanity checks on extracted invoice data.

    Catches arithmetic and structural errors that would otherwise flow straight
    into the verdict. Returns a list of human-readable warning strings.
    """
    warnings: list[str] = []

    # --- Required identity fields ---
    if not invoice.vendor_name.strip():
        warnings.append("Vendor name is missing from the extracted invoice.")
    if not invoice.invoice_number.strip():
        warnings.append("Invoice number is missing from the extracted invoice.")

    # --- Total sanity ---
    if invoice.total_amount <= 0:
        warnings.append("Invoice total could not be read (or is zero).")

    # --- Line item arithmetic ---
    for i, li in enumerate(invoice.line_items, start=1):
        computed = round(li.quantity * li.unit_price, 2)
        if li.line_total and abs(computed - li.line_total) > max(1.0, li.line_total * 0.01):
            warnings.append(
                f"Line {i} ('{li.description[:30]}'): qty x unit price = {computed:,.2f} "
                f"but line total reads {li.line_total:,.2f}."
            )

    # --- Line items vs invoice total ---
    if invoice.line_items:
        line_sum = round(sum(li.line_total for li in invoice.line_items), 2)
        if invoice.total_amount > 0 and abs(line_sum - invoice.total_amount) > max(
            1.0, invoice.total_amount * 0.01
        ):
            warnings.append(
                f"Line items sum to {line_sum:,.2f} but the stated total is "
                f"{invoice.total_amount:,.2f} — extraction or invoice error."
            )

    # --- Date ordering ---
    if not _parse_date_ok(invoice.invoice_date, invoice.due_date):
        warnings.append(
            f"Invoice date ({invoice.invoice_date}) is after due date ({invoice.due_date})."
        )

    return warnings


def has_blocking_errors(warnings: list[str]) -> bool:
    """True if extraction is too broken to reconcile safely."""
    blocking_markers = (
        "Vendor name is missing",
        "Invoice number is missing",
        "total could not be read",
    )
    return any(w.startswith(blocking_markers) for w in warnings)
