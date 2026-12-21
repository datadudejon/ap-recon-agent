from __future__ import annotations

import csv
import hashlib
import re
from datetime import datetime, date
from difflib import SequenceMatcher
from pathlib import Path
from typing import Optional

from app.config import settings
from app.models import DeliveryReceipt, PurchaseOrder, ReconResult

LOG_FIELDS = [
    "timestamp",
    "invoice_number",
    "vendor_name",
    "invoice_amount",
    "currency",
    "matched_po",
    "status",
    "discrepancies",
    "confidence",
    "human_confirmed",
    "verified",
    "draft_message",
]


def _norm(s: str) -> str:
    """Normalise text for fuzzy matching: lowercase, strip ltd/plc/inc suffixes, collapse whitespace."""
    s = (s or "").lower().strip()
    s = re.sub(r"\b(ltd|limited|plc|inc|llc|co|company|ent|enterprises?|ltd\.)\b\.?", "", s)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def _parse_date(s: Optional[str]) -> Optional[date]:
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s.strip(), fmt).date()
        except ValueError:
            continue
    return None


class POStore:
    """CSV-backed store for Purchase Orders, Delivery Receipts and the Reconciliation Log."""

    def __init__(
        self,
        po_csv: Path = settings.PO_CSV,
        grn_csv: Path = settings.GRN_CSV,
        log_csv: Path = settings.RECON_LOG_CSV,
    ):
        self.po_csv = Path(po_csv)
        self.grn_csv = Path(grn_csv)
        self.log_csv = Path(log_csv)
        self._pos: list[PurchaseOrder] = []
        self._grns: list[DeliveryReceipt] = []
        self.reload()

    def reload(self) -> None:
        self._load_pos()
        self._load_grns()

    def _load_pos(self) -> None:
        self._pos = []
        if not self.po_csv.exists():
            return
        with self.po_csv.open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                self._pos.append(
                    PurchaseOrder(
                        po_number=row["po_number"].strip(),
                        vendor_name=row["vendor_name"].strip(),
                        po_date=(row.get("po_date") or "").strip() or None,
                        expected_amount=float(row["expected_amount"] or 0),
                        currency=(row.get("currency") or "NGN").strip(),
                        status=(row.get("status") or "Open").strip(),
                        requestor=(row.get("requestor") or "").strip() or None,
                        notes=(row.get("notes") or "").strip() or None,
                    )
                )

    def _load_grns(self) -> None:
        self._grns = []
        if not self.grn_csv.exists():
            return
        with self.grn_csv.open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                self._grns.append(
                    DeliveryReceipt(
                        grn_number=(row.get("grn_number") or "").strip(),
                        po_number=(row.get("po_number") or "").strip(),
                        vendor_name=(row.get("vendor_name") or "").strip(),
                        received_date=(row.get("received_date") or "").strip() or None,
                        received_quantity=float(row.get("received_quantity") or 0),
                        received_amount=float(row.get("received_amount") or 0),
                        currency=(row.get("currency") or "NGN").strip(),
                        notes=(row.get("notes") or "").strip() or None,
                    )
                )

    @property
    def purchase_orders(self) -> list[PurchaseOrder]:
        return list(self._pos)

    @property
    def delivery_receipts(self) -> list[DeliveryReceipt]:
        return list(self._grns)

    # -- lookups ----------------------------------------------------------
    def lookup_by_po_number(self, po_number: str) -> Optional[PurchaseOrder]:
        if not po_number:
            return None
        target = po_number.strip().upper()
        for po in self._pos:
            if po.po_number.strip().upper() == target:
                return po
        best, best_score = None, 0.0
        for po in self._pos:
            score = _similarity(po.po_number, po_number)
            if score > best_score:
                best, best_score = po, score
        if best and best_score >= 0.9:
            return best
        return None

    def lookup_by_vendor(self, vendor_name: str) -> list[PurchaseOrder]:
        if not vendor_name:
            return []
        scored = [(po, _similarity(po.vendor_name, vendor_name)) for po in self._pos]
        matches = [(po, s) for po, s in scored if s >= 0.6]
        matches.sort(key=lambda x: x[1], reverse=True)
        return [po for po, _ in matches]

    def vendor_similarity(self, a: str, b: str) -> float:
        return _similarity(a, b)

    def get_delivery_receipts(self, po_number: str) -> list[DeliveryReceipt]:
        if not po_number:
            return []
        target = po_number.strip().upper()
        return [g for g in self._grns if g.po_number.strip().upper() == target]

    def find_duplicate(self, invoice_number: str, vendor_name: str) -> bool:
        """Exact duplicate: same invoice number + vendor already in the log."""
        if not invoice_number or not self.log_csv.exists():
            return False
        target_inv = invoice_number.strip().lower()
        target_vendor = _norm(vendor_name)
        with self.log_csv.open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if (
                    row.get("invoice_number", "").strip().lower() == target_inv
                    and _norm(row.get("vendor_name", "")) == target_vendor
                ):
                    return True
        return False

    def find_near_duplicate(
        self,
        invoice_number: str,
        vendor_name: str,
        amount: float,
        inv_date: Optional[str],
        window_days: int = 30,
        amount_tolerance_pct: float = 0.5,
    ) -> Optional[dict]:
        """Fraud/mistake signal: same vendor, near-identical amount, different
        invoice number, within `window_days`. Returns the matching log row or None."""
        if not self.log_csv.exists():
            return None
        target_vendor = _norm(vendor_name)
        d0 = _parse_date(inv_date)
        with self.log_csv.open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if _norm(row.get("vendor_name", "")) != target_vendor:
                    continue
                if row.get("invoice_number", "").strip().lower() == invoice_number.strip().lower():
                    continue  # exact duplicate is handled separately
                try:
                    row_amount = float(row.get("invoice_amount") or 0)
                except ValueError:
                    continue
                if row_amount == 0 or amount == 0:
                    continue
                if abs(row_amount - amount) / amount * 100 <= amount_tolerance_pct:
                    if d0 and row.get("timestamp"):
                        d1 = _parse_date(row["timestamp"][:10])
                        if d1 and abs((d0 - d1).days) > window_days:
                            continue
                    return row
        return None

    def state_fingerprint(self) -> str:
        """Hash of the underlying CSV files, used to invalidate cached results
        when POs, GRNs or the reconciliation log change."""
        h = hashlib.sha256()
        for p in (self.po_csv, self.grn_csv, self.log_csv):
            h.update(p.name.encode("utf-8"))
            if p.exists():
                h.update(p.read_bytes())
        return h.hexdigest()

    def read_recon_log(self, limit: int = 100) -> list[dict]:
        """Most recent reconciliation-log rows first."""
        if not self.log_csv.exists():
            return []
        rows: list[dict] = []
        with self.log_csv.open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                rows.append(dict(row))
        rows.reverse()
        return rows[:limit]

    def append_recon_log(self, result: ReconResult) -> None:
        self.log_csv.parent.mkdir(parents=True, exist_ok=True)
        write_header = not self.log_csv.exists()
        disc = "; ".join(
            f"{d.field}: invoice={d.invoice_value} po={d.po_value}" for d in result.discrepancies
        )
        verified = "yes"
        if result.verification and not result.verification.agrees_with_agent:
            verified = "corrected"
        row = {
            "timestamp": datetime.utcnow().isoformat(timespec="seconds") + "Z",
            "invoice_number": result.invoice.invoice_number,
            "vendor_name": result.invoice.vendor_name,
            "invoice_amount": result.invoice.total_amount,
            "currency": result.invoice.currency,
            "matched_po": result.matched_po.po_number if result.matched_po else "",
            "status": result.status.value,
            "discrepancies": disc,
            "confidence": result.confidence.value,
            "human_confirmed": "yes" if result.human_confirmed else "no",
            "verified": verified,
            "draft_message": result.draft_message,
        }
        with self.log_csv.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=LOG_FIELDS)
            if write_header:
                w.writeheader()
            w.writerow({k: row.get(k, "") for k in LOG_FIELDS})
