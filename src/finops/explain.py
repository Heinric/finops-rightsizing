"""Explanations for resource owners.

The LLM receives the recommendation already computed (action, evidence, savings)
and only writes a short, plain explanation with the risk and how to verify it.
It cannot change the numbers: the output is checked so that every figure it
mentions exists in the input. Offline mode uses a template, so CI needs no key.
"""

from __future__ import annotations

import os
import re

from .models import Action, Recommendation

TEMPLATES = {
    Action.terminate_idle: (
        "{rid} looks idle ({evidence}). Stopping it saves about ${save:.2f}/month. "
        "Confirm with {owner} that nothing scheduled depends on it, then stop it first "
        "and delete after a week."
    ),
    Action.delete_unattached_volume: (
        "{rid} is a volume {evidence}. Deleting it saves about ${save:.2f}/month. "
        "Take a snapshot first if {owner} may need the data."
    ),
    Action.downsize: (
        "{rid} runs well below capacity ({evidence}). Moving from {cur} to {target} saves about "
        "${save:.2f}/month. Resize in a maintenance window and watch latency for a few days."
    ),
}


def _template(r: Recommendation) -> str:
    return TEMPLATES[r.action].format(
        rid=r.resource_id,
        evidence=r.evidence,
        save=r.monthly_savings,
        owner=r.owner_team or "the owner",
        cur=r.current_type,
        target=r.target_type,
    )


def numbers_are_grounded(text: str, r: Recommendation) -> bool:
    """Every number in the explanation must come from the recommendation itself."""
    allowed = set(re.findall(r"\d+(?:\.\d+)?", r.model_dump_json()))
    allowed |= {f"{r.monthly_savings:.2f}", f"{r.monthly_cost:.2f}"}
    return all(n in allowed for n in re.findall(r"\d+(?:\.\d+)?", text))


def explain(r: Recommendation) -> str:
    if os.getenv("LLM_PROVIDER") != "anthropic":
        return _template(r)
    import anthropic

    msg = anthropic.Anthropic().messages.create(
        model=os.getenv("LLM_MODEL", "claude-sonnet-4-5"),
        max_tokens=300,
        system=(
            "You explain cloud cost recommendations to engineers in 2 or 3 sentences. Use only the numbers "
            "given. Mention the risk and how to verify before acting."
        ),
        messages=[{"role": "user", "content": r.model_dump_json()}],
    )
    text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip()
    return text if numbers_are_grounded(text, r) else _template(r)
