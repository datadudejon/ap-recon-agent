from __future__ import annotations

import csv
import hashlib
import json
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Optional

from app.config import settings

OUTBOX_FIELDS = [
    "timestamp",
    "invoice_number",
    "vendor_name",
    "channel",
    "kind",
    "recipient",
    "status",
    "body",
]

PAYMENT_FIELDS = [
    "timestamp",
    "invoice_number",
    "vendor_name",
    "amount",
    "currency",
    "po_number",
    "status",
    "pay_date",
]

APPROVAL_FIELDS = [
    "timestamp",
    "invoice_number",
    "vendor_name",
    "amount",
    "currency",
    "po_number",
    "verdict",
    "due_date",
    "approver",
    "approver_email",
    "status",
    "decided_at",
]


class ApprovalStore:
    """CSV-backed approval requests routed to the right approver."""

    def __init__(self, path: Path = settings.APPROVALS_CSV) -> None:
        self.path = Path(path)

    def _read(self) -> list[dict]:
        if not self.path.exists():
            return []
        with self.path.open(newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def _write_all(self, rows: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=APPROVAL_FIELDS)
            writer.writeheader()
            for row in rows:
                writer.writerow({k: row.get(k, "") for k in APPROVAL_FIELDS})

    def entries(self, limit: int = 100) -> list[dict]:
        rows = self._read()
        rows.reverse()
        return rows[:limit]

    def find_open(self, invoice_number: str) -> Optional[dict]:
        target = _norm(invoice_number)
        for row in reversed(self._read()):
            if _norm(row.get("invoice_number", "")) == target and row.get("status") == "Pending":
                return row
        return None

    def add(self, row: dict) -> dict:
        rows = self._read()
        rows.append(row)
        self._write_all(rows)
        return row

    def decide(self, invoice_number: str, decision: str) -> Optional[dict]:
        rows = self._read()
        target = _norm(invoice_number)
        for row in reversed(rows):
            if _norm(row.get("invoice_number", "")) == target and row.get("status") == "Pending":
                row["status"] = decision
                row["decided_at"] = _now()
                self._write_all(rows)
                return row
        return None


def _norm(value: str) -> str:
    return (value or "").strip().lower()


def _now() -> str:
    return datetime.utcnow().isoformat(timespec="seconds") + "Z"


class ActionStore:
    """CSV-backed outbox and payments ledger for agent actions."""

    def __init__(
        self,
        outbox_csv: Path = settings.OUTBOX_CSV,
        payments_csv: Path = settings.PAYMENTS_CSV,
    ) -> None:
        self.outbox_csv = Path(outbox_csv)
        self.payments_csv = Path(payments_csv)

    def _read(self, path: Path) -> list[dict]:
        if not path.exists():
            return []
        with path.open(newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def _append(self, path: Path, fields: list[str], row: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_header = not path.exists()
        with path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            if write_header:
                writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in fields})

    def outbox(self, limit: int = 100) -> list[dict]:
        rows = self._read(self.outbox_csv)
        rows.reverse()
        return rows[:limit]

    def payments(self, limit: int = 100) -> list[dict]:
        rows = self._read(self.payments_csv)
        rows.reverse()
        return rows[:limit]

    def find_payment(self, invoice_number: str) -> Optional[dict]:
        target = _norm(invoice_number)
        for row in self._read(self.payments_csv):
            if _norm(row.get("invoice_number", "")) == target:
                return row
        return None

    def record_outbox(self, row: dict) -> None:
        self._append(self.outbox_csv, OUTBOX_FIELDS, row)

    def record_payment(self, row: dict) -> None:
        self._append(self.payments_csv, PAYMENT_FIELDS, row)


def _post_slack(webhook: str, text: str) -> bool:
    try:
        payload = json.dumps({"text": text}).encode("utf-8")
        req = urllib.request.Request(
            webhook, data=payload, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def _load_approvers() -> dict:
    path = settings.APPROVERS_JSON
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def resolve_approver(amount: float, department: str = "") -> dict:
    """Pick the approver: senior threshold first, then department, then default."""
    cfg = _load_approvers()
    try:
        amount_value = float(amount or 0)
    except (TypeError, ValueError):
        amount_value = 0.0
    senior = cfg.get("senior") or {}
    threshold = float(senior.get("threshold") or 0)
    if senior and threshold and amount_value >= threshold:
        return {
            "name": senior.get("name", "Finance Director"),
            "email": senior.get("email", ""),
            "reason": f"Amount reaches the senior approval threshold ({threshold:,.0f}).",
        }
    departments = cfg.get("departments") or {}
    entry = departments.get(department) if department else None
    if entry:
        return {
            "name": entry.get("name", ""),
            "email": entry.get("email", ""),
            "reason": f"Routed to the {department} approver.",
        }
    default = cfg.get("default") or {"name": "Finance Manager", "email": ""}
    return {
        "name": default.get("name", "Finance Manager"),
        "email": default.get("email", ""),
        "reason": "Routed to the default finance approver.",
    }


def format_recipient(name: str, email: str) -> str:
    name = (name or "").strip()
    email = (email or "").strip()
    if name and email:
        return f"{name} <{email}>"
    return name or email


def _send_email(to_email: str, subject: str, body: str) -> bool:
    if not settings.SMTP_HOST or not to_email:
        return False
    try:
        import smtplib
        from email.message import EmailMessage

        msg = EmailMessage()
        msg["Subject"] = subject or "Invoice message"
        msg["From"] = settings.SMTP_FROM
        msg["To"] = to_email
        msg.set_content(body)
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10) as server:
            server.starttls()
            if settings.SMTP_USER:
                server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.send_message(msg)
        return True
    except Exception:
        return False


def send_message(
    store: ActionStore,
    invoice_number: str,
    vendor_name: str,
    body: str,
    channel: str = "auto",
    kind: str = "message",
    recipient: str = "",
    recipient_email: str = "",
) -> dict:
    body = (body or "").strip()
    if not body:
        return {"status": "rejected", "reason": "Message body is empty."}

    channel = (channel or "auto").strip().lower()
    if channel == "auto":
        channel = "slack" if settings.SLACK_WEBHOOK_URL else "email"

    signature = hashlib.sha256(
        f"{_norm(invoice_number)}|{kind}|{body}".encode()
    ).hexdigest()
    for row in store.outbox(limit=500):
        prior = hashlib.sha256(
            f"{_norm(row.get('invoice_number', ''))}|{row.get('kind', '')}|{row.get('body', '')}".encode()
        ).hexdigest()
        if prior == signature:
            return {"status": "duplicate", "message": row}

    status = "recorded"
    if channel == "slack" and settings.SLACK_WEBHOOK_URL:
        status = "sent" if _post_slack(settings.SLACK_WEBHOOK_URL, body) else "failed"
    elif channel == "email" and settings.SMTP_HOST and recipient_email:
        status = "sent" if _send_email(recipient_email, f"Invoice {invoice_number}", body) else "failed"

    row = {
        "timestamp": _now(),
        "invoice_number": invoice_number,
        "vendor_name": vendor_name,
        "channel": channel,
        "kind": kind,
        "recipient": recipient,
        "status": status,
        "body": body,
    }
    store.record_outbox(row)
    return {"status": status, "message": row}


def stage_payment(
    store: ActionStore,
    invoice_number: str,
    vendor_name: str,
    amount: float,
    currency: str = "NGN",
    po_number: Optional[str] = None,
    due_date: Optional[str] = None,
    verdict: str = "",
) -> dict:
    if verdict != "Exact Match":
        return {
            "status": "rejected",
            "reason": "Only invoices that match the purchase order and delivery note can be staged for payment.",
        }
    if not invoice_number:
        return {"status": "rejected", "reason": "Invoice number is missing."}
    try:
        amount_value = float(amount)
    except (TypeError, ValueError):
        amount_value = 0.0
    if amount_value <= 0:
        return {"status": "rejected", "reason": "Payment amount must be greater than zero."}

    existing = store.find_payment(invoice_number)
    if existing:
        return {"status": "duplicate", "payment": existing}

    row = {
        "timestamp": _now(),
        "invoice_number": invoice_number,
        "vendor_name": vendor_name,
        "amount": f"{amount_value:.2f}",
        "currency": currency or "NGN",
        "po_number": po_number or "",
        "status": "Scheduled",
        "pay_date": due_date or "",
    }
    store.record_payment(row)
    return {"status": "staged", "payment": row}
