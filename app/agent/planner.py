from __future__ import annotations

# Inline planning: the agent states its plan in its first reply (no separate LLM
# call). This module only provides the fallback plan used for display when the
# agent does not supply one.

DEFAULT_GOAL = "Reconcile this invoice against the PO and delivery receipts."

DEFAULT_PLAN_STEPS = [
    "Use the pre-computed findings (PO match, amount, delivery, duplicates).",
    "Decide the status and list any discrepancies.",
    "Draft the approval or exception message.",
]


def default_plan() -> list[str]:
    return list(DEFAULT_PLAN_STEPS)
