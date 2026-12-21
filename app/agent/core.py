from __future__ import annotations

import json
from typing import Optional

from app.agent.critic import critique
from app.agent.planner import DEFAULT_GOAL, default_plan
from app.agent.prompts import AGENT_SYSTEM_PROMPT
from app.agent.tools import TOOL_DESCRIPTIONS, execute_tool, gather_facts
from app.agent.verifier import compute_verdict, verify
from app.config import settings
from app.jsonutil import strip_json
from app.models import (
    Confidence,
    Discrepancy,
    Invoice,
    ReconResult,
    ReconStatus,
    VerificationReport,
)
from app.providers.base import LLMProvider
from app.store.po_store import POStore
from app.validation import validate_extraction

_TOOL_PHRASES = {
    "lookup_po": "Looking up the purchase order",
    "compare_amounts": "Comparing the amounts",
    "get_delivery_receipts": "Checking the delivery note",
    "check_duplicates": "Checking for duplicates",
}


def _notify(emit, stage: str, detail: str) -> None:
    if emit is None:
        return
    try:
        emit({"stage": stage, "detail": detail})
    except Exception:
        pass


def _parse_action(response: str) -> dict:
    try:
        return json.loads(strip_json(response))
    except json.JSONDecodeError:
        return {"action": "final", "result": {}, "thought": response}


def _build_result(result_obj: dict, invoice: Invoice) -> ReconResult:
    status_raw = (result_obj.get("status") or "No Matching PO Found").strip()
    try:
        status = ReconStatus(status_raw)
    except ValueError:
        status = next(
            (s for s in ReconStatus if s.value.lower() in status_raw.lower()),
            ReconStatus.no_po_found,
        )

    discrepancies = []
    for d in result_obj.get("discrepancies", []) or []:
        try:
            discrepancies.append(Discrepancy(**d))
        except Exception:
            continue

    try:
        confidence = Confidence(result_obj.get("confidence", "medium"))
    except ValueError:
        confidence = Confidence.medium

    return ReconResult(
        invoice=invoice,
        status=status,
        discrepancies=discrepancies,
        confidence=confidence,
        draft_message=result_obj.get("draft_message", ""),
        reasoning=result_obj.get("reasoning", ""),
    )


def _format_plan(steps: list[str]) -> str:
    return "\n".join(f"  {i}. {s}" for i, s in enumerate(steps, 1)) if steps else "  (none)"


def _run_agent(
    invoice: Invoice,
    provider: LLMProvider,
    store: POStore,
    findings: dict,
    goal: str,
    emit=None,
) -> tuple[ReconResult, list[list[str]]]:
    """One-pass-first ReAct loop. In the common case the agent finalises on the
    first reply using the pre-computed findings, so a clean invoice costs a
    single LLM call."""
    plan_instruction = (
        "State a brief plan in your first reply using a 'plan' array, then call a tool ONLY "
        "if the findings are insufficient, otherwise emit 'final'."
        if settings.PLANNING_ENABLED
        else "Call a tool only if the findings are insufficient; otherwise emit 'final'."
    )
    first_message = (
        f"GOAL: {goal}\n\n"
        f"INITIAL FINDINGS:\n{json.dumps(findings, separators=(',', ':'))}\n\n"
        f"{plan_instruction}\n"
        "Trust the findings. Be decisive."
    )
    messages: list[dict] = [{"role": "user", "content": first_message}]
    plan_history: list[list[str]] = []

    for _ in range(settings.MAX_AGENT_STEPS):
        action = _parse_action(provider.chat(AGENT_SYSTEM_PROMPT, messages))

        if action.get("plan"):
            newp = [str(s).strip() for s in action["plan"] if str(s).strip()]
            if newp and (not plan_history or newp != plan_history[-1]):
                plan_history.append(newp)

        name = action.get("action")
        thought = str(action.get("thought") or "").strip()

        if name in TOOL_DESCRIPTIONS:
            _notify(emit, "agent", thought or _TOOL_PHRASES.get(name, "Checking the details"))
        elif name == "replan":
            _notify(emit, "agent", thought or "Adjusting the plan")
        elif name == "final":
            _notify(emit, "agent", thought or "Finalizing the verdict")
        elif thought:
            _notify(emit, "agent", thought)

        if name == "final":
            result_obj = action.get("result", {}) or {}
            if not result_obj and "status" in action:
                result_obj = action
            return _build_result(result_obj, invoice), plan_history

        if name == "replan":
            messages.append({"role": "assistant", "content": json.dumps(action)})
            current = plan_history[-1] if plan_history else default_plan()
            messages.append({"role": "user", "content": "Plan updated:\n" + _format_plan(current)})
            continue

        if name in TOOL_DESCRIPTIONS:
            tool_result = execute_tool(name, action.get("args", {}) or {}, store, invoice)
            messages.append({"role": "assistant", "content": json.dumps(action)})
            messages.append({"role": "tool", "name": name, "content": json.dumps(tool_result)})
            continue

        messages.append({"role": "assistant", "content": json.dumps(action)})
        messages.append({"role": "user", "content": "Reply with a tool action, 'replan', or 'final'."})

    fallback = ReconResult(
        invoice=invoice,
        status=ReconStatus.no_po_found,
        confidence=Confidence.low,
        draft_message="",
        reasoning="The agent did not produce a final result within the step budget.",
    )
    return fallback, plan_history


