"""Append-only, hash-chained audit log (worker side).
Uses exactly the same hashing rule as the API, so the chain stays one chain.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json

from pipeline import db

GENESIS = "0" * 64


def _canonical(
    ts_iso, actor_type, actor_id, action, entity_type, entity_id, data
) -> str:
    """Turn one audit row into fixed JSON text, so its hash is always the same."""
    return json.dumps(
        {
            "ts": ts_iso,
            "actor_type": actor_type,
            "actor_id": actor_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "data": data,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


async def append(
    *,
    actor_type: str,
    actor_id: str,
    action: str,
    entity_type: str,
    entity_id: str,
    data: dict,
) -> str:
    """Add one row to the audit log, linked to the row before it by a hash."""
    async with db.pool.connection() as conn:
        async with conn.transaction():
            # make all audit writes (API and worker) happen one at a time, using one
            # transaction-level advisory lock. Locking only the last row is not enough:
            # two writers can both read the same last row and split the chain.
            await conn.execute("SELECT pg_advisory_xact_lock(742042)")
            cur = await conn.execute(
                "SELECT row_hash FROM audit_log ORDER BY id DESC LIMIT 1"
            )
            last = await cur.fetchone()
            prev = last[0] if last else GENESIS
            ts_iso = dt.datetime.now(dt.UTC).isoformat()
            canonical = _canonical(
                ts_iso, actor_type, actor_id, action, entity_type, entity_id, data
            )
            row_hash = hashlib.sha256((prev + canonical).encode()).hexdigest()
            await conn.execute(
                "INSERT INTO audit_log "
                "(ts, actor_type, actor_id, action, entity_type, entity_id, data, prev_hash, row_hash) "
                "VALUES (%(ts)s,%(at)s,%(ai)s,%(ac)s,%(et)s,%(ei)s,%(d)s,%(ph)s,%(rh)s)",
                {
                    "ts": ts_iso,
                    "at": actor_type,
                    "ai": actor_id,
                    "ac": action,
                    "et": entity_type,
                    "ei": entity_id,
                    "d": json.dumps(data, default=str),
                    "ph": prev,
                    "rh": row_hash,
                },
            )
    return row_hash
