from __future__ import annotations

from typing import Any

from app.config import settings
from app.models import DeliveryReceipt, Invoice, PurchaseOrder
from app.store.po_store import POStore

# Tools the agent may call for extra detail. In the normal path the agent is
# given pre-computed findings and finalises without calling these; they exist
# for drill-down (e.g. multiple vendor candidates) and to keep the agent honest.

TOOL_DESCRIPTIONS = {
    "lookup_po": {
        "description": "Find a matching purchase order by po_number and/or vendor_name.",
        "args": {"po_number": "string (optional)", "vendor_name": "string (optional)"},
    },
    "compare_amounts": {
        "description": "Compare two amounts within a tolerance percentage.",
        "args": {"invoice_total": "float", "compared_amount": "float", "tolerance_pct": "float (optional)"},
    },
    "get_delivery_receipts": {
        "description": "Goods-received notes (GRNs) for a PO.",
        "args": {"po_number": "string"},
    },
    "check_duplicates": {
        "description": "Exact or near-duplicate invoice already processed?",
        "args": {"invoice_number": "string", "vendor_name": "string", "amount": "float (optional)"},
    },
}


def compact_po(po: PurchaseOrder) -> dict:
    return {
        "po_number": po.po_number,
        "vendor_name": po.vendor_name,
        "expected_amount": po.expected_amount,
        "currency": po.currency,
        "status": po.status,
    }


def compact_grn(g: DeliveryReceipt) -> dict:
    return {
        "grn_number": g.grn_number,
        "received_date": g.received_date,
        "received_quantity": g.received_quantity,
        "received_amount": g.received_amount,
    }


def _amount_compare(invoice_total: float, compared: float, tol: float) -> dict:
    if compared == 0:
        return {"error": "compared amount is zero"}
    diff = invoice_total - compared
    pct = abs(diff) / compared * 100
    return {
        "invoice_total": round(invoice_total, 2),
        "compared_amount": round(compared, 2),
        "difference": round(diff, 2),
        "difference_pct": round(pct, 2),
        "within_tolerance": pct <= tol,
        "tolerance_pct": tol,
    }


def gather_facts(invoice: Invoice, store: POStore) -> dict:
    """Run all deterministic checks once and return a compact digest.

    Injected into the agent's first message so it does not rediscover everything
    through multiple tool round-trips — the main token/latency saving.
    """
    tol = settings.AMOUNT_TOLERANCE_PCT

    po: PurchaseOrder | None = None
    matched_by: str | None = None
    if invoice.po_number:
        po = store.lookup_by_po_number(invoice.po_number)
        if po:
            matched_by = "po_number"
    vendor_matches = store.lookup_by_vendor(invoice.vendor_name)
    if po is None and vendor_matches:
        po = vendor_matches[0]
        matched_by = "vendor_name"

    exact_dup = store.find_duplicate(invoice.invoice_number, invoice.vendor_name)
    near = (
        None
        if exact_dup
        else store.find_near_duplicate(
            invoice.invoice_number, invoice.vendor_name, invoice.total_amount, invoice.invoice_date
        )
    )

    facts: dict[str, Any] = {
        "invoice": {
            "vendor_name": invoice.vendor_name,
            "invoice_number": invoice.invoice_number,
            "po_number": invoice.po_number,
            "total_amount": invoice.total_amount,
            "currency": invoice.currency,
            "invoice_date": invoice.invoice_date,
            "line_items": [li.model_dump() for li in invoice.line_items],
        },
        "duplicate": {"exact": exact_dup, "near": bool(near)},
        "matched_po": compact_po(po) if po else None,
        "matched_by": matched_by,
    }

    if po:
        facts["amount_vs_po"] = _amount_compare(invoice.total_amount, po.expected_amount, tol)
        grns = store.get_delivery_receipts(po.po_number)
        facts["delivery"] = {
            "count": len(grns),
            "total_received_amount": round(sum(g.received_amount for g in grns), 2),
            "receipts": [compact_grn(g) for g in grns],
        }
        if matched_by == "vendor_name" and len(vendor_matches) > 1:
            facts["other_vendor_candidates"] = [compact_po(p) for p in vendor_matches[1:4]]
    elif vendor_matches:
        facts["vendor_candidates"] = [compact_po(p) for p in vendor_matches[:3]]

    return facts


def execute_tool(
    name: str,
    args: dict[str, Any],
    store: POStore,
    invoice: Invoice,
) -> dict[str, Any]:
    if name == "lookup_po":
        po_number = args.get("po_number") or invoice.po_number
        vendor_name = args.get("vendor_name") or invoice.vendor_name
        if po_number:
            po = store.lookup_by_po_number(po_number)
            if po:
                return {"found_by_po_number": compact_po(po)}
        matches = store.lookup_by_vendor(vendor_name)
        return {"vendor_search": vendor_name, "matches": [compact_po(p) for p in matches[:3]], "count": len(matches)}

    if name == "compare_amounts":
        inv_total = float(args.get("invoice_total", invoice.total_amount))
        compared = float(args.get("compared_amount", args.get("po_expected_amount", 0)))
        tol = float(args.get("tolerance_pct", settings.AMOUNT_TOLERANCE_PCT))
        return _amount_compare(inv_total, compared, tol)

    if name == "get_delivery_receipts":
        po_number = args.get("po_number") or invoice.po_number or ""
        receipts = store.get_delivery_receipts(po_number)
        return {
            "po_number": po_number,
            "receipts": [compact_grn(g) for g in receipts],
            "count": len(receipts),
            "total_received_amount": round(sum(g.received_amount for g in receipts), 2),
        }

    if name == "check_duplicates":
        inv_num = args.get("invoice_number", invoice.invoice_number)
        vendor = args.get("vendor_name", invoice.vendor_name)
        amount = float(args.get("amount", invoice.total_amount) or 0)
        exact = store.find_duplicate(inv_num, vendor)
        near = None if exact else store.find_near_duplicate(inv_num, vendor, amount, invoice.invoice_date)
        return {
            "is_duplicate": exact or near is not None,
            "exact_duplicate": exact,
            "near_duplicate": near is not None,
        }

    return {"error": f"unknown tool: {name}"}
