"""Golden test suite for the AP reconciliation pipeline.

Offline mode (default) validates the deterministic accuracy floor — the verifier
and 3-way matching — with NO LLM call, so it runs with no API key:

    python scripts/eval.py

Live mode (--live) runs the full pipeline (vision extraction + agent + verifier)
over the sample invoice images and asserts the final status. Needs a configured
provider in .env:

    python scripts/eval.py --live
"""

from __future__ import annotations

import argparse
import csv
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agent.verifier import verify
from app.config import PROJECT_ROOT, settings
from app.models import Invoice, LineItem, ReconStatus
from app.store.po_store import POStore

# (label, invoice kwargs, expected status)
GOLDEN_CASES = [
    (
        "01 exact match",
        dict(vendor_name="Dangote Cement Plc", invoice_number="INV-9001", po_number="PO-2041",
             total_amount=1250000, line_items=[LineItem(description="Cement", quantity=500, unit_price=2500, line_total=1250000)]),
        ReconStatus.exact_match,
    ),
    (
        "02 within tolerance",
        dict(vendor_name="TotalEnergies Marketing Nigeria Plc", invoice_number="INV-9007", po_number="PO-2046",
             total_amount=2748000, line_items=[LineItem(description="Diesel", quantity=2000, unit_price=1374, line_total=2748000)]),
        ReconStatus.exact_match,
    ),
    (
        "03 amount mismatch",
        dict(vendor_name="Julius Berger Nigeria Plc", invoice_number="INV-9002", po_number="PO-2042",
             total_amount=4800000, line_items=[LineItem(description="Works", quantity=1, unit_price=4800000, line_total=4800000)]),
        ReconStatus.amount_mismatch,
    ),
    (
        "04 vendor variant",
        dict(vendor_name="MTN Nig. Communications Ltd", invoice_number="INV-9003", po_number="PO-2043",
             total_amount=890000, line_items=[LineItem(description="Data bundle", quantity=1, unit_price=890000, line_total=890000)]),
        ReconStatus.exact_match,
    ),
    (
        "05 missing PO number",
        dict(vendor_name="Jumia Technologies Limited", invoice_number="INV-9004", po_number=None,
             total_amount=345000, line_items=[LineItem(description="Ads", quantity=1, unit_price=345000, line_total=345000)]),
        ReconStatus.partial_match,
    ),
    (
        "06 no matching vendor",
        dict(vendor_name="Nonexistent Vendor Co", invoice_number="INV-9005", po_number=None,
             total_amount=999000, line_items=[LineItem(description="Consulting", quantity=1, unit_price=999000, line_total=999000)]),
        ReconStatus.no_po_found,
    ),
    (
        "08 partial delivery (3-way)",
        dict(vendor_name="BUA Cement Plc", invoice_number="INV-9008", po_number="PO-2048",
             total_amount=3200000, line_items=[LineItem(description="Cement", quantity=500, unit_price=6400, line_total=3200000)]),
        ReconStatus.amount_mismatch,
    ),
]

# filename -> expected status, for live end-to-end mode
LIVE_EXPECTATIONS = {
    "01_exact_match.png": ReconStatus.exact_match,
    "02_within_tolerance.png": ReconStatus.exact_match,
    "03_amount_mismatch.png": ReconStatus.amount_mismatch,
    "04_vendor_variant.png": ReconStatus.exact_match,
    "05_missing_po_number.png": ReconStatus.partial_match,
    "06_no_matching_vendor.png": ReconStatus.no_po_found,
    "08_partial_delivery.png": ReconStatus.amount_mismatch,
}


def _temp_store_with_log(rows: list[dict]) -> POStore:
    """A store using the real POs/GRNs but a throwaway reconciliation log."""
    tmp = Path(tempfile.mkdtemp()) / "recon_log.csv"
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(
            f,
            fieldnames=["timestamp", "invoice_number", "vendor_name", "invoice_amount",
                        "currency", "matched_po", "status", "discrepancies", "confidence",
                        "human_confirmed", "verified", "draft_message"],
        )
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return POStore(po_csv=settings.PO_CSV, grn_csv=settings.GRN_CSV, log_csv=tmp)


def run_offline() -> int:
    failures = 0
    store = _temp_store_with_log([])
    print("Offline — deterministic verifier + 3-way matching\n")
    for label, kwargs, expected in GOLDEN_CASES:
        inv = Invoice(**kwargs)
        report, discs = verify(inv, store, expected)
        ok = report.authoritative_status == expected
        mark = "PASS" if ok else "FAIL"
        if not ok:
            failures += 1
        extra = f"  ({len(discs)} discrepancy/ies)" if discs else ""
        print(f"  [{mark}] {label:32s} -> {report.authoritative_status.value}{extra}")
        if not ok:
            print(f"         expected {expected.value}; notes: {report.notes}")

    # Duplicate cases need a seeded log.
    dup_store = _temp_store_with_log([
        {"timestamp": "2026-12-01T10:00:00Z", "invoice_number": "INV-9001",
         "vendor_name": "Dangote Cement Plc", "invoice_amount": "1250000", "currency": "NGN",
         "matched_po": "PO-2041", "status": "Exact Match", "discrepancies": "",
         "confidence": "high", "human_confirmed": "yes", "verified": "yes", "draft_message": ""},
    ])
    dup_cases = [
        ("07 exact duplicate",
         dict(vendor_name="Dangote Cement Plc", invoice_number="INV-9001", po_number="PO-2041", total_amount=1250000),
         ReconStatus.possible_duplicate),
        ("09 near duplicate",
         dict(vendor_name="Dangote Cement Plc", invoice_number="INV-9099", po_number=None, total_amount=1250000),
         ReconStatus.possible_duplicate),
    ]
    for label, kwargs, expected in dup_cases:
        inv = Invoice(**kwargs)
        report, _ = verify(inv, dup_store, expected)
        ok = report.authoritative_status == expected
        mark = "PASS" if ok else "FAIL"
        if not ok:
            failures += 1
        print(f"  [{mark}] {label:32s} -> {report.authoritative_status.value}")

    total = len(GOLDEN_CASES) + len(dup_cases)
    print(f"\n{total - failures}/{total} passed")
    return 0 if failures == 0 else 1


def run_live() -> int:
    from app.agent.core import reconcile
    from app.extraction import extract_invoice
    from app.providers.base import get_extraction_provider, get_reasoning_provider

    ext = get_extraction_provider()
    rea = get_reasoning_provider()
    if not ext.is_ready() or not rea.is_ready():
        print("Live mode needs configured providers in .env. Aborting.")
        return 2

    store = POStore()
    samples = PROJECT_ROOT / "data" / "sample_invoices"
    failures = 0
    names = sorted(LIVE_EXPECTATIONS)
    print("Live — full pipeline (extraction + agent + verifier)\n")
    for name in names:
        path = samples / name
        if not path.exists():
            print(f"  [SKIP] {name} (run scripts/generate_samples.py first)")
            continue
        inv = extract_invoice(path.read_bytes(), name, ext)
        result = reconcile(inv, rea, store)
        expected = LIVE_EXPECTATIONS[name]
        ok = result.status == expected
        if not ok:
            failures += 1
        mark = "PASS" if ok else "FAIL"
        print(f"  [{mark}] {name:28s} -> {result.status.value} (expected {expected.value})")
    total = len(names)
    print(f"\n{total - failures}/{total} passed")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="run the full LLM pipeline")
    args = ap.parse_args()
    sys.exit(run_live() if args.live else run_offline())
