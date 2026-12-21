from __future__ import annotations

import json

from app.agent.prompts import CRITIC_PROMPT
from app.jsonutil import strip_json
from app.models import Critique, Discrepancy, Invoice, ReconResult, VerificationReport
from app.providers.base import LLMProvider


def critique(
    invoice: Invoice,
    agent_result: ReconResult,
    report: VerificationReport,
    verified_discrepancies: list[Discrepancy],
    provider: LLMProvider,
) -> Critique:
    """Review the agent's reasoning + draft message against the verified facts.

    Advisory only. Returns a Critique; never overrides the verifier's verdict.
    """
    payload = {
        "invoice": invoice.model_dump(),
        "agent_proposed_status": (
            agent_result.agent_proposed_status.value
            if agent_result.agent_proposed_status
            else agent_result.status.value
        ),
        "agent_reasoning": agent_result.reasoning,
        "draft_message": agent_result.draft_message,
        "verified_status": report.authoritative_status.value,
        "verified_discrepancies": [d.model_dump() for d in verified_discrepancies],
        "verification_notes": report.notes,
    }
    user = json.dumps(payload, indent=2)

    try:
        resp = provider.chat(
            CRITIC_PROMPT, [{"role": "user", "content": user}], response_json=True
        )
        data = json.loads(strip_json(resp))
        return Critique(
            reviewer=getattr(provider, "_model", provider.name),
            reasoning_sound=bool(data.get("reasoning_sound", True)),
            message_ok=bool(data.get("message_ok", True)),
            issues=[str(i) for i in data.get("issues", []) if str(i).strip()],
            suggested_message=(data.get("suggested_message") or None),
        )
    except Exception as exc:  # never fail the reconciliation on a critic error
        return Critique(
            reviewer=getattr(provider, "_model", provider.name),
            reasoning_sound=True,
            message_ok=True,
            issues=[f"Critic unavailable: {exc}"],
        )
