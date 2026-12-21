from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class Confidence(str, Enum):
    high = "high"
    medium = "medium"
    low = "low"


class ReconStatus(str, Enum):
    exact_match = "Exact Match"
    amount_mismatch = "Amount Mismatch"
    partial_match = "Partial Match"
    no_po_found = "No Matching PO Found"
    possible_duplicate = "Possible Duplicate"


class LineItem(BaseModel):
    description: str = ""
    quantity: float = 0.0
    unit_price: float = 0.0
    line_total: float = 0.0


class Invoice(BaseModel):
    vendor_name: str
    invoice_number: str
    invoice_date: Optional[str] = None
    due_date: Optional[str] = None
    po_number: Optional[str] = None
    currency: str = "NGN"
    total_amount: float = 0.0
    line_items: list[LineItem] = Field(default_factory=list)
    extraction_confidence: Confidence = Confidence.medium


class PurchaseOrder(BaseModel):
    po_number: str
    vendor_name: str
    po_date: Optional[str] = None
    expected_amount: float
    currency: str = "NGN"
    status: str = "Open"
    requestor: Optional[str] = None
    notes: Optional[str] = None


class DeliveryReceipt(BaseModel):
    """A goods-received note (GRN). Enables 3-way matching: PO ↔ GRN ↔ invoice."""

    grn_number: str
    po_number: str
    vendor_name: str = ""
    received_date: Optional[str] = None
    received_quantity: float = 0.0
    received_amount: float = 0.0
    currency: str = "NGN"
    notes: Optional[str] = None


class Discrepancy(BaseModel):
    field: str
    invoice_value: str
    po_value: str
    note: str = ""


class VerificationReport(BaseModel):
    """Output of the deterministic verifier — the accuracy floor."""

    authoritative_status: ReconStatus
    agent_proposed_status: Optional[ReconStatus] = None
    agrees_with_agent: bool = True
    notes: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)


class Critique(BaseModel):
    """Output of the optional LLM critic — reviews reasoning + message quality.

    Advisory only: it never overrides the deterministic verifier's verdict.
    """

    reviewer: str = ""
    reasoning_sound: bool = True
    message_ok: bool = True
    issues: list[str] = Field(default_factory=list)
    suggested_message: Optional[str] = None
    original_message: Optional[str] = None
    revised: bool = False


class ReconResult(BaseModel):
    invoice: Invoice
    matched_po: Optional[PurchaseOrder] = None
    status: ReconStatus = ReconStatus.no_po_found
    discrepancies: list[Discrepancy] = Field(default_factory=list)
    confidence: Confidence = Confidence.medium
    draft_message: str = ""
    reasoning: str = ""
    processed_at: Optional[str] = None
    human_confirmed: bool = False

    # Extended (ambitious) fields
    agent_proposed_status: Optional[ReconStatus] = None
    verification: Optional[VerificationReport] = None
    extraction_warnings: list[str] = Field(default_factory=list)
    delivery_receipts: list[DeliveryReceipt] = Field(default_factory=list)

    # Planner / critic
    plan_goal: str = ""
    plan: list[str] = Field(default_factory=list)
    plan_history: list[list[str]] = Field(default_factory=list)
    critique: Optional[Critique] = None
    fast_path: bool = False
    memory_notes: list[str] = Field(default_factory=list)


class ReconResponse(BaseModel):
    """Full response returned to the frontend after reconciliation."""

    invoice: Invoice
    result: ReconResult
    cached: bool = False


class ConfirmRequest(BaseModel):
    """Frontend sends the (possibly edited) invoice + result back for logging."""

    invoice: Invoice
    result: ReconResult
    original_invoice: Optional[Invoice] = None


class SendMessageRequest(BaseModel):
    invoice_number: str
    vendor_name: str = ""
    body: str
    channel: str = "auto"
    kind: str = "message"
    recipient: str = ""
    amount: float = 0.0
    currency: str = "NGN"
    po_number: Optional[str] = None
    due_date: Optional[str] = None
    requestor: str = ""
    verdict: str = ""


class ApprovalDecisionRequest(BaseModel):
    invoice_number: str
    decision: str
    note: str = ""


class StagePaymentRequest(BaseModel):
    invoice_number: str
    vendor_name: str = ""
    amount: float
    currency: str = "NGN"
    po_number: Optional[str] = None
    due_date: Optional[str] = None
    status: str = ""
