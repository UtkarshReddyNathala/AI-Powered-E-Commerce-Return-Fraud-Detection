"""Behaviour risk score: loads the trained model by version and scores a return
from the customer's numbers (return rate, account age, shared fingerprints...).
"""

from __future__ import annotations

import datetime as dt
import pathlib
import threading

import structlog

log = structlog.get_logger()
_lock = threading.Lock()
_bundle = None
_version = None

REGISTRY = pathlib.Path("/app/ml/registry")  # worker mounts ./ml at /app/ml


def _load():
    """Load the latest registered risk model once."""
    global _bundle, _version
    if _bundle is not None:
        return
    with _lock:
        if _bundle is not None:
            return
        import joblib

        latest = REGISTRY / "LATEST"
        if not latest.exists():
            log.warning("behavior_model.no_registered_model")
            return
        _version = latest.read_text().strip()
        _bundle = joblib.load(REGISTRY / _version / "model.joblib")
        log.info("behavior_model.loaded", version=_version)


async def _extra_features(ctx: dict) -> dict:
    """Read account age, past denials and shared fingerprints from the database."""
    from pipeline import db

    row = (
        await db.fetchrow(
            """
        SELECT
          extract(epoch from (now() - u.created_at))/86400 AS account_age_days,
          (SELECT count(*) FROM returns r2
             WHERE r2.user_id = %(uid)s AND r2.final_decision = 'deny') AS prior_denied_returns
        FROM users u WHERE u.id = %(uid)s
        """,
            {"uid": ctx["user_id"]},
        )
        or {}
    )
    fp = (
        await db.fetchrow(
            """
        SELECT
          coalesce(count(*) FILTER (WHERE kind='address'),0) AS a,
          coalesce(count(*) FILTER (WHERE kind='device'),0)  AS d,
          coalesce(count(*) FILTER (WHERE kind='payment'),0)  AS p
        FROM fingerprints f
        WHERE f.value_hash IN (SELECT value_hash FROM fingerprints WHERE user_id = %(uid)s)
          AND f.user_id <> %(uid)s
        """,
            {"uid": ctx["user_id"]},
        )
        or {}
    )
    now = dt.datetime.now(dt.UTC)
    return {
        "account_age_days": float(row.get("account_age_days") or 365),
        "prior_denied_returns": int(row.get("prior_denied_returns") or 0),
        "shared_address_accounts": int(fp.get("a") or 0),
        "shared_device_accounts": int(fp.get("d") or 0),
        "shared_payment_accounts": int(fp.get("p") or 0),
        "seasonal": 1 if now.month in (11, 12) else 0,
        "night_submission": 1 if now.hour < 6 or now.hour >= 22 else 0,
    }


def _feature_row(ctx: dict, extra: dict):
    """Build the one-row table the model scores."""
    import pandas as pd

    age = ctx.get("age_since_order")
    if age:
        days_since_order = round(age.total_seconds() / 86400, 1)
    else:
        days_since_order = 30.0
    orders = max(int(ctx["user_order_count"]), 1)
    row = {
        "account_age_days": extra["account_age_days"],
        "order_total": float(ctx["order_total"]),
        "refund_amount": float(ctx["amount"]),
        "days_since_order": days_since_order,
        "seasonal": extra["seasonal"],
        "photo_provided": 1 if ctx["photo_count"] > 0 else 0,
        "night_submission": extra["night_submission"],
        "customer_lifetime_orders": orders,
        "customer_return_rate": round(int(ctx["user_return_count"]) / orders, 3),
        "prior_denied_returns": extra["prior_denied_returns"],
        "shared_address_accounts": extra["shared_address_accounts"],
        "shared_device_accounts": extra["shared_device_accounts"],
        "shared_payment_accounts": extra["shared_payment_accounts"],
        "category": ctx["category"],
        "reason_code": ctx["reason_code"],
    }
    return pd.DataFrame([row])


_extra_cache: dict = {}


def risk_score(ctx: dict) -> tuple[float, str, dict]:
    """Return (calibrated risk from 0 to 1, model version, features). This function is
    synchronous: the extra features are loaded first by the async caller and saved on
    `ctx`.
    """
    _load()
    extra = ctx["_behavior_extra"]
    X = _feature_row(ctx, extra)
    feats = X.iloc[0].to_dict()
    if _bundle is None:
        # simple, visible fallback until a model is registered (make train).
        risk = 0.05
        risk += 0.4 * feats["customer_return_rate"]
        if feats["shared_address_accounts"] > 0:
            risk += 0.15
        if feats["refund_amount"] > 300:
            risk += 0.1
        if feats["days_since_order"] > 45:
            risk += 0.05
        risk = min(1.0, risk)
        return round(float(risk), 4), "heuristic-fallback", feats
    import pandas as pd

    Xd = pd.get_dummies(X, columns=_bundle["cat_cols"], dtype=float)
    Xd = Xd.reindex(columns=_bundle["features"], fill_value=0.0)
    p = float(_bundle["model"].predict_proba(Xd)[0, 1])
    return round(p, 4), _version, feats


async def prepare(ctx: dict) -> None:
    """Load the extra features and keep them on the context."""
    ctx["_behavior_extra"] = await _extra_features(ctx)
