"""Read models for the dashboard and MCP tools. Everything is computed from traces, the ledger and live state."""
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import text

from ..config import get_settings
from ..db import session
from ..finops.budget import periods
from ..redis_client import redis
from ..resilience.breaker import effective_state

TZ = get_settings().billing_timezone


def clean(v):
    if isinstance(v, Decimal):
        return float(v)
    return v


async def rows(sql: str, **p) -> list[dict]:
    async with session() as db:
        return [{k: clean(v) for k, v in r.items()} for r in (await db.execute(text(sql), p)).mappings()]


async def one(sql: str, **p) -> dict:
    return (await rows(sql, **p) or [{}])[0]


def window(start: date | None, end: date | None) -> tuple[datetime, datetime]:
    """Inclusive local dates in the billing time zone."""
    tz = ZoneInfo(TZ)
    today = datetime.now(tz).date()
    a, b = start or today - timedelta(days=6), end or today
    return datetime(a.year, a.month, a.day, tzinfo=tz), datetime(b.year, b.month, b.day, tzinfo=tz) + timedelta(days=1)


def _where(team_id, provider, alias: str = "t") -> str:
    return (f" AND {alias}.team_id = CAST(:team AS uuid)" if team_id else "") + (f" AND {alias}.provider = :provider" if provider else "")


async def overview(start=None, end=None, team_id=None, provider=None) -> dict:
    a, b = window(start, end)
    p = {"a": a, "b": b, "team": team_id, "provider": provider}
    w = _where(team_id, provider)
    # p50/p95 cover answered requests; rejections by policy or limits would flatter them.
    totals = await one(f"""
        SELECT count(*) AS requests, count(*) FILTER (WHERE status < 400) AS successes, count(*) FILTER (WHERE status >= 500 OR status = 499) AS failures, count(*) FILTER (WHERE status BETWEEN 400 AND 498) AS rejected,
          percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE status < 400) AS p50_ms, percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE status < 400) AS p95_ms,
          percentile_cont(0.95) WITHIN GROUP (ORDER BY overhead_ms) FILTER (WHERE status < 400) AS overhead_p95_ms, coalesce(sum(input_tokens + output_tokens), 0) AS tokens,
          count(*) FILTER (WHERE cache IN ('exact','semantic')) AS cache_hits, count(*) FILTER (WHERE cache IN ('exact','semantic','miss')) AS cache_eligible, count(*) FILTER (WHERE fallback_used) AS fallbacks,
          count(*) FILTER (WHERE simulated) AS simulated, coalesce(sum(pii_count), 0) AS pii_redacted
        FROM traces t WHERE created_at >= :a AND created_at < :b {w}""", **p)
    money = await one(f"SELECT coalesce(sum(cost_inr),0) AS cost_inr, coalesce(sum(cache_saved_inr),0) AS cache_saved_inr, coalesce(sum(routing_saved_inr),0) AS routing_saved_inr FROM ledger t WHERE created_at >= :a AND created_at < :b {w}", **p)
    series = await rows(f"""
        SELECT to_char(date_trunc(:g, created_at AT TIME ZONE :tz), 'YYYY-MM-DD"T"HH24:MI') AS at, count(*) AS requests, count(*) FILTER (WHERE status >= 500) AS errors, count(*) FILTER (WHERE status BETWEEN 400 AND 499) AS rejected,
          percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE status < 400) AS p50_ms, percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE status < 400) AS p95_ms,
          coalesce(sum(cost_inr),0) AS cost_inr FROM traces t WHERE created_at >= :a AND created_at < :b {w} GROUP BY 1 ORDER BY 1""", **p, g="hour" if (b - a).days <= 2 else "day", tz=TZ)
    errors = await rows(f"SELECT coalesce(error_code, status::text) AS code, count(*) AS n FROM traces t WHERE status >= 400 AND created_at >= :a AND created_at < :b {w} GROUP BY 1 ORDER BY 2 DESC LIMIT 8", **p)
    prompts = await rows(f"SELECT prompt_name AS name, prompt_version AS version, count(*) AS n FROM traces t WHERE prompt_name IS NOT NULL AND created_at >= :a AND created_at < :b {w} GROUP BY 1,2 ORDER BY 3 DESC LIMIT 10", **p)
    return {"totals": {**totals, **money}, "series": series, "errors": errors, "prompts": prompts, "from": a.date().isoformat(), "to": (b - timedelta(days=1)).date().isoformat()}


