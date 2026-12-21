from __future__ import annotations

import json
import queue
import threading
from datetime import datetime

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.actions import (
    ActionStore,
    ApprovalStore,
    format_recipient,
    resolve_approver,
    send_message,
    stage_payment,
)
from app.cache import DiskCache
from app.config import PROJECT_ROOT, settings
from app.memory import Memory
from app.models import (
    ApprovalDecisionRequest,
    ConfirmRequest,
    ReconResponse,
    SendMessageRequest,
    StagePaymentRequest,
)
from app.providers.base import get_critic_provider, get_extraction_provider, get_reasoning_provider
from app.service import ReconcileService
from app.store.po_store import POStore

app = FastAPI(title="AP Invoice Reconciliation Agent")

store = POStore()
extraction_provider = get_extraction_provider()
reasoning_provider = get_reasoning_provider()
critic_provider = get_critic_provider() if settings.CRITIC_ENABLED else None
cache = DiskCache(settings.CACHE_DIR, enabled=settings.CACHE_ENABLED)
memory = Memory()
service = ReconcileService(
    store, extraction_provider, reasoning_provider, critic_provider, cache, memory
)
actions = ActionStore()
approvals = ApprovalStore()

SAMPLES_DIR = PROJECT_ROOT / "data" / "sample_invoices"
SAMPLE_LABELS = {
    "01_exact_match.png": "Exact match",
    "02_within_tolerance.png": "Within 1% tolerance",
    "03_amount_mismatch.png": "Amount mismatch",
    "04_vendor_variant.png": "Vendor name variant",
    "05_missing_po_number.png": "Missing PO number",
    "06_no_matching_vendor.png": "No matching vendor",
    "07_duplicate.png": "Duplicate of a processed invoice",
    "08_partial_delivery.png": "Partial delivery",
}


def _ensure_ready() -> None:
    if not extraction_provider.is_ready():
        raise HTTPException(
            status_code=500,
            detail=f"Extraction provider '{extraction_provider.name}' is not configured. Add your API key to .env.",
        )
    if not reasoning_provider.is_ready():
        raise HTTPException(
            status_code=500,
            detail=f"Reasoning provider '{reasoning_provider.name}' is not configured. Add its API key to .env.",
        )


def _stream_response(work) -> StreamingResponse:
    """Run `work(emit)` in a worker thread and stream its events as NDJSON."""
    q: queue.Queue = queue.Queue()

    def emit(event: dict) -> None:
        q.put(event)

    def runner() -> None:
        try:
            resp = work(emit)
            q.put({
                "stage": "complete",
                "detail": "Review ready",
                "result": resp.model_dump(mode="json"),
            })
        except Exception as exc:
            q.put({"stage": "error", "detail": str(exc)})
        finally:
            q.put(None)

    threading.Thread(target=runner, daemon=True).start()

    def gen():
        while True:
            item = q.get()
            if item is None:
                break
            yield json.dumps(item) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")


def _stream_events(work) -> StreamingResponse:
    """Like _stream_response, but the work emits its own terminal events."""
    q: queue.Queue = queue.Queue()

    def emit(event: dict) -> None:
        q.put(event)

    def runner() -> None:
        try:
            work(emit)
        except Exception as exc:
            q.put({"stage": "error", "detail": str(exc)})
        finally:
            q.put(None)

    threading.Thread(target=runner, daemon=True).start()

    def gen():
        while True:
            item = q.get()
            if item is None:
                break
            yield json.dumps(item) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")


def _summarize_batch(results: list[dict]) -> dict:
    ready = review = hold = 0
    items = []
    for entry in results:
        response = entry["response"]
        res = response.get("result", {})
        inv = response.get("invoice", {})
        status = res.get("status", "")
        if status == "Exact Match":
            ready += 1
        elif status in ("Amount Mismatch", "Possible Duplicate"):
            hold += 1
        else:
            review += 1
        items.append({
            "name": entry["name"],
            "label": entry["label"],
            "vendor": inv.get("vendor_name", ""),
            "invoice_number": inv.get("invoice_number", ""),
            "amount": inv.get("total_amount", 0),
            "currency": inv.get("currency", ""),
            "status": status,
        })
    return {
        "total": len(results),
        "ready": ready,
        "review": review,
        "hold": hold,
        "items": items,
    }


