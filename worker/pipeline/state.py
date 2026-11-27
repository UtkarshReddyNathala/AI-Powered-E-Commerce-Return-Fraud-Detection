"""The State of the LangGraph pipeline.

State is one dictionary that is passed from agent to agent.
Each agent reads what it needs from the State and returns only the fields it changes.
"""

from __future__ import annotations

from typing import Any

from typing_extensions import TypedDict


class State(TypedDict, total=False):
    # ---- set before the pipeline starts
    return_id: str
    graph_run_id: str
    automation_level: str
    category: str
    context: dict[str, Any]  # all the facts about the return (from db.get_review_context)
    seq: int  # counter used to number the live trace events

    # ---- filled in by the agents, one field per agent
    data_quality: dict[str, Any]  # {ok, reason}
    plan: list[str]  # the agent names the Planner chose
    intake: dict[str, Any]  # {complete, missing, reason}
    policy: dict[str, Any]  # {eligible, reason, policy_version, citations}
    image: dict[str, Any]  # {clip_similarity, ai_generated_score, verdict, reason, checked}
    behavior: dict[str, Any]  # {risk_score, model_version, ring_accounts, pattern, reason}
    decision: dict[str, Any]  # {decision, confidence, risk, reason, signals}
    critic: dict[str, Any]  # {veto, concern, agree}
    explanation: str

    # ---- filled in only by the Governance Gate (the last step)
    final: dict[str, Any]  # {route, proposed, reason, auto}
