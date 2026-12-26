"""Team-isolated semantic cache in pgvector, with an exact-match fast path."""
import asyncio
import json
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import text

from ..db import autocommit, session
from ..embeddings import get_embedder, pg_vector
from .policy import CachePlan

MAX_ENTRIES_PER_TEAM = 2000


@dataclass
class Hit:
    id: object
    kind: str  # exact | semantic
    similarity: float
    response: dict
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost: Decimal


_COLS = "id, response, provider, model, input_tokens, output_tokens, cost_inr"
_EXACT = text(f"SELECT {_COLS} FROM cache_entries WHERE team_id = :t AND scope_hash = :s AND query_hash = :q AND expires_at > now()")
# (team_id, scope_hash) is indexed and small, so an exact scan of that partition gives perfect recall.
_NEAR = text(f"SELECT {_COLS}, 1 - (embedding <=> CAST(:v AS vector)) AS sim FROM cache_entries "
             "WHERE team_id = :t AND scope_hash = :s AND guard = :g AND expires_at > now() AND embedding IS NOT NULL ORDER BY embedding <=> CAST(:v AS vector) LIMIT 1")

_SAME_WORDS = text("SELECT id, question FROM cache_entries WHERE team_id = :t AND scope_hash = :s AND guard = :g AND expires_at > now() ORDER BY question IS NULL LIMIT 16")
_EMBEDDED = text("UPDATE cache_entries SET embedding = CAST(:v AS vector), question = NULL WHERE id = :i")


async def lookup(team_id, plan: CachePlan, threshold: float) -> tuple[Hit | None, float | None]:
    """Returns the hit, plus the best similarity seen so near misses can be inspected."""
    async with autocommit() as db:
        r = (await db.execute(_EXACT, {"t": team_id, "s": plan.scope_hash, "q": plan.query_hash})).first()
        if r is None and plan.strategy == "semantic":
            some = (await db.execute(_SAME_WORDS, {"t": team_id, "s": plan.scope_hash, "g": plan.guard})).all()
        else:
            some = []
    if r is not None:
        return Hit(r.id, "exact", 1.0, r.response, r.provider, r.model, r.input_tokens, r.output_tokens, r.cost_inr), 1.0
    if not some:
        return None, None  # no question with the same content words: skip the embedding cost
    # Most stored questions are never asked again in other words, so their embedding is computed here, on first need.
    e = get_embedder()
    pending = [x for x in some if x.question is not None]
    v, *stored = await asyncio.gather(e.embed(plan.query), *(e.embed(x.question) for x in pending))
    async with autocommit() as db:
        for x, w in zip(pending, stored, strict=True):
            await db.execute(_EMBEDDED, {"v": pg_vector(w), "i": x.id})
        r = (await db.execute(_NEAR, {"t": team_id, "s": plan.scope_hash, "g": plan.guard, "v": pg_vector(v)})).first()
    if r is None:
        return None, None
    if r.sim < threshold:
        return None, float(r.sim)
    return Hit(r.id, "semantic", float(r.sim), r.response, r.provider, r.model, r.input_tokens, r.output_tokens, r.cost_inr), float(r.sim)


async def mark_hit(entry_id) -> None:
    async with session() as db, db.begin():
        await db.execute(text("UPDATE cache_entries SET hits = hits + 1 WHERE id = :i"), {"i": entry_id})


async def store(team_id, plan: CachePlan, response: dict, provider: str, model: str, in_tok: int, out_tok: int, cost: Decimal, ttl_s: int) -> None:
    async with session() as db, db.begin():
        await db.execute(text("""
            INSERT INTO cache_entries (team_id, scope_hash, query_hash, guard, query_preview, question, response, provider, model, input_tokens, output_tokens, cost_inr, expires_at)
            VALUES (:t, :s, :q, :g, :p, :full, CAST(:r AS jsonb), :prov, :m, :i, :o, :c, now() + make_interval(secs => :ttl))
            ON CONFLICT (team_id, scope_hash, query_hash) DO UPDATE SET response = excluded.response, provider = excluded.provider, model = excluded.model,
              input_tokens = excluded.input_tokens, output_tokens = excluded.output_tokens, cost_inr = excluded.cost_inr, expires_at = excluded.expires_at, created_at = now()"""),
            {"t": team_id, "s": plan.scope_hash, "q": plan.query_hash, "g": plan.guard, "p": plan.query[:160], "full": plan.query, "r": json.dumps(response),
             "prov": provider, "m": model, "i": in_tok, "o": out_tok, "c": cost, "ttl": ttl_s})


async def evict() -> int:
    """Drop expired entries, then the least useful ones above the per-team cap."""
    async with session() as db, db.begin():
        a = await db.execute(text("DELETE FROM cache_entries WHERE expires_at <= now()"))
        b = await db.execute(text(
            "DELETE FROM cache_entries WHERE id IN (SELECT id FROM (SELECT id, row_number() OVER (PARTITION BY team_id ORDER BY hits DESC, created_at DESC) AS n "
            "FROM cache_entries) x WHERE n > :cap)"), {"cap": MAX_ENTRIES_PER_TEAM})
    return (a.rowcount or 0) + (b.rowcount or 0)
