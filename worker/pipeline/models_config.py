"""Which Gemini model each role uses (fast, reason, deep, vision, embed),
and which roles each agent may use. Change models in .env (RG_MODEL_*).
"""

from __future__ import annotations

import os

from pipeline import opa

_DEFAULTS = {
    "fast": "gemini/gemini-3.1-flash-lite",  # planner, intake
    "reason": "gemini/gemini-3.5-flash",  # policy, behaviour, decision
    "deep": "gemini/gemini-3.5-flash",  # critic, explanation
    "vision": "gemini/gemini-3.5-flash",  # borderline image checks (image only)
    "embed": "gemini/gemini-embedding-001",  # policy search (RAG)
}

# If the main model fails (for example a free-tier rate limit), Bifrost tries these.
_LITE = "gemini/gemini-3.1-flash-lite"
_FALLBACKS = {
    "fast": [],
    "reason": [_LITE],
    "deep": [_LITE],
    "vision": [_LITE],
    "embed": [],
}

# Copy of `model_grants` in infra/opa/authz.rego, used when OPA cannot be reached (fails closed).
AGENT_MODEL_GRANTS: dict[str, set[str]] = {
    "planner": {"fast"},
    "intake": {"fast"},
    "policy": {"reason", "embed"},
    "image": {"vision"},
    "behavior": {"reason"},
    "decision": {"reason", "deep"},
    "critic": {"deep"},
    "explanation": {"deep"},
}


def model(role: str) -> str:
    """The model id for a role (from .env, or the default)."""
    return os.getenv(f"RG_MODEL_{role.upper()}", _DEFAULTS[role])


def fallbacks(role: str) -> list[str]:
    """Backup models for a role."""
    return _FALLBACKS.get(role, [])


def is_granted(agent: str | None, role: str) -> bool:
    """Ask OPA; if OPA cannot be reached, use the copy of the rules in this file.
    `agent=None` (helper jobs such as the policy re-embed) has no limits.
    """
    if agent is None:
        return True
    return opa.allowed(
        "returnguard/authz/allow_model",
        {"agent": agent, "role": role},
        offline=role in AGENT_MODEL_GRANTS.get(agent, set()),
    )


def assert_grant(agent: str | None, role: str) -> None:
    """Raise if `agent` is not permitted to use `role`."""
    if agent is None:
        return
    if not is_granted(agent, role):
        raise PermissionError(
            f"agent '{agent}' is not granted the '{role}' model role "
            f"(granted: {sorted(AGENT_MODEL_GRANTS.get(agent, set())) or 'none'})"
        )
