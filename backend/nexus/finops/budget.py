"""Atomic budget reservations. PostgreSQL is the authority; the team's month row is the lock."""
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import text

from ..config import get_settings
from ..db import session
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


_ENSURE = text("INSERT INTO budget_periods (team_id, kind, start) VALUES (:t,'month',:m),(:t,'day',:d) ON CONFLICT DO NOTHING")
_HEADROOM = text("""
SELECT t.monthly_budget_inr - coalesce(m.spent_inr + m.reserved_inr, 0) AS month_left,
       t.daily_budget_inr - coalesce(d.spent_inr + d.reserved_inr, 0) AS day_left,
       t.monthly_token_limit - coalesce(m.tokens_spent + m.tokens_reserved, 0) AS tokens_left
FROM teams t
LEFT JOIN budget_periods m ON m.team_id = t.id AND m.kind = 'month' AND m.start = :m
LEFT JOIN budget_periods d ON d.team_id = t.id AND d.kind = 'day' AND d.start = :d
WHERE t.id = :t""")
_RESERVE = text("""
UPDATE budget_periods b SET reserved_inr = b.reserved_inr + :a, tokens_reserved = b.tokens_reserved + :k
FROM teams t WHERE t.id = b.team_id AND b.team_id = :t AND b.kind = 'month' AND b.start = :m
  AND b.spent_inr + b.reserved_inr + :a <= t.monthly_budget_inr
  AND (t.monthly_token_limit IS NULL OR b.tokens_spent + b.tokens_reserved + :k <= t.monthly_token_limit)
RETURNING 1""")
_RESERVE_DAY = text("""
UPDATE budget_periods b SET reserved_inr = b.reserved_inr + :a, tokens_reserved = b.tokens_reserved + :k
FROM teams t WHERE t.id = b.team_id AND b.team_id = :t AND b.kind = 'day' AND b.start = :d
  AND (t.daily_budget_inr IS NULL OR b.spent_inr + b.reserved_inr + :a <= t.daily_budget_inr)
RETURNING 1""")
_CLOSE = text("UPDATE reservations SET status = :s WHERE id = :id AND status = 'held' RETURNING 1")
_APPLY = text("""
UPDATE budget_periods SET
  reserved_inr = greatest(reserved_inr - :a, 0), tokens_reserved = greatest(tokens_reserved - :k, 0),
  spent_inr = spent_inr + :cost, tokens_spent = tokens_spent + :used
WHERE team_id = :t AND kind = :kind AND start = :start""")


async def _apply(db, team_id, month: date, day: date, amount, tokens: int, cost, used: int) -> None:
    # Month first, then day: the same lock order as reserve(), so concurrent requests cannot deadlock.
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
    async with session() as db:
        r = (await db.execute(_HEADROOM, {"t": team_id, "m": m, "d": d})).one()
    left = r.month_left if r.day_left is None else min(r.month_left, r.day_left)
    return Headroom(left, r.tokens_left)


async def reserve(team_id: uuid.UUID, request_id: str, amount: Decimal, tokens: int) -> Hold:
    m, d = periods()
    p = {"t": team_id, "m": m, "d": d, "a": amount, "k": tokens}
    async with session() as db, db.begin():
        await db.execute(_ENSURE, p)
        if (await db.execute(_RESERVE, p)).first() is None:
            raise budget_exceeded("Team budget exceeded: the request cannot be funded from the remaining monthly budget or token allowance.")
        if (await db.execute(_RESERVE_DAY, p)).first() is None:
            raise budget_exceeded("Team budget exceeded: the request cannot be funded from the remaining daily budget.")
        hid = uuid.uuid4()
        await db.execute(text(
            "INSERT INTO reservations (id, request_id, team_id, month, day, amount_inr, tokens, expires_at) "
            "VALUES (:id, :r, :t, :m, :d, :a, :k, now() + make_interval(secs => :ttl))"),
            {**p, "id": hid, "r": request_id, "ttl": get_settings().reservation_ttl_s})
    return Hold(hid, team_id, m, d, amount, tokens)


async def settle(hold: Hold, ledger: dict | None) -> None:
    """Charge actual usage and return the unused part of the hold, in one transaction. `ledger=None` releases it all."""
    async with session() as db, db.begin():
        cost, used = Decimal(0), 0
        if ledger is not None:
            if (await db.execute(_LEDGER, ledger)).first() is None:
                return  # already settled; never charge twice
            cost, used = ledger["cost_inr"], ledger["input_tokens"] + ledger["output_tokens"]
        live = (await db.execute(_CLOSE, {"id": hold.id, "s": "settled" if ledger else "released"})).first() is not None
        # If the sweeper already released an expired hold, only the spend is added.
        await _apply(db, hold.team_id, hold.month, hold.day, hold.amount if live else 0, hold.tokens if live else 0, cost, used)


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
