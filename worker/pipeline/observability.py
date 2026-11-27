"""Langfuse tracing: every model call is recorded as a generation.
If Langfuse fails, the error is logged and the review carries on.
"""

from __future__ import annotations

import structlog

from pipeline.settings import get_settings

log = structlog.get_logger()
_lf = None


def lf():
    """The shared Langfuse client."""
    global _lf
    if _lf is None:
        from langfuse import Langfuse

        s = get_settings()
        _lf = Langfuse(
            public_key=s.langfuse_public_key,
            secret_key=s.langfuse_secret_key,
            host=s.langfuse_host,
        )
    return _lf


def record_generation(
    *,
    agent: str,
    model: str,
    prompt: str,
    output: str,
    return_id: str,
    graph_run_id: str,
    tokens_in: int,
    tokens_out: int,
    cost: float,
    langfuse_prompt=None,
) -> str | None:
    """Record one model call in Langfuse and return its trace id."""
    try:
        kw = {"prompt": langfuse_prompt} if langfuse_prompt is not None else {}
        gen = lf().start_generation(
            name=agent,
            model=model,
            input=prompt,
            metadata={"return_id": return_id, "graph_run_id": graph_run_id},
            **kw,
        )
        gen.update(
            output=output,
            usage_details={"input": tokens_in, "output": tokens_out},
            cost_details={"total": cost},
        )
        gen.update_trace(session_id=graph_run_id, tags=[f"return:{return_id}"])
        gen.end()
        return gen.trace_id
    except Exception as e:  # noqa: BLE001
        log.warning(
            "langfuse.record_failed", agent=agent, error=f"{type(e).__name__}: {e}"
        )
        return None


def flush() -> None:
    """Send any waiting Langfuse data now."""
    try:
        if _lf is not None:
            _lf.flush()
    except Exception as e:  # noqa: BLE001
        log.warning("langfuse.flush_failed", error=str(e))
