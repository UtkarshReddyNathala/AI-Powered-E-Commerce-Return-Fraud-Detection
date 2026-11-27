"""The agent pipeline, built with LangGraph.

This file decides which agent runs after which:

    data_quality → planner → intake → policy → [image] → behavior
        → decision → critic → explanation → governance

The state is saved in PostgreSQL after every step (the "checkpointer").
"""

from __future__ import annotations

import structlog
from langgraph.graph import END, START, StateGraph

from pipeline import governance
from pipeline.nodes import agents
from pipeline.settings import get_settings
from pipeline.state import State

log = structlog.get_logger()

app = None
_saver_context = None


def route_after_data_quality(state: State) -> str:
    """If the data is good enough, go on to the Planner.
    If not, jump straight to the Governance Gate (which sends it to a human).
    """
    if state.get("data_quality", {}).get("ok"):
        return "planner"
    else:
        return "governance"


def route_after_policy(state: State) -> str:
    """Run the Image agent only if the Planner kept it in the plan."""
    if "image" in state.get("plan", []):
        return "image"
    else:
        return "behavior"


async def get_checkpointer():
    """Connect to PostgreSQL so LangGraph can save the state after every step.
    If PostgreSQL is not reachable, the pipeline still runs, just without saving.
    """
    global _saver_context
    try:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        dsn = get_settings().database_url.replace("postgresql+psycopg://", "postgresql://")
        _saver_context = AsyncPostgresSaver.from_conn_string(dsn)
        checkpointer = await _saver_context.__aenter__()
        await checkpointer.setup()
        log.info("graph.checkpointer.postgres")
        return checkpointer
    except Exception as e:  # noqa: BLE001
        log.warning("graph.checkpointer.unavailable", error=f"{type(e).__name__}: {e}")
        return None


async def get_graph():
    """Build the pipeline graph once, and reuse it for every return."""
    global app
    if app is not None:
        return app

    workflow = StateGraph(State)

    # Add every agent as a node.
    workflow.add_node("data_quality", agents.data_quality)
    workflow.add_node("planner", agents.planner)
    workflow.add_node("intake", agents.intake)
    workflow.add_node("policy", agents.policy)
    workflow.add_node("image", agents.image)
    workflow.add_node("behavior", agents.behavior)
    workflow.add_node("decision", agents.decision)
    workflow.add_node("critic", agents.critic)
    workflow.add_node("explanation", agents.explanation)
    workflow.add_node("governance", governance.run)

    # Connect the nodes in order.
    workflow.add_edge(START, "data_quality")
    workflow.add_conditional_edges("data_quality", route_after_data_quality)
    workflow.add_edge("planner", "intake")
    workflow.add_edge("intake", "policy")
    workflow.add_conditional_edges("policy", route_after_policy)
    workflow.add_edge("image", "behavior")
    workflow.add_edge("behavior", "decision")
    workflow.add_edge("decision", "critic")
    workflow.add_edge("critic", "explanation")
    workflow.add_edge("explanation", "governance")
    workflow.add_edge("governance", END)

    checkpointer = await get_checkpointer()
    app = workflow.compile(checkpointer=checkpointer)
    return app


async def run_pipeline(initial_state: dict) -> dict:
    """Run the whole pipeline for one return and return the final state.

    thread_id tells the checkpointer which saved state belongs to this return.
    """
    app = await get_graph()
    config = {"configurable": {"thread_id": initial_state["return_id"]}}
    results = await app.ainvoke(initial_state, config)
    return results