def _run_batch(names: list[str], emit) -> None:
    total = len(names)
    emit({"stage": "batch_plan", "detail": f"Planning a run across {total} invoices", "total": total})
    results = []
    for index, name in enumerate(names, 1):
        title = SAMPLE_LABELS.get(name, name)
        emit({
            "stage": "batch_start",
            "detail": f"Invoice {index} of {total}: {title}",
            "index": index,
            "total": total,
            "label": name,
            "title": title,
        })

        def per_invoice(event, _index=index, _name=name, _title=title):
            item = dict(event)
            item.update({"index": _index, "total": total, "label": _name, "title": _title})
            emit(item)

        resp = service.reconcile_upload((SAMPLES_DIR / name).read_bytes(), name, emit=per_invoice)
        results.append({"name": name, "label": title, "response": resp.model_dump(mode="json")})
        emit({
            "stage": "batch_result",
            "index": index,
            "total": total,
            "label": name,
            "title": title,
            "result": resp.model_dump(mode="json"),
        })

    emit({"stage": "batch_summary", "detail": "Run complete", "summary": _summarize_batch(results)})


@app.get("/api/health")
def health() -> dict:
    return {
        "extraction": {
            "provider": extraction_provider.name,
            "model": settings.EXTRACTION_MODEL,
            "ready": extraction_provider.is_ready(),
        },
        "reasoning": {
            "provider": reasoning_provider.name,
            "model": settings.REASONING_MODEL,
            "ready": reasoning_provider.is_ready(),
        },
        "po_count": len(store.purchase_orders),
        "grn_count": len(store.delivery_receipts),
        "critic_enabled": settings.CRITIC_ENABLED,
        "critic_model": settings.CRITIC_MODEL if settings.CRITIC_ENABLED else None,
        "planning_enabled": settings.PLANNING_ENABLED,
        "fastpath_when_clean": settings.FASTPATH_WHEN_CLEAN,
        "pdf_render_dpi": settings.PDF_RENDER_DPI,
        "cache": cache.stats(),
    }


@app.get("/api/pos")
def list_pos() -> dict:
    return {"purchase_orders": [po.model_dump() for po in store.purchase_orders]}


@app.get("/api/grns")
def list_grns() -> dict:
    return {"delivery_receipts": [g.model_dump() for g in store.delivery_receipts]}


@app.get("/api/recon-log")
def recon_log() -> dict:
    return {"entries": store.read_recon_log(limit=100)}


def _sample_files() -> list[str]:
    if not SAMPLES_DIR.exists():
        return []
    return sorted(p.name for p in SAMPLES_DIR.glob("*.png"))


@app.get("/api/samples")
def list_samples() -> dict:
    return {
        "samples": [
            {"name": n, "label": SAMPLE_LABELS.get(n, n)} for n in _sample_files()
        ]
    }


@app.post("/api/reconcile-sample", response_model=ReconResponse)
def reconcile_sample(name: str) -> ReconResponse:
    """Run the pipeline on a built-in sample invoice (one-click demo)."""
    _ensure_ready()
    if name not in set(_sample_files()):
        raise HTTPException(status_code=404, detail=f"Unknown sample invoice: {name}")
    file_bytes = (SAMPLES_DIR / name).read_bytes()
    try:
        return service.reconcile_upload(file_bytes, name)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Reconciliation failed: {exc}")


@app.post("/api/reconcile-sample-stream")
def reconcile_sample_stream(name: str) -> StreamingResponse:
    """Same as /api/reconcile-sample, streaming progress events as NDJSON."""
    _ensure_ready()
    if name not in set(_sample_files()):
        raise HTTPException(status_code=404, detail=f"Unknown sample invoice: {name}")
    file_bytes = (SAMPLES_DIR / name).read_bytes()
    return _stream_response(lambda emit: service.reconcile_upload(file_bytes, name, emit=emit))


@app.post("/api/batch/run-stream")
def batch_run_stream(names: str = "") -> StreamingResponse:
    """Autonomous inbox run across sample invoices, streamed as NDJSON."""
    _ensure_ready()
    available = _sample_files()
    selected = [n.strip() for n in names.split(",") if n.strip()] if names.strip() else available
    if not selected:
        raise HTTPException(status_code=400, detail="No invoices to run.")
    unknown = [n for n in selected if n not in set(available)]
    if unknown:
        raise HTTPException(status_code=404, detail=f"Unknown sample invoice: {unknown[0]}")
    return _stream_events(lambda emit: _run_batch(selected, emit))