def _fastpath_result(
    invoice: Invoice,
    store: POStore,
    status: ReconStatus,
    notes: list[str],
    discrepancies: list[Discrepancy],
) -> ReconResult:
    """Deterministic result for an unambiguous clean exact match — 0 LLM calls.

    The verifier already proved the verdict; the message is templated from the
    verified facts, so quality is identical to the agent path for this case.
    """
    po = store.lookup_by_po_number(invoice.po_number) if invoice.po_number else None
    if po is None:
        vendor_matches = store.lookup_by_vendor(invoice.vendor_name)
        po = vendor_matches[0] if vendor_matches else None

    result = ReconResult(
        invoice=invoice,
        matched_po=po,
        status=status,
        discrepancies=discrepancies,
        confidence=Confidence.high,
        reasoning="Deterministic fast-path: PO number, amount and delivery all match within tolerance.",
        fast_path=True,
    )
    result.agent_proposed_status = status
    result.verification = VerificationReport(
        authoritative_status=status,
        agent_proposed_status=status,
        agrees_with_agent=True,
        notes=list(notes),
    )
    result.plan_goal = DEFAULT_GOAL
    result.plan_history = [default_plan()]
    result.plan = result.plan_history[0]
    if po:
        result.delivery_receipts = store.get_delivery_receipts(po.po_number)
        result.draft_message = (
            f"Invoice {invoice.invoice_number} from {invoice.vendor_name} for "
            f"{invoice.currency} {invoice.total_amount:,.2f} matches PO {po.po_number} and the "
            f"delivery record. Please approve for payment."
        )
    else:
        result.draft_message = (
            f"Invoice {invoice.invoice_number} from {invoice.vendor_name} for "
            f"{invoice.currency} {invoice.total_amount:,.2f} is ready for approval."
        )
    return result


def reconcile(
    invoice: Invoice,
    provider: LLMProvider,
    store: POStore,
    critic_provider: Optional[LLMProvider] = None,
    emit=None,
) -> ReconResult:
    """Fast-path (optional) → prefetch facts → agent → verify → gated critic."""
    goal = DEFAULT_GOAL

    # 0. Optional deterministic fast-path: skip the agent entirely on clean,
    #    unambiguous exact matches (toggle: FASTPATH_WHEN_CLEAN).
    if settings.FASTPATH_WHEN_CLEAN:
        status, notes, discs = compute_verdict(invoice, store)
        warnings = validate_extraction(invoice)
        if (
            status == ReconStatus.exact_match
            and invoice.extraction_confidence == Confidence.high
            and not warnings
        ):
            _notify(emit, "verify", "Checking the invoice against the purchase order and delivery note")
            return _fastpath_result(invoice, store, status, notes, discs)

    # 1. Prefetch deterministic facts (0 LLM calls).
    findings = gather_facts(invoice, store)
    _notify(emit, "review", "Matching the invoice against the purchase order and delivery records")

    # 2. Agent — typically finalises on the first reply using the findings.
    agent_result, plan_history = _run_agent(invoice, provider, store, findings, goal, emit=emit)

    # 3. Verify (deterministic — the accuracy floor).
    _notify(emit, "verify", "Double-checking the result against the records")
    report, verified_discrepancies = verify(
        invoice, store, agent_result.status, agent_result.discrepancies
    )
    result = agent_result
    result.agent_proposed_status = agent_result.status
    result.status = report.authoritative_status
    result.verification = report
    result.discrepancies = verified_discrepancies
    result.plan_goal = goal
    result.plan_history = plan_history or [default_plan()]
    result.plan = result.plan_history[0]

    # Matched PO comes from the store (deterministic), not the model.
    po = store.lookup_by_po_number(invoice.po_number) if invoice.po_number else None
    if po is None:
        vendor_matches = store.lookup_by_vendor(invoice.vendor_name)
        po = vendor_matches[0] if vendor_matches else None
    result.matched_po = po
    if po:
        result.delivery_receipts = store.get_delivery_receipts(po.po_number)

    # Confidence.
    if invoice.extraction_confidence == Confidence.low:
        result.confidence = Confidence.low
    elif not report.agrees_with_agent:
        result.confidence = Confidence.low
    elif invoice.extraction_confidence == Confidence.high and report.agrees_with_agent:
        result.confidence = Confidence.high
    else:
        result.confidence = Confidence.medium

    # 4. Critic (optional). Only run on non-trivial invoices unless forced —
    #    a clean exact match rarely needs a second opinion.
    if settings.CRITIC_ENABLED and critic_provider is not None and critic_provider.is_ready():
        risky = (not report.agrees_with_agent) or result.status != ReconStatus.exact_match
        if risky or settings.CRITIC_ALWAYS:
            _notify(emit, "critic", "Running a second-opinion check on the message")
            cr = critique(invoice, agent_result, report, verified_discrepancies, critic_provider)
            result.critique = cr
            if not cr.message_ok and cr.suggested_message:
                cr.original_message = result.draft_message
                result.draft_message = cr.suggested_message
                cr.revised = True

    return result
