from __future__ import annotations

from typing import Optional

from app.config import settings
from app.models import (
    Discrepancy,
    Invoice,
    PurchaseOrder,
    ReconStatus,
    VerificationReport,
)
from app.store.po_store import POStore

# Below this vendor-name similarity, a PO-number match is treated as suspicious.
VENDOR_MATCH_MIN = 0.6


def _fmt(amount: float) -> str:
    return f"{amount:,.2f}"


def compute_verdict(
    invoice: Invoice, store: POStore
) -> tuple[ReconStatus, list[str], list[Discrepancy]]:
    """Purely deterministic reconciliation verdict — no LLM, no trust.

    Returns (authoritative_status, notes, discrepancies). Used both by the
    verifier (to cross-check the agent) and by the optional fast-path.
    """
    tol = settings.AMOUNT_TOLERANCE_PCT
    notes: list[str] = []
    comp_discs: list[Discrepancy] = []

    # --- Deterministic facts ---
    exact_dup = store.find_duplicate(invoice.invoice_number, invoice.vendor_name)
    near_dup = (
        None
        if exact_dup
        else store.find_near_duplicate(
            invoice.invoice_number, invoice.vendor_name, invoice.total_amount, invoice.invoice_date
        )
    )

    matched_by_po_number = False
    po: Optional[PurchaseOrder] = None
    if invoice.po_number:
        po = store.lookup_by_po_number(invoice.po_number)
        matched_by_po_number = po is not None
    if po is None:
        vendor_matches = store.lookup_by_vendor(invoice.vendor_name)
        po = vendor_matches[0] if vendor_matches else None

    receipts = store.get_delivery_receipts(po.po_number) if po else []
    received_total = sum(r.received_amount for r in receipts)

    # --- Derive authoritative status ---
    if exact_dup:
        status = ReconStatus.possible_duplicate
        notes.append("Invoice number + vendor already exist in the reconciliation log.")
    elif near_dup:
        status = ReconStatus.possible_duplicate
        notes.append(
            f"Near-duplicate of a previously processed invoice from the same vendor "
            f"for a similar amount ({near_dup.get('invoice_number', '?')})."
        )
    elif po is None:
        status = ReconStatus.no_po_found
        notes.append("No purchase order matches this invoice's PO number or vendor.")
    else:
        vendor_sim = store.vendor_similarity(po.vendor_name, invoice.vendor_name)
        amount_ok = (
            po.expected_amount > 0
            and abs(invoice.total_amount - po.expected_amount)
            <= po.expected_amount * tol / 100
        )
        short_delivery = (
            bool(receipts)
            and received_total > 0
            and (invoice.total_amount - received_total) > max(1.0, received_total * tol / 100)
        )

        if invoice.total_amount > 0 and not amount_ok:
            status = ReconStatus.amount_mismatch
            diff = invoice.total_amount - po.expected_amount
            comp_discs.append(
                Discrepancy(
                    field="total_amount",
                    invoice_value=_fmt(invoice.total_amount),
                    po_value=_fmt(po.expected_amount),
                    note=f"Difference {_fmt(diff)} ({diff / po.expected_amount * 100:+.2f}% vs PO)",
                )
            )
        elif short_delivery:
            status = ReconStatus.amount_mismatch
            comp_discs.append(
                Discrepancy(
                    field="delivery",
                    invoice_value=f"billed {_fmt(invoice.total_amount)}",
                    po_value=f"received {_fmt(received_total)}",
                    note="Invoice bills more than was actually delivered (3-way mismatch).",
                )
            )
        elif vendor_sim < VENDOR_MATCH_MIN:
            status = ReconStatus.partial_match
            comp_discs.append(
                Discrepancy(
                    field="vendor_name",
                    invoice_value=invoice.vendor_name,
                    po_value=po.vendor_name,
                    note="PO number matched but the vendor name does not match this PO.",
                )
            )
        elif not matched_by_po_number:
            status = ReconStatus.partial_match
            notes.append("Matched by vendor name only — no PO number on the invoice to confirm.")
        else:
            status = ReconStatus.exact_match
            notes.append("PO number matches, amount within tolerance, delivery consistent.")

        if receipts:
            notes.append(
                f"Delivery receipts found: received value {_fmt(received_total)} "
                f"vs PO {_fmt(po.expected_amount)}."
            )

    return status, notes, comp_discs


def verify(
    invoice: Invoice,
    store: POStore,
    agent_status: ReconStatus,
    agent_discrepancies: list[Discrepancy] | None = None,
) -> tuple[VerificationReport, list[Discrepancy]]:
    """Independently recompute the reconciliation facts, cross-check the agent's
    proposed verdict, and return the report + authoritative discrepancies."""
    status, notes, comp_discs = compute_verdict(invoice, store)

    issues: list[str] = []
    agrees = status == agent_status
    if not agrees:
        issues.append(
            f"Verifier computed '{status.value}' but the agent proposed "
            f"'{agent_status.value}'. Verified verdict takes precedence."
        )

    report = VerificationReport(
        authoritative_status=status,
        agent_proposed_status=agent_status,
        agrees_with_agent=agrees,
        notes=notes,
        issues=issues,
    )

    # Merge: deterministic discrepancies win; append agent-only ones by field.
    seen = {d.field for d in comp_discs}
    for d in agent_discrepancies or []:
        if d.field not in seen:
            comp_discs.append(d)
            seen.add(d.field)

    return report, comp_discs