async def spend(start=None, end=None) -> dict:
    a, b = window(start, end)
    p = {"a": a, "b": b}
    base = "FROM ledger l JOIN teams t ON t.id = l.team_id WHERE l.created_at >= :a AND l.created_at < :b"
    return {
        "by_team": await rows(f"SELECT t.id::text AS team_id, t.name, sum(l.cost_inr) AS cost_inr, sum(l.input_tokens + l.output_tokens) AS tokens, count(DISTINCT l.request_id) AS requests, sum(l.cache_saved_inr) AS cache_saved_inr, sum(l.routing_saved_inr) AS routing_saved_inr {base} GROUP BY 1,2 ORDER BY 3 DESC, 5 DESC LIMIT 40", **p),
        "by_provider": await rows(f"SELECT l.provider AS name, sum(l.cost_inr) AS cost_inr, count(*) AS requests {base} AND l.kind = 'provider' GROUP BY 1 ORDER BY 2 DESC", **p),
        "by_model": await rows(f"SELECT l.provider, l.model AS name, sum(l.cost_inr) AS cost_inr, count(*) AS requests, sum(l.input_tokens) AS input_tokens, sum(l.output_tokens) AS output_tokens {base} AND l.kind = 'provider' GROUP BY 1,2 ORDER BY 3 DESC", **p),
        "daily": await rows(f"SELECT to_char(l.created_at AT TIME ZONE :tz, 'YYYY-MM-DD') AS day, sum(l.cost_inr) AS cost_inr, sum(l.cache_saved_inr) AS cache_saved_inr, sum(l.routing_saved_inr) AS routing_saved_inr {base} GROUP BY 1 ORDER BY 1", **p, tz=TZ),
        "by_source": await rows(f"SELECT l.usage_source AS source, sum(l.cost_inr) AS cost_inr, count(*) AS requests {base} AND l.kind = 'provider' GROUP BY 1", **p),
        "monthly": await rows("SELECT to_char(created_at AT TIME ZONE :tz, 'YYYY-MM') AS month, sum(cost_inr) AS cost_inr FROM ledger GROUP BY 1 ORDER BY 1 DESC LIMIT 12", tz=TZ),
    }


async def budgets(team_id: str | None = None) -> list[dict]:
    m, d = periods()
    out = await rows(f"""
        SELECT t.id::text AS team_id, t.name, t.origin, t.monthly_budget_inr, t.daily_budget_inr, t.monthly_token_limit, coalesce(m.spent_inr,0) AS spent_inr, coalesce(m.reserved_inr,0) AS reserved_inr,
               coalesce(d.spent_inr,0) AS spent_today_inr, coalesce(m.tokens_spent,0) AS tokens_spent
        FROM teams t LEFT JOIN budget_periods m ON m.team_id = t.id AND m.kind='month' AND m.start = :m LEFT JOIN budget_periods d ON d.team_id = t.id AND d.kind='day' AND d.start = :d
        WHERE t.status = 'active' {"AND t.id = CAST(:t AS uuid)" if team_id else ""} ORDER BY coalesce(m.spent_inr,0) DESC, t.created_at LIMIT 200""", m=m, d=d, t=team_id)
    now = datetime.now(ZoneInfo(TZ))
    nxt = (m.replace(day=28) + timedelta(days=4)).replace(day=1)
    length = (nxt - m).days
    elapsed = (now.date() - m).days + now.hour / 24
    for r in out:
        lim = r["monthly_budget_inr"]
        r["utilisation"] = r["spent_inr"] / lim if lim else (1.0 if r["spent_inr"] else 0.0)
        # Straight-line projection, clearly separate from actual spend. Needs at least one elapsed day.
        r["projected_month_inr"] = r["spent_inr"] / elapsed * length if elapsed >= 1 else None
        r["alert"] = "exhausted" if r["utilisation"] >= 1 else "critical" if r["utilisation"] >= 0.9 else "warning" if r["utilisation"] >= 0.75 else "forecast" if lim and (r["projected_month_inr"] or 0) > lim else None
    return out


