"""Live agent trace for one return, over a WebSocket.

A normal API sends one answer and closes. A WebSocket keeps the connection open,
so the reviewer's screen can show each agent step the moment it happens.
"""

from __future__ import annotations

import json

import redis.asyncio as aioredis
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import text

from app.db import SessionLocal
from app.settings import get_settings

router = APIRouter(tags=["ws"])


async def get_saved_events(return_id: str) -> list[dict]:
    """Get all trace events already saved for this return."""
    async with SessionLocal() as db:
        result = await db.execute(
            text(
                "SELECT seq, agent, kind, payload, "
                "extract(epoch from created_at)::float8 AS ts "
                "FROM agent_run_events WHERE return_id = :rid ORDER BY seq"
            ),
            {"rid": return_id},
        )
        return [dict(row) for row in result.mappings().all()]


@router.websocket("/ws/returns/{return_id}")
async def live_trace(websocket: WebSocket, return_id: str):
    """Send the saved events first, then new events live as the worker publishes them.

    The worker publishes each new event to the Redis channel rg:events:{return_id}.
    If nothing happens for 20 seconds, we send a small "heartbeat" message
    so the connection stays open.
    """
    await websocket.accept()

    # 1. Send everything that already happened.
    for event in await get_saved_events(return_id):
        await websocket.send_json({"replayed": True, **event})

    # 2. Listen to Redis and forward each new event.
    redis_client = aioredis.from_url(get_settings().redis_url)
    pubsub = redis_client.pubsub()
    await pubsub.subscribe(f"rg:events:{return_id}")
    try:
        while True:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=20)
            if message is None:
                await websocket.send_json({"heartbeat": True})
            else:
                event = json.loads(message["data"])
                await websocket.send_json({"replayed": False, **event})
    except (WebSocketDisconnect, RuntimeError):
        # The reviewer closed the page.
        pass
    except Exception:  # noqa: BLE001
        # The connection broke in some other way. Nothing more to do.
        pass
    finally:
        await pubsub.unsubscribe()
        await pubsub.aclose()
        await redis_client.aclose()
