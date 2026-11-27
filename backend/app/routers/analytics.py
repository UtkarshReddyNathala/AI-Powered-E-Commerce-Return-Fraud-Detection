"""Analytics APIs for the dashboard: counts, time saved, AI cost, agent health
and fraud rings.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.security import Principal, require_role

router = APIRouter(
    prefix="/dashboard",
    tags=["analytics"]
)

# Only reviewers and admins can see analytics.
get_reviewer = require_role("reviewer", "admin")

# Fixed assumptions used to estimate the time and money saved.
BASELINE = {
    "reviewer_cost_per_hour": 32.0,  # dollars
    "human_min_all": 7.5,  # minutes to review a case fully by hand
    "human_min_escalated": 4.0,  # minutes when the agents already did the groundwork
    "qa_min": 1.5,  # minutes for a quick QA check of an auto-approval
    "fraud_loss": 140.0,  # dollars
}


def ratio(part: int, total: int) -> float:
    """part / total, rounded to 3 places. Returns 0 when total is 0."""
    if not total:
        return 0
    return round(part / total, 3)


@router.get("/analytics")
async def get_analytics(
    current_user: Principal = Depends(get_reviewer),
    db: AsyncSession = Depends(get_db)
) -> dict:
    """Numbers for the Analytics page: counts, savings, AI cost and agreement."""
    baseline = dict(BASELINE)

    # 1. How many returns were auto-approved, escalated and decided by a human.
    result = await db.execute(
        text(
            """
            SELECT
              count(*) FILTER (WHERE a.action = 'auto_approve') AS auto_approved,
              count(*) FILTER (WHERE a.action = 'escalate') AS escalated,
              count(*) FILTER (WHERE a.action IN ('decide_approve', 'decide_deny'))
                AS human_decided
            FROM audit_log a WHERE a.entity_type = 'return'
            """
        )
    )
    counts = result.mappings().one()

    qa_samples = await db.scalar(
        text("SELECT count(*) FROM agreement_samples WHERE kind = 'qa_sample'")
    )

    # 2. Reviewer time and money saved, compared with doing everything by hand.
    minutes_saved = (
        counts["auto_approved"] * baseline["human_min_all"]
        + counts["escalated"] * (baseline["human_min_all"] - baseline["human_min_escalated"])
        + qa_samples * (baseline["human_min_all"] - baseline["qa_min"])
    )
    hours_saved = minutes_saved / 60.0
    dollars_saved = round(hours_saved * baseline["reviewer_cost_per_hour"], 2)

    # 3. AI cost per model and per decision.
    result = await db.execute(
        text(
            "SELECT model, sum(cost_usd) AS cost, count(DISTINCT graph_run_id) AS runs "
            "FROM agent_runs GROUP BY model ORDER BY cost DESC"
        )
    )
    spend = result.mappings().all()
    total_cost = float(sum(row["cost"] for row in spend))
    total_runs = (
        await db.scalar(text("SELECT count(DISTINCT graph_run_id) FROM agent_runs"))
        or 1
    )
    cost_per_decision = round(total_cost / total_runs, 6)

    # 4. How often humans agreed with the agents.
    result = await db.execute(
        text(
            """
            SELECT count(*) AS n, count(*) FILTER (WHERE agreed) AS agreed
            FROM agreement_samples WHERE kind = 'override'
            """
        )
    )
    agreement = result.mappings().one()

    # Cases the agents wanted to approve but a human denied.
    false_positives = await db.scalar(
        text(
            """
            SELECT count(*) FROM agreement_samples
            WHERE kind = 'override' AND agent_decision = 'approve'
              AND human_decision = 'deny'
            """
        )
    )

    # 5. Time from submitting a return to the final decision (median and 95th percentile).
    result = await db.execute(
        text(
            """
            SELECT
              percentile_cont(0.5) WITHIN GROUP
                (ORDER BY EXTRACT(epoch FROM (decided_at - created_at))) AS p50,
              percentile_cont(0.95) WITHIN GROUP
                (ORDER BY EXTRACT(epoch FROM (decided_at - created_at))) AS p95
            FROM returns WHERE decided_at IS NOT NULL
            """
        )
    )
    decision_time = result.mappings().one()

    return {
        "counts": dict(counts) | {"qa_samples": qa_samples},
        "vs_baseline": {
            "reviewer_hours_saved": round(hours_saved, 2),
            "dollars_saved": dollars_saved,
            "time_to_decision_p50_s": round(decision_time["p50"] or 0, 1),
            "time_to_decision_p95_s": round(decision_time["p95"] or 0, 1),
        },
        "unit_economics": {
            "cost_per_decision_usd": cost_per_decision,
            "by_model": [
                {
                    "model": row["model"],
                    "cost_usd": round(float(row["cost"]), 6),
                    "runs": row["runs"],
                }
                for row in spend
            ],
            "monthly_projection_usd": round(cost_per_decision * total_runs, 4),
        },
        "quality": {
            "reviewed": agreement["n"],
            "agreement_rate": ratio(agreement["agreed"], agreement["n"]),
            "false_positive_overrides": false_positives,
        },
    }


@router.get("/agent-health")
async def get_agent_health(
    current_user: Principal = Depends(get_reviewer),
    db: AsyncSession = Depends(get_db)
) -> dict:
    """Speed, confidence, cost and errors for each agent, plus the daily agreement trend."""
    result = await db.execute(
        text(
            """
            SELECT agent,
                   count(*) AS runs,
                   round(avg(latency_ms))::int AS avg_latency_ms,
                   round(avg(NULLIF(confidence, 0))::numeric, 3) AS avg_confidence,
                   round(sum(cost_usd)::numeric, 6) AS cost_usd,
                   sum(tokens_in + tokens_out) AS tokens,
                   count(*) FILTER (WHERE error IS NOT NULL) AS errors
            FROM agent_runs GROUP BY agent ORDER BY agent
            """
        )
    )
    per_agent = result.mappings().all()

    result = await db.execute(
        text(
            """
            SELECT date_trunc('day', created_at) AS day,
                   count(*) AS n, count(*) FILTER (WHERE agreed) AS agreed
            FROM agreement_samples WHERE kind = 'override'
            GROUP BY 1 ORDER BY 1
            """
        )
    )
    trend = result.mappings().all()

    return {
        "per_agent": [dict(row) for row in per_agent],
        "agreement_trend": [
            {
                "day": str(row["day"]),
                "agreement": ratio(row["agreed"], row["n"]),
                "n": row["n"],
            }
            for row in trend
        ],
    }


@router.get("/rings")
async def get_fraud_rings(
    current_user: Principal = Depends(get_reviewer),
    db: AsyncSession = Depends(get_db)
) -> list[dict]:
    """List groups of accounts that share an address, device or payment detail."""
    result = await db.execute(
        text(
            """
            SELECT f1.value_hash, f1.kind, array_agg(DISTINCT u.email) AS accounts
            FROM fingerprints f1
            JOIN fingerprints f2 ON f1.value_hash = f2.value_hash AND f1.kind = f2.kind
                 AND f2.user_id <> f1.user_id
            JOIN users u ON u.id = f1.user_id
            GROUP BY f1.value_hash, f1.kind
            HAVING count(DISTINCT f1.user_id) >= 1
            ORDER BY cardinality(array_agg(DISTINCT u.email)) DESC
            """
        )
    )
    return [
        {
            "kind": row["kind"],
            "fingerprint": row["value_hash"][:12],
            "accounts": row["accounts"],
        }
        for row in result.mappings().all()
    ]