async def provider_health() -> list[dict]:
    s = get_settings()
    models = await rows("SELECT m.*, p.input_per_m_usd, p.output_per_m_usd, p.source AS price_source FROM provider_models m LEFT JOIN LATERAL (SELECT * FROM model_prices x WHERE x.model_id = m.id AND x.effective_from <= now() AND (x.effective_until IS NULL OR x.effective_until > now()) ORDER BY effective_from DESC LIMIT 1) p ON true ORDER BY m.provider, m.model")
    day = await rows("SELECT provider || ':' || model AS id, count(*) AS requests, count(*) FILTER (WHERE status < 400) AS successes, percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE status<400) AS p50_ms, percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE status<400) AS p95_ms FROM traces WHERE model IS NOT NULL AND cache NOT IN ('exact','semantic') AND created_at > now() - interval '24 hours' GROUP BY 1")
    stats = {r["id"]: r for r in day}
    now = datetime.now(UTC)
    from ..gateway.pipeline import Gateway

    try:
        async with redis().pipeline(transaction=False) as p:
            for m in models:
                p.hgetall(f"cb:{m['id']}")
                p.hgetall(f"perf:{m['id']}")
                p.get(f"pq:{m['id']}:m:{int(now.timestamp() // 60)}")
                p.get(Gateway._day_key(m))
                p.pttl(f"cool:{m['id']}")
            live = await p.execute()
    except Exception:  # noqa: BLE001
        live = [{}, {}, None, None, -2] * len(models)
    out = []
    for i, m in enumerate(models):
        cb, perf, rpm, rpd, cool = live[i * 5 : i * 5 + 5]
        x = stats.get(m["id"], {})
        configured = bool(getattr(s, f"{m['provider']}_api_key", ""))
        state = effective_state(cb or {}, time.time())
        out.append({**{k: m[k] for k in ("id", "provider", "model", "display_name", "enabled", "capabilities", "context_window", "max_output_tokens", "quality_prior", "quality_measured", "quality_samples", "rpm_limit", "rpd_limit", "input_per_m_usd", "output_per_m_usd", "price_source", "credential_ref")},
                    "configured": configured, "simulated": s.simulated_upstreams.get(m["provider"], False), "circuit": state, "cooldown_s": max(0, int(cool or 0)) // 1000,
                    "live_latency_ms": float(perf["lat"]) if perf and perf.get("lat") else None, "live_success": float(perf["ok"]) if perf and perf.get("ok") else None, "live_samples": int((perf or {}).get("n") or 0),
                    "rpm_used": int(rpm or 0), "rpd_used": int(rpd or 0), "requests_24h": x.get("requests", 0), "successes_24h": x.get("successes", 0), "p50_ms": x.get("p50_ms"), "p95_ms": x.get("p95_ms"),
                    "status": "disabled" if not m["enabled"] else "no credential" if not configured else "down" if state == "OPEN" else "recovering" if state == "HALF_OPEN" else "cooling down" if (cool or 0) > 0 else "healthy"})
    return out


# --- MCP read-only tools -------------------------------------------------------------------------
def _day(d: str | None) -> date:
    if not d or d == "today":
        return datetime.now(ZoneInfo(TZ)).date()
    if d == "yesterday":
        return datetime.now(ZoneInfo(TZ)).date() - timedelta(days=1)
    return date.fromisoformat(d)


async def get_team_spending(date: str = "today") -> dict:
    """Spend, tokens and requests per team for one day. `date` is YYYY-MM-DD, "today" or "yesterday" in IST."""
    d = _day(date)
    s = (await spend(d, d))["by_team"]
    total = sum(r["cost_inr"] for r in s)
    return {"date": d.isoformat(), "currency": "INR", "basis": "metered at list price", "total_inr": total, "teams": [{**r, "share": r["cost_inr"] / total if total else 0} for r in s]}


async def get_provider_health() -> dict:
    """Current status, circuit state, latency and quota use for every registered model."""
    keep = ("provider", "model", "status", "circuit", "requests_24h", "successes_24h", "p50_ms", "p95_ms", "rpd_used", "rpd_limit")
    return {"models": [{k: r[k] for k in keep} for r in await provider_health()]}


async def get_team_budget_status(team_id: str) -> dict:
    """Budget, spend, reservations and projection for one team. `team_id` is the team's UUID or its exact name."""
    try:
        import uuid

        tid = str(uuid.UUID(team_id))
    except ValueError:
        tid = (await one("SELECT id::text AS id FROM teams WHERE lower(name) = lower(:n) OR slug = lower(:n) LIMIT 1", n=team_id)).get("id")
    r = await budgets(tid) if tid else []
    return r[0] if r else {"error": "team not found"}


async def get_top_expensive_requests(date: str = "today") -> dict:
    """The ten most expensive requests for one day, without any prompt or response content."""
    d = _day(date)
    a, b = window(d, d)
    return {"date": d.isoformat(), "requests": await rows("SELECT x.request_id, t.name AS team, x.provider, x.model, x.input_tokens, x.output_tokens, x.cost_inr, x.latency_ms FROM traces x JOIN teams t ON t.id = x.team_id WHERE x.created_at >= :a AND x.created_at < :b AND x.cost_inr > 0 ORDER BY x.cost_inr DESC LIMIT 10", a=a, b=b)}


async def get_cache_hit_rate(team_id: str = "") -> dict:
    """Cache hits as a share of cache-eligible requests over seven days, for one team UUID or, if empty, all teams."""
    a, b = window(None, None)
    r = await one(f"SELECT count(*) FILTER (WHERE cache IN ('exact','semantic')) AS hits, count(*) FILTER (WHERE cache IN ('exact','semantic','miss')) AS eligible FROM traces t WHERE created_at >= :a AND created_at < :b {_where(team_id or None, None)}", a=a, b=b, team=team_id)
    return {**r, "hit_rate": r["hits"] / r["eligible"] if r["eligible"] else None, "days": 7}


MCP_TOOLS = {f.__name__: f for f in (get_team_spending, get_provider_health, get_team_budget_status, get_top_expensive_requests, get_cache_hit_rate)}
