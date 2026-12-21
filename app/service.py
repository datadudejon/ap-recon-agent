from __future__ import annotations

import hashlib
import json

from app.agent.core import reconcile
from app.cache import DiskCache, sha256_hex
from app.config import settings
from app.extraction import extract_invoice
from app.models import Invoice, ReconResponse, ReconResult
from app.validation import validate_extraction


def _config_fingerprint() -> str:
    """Hash of settings that can change the reconciliation output, so a config
    change (model, tolerance, critic, fast-path) invalidates cached results."""
    fp = {
        "tolerance": settings.AMOUNT_TOLERANCE_PCT,
        "extraction": settings.EXTRACTION_MODEL,
        "reasoning": settings.REASONING_MODEL,
        "critic": settings.CRITIC_ENABLED,
        "critic_model": settings.CRITIC_MODEL if settings.CRITIC_ENABLED else None,
        "planning": settings.PLANNING_ENABLED,
        "fastpath": settings.FASTPATH_WHEN_CLEAN,
    }
    return hashlib.sha256(json.dumps(fp, sort_keys=True).encode()).hexdigest()[:16]


class ReconcileService:
    """Orchestrates extraction + reconciliation with content-addressed caching.

    Cache layers:
      - extract:<sha256(file)>                     → Invoice
      - result:<sha256(file)>:<store_state>:<cfg>  → ReconResult
    The result key includes the store state (PO/GRN/recon-log content) so that
    confirming an invoice — which changes duplicate detection — invalidates it.
    """

    def __init__(
        self,
        store,
        extraction_provider,
        reasoning_provider,
        critic_provider,
        cache: DiskCache,
        memory=None,
    ) -> None:
        self.store = store
        self.extraction_provider = extraction_provider
        self.reasoning_provider = reasoning_provider
        self.critic_provider = critic_provider
        self.cache = cache
        self.memory = memory

    def reconcile_upload(self, file_bytes: bytes, filename: str, emit=None) -> ReconResponse:
        def notify(stage: str, detail: str) -> None:
            if emit is None:
                return
            try:
                emit({"stage": stage, "detail": detail})
            except Exception:
                pass

        file_hash = sha256_hex(file_bytes)

        # 1) Extraction cache — content-addressed, never stale.
        notify("extract", "Reading the invoice")
        cached_inv = self.cache.get(f"extract:{file_hash}")
        if cached_inv is not None:
            invoice = Invoice(**cached_inv)
        else:
            invoice = extract_invoice(file_bytes, filename, self.extraction_provider)
            self.cache.set(f"extract:{file_hash}", invoice.model_dump(mode="json"))

        summary = f"{invoice.vendor_name or 'Invoice'} · {invoice.invoice_number or ''}".strip(" ·")
        if invoice.total_amount:
            summary += f" · {invoice.currency} {invoice.total_amount:,.2f}"
        notify("extracted", summary)

        memory_notes: list[str] = []
        if self.memory is not None:
            original_vendor = invoice.vendor_name
            canonical, applied = self.memory.apply_vendor_alias(invoice.vendor_name)
            if applied:
                invoice.vendor_name = canonical
                memory_notes.append(
                    f"Vendor name '{original_vendor}' was matched to '{canonical}' using an earlier correction."
                )

        # Validation is cheap + deterministic — always derive it fresh.
        warnings = validate_extraction(invoice)

        # 2) Reconciliation cache — invalidated by store/log/config/memory changes.
        state = self.store.state_fingerprint()
        mem_fp = self.memory.fingerprint() if self.memory is not None else "0"
        key = f"result:{file_hash}:{state}:{mem_fp}:{_config_fingerprint()}"
        cached_res = self.cache.get(key)
        result_hit = cached_res is not None
        if result_hit:
            result = ReconResult(**cached_res)
            result.invoice = invoice
            notify("done", "Review ready")
        else:
            result = reconcile(
                invoice,
                self.reasoning_provider,
                self.store,
                self.critic_provider,
                emit=emit,
            )
            self.cache.set(key, result.model_dump(mode="json"))

        result.extraction_warnings = warnings
        result.memory_notes = memory_notes
        return ReconResponse(invoice=invoice, result=result, cached=result_hit)

    def stats(self) -> dict:
        return self.cache.stats()