@app.post("/api/reload")
def reload_store() -> dict:
    """Reload PO/GRN CSVs from disk (clears PO-first result caches via the
    store fingerprint automatically)."""
    store.reload()
    return {
        "reloaded": True,
        "po_count": len(store.purchase_orders),
        "grn_count": len(store.delivery_receipts),
    }


@app.post("/api/reconcile", response_model=ReconResponse)
async def reconcile_invoice(file: UploadFile = File(...)) -> ReconResponse:
    _ensure_ready()

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Empty file upload.")

    try:
        return service.reconcile_upload(file_bytes, file.filename or "invoice.png")
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Reconciliation failed: {exc}")


@app.post("/api/reconcile-stream")
async def reconcile_invoice_stream(file: UploadFile = File(...)) -> StreamingResponse:
    _ensure_ready()
    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Empty file upload.")
    filename = file.filename or "invoice.png"
    return _stream_response(lambda emit: service.reconcile_upload(file_bytes, filename, emit=emit))


@app.post("/api/confirm")
def confirm_reconciliation(req: ConfirmRequest) -> dict:
    """Log the human-reviewed reconciliation result to the reconciliation log."""
    result = req.result
    result.invoice = req.invoice
    result.human_confirmed = True
    result.processed_at = datetime.utcnow().isoformat(timespec="seconds") + "Z"
    store.append_recon_log(result)
    learned = []
    if req.original_invoice is not None:
        try:
            learned = memory.record_corrections(
                result.invoice.invoice_number,
                req.original_invoice.model_dump(mode="json"),
                req.invoice.model_dump(mode="json"),
            )
        except Exception:
            learned = []
    return {"logged": True, "status": result.status.value, "learned": learned}


@app.get("/api/memory")
def get_memory() -> dict:
    return memory.snapshot()


@app.get("/api/outbox")
def list_outbox() -> dict:
    return {"entries": actions.outbox(limit=100)}


@app.get("/api/payments")
def list_payments() -> dict:
    return {"entries": actions.payments(limit=100)}


@app.post("/api/actions/send-message")
def action_send_message(req: SendMessageRequest) -> dict:
    approver = resolve_approver(req.amount, req.requestor)
    recipient = req.recipient or format_recipient(approver["name"], approver["email"])
    result = send_message(
        actions,
        req.invoice_number,
        req.vendor_name,
        req.body,
        req.channel,
        req.kind,
        recipient,
        approver["email"],
    )
    approval = None
    if result.get("status") in ("recorded", "sent") and req.kind in ("approval", "exception"):
        existing = approvals.find_open(req.invoice_number)
        if existing is not None:
            approval = existing
        else:
            approval = approvals.add({
                "timestamp": datetime.utcnow().isoformat(timespec="seconds") + "Z",
                "invoice_number": req.invoice_number,
                "vendor_name": req.vendor_name,
                "amount": f"{float(req.amount or 0):.2f}",
                "currency": req.currency or "NGN",
                "po_number": req.po_number or "",
                "verdict": req.verdict,
                "due_date": req.due_date or "",
                "approver": approver["name"],
                "approver_email": approver["email"],
                "status": "Pending",
                "decided_at": "",
            })
    return {
        **result,
        "approval": approval,
        "recipient": recipient,
        "route_reason": approver["reason"],
    }


@app.get("/api/approvals")
def list_approvals() -> dict:
    return {"entries": approvals.entries(limit=100)}


@app.post("/api/approvals/decide")
def decide_approval(req: ApprovalDecisionRequest) -> dict:
    decision = req.decision.strip().title()
    if decision not in ("Approved", "Rejected"):
        raise HTTPException(status_code=400, detail="Decision must be 'Approved' or 'Rejected'.")
    updated = approvals.decide(req.invoice_number, decision)
    if updated is None:
        raise HTTPException(status_code=404, detail="No pending approval for this invoice.")
    staged = None
    if decision == "Approved" and updated.get("verdict") == "Exact Match":
        staged = stage_payment(
            actions,
            updated["invoice_number"],
            updated["vendor_name"],
            updated["amount"],
            updated.get("currency") or "NGN",
            updated.get("po_number") or None,
            updated.get("due_date") or None,
            "Exact Match",
        )
    return {"approval": updated, "staged": staged}


@app.post("/api/actions/stage-payment")
def action_stage_payment(req: StagePaymentRequest) -> dict:
    return stage_payment(
        actions,
        req.invoice_number,
        req.vendor_name,
        req.amount,
        req.currency,
        req.po_number,
        req.due_date,
        req.status,
    )


# Serve the frontend
static_dir = PROJECT_ROOT / "static"
app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")
