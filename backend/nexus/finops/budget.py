"""Atomic budget reservations. PostgreSQL is the authority; the team's month row is the lock."""
import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import text

from ..config import get_settings
from ..db import autocommit, session
from ..errors import budget_exceeded


def periods(at: datetime | None = None) -> tuple[date, date]:
    now = (at or datetime.now(ZoneInfo("UTC"))).astimezone(ZoneInfo(get_settings().billing_timezone))
    return now.date().replace(day=1), now.date()


@dataclass
class Hold:
    id: uuid.UUID
    team_id: uuid.UUID
    month: date
    day: date
    amount: Decimal
    tokens: int


@dataclass
class Headroom:
    inr: Decimal
    tokens: int | None


_HEADROOM = text("""
SELECT t.monthly_budget_inr - coalesce(m.spent_inr + m.reserved_inr, 0) AS month_left,
       t.daily_budget_inr - coalesce(d.spent_inr + d.reserved_inr, 0) AS day_left,
       t.monthly_token_limit - coalesce(m.tokens_spent + m.tokens_reserved, 0) AS tokens_left
FROM teams t
LEFT JOIN budget_periods m ON m.team_id = t.id AND m.kind = 'month' AND m.start = :m
LEFT JOIN budget_periods d ON d.team_id = t.id AND d.kind = 'day' AND d.start = :d
WHERE t.id = :t""")
_RESERVE = text("SELECT nexus_reserve(:id, :r, :t, :m, :d, :a, :k, :ttl)")
_SETTLE = text("SELECT nexus_settle(:id, :t, :m, :d, :a, :k, CAST(:l AS jsonb))")
_REFUSED = {"month": "monthly budget", "tokens": "monthly token allowance", "day": "daily budget"}
_APPLY = text("""
UPDATE budget_periods SET
  reserved_inr = greatest(reserved_inr - :a, 0), tokens_reserved = greatest(tokens_reserved - :k, 0),
  spent_inr = spent_inr + :cost, tokens_spent = tokens_spent + :used
WHERE team_id = :t AND kind = :kind AND start = :start""")


async def _apply(db, team_id, month: date, day: date, amount, tokens: int, cost, used: int) -> None:
    # Month first, then day: the same lock order as nexus_reserve, so concurrent requests cannot deadlock.
    for kind, start in (("month", month), ("day", day)):
        await db.execute(_APPLY, {"t": team_id, "kind": kind, "start": start, "a": amount, "k": tokens, "cost": cost, "used": used})


_LEDGER = text("""
INSERT INTO ledger (request_id, seq, team_id, api_key_id, kind, traffic, provider, model, price_id, usd_inr, input_tokens, output_tokens,
                    usage_source, cost_inr, cache_saved_inr, routing_saved_inr, simulated)
VALUES (:request_id, :seq, :team_id, :api_key_id, :kind, :traffic, :provider, :model, :price_id, :usd_inr, :input_tokens, :output_tokens,
        :usage_source, :cost_inr, :cache_saved_inr, :routing_saved_inr, :simulated)
ON CONFLICT (request_id, seq) DO NOTHING RETURNING id""")


async def headroom(team_id: uuid.UUID) -> Headroom:
    m, d = periods()
    async with autocommit() as db:
        r = (await db.execute(_HEADROOM, {"t": team_id, "m": m, "d": d})).one()
    left = r.month_left if r.day_left is None else min(r.month_left, r.day_left)
    return Headroom(left, r.tokens_left)


async def reserve(team_id: uuid.UUID, request_id: str, amount: Decimal, tokens: int) -> Hold:
    """Sets the estimated cost aside, or refuses. One round trip, so the team's budget row is locked only inside PostgreSQL."""
    m, d = periods()
    hold = Hold(uuid.uuid4(), team_id, m, d, amount, tokens)
    async with autocommit() as db:
        r = (await db.execute(_RESERVE, {"id": hold.id, "r": request_id, "t": team_id, "m": m, "d": d, "a": amount, "k": tokens, "ttl": get_settings().reservation_ttl_s})).scalar_one()
    if r != "ok":
        raise budget_exceeded(f"Team budget exceeded: the request cannot be funded from the remaining {_REFUSED[r]}.")
    return hold


async def settle(hold: Hold, ledger: dict | None) -> None:
    """Charge actual usage and return the unused part of the hold, atomically. `ledger=None` releases it all."""
    async with autocommit() as db:
        await db.execute(_SETTLE, {"id": hold.id, "t": hold.team_id, "m": hold.month, "d": hold.day, "a": hold.amount, "k": hold.tokens, "l": None if ledger is None else json.dumps(ledger, default=str)})


async def record_free(ledger: dict) -> None:
    async with session() as db, db.begin():
        await db.execute(_LEDGER, ledger)


async def sweep_expired() -> int:
    """Release holds left behind by a crashed gateway."""
    async with session() as db, db.begin():
        rows = (await db.execute(text(
            "UPDATE reservations SET status = 'expired' WHERE id IN (SELECT id FROM reservations WHERE status = 'held' AND expires_at < now() "
            "FOR UPDATE SKIP LOCKED LIMIT 500) RETURNING team_id, month, day, amount_inr, tokens"))).all()
        for r in rows:
            await _apply(db, r.team_id, r.month, r.day, r.amount_inr, r.tokens, 0, 0)
    return len(rows)
