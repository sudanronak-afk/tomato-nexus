"""Control plane: admin authentication and the management API behind the dashboard."""
import hashlib
import json
import logging
import re
import uuid
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .. import db as dbm
from .. import redis_client
from ..config import get_settings
from ..db import session
from ..errors import APIError
from ..evals.scoring import CRITERIA
from ..gateway.eval_hooks import client_ip
from ..gateway.normalize import _VAR, check_schema
from ..gateway.pipeline import Gateway
from ..gateway.state import bump_epoch
from ..mcp.server import build
from ..privacy.pii import Redactor, detect
from ..privacy.topics import lexical_match
from ..redis_client import redis
from ..resilience import breaker
from ..routing.engine import POLICIES, Needs, decide
from ..security import display_prefix, hash_key, issue_session, new_api_key, read_session, same
from . import queries as q

log = logging.getLogger("nexus.control")
COOKIE = "nexus_session"
mcp_server, mcp_app = build()


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.gw = Gateway()  # used read-only, for routing previews
    app.state.http = httpx.AsyncClient(timeout=90)
    async with mcp_server.session_manager.run():
        yield
    await app.state.http.aclose()
    await redis_client.dispose()
    await dbm.dispose()


class User(BaseModel):
    email: str
    role: Literal["admin", "viewer"]


def current(request: Request) -> User:
    data = read_session(request.cookies.get(COOKIE, ""))
    if not data:
        raise HTTPException(401, "Sign in to continue.")
    if request.method not in ("GET", "HEAD") and request.headers.get("x-requested-with") != "nexus":
        raise HTTPException(403, "Missing request header.")
    return User(email=data["sub"], role=data["role"])


def admin(u: User = Depends(current)) -> User:
    if u.role != "admin":
        raise HTTPException(403, "The public demo is read-only. Sign in as an administrator to make changes.")
    return u


async def audit(db, u: User, action: str, kind: str, target, detail: dict | None = None) -> None:
    await db.execute(text("INSERT INTO audit_log (actor, action, target_type, target_id, detail) VALUES (:a,:b,:c,:d,CAST(:e AS jsonb))"), {"a": u.email, "b": action, "c": kind, "d": str(target)[:160], "e": json.dumps(detail or {}, default=str)})


pub = APIRouter(prefix="/api/admin")
r = APIRouter(prefix="/api/admin", dependencies=[Depends(current)])
Body = ConfigDict(extra="forbid")


# --- session -------------------------------------------------------------------------------------
class Login(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


async def throttle(key: str, limit: int, seconds: int, msg: str) -> None:
    try:
        n = await redis().incr(key)
        if n == 1:
            await redis().expire(key, seconds)
    except Exception:  # noqa: BLE001
        return
    if n > limit:
        raise HTTPException(429, msg)


def set_cookie(resp: Response, token: str) -> None:
    resp.set_cookie(COOKIE, token, max_age=12 * 3600, httponly=True, samesite="strict", secure=get_settings().environment == "production", path="/")


@pub.get("/health")
async def health():
    return {"status": "ok"}


@pub.post("/login")
async def login(body: Login, request: Request, response: Response):
    key = f"login:{client_ip(request)}"
    await throttle(key, 10, 900, "Too many attempts. Try again in 15 minutes.")
    s = get_settings()
    if not (same(body.email.strip().lower(), s.admin_email.lower()) & same(body.password, s.admin_password)):
        raise HTTPException(401, "Email or password is incorrect.")
    try:
        await redis().delete(key)  # only failures count
    except Exception:  # noqa: BLE001
        pass
    set_cookie(response, issue_session(s.admin_email, "admin"))
    return {"email": s.admin_email, "role": "admin"}


@pub.post("/demo")
async def demo(response: Response):
    if not get_settings().public_demo_enabled:
        raise HTTPException(403, "The public demo is turned off.")
    set_cookie(response, issue_session("demo visitor", "viewer"))
    return {"email": "demo visitor", "role": "viewer"}


@pub.post("/logout")
async def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    return {}


@r.get("/me")
async def me(u: User = Depends(current)):
    return u


# --- overview and traces -------------------------------------------------------------------------
@r.get("/overview")
async def overview(start: date | None = None, end: date | None = None, team_id: uuid.UUID | None = None, provider: str | None = None):
    return await q.overview(start, end, str(team_id) if team_id else None, provider)


@r.get("/traces")
async def traces(start: date | None = None, end: date | None = None, team_id: uuid.UUID | None = None, provider: str | None = None, status: Literal["ok", "error", "rejected"] | None = None, search: str = Query("", max_length=80),
                 flag: Literal["fallback", "chaos", "cache", "pii", "repair"] | None = None, traffic: Literal["live", "eval", "shadow"] | None = None, before: str | None = None, limit: int = Query(50, ge=1, le=200)):
    a, b = q.window(start, end)
    w = q._where(team_id, provider, "x")
    w += {"ok": " AND x.status < 400", "error": " AND (x.status >= 500 OR x.status = 499)", "rejected": " AND x.status BETWEEN 400 AND 498"}.get(status or "", "")
    w += {"fallback": " AND x.fallback_used", "chaos": " AND x.chaos_injected", "cache": " AND x.cache IN ('exact','semantic')", "pii": " AND x.pii_count > 0", "repair": " AND x.schema_result IN ('repaired','failed')"}.get(flag or "", "")
    if search:
        w += " AND (x.request_id ILIKE :s OR x.model ILIKE :s OR x.parent_id ILIKE :s OR x.error_code ILIKE :s OR t.name ILIKE :s)"
    if traffic:
        w += " AND x.traffic = :traffic"
    if before:
        w += " AND (x.created_at, x.request_id) < (SELECT created_at, request_id FROM traces WHERE request_id = :before)"
    return await q.rows(f"SELECT x.request_id, x.parent_id, x.team_id::text, t.name AS team, x.traffic, x.requested_model, x.provider, x.model, x.status, x.error_code, x.stream, x.latency_ms, x.overhead_ms, x.cost_inr, x.input_tokens, x.output_tokens, "
                        f"x.cache, x.fallback_used, x.chaos_injected, x.pii_count, x.schema_result, x.simulated, x.created_at FROM traces x JOIN teams t ON t.id = x.team_id WHERE x.created_at >= :a AND x.created_at < :b {w} ORDER BY x.created_at DESC, x.request_id DESC LIMIT :n",
                        a=a, b=b, team=team_id, provider=provider, s="%" + re.sub(r"([%_\\])", r"\\\1", search) + "%", traffic=traffic, before=before, n=limit)


@r.get("/traces/{rid}")
async def trace(rid: str):
    t = await q.one("SELECT x.*, x.team_id::text AS team_id, x.api_key_id::text AS api_key_id, t.name AS team, k.prefix AS key_prefix FROM traces x JOIN teams t ON t.id = x.team_id LEFT JOIN api_keys k ON k.id = x.api_key_id WHERE request_id = :r", r=rid)
    if not t:
        raise HTTPException(404, "Trace not found. New traces can take a second to arrive.")
    t["ledger"] = await q.rows("SELECT seq, kind, provider, model, input_tokens, output_tokens, usage_source, cost_inr, cache_saved_inr, routing_saved_inr FROM ledger WHERE request_id = :r ORDER BY seq", r=rid)
    return t


# --- providers and routing -----------------------------------------------------------------------
@r.get("/providers")
async def providers():
    return {"models": await q.provider_health(), "events": await q.rows("SELECT model_id, from_state, to_state, reason, created_at FROM health_events ORDER BY created_at DESC LIMIT 50"),
            "prices": await q.rows("SELECT id, model_id, input_per_m_usd, output_per_m_usd, effective_from, effective_until, source FROM model_prices ORDER BY model_id, effective_from")}


class ModelPatch(BaseModel):
    model_config = Body
    enabled: bool | None = None
    rpm_limit: int | None = Field(None, ge=0)
    rpd_limit: int | None = Field(None, ge=0)
    quality_prior: float | None = Field(None, ge=0, le=1)


async def patch_row(table: str, key, body: BaseModel, u: User, action: str, jsonb: tuple[str, ...] = ()) -> None:
    vals = body.model_dump(exclude_unset=True)
    if not vals:
        raise HTTPException(400, "Nothing to change.")
    sets = ", ".join(f"{k} = CAST(:{k} AS jsonb)" if k in jsonb else f"{k} = :{k}" for k in vals)  # names come from the model, never from input
    params = {k: json.dumps(v) if k in jsonb and v is not None else v for k, v in vals.items()}
    try:
        async with session() as db, db.begin():
            if (await db.execute(text(f"UPDATE {table} SET {sets} WHERE id = :_id RETURNING 1"), {**params, "_id": key})).first() is None:
                raise HTTPException(404, "Not found.")
            await audit(db, u, action, table, key, vals)
    except IntegrityError:
        raise HTTPException(400, "That value is not allowed.") from None
    await bump_epoch()


@r.patch("/providers/{mid:path}")
async def patch_model(mid: str, body: ModelPatch, u: User = Depends(admin)):
    if body.enabled is None and "enabled" in body.model_fields_set:
        raise HTTPException(400, "enabled must be true or false.")
    await patch_row("provider_models", mid, body, u, "provider.updated")
    return {}


@r.post("/providers/reset")
async def reset_circuit(body: dict, u: User = Depends(admin)):
    mid = str(body.get("model_id", ""))
    if not await q.one("SELECT 1 AS x FROM provider_models WHERE id = :i", i=mid):
        raise HTTPException(404, "Model not found.")
    await redis().delete(f"cb:{mid}", f"cbw:{mid}", f"cool:{mid}")
    async with session() as db, db.begin():
        await audit(db, u, "provider.circuit_reset", "model", mid)
    return {}


@r.get("/routing")
async def routing():
    return {"policies": POLICIES, "audit": await q.rows("SELECT actor, target_id, detail, created_at FROM audit_log WHERE action = 'routing.quality_updated' ORDER BY id DESC LIMIT 20")}


class Preview(BaseModel):
    model_config = Body
    team_id: uuid.UUID
    policy: Literal["CHEAPEST", "FASTEST", "BEST_QUALITY", "BALANCED"]
    input_tokens: int = Field(500, ge=1, le=2_000_000)
    max_output_tokens: int = Field(500, ge=1, le=65_536)
    tools: bool = False
    json_schema: bool = False
    fail_provider: str | None = None
    weights: dict[str, float] | None = None


def check_weights(w: dict | None) -> None:
    if w and (set(w) - set(POLICIES["BALANCED"]) or any(not 0 <= v <= 1 for v in w.values())):
        raise HTTPException(400, "Weights must be between 0 and 1 and use the known dimensions.")


@r.post("/routing/preview")
async def preview(body: Preview, request: Request):
    """Runs the live routing engine against current health, quota and budget, without calling a provider."""
    check_weights(body.weights)
    gw: Gateway = request.app.state.gw
    await gw.state.sync()
    needs = Needs(body.input_tokens, body.max_output_tokens, body.tools, body.json_schema)
    cands, room = await gw.candidates(body.team_id, needs)
    d = decide(cands, needs, body.policy, room.inr, body.weights)
    if body.fail_provider:
        d.rejected += [{**{k: x[k] for k in ("id", "provider", "model")}, "code": "chaos", "reason": "provider failure simulated"} for x in d.ranked if x["provider"] == body.fail_provider]
        d.ranked = [x for x in d.ranked if x["provider"] != body.fail_provider]
    return {**d.as_dict(), "budget_left_inr": float(room.inr)}


# --- teams and keys ------------------------------------------------------------------------------
class TeamIn(BaseModel):
    model_config = Body
    name: str = Field(min_length=2, max_length=120)
    rpm_limit: int = Field(60, ge=0, le=100_000)
    monthly_budget_inr: Decimal = Field(Decimal(100), ge=0, le=10_000_000)
    daily_budget_inr: Decimal | None = Field(None, ge=0)
    monthly_token_limit: int | None = Field(None, ge=0)
    blocked_topics: list[str] = Field(default=[], max_length=50)
    routing_policy: Literal["CHEAPEST", "FASTEST", "BEST_QUALITY", "BALANCED"] = "BALANCED"


class TeamPatch(BaseModel):
    model_config = Body
    name: str = Field(None, min_length=2, max_length=120)
    status: Literal["active", "suspended"] = None
    rpm_limit: int = Field(None, ge=0, le=100_000)
    monthly_budget_inr: Decimal = Field(None, ge=0, le=10_000_000)
    daily_budget_inr: Decimal | None = Field(None, ge=0)
    monthly_token_limit: int | None = Field(None, ge=0)
    blocked_topics: list[str] = Field(None, max_length=50)
    routing_policy: Literal["CHEAPEST", "FASTEST", "BEST_QUALITY", "BALANCED"] = None
    routing_weights: dict[str, float] | None = None
    cache_enabled: bool = None
    cache_ttl_s: int = Field(None, ge=10, le=604_800)
    cache_threshold: float = Field(None, ge=0.5, le=1)


@r.get("/teams")
async def teams():
    spent = {b["team_id"]: b for b in await q.budgets()}
    out = await q.rows("SELECT id::text AS id, name, slug, status, origin, rpm_limit, monthly_token_limit, monthly_budget_inr, daily_budget_inr, blocked_topics, routing_policy, routing_weights, cache_enabled, cache_ttl_s, cache_threshold, created_at, "
                       "(SELECT count(*) FROM api_keys k WHERE k.team_id = t.id AND revoked_at IS NULL) AS active_keys FROM teams t ORDER BY CASE origin WHEN 'evaluator' THEN 1 ELSE 0 END, created_at DESC LIMIT 200")
    return [{**t, "spent_inr": spent.get(t["id"], {}).get("spent_inr", 0)} for t in out]


async def new_key(db, team_id, name: str, u: User, rpm: int | None = None) -> str:
    key = new_api_key()
    kid = (await db.execute(text("INSERT INTO api_keys (team_id, name, key_hash, prefix, rpm_limit) VALUES (:t,:n,:h,:p,:r) RETURNING id"), {"t": team_id, "n": name, "h": hash_key(key), "p": display_prefix(key), "r": rpm})).scalar_one()
    await audit(db, u, "key.created", "api_key", kid, {"team_id": team_id, "name": name})
    return key


@r.post("/teams")
async def create_team(body: TeamIn, u: User = Depends(admin)):
    slug = (re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-") or "team") + "-" + uuid.uuid4().hex[:6]
    async with session() as db, db.begin():
        d = body.model_dump()
        tid = (await db.execute(text("INSERT INTO teams (name, slug, rpm_limit, monthly_budget_inr, daily_budget_inr, monthly_token_limit, blocked_topics, routing_policy) VALUES (:name,:slug,:rpm_limit,:monthly_budget_inr,:daily_budget_inr,:monthly_token_limit,CAST(:blocked_topics AS jsonb),:routing_policy) RETURNING id"),
                                {**d, "slug": slug, "blocked_topics": json.dumps(d["blocked_topics"])})).scalar_one()
        await audit(db, u, "team.created", "team", tid, d)
        key = await new_key(db, tid, "default", u)
    return {"id": str(tid), "api_key": key}


@r.patch("/teams/{tid}")
async def patch_team(tid: uuid.UUID, body: TeamPatch, u: User = Depends(admin)):
    if "routing_weights" in body.model_fields_set:
        check_weights(body.routing_weights)
    await patch_row("teams", tid, body, u, "team.updated", ("blocked_topics", "routing_weights"))
    return {}


@r.get("/teams/{tid}/keys")
async def keys(tid: uuid.UUID, u: User = Depends(admin)):
    return await q.rows("SELECT k.id::text AS id, k.name, k.prefix, k.rpm_limit, k.revoked_at, k.created_at, (SELECT max(created_at) FROM traces x WHERE x.api_key_id = k.id) AS last_used_at FROM api_keys k WHERE team_id = :t ORDER BY k.created_at DESC", t=tid)


class KeyIn(BaseModel):
    model_config = Body
    name: str = Field(min_length=1, max_length=120)
    rpm_limit: int | None = Field(None, ge=1)


@r.post("/teams/{tid}/keys")
async def create_key(tid: uuid.UUID, body: KeyIn, u: User = Depends(admin)):
    try:
        async with session() as db, db.begin():
            return {"api_key": await new_key(db, tid, body.name, u, body.rpm_limit)}
    except IntegrityError:
        raise HTTPException(404, "Team not found.") from None


@r.delete("/keys/{kid}")
async def revoke_key(kid: uuid.UUID, u: User = Depends(admin)):
    async with session() as db, db.begin():
        if (await db.execute(text("UPDATE api_keys SET revoked_at = now() WHERE id = :k AND revoked_at IS NULL RETURNING 1"), {"k": kid})).first() is None:
            raise HTTPException(404, "Key not found or already revoked.")
        await audit(db, u, "key.revoked", "api_key", kid)
    await bump_epoch()
    return {}


# --- finops --------------------------------------------------------------------------------------
@r.get("/finops")
async def finops(start: date | None = None, end: date | None = None):
    b = await q.budgets()
    return {**await q.spend(start, end), "budgets": b, "alerts": [x for x in b if x["alert"]], "fx": await q.rows("SELECT usd_inr, source, effective_from FROM fx_rates ORDER BY effective_from DESC, id DESC LIMIT 5")}


class Fx(BaseModel):
    model_config = Body
    usd_inr: Decimal = Field(gt=1, lt=1000)
    source: str = Field(min_length=2, max_length=200)


@r.post("/finops/fx")
async def set_fx(body: Fx, u: User = Depends(admin)):
    async with session() as db, db.begin():
        await db.execute(text("INSERT INTO fx_rates (usd_inr, source) VALUES (:r,:s)"), {"r": body.usd_inr, "s": body.source})
        await audit(db, u, "fx.updated", "fx", "USD/INR", {"rate": body.usd_inr})
    await bump_epoch()
    return {}


class PriceIn(BaseModel):
    model_config = Body
    model_id: str
    input_per_m_usd: Decimal = Field(ge=0, lt=10_000)
    output_per_m_usd: Decimal = Field(ge=0, lt=10_000)
    source: str = Field(min_length=2, max_length=300)


@r.post("/finops/prices")
async def set_price(body: PriceIn, u: User = Depends(admin)):
    """Adds a new price version from now. Past ledger rows keep the price they were charged at."""
    try:
        async with session() as db, db.begin():
            nxt = (await db.execute(text("SELECT min(effective_from) FROM model_prices WHERE model_id = :m AND effective_from > now()"), {"m": body.model_id})).scalar()
            await db.execute(text("UPDATE model_prices SET effective_until = now() WHERE model_id = :m AND effective_from <= now() AND (effective_until IS NULL OR effective_until > now())"), {"m": body.model_id})
            await db.execute(text("INSERT INTO model_prices (model_id, input_per_m_usd, output_per_m_usd, effective_from, effective_until, source) VALUES (:m,:i,:o,now(),:n,:s)"), {"m": body.model_id, "i": body.input_per_m_usd, "o": body.output_per_m_usd, "n": nxt, "s": body.source})
            await audit(db, u, "price.updated", "model", body.model_id, body.model_dump())
    except IntegrityError:
        raise HTTPException(404, "Model not found.") from None
    await bump_epoch()
    return {}


# --- cache ---------------------------------------------------------------------------------------
@r.get("/cache")
async def cache(start: date | None = None, end: date | None = None):
    a, b = q.window(start, end)
    return {
        "stats": await q.one("SELECT count(*) FILTER (WHERE cache='exact') AS exact, count(*) FILTER (WHERE cache='semantic') AS semantic, count(*) FILTER (WHERE cache='miss') AS miss, count(*) FILTER (WHERE cache='bypass') AS bypass, "
                             "percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE cache IN ('exact','semantic')) AS hit_p50_ms, percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE cache='miss' AND status<400) AS miss_p50_ms FROM traces WHERE created_at >= :a AND created_at < :b", a=a, b=b),
        "saved_inr": (await q.one("SELECT coalesce(sum(cache_saved_inr),0) AS s FROM ledger WHERE created_at >= :a AND created_at < :b", a=a, b=b))["s"],
        "reasons": await q.rows("SELECT decision->'cache'->>'note' AS reason, count(*) AS n FROM traces WHERE cache='bypass' AND decision->'cache'->>'note' <> '' AND created_at >= :a AND created_at < :b GROUP BY 1 ORDER BY 2 DESC LIMIT 12", a=a, b=b),
        "daily": await q.rows("SELECT to_char(created_at AT TIME ZONE :tz,'YYYY-MM-DD') AS day, count(*) FILTER (WHERE cache IN ('exact','semantic')) AS hits, count(*) FILTER (WHERE cache='miss') AS misses FROM traces WHERE created_at >= :a AND created_at < :b GROUP BY 1 ORDER BY 1", a=a, b=b, tz=q.TZ),
        "entries": await q.rows("SELECT c.id::text AS id, t.name AS team, c.query_preview, c.model, c.hits, c.cost_inr, c.created_at, c.expires_at FROM cache_entries c JOIN teams t ON t.id = c.team_id WHERE c.expires_at > now() ORDER BY c.hits DESC, c.created_at DESC LIMIT 100")}


class Purge(BaseModel):
    model_config = Body
    entry_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None
    everything: bool = False


@r.post("/cache/invalidate")
async def purge(body: Purge, u: User = Depends(admin)):
    if sum((body.entry_id is not None, body.team_id is not None, body.everything)) != 1:
        raise HTTPException(400, "Choose one entry, one team, or everything.")
    cond = "id = :x" if body.entry_id else "team_id = :x" if body.team_id else "true"
    async with session() as db, db.begin():
        n = (await db.execute(text(f"DELETE FROM cache_entries WHERE {cond}"), {"x": body.entry_id or body.team_id} if not body.everything else {})).rowcount
        await audit(db, u, "cache.invalidated", "cache", body.entry_id or body.team_id or "all", {"entries": n})
    return {"deleted": n}


# --- guardrails ----------------------------------------------------------------------------------
@r.get("/guardrails")
async def guardrails(start: date | None = None, end: date | None = None):
    a, b = q.window(start, end)
    return {"totals": await q.one("SELECT count(*) AS requests, count(*) FILTER (WHERE pii_count > 0) AS with_pii, count(*) FILTER (WHERE guardrail='blocked_topic') AS blocked, count(*) FILTER (WHERE schema_result='repaired') AS repaired, count(*) FILTER (WHERE schema_result='failed') AS schema_failed, "
                                  "count(*) FILTER (WHERE schema_result IN ('valid','cleaned')) AS schema_valid FROM traces WHERE created_at >= :a AND created_at < :b", a=a, b=b),
            "types": await q.rows("SELECT e.key AS type, sum(e.value::int) AS n FROM traces, jsonb_each_text(pii_types) e WHERE created_at >= :a AND created_at < :b GROUP BY 1 ORDER BY 2 DESC", a=a, b=b),
            "teams": await q.rows("SELECT id::text AS id, name, blocked_topics FROM teams WHERE jsonb_array_length(blocked_topics) > 0 AND status='active' ORDER BY created_at DESC LIMIT 50")}


class GuardTest(BaseModel):
    model_config = Body
    text: str = Field(max_length=5000)
    blocked_topics: list[str] = Field(default=[], max_length=50)


@r.post("/guardrails/test")
async def guard_test(body: GuardTest):
    """Runs the gateway's own detectors. The text is not stored or logged."""
    red = Redactor()
    out = red.redact(body.text)
    return {"redacted": out, "found": [{"type": m.kind, "confidence": m.confidence} for m in detect(body.text)], "blocked_topic": lexical_match(out, body.blocked_topics)}


# --- prompts -------------------------------------------------------------------------------------
@r.get("/prompts")
async def prompts():
    out = await q.rows("SELECT id::text AS id, name, description, restricted, created_at FROM prompts ORDER BY name")
    vs = await q.rows("SELECT id::text AS id, prompt_id::text AS prompt_id, version, content, variables, content_hash, status, created_by, created_at FROM prompt_versions ORDER BY version DESC")
    acts = await q.rows("SELECT a.prompt_id::text AS prompt_id, a.action, a.actor, a.created_at, v.version, p.version AS previous FROM prompt_activations a JOIN prompt_versions v ON v.id = a.version_id LEFT JOIN prompt_versions p ON p.id = a.previous_version_id ORDER BY a.id DESC LIMIT 200")
    evals = await q.rows("SELECT id::text AS id, name, status, variants, summary FROM eval_runs ORDER BY created_at DESC LIMIT 100")
    grants = await q.rows("SELECT g.prompt_id::text AS prompt_id, t.id::text AS id, t.name FROM prompt_permissions g JOIN teams t ON t.id = g.team_id")
    for p in out:
        p["versions"] = [{**v, "evaluations": [{"run_id": e["id"], "run": e["name"], "status": e["status"], **({"accuracy": e["summary"]["variants"][i]["accuracy"], "model": x["model"], "simulated": e["summary"]["variants"][i]["simulated"]} if e["summary"] else {})}
                                               for e in evals for i, x in enumerate(e["variants"]) if x.get("prompt_version_id") == v["id"]]} for v in vs if v["prompt_id"] == p["id"]]
        p["history"] = [a for a in acts if a["prompt_id"] == p["id"]]
        p["teams"] = [{"id": g["id"], "name": g["name"]} for g in grants if g["prompt_id"] == p["id"]]
    return out


class VersionIn(BaseModel):
    model_config = Body
    content: str = Field(min_length=1, max_length=50_000)


class PromptIn(VersionIn):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,80}$")
    description: str = Field("", max_length=500)


async def add_version(db, pid, content: str, u: User) -> int:
    await db.execute(text("SELECT 1 FROM prompts WHERE id = :p FOR UPDATE"), {"p": pid})
    v = (await db.execute(text("SELECT coalesce(max(version),0)+1 FROM prompt_versions WHERE prompt_id = :p"), {"p": pid})).scalar_one()
    vid = (await db.execute(text("INSERT INTO prompt_versions (prompt_id, version, content, variables, content_hash, created_by) VALUES (:p,:v,:c,CAST(:x AS jsonb),:h,:u) RETURNING id"),
                            {"p": pid, "v": v, "c": content, "x": json.dumps(sorted(set(_VAR.findall(content)))), "h": hashlib.sha256(content.encode()).hexdigest(), "u": u.email})).scalar_one()
    await audit(db, u, "prompt.version_created", "prompt_version", vid, {"version": v})
    return v


@r.post("/prompts")
async def create_prompt(body: PromptIn, u: User = Depends(admin)):
    try:
        async with session() as db, db.begin():
            pid = (await db.execute(text("INSERT INTO prompts (name, description) VALUES (:n,:d) RETURNING id"), {"n": body.name, "d": body.description})).scalar_one()
            await add_version(db, pid, body.content, u)
    except IntegrityError:
        raise HTTPException(409, "A prompt with this name already exists.") from None
    return {"id": str(pid)}


@r.post("/prompts/{pid}/versions")
async def create_version(pid: uuid.UUID, body: VersionIn, u: User = Depends(admin)):
    try:
        async with session() as db, db.begin():
            return {"version": await add_version(db, pid, body.content, u)}
    except IntegrityError:
        raise HTTPException(404, "Prompt not found.") from None


class PromptAccess(BaseModel):
    model_config = Body
    restricted: bool
    team_ids: list[uuid.UUID] = []


@r.put("/prompts/{pid}/access")
async def prompt_access(pid: uuid.UUID, body: PromptAccess, u: User = Depends(admin)):
    try:
        async with session() as db, db.begin():
            if (await db.execute(text("UPDATE prompts SET restricted = :r WHERE id = :p RETURNING 1"), {"r": body.restricted, "p": pid})).first() is None:
                raise HTTPException(404, "Prompt not found.")
            await db.execute(text("DELETE FROM prompt_permissions WHERE prompt_id = :p"), {"p": pid})
            for t in set(body.team_ids):
                await db.execute(text("INSERT INTO prompt_permissions VALUES (:p,:t)"), {"p": pid, "t": t})
            await audit(db, u, "prompt.access_changed", "prompt", pid, body.model_dump(mode="json"))
    except IntegrityError:
        raise HTTPException(400, "Unknown team.") from None
    await bump_epoch()
    return {}


class StatusIn(BaseModel):
    model_config = Body
    status: Literal["draft", "candidate", "archived"]


@r.patch("/prompt-versions/{vid}")
async def version_status(vid: uuid.UUID, body: StatusIn, u: User = Depends(admin)):
    async with session() as db, db.begin():
        if (await db.execute(text("UPDATE prompt_versions SET status = :s WHERE id = :v AND status <> 'active' RETURNING 1"), {"s": body.status, "v": vid})).first() is None:
            raise HTTPException(409, "The active version cannot change status directly. Promote another version first.")
        await audit(db, u, "prompt.status_changed", "prompt_version", vid, {"status": body.status})
    return {}


async def activate(db, pid, vid, action: str, u: User) -> None:
    """Archives the current version and activates the new one in one transaction; a unique index allows only one active."""
    await db.execute(text("SELECT 1 FROM prompts WHERE id = :p FOR UPDATE"), {"p": pid})
    old = (await db.execute(text("SELECT id FROM prompt_versions WHERE prompt_id = :p AND status = 'active'"), {"p": pid})).scalar()
    if old == vid:
        raise HTTPException(409, "This version is already active.")
    await db.execute(text("UPDATE prompt_versions SET status = 'archived' WHERE id = :o"), {"o": old})
    await db.execute(text("UPDATE prompt_versions SET status = 'active' WHERE id = :v"), {"v": vid})
    await db.execute(text("INSERT INTO prompt_activations (prompt_id, version_id, previous_version_id, action, actor) VALUES (:p,:v,:o,:a,:u)"), {"p": pid, "v": vid, "o": old, "a": action, "u": u.email})
    await audit(db, u, f"prompt.{action}", "prompt_version", vid, {"previous": old})


@r.post("/prompt-versions/{vid}/promote")
async def promote(vid: uuid.UUID, u: User = Depends(admin)):
    async with session() as db, db.begin():
        pid = (await db.execute(text("SELECT prompt_id FROM prompt_versions WHERE id = :v"), {"v": vid})).scalar()
        if pid is None:
            raise HTTPException(404, "Version not found.")
        await activate(db, pid, vid, "promote", u)
    await bump_epoch()
    return {}


@r.post("/prompts/{pid}/rollback")
async def rollback(pid: uuid.UUID, u: User = Depends(admin)):
    async with session() as db, db.begin():
        await db.execute(text("SELECT 1 FROM prompts WHERE id = :p FOR UPDATE"), {"p": pid})
        prev = (await db.execute(text("SELECT previous_version_id FROM prompt_activations WHERE prompt_id = :p ORDER BY id DESC LIMIT 1"), {"p": pid})).scalar()
        if prev is None:
            raise HTTPException(409, "There is no earlier version to roll back to.")
        await activate(db, pid, prev, "rollback", u)
    await bump_epoch()
    return {}


# --- evaluations ---------------------------------------------------------------------------------
@r.get("/evals")
async def evals():
    ds = await q.rows("SELECT d.id::text AS id, d.name, d.description, v.id::text AS version_id, v.version, v.items, v.content_hash FROM datasets d JOIN LATERAL (SELECT * FROM dataset_versions x WHERE x.dataset_id = d.id ORDER BY version DESC LIMIT 1) v ON true ORDER BY d.created_at")
    runs = await q.rows("SELECT r.id::text AS id, r.name, r.variants, r.config, r.status, r.note, r.summary, r.created_by, r.created_at, r.started_at, r.finished_at, d.name AS dataset, v.version AS dataset_version, jsonb_array_length(v.items) * jsonb_array_length(r.variants) AS total, (SELECT count(*) FROM eval_results e WHERE e.run_id = r.id) AS done "
                        "FROM eval_runs r JOIN dataset_versions v ON v.id = r.dataset_version_id JOIN datasets d ON d.id = v.dataset_id ORDER BY r.created_at DESC LIMIT 50")
    return {"datasets": ds, "runs": runs, "criteria": sorted(CRITERIA)}


@r.get("/evals/{rid}")
async def eval_detail(rid: uuid.UUID):
    return await q.rows("SELECT variant, item, passed, checks, output, schema_valid, safety_violation, judge_score, latency_ms, input_tokens, output_tokens, cost_inr, model, request_id, simulated FROM eval_results WHERE run_id = :r ORDER BY item, variant", r=rid)


class Item(BaseModel):
    model_config = Body
    input: str = Field(min_length=1, max_length=20_000)
    expected: object = None
    context: str | None = Field(None, max_length=20_000)
    criteria: list[dict] = Field(min_length=1, max_length=10)
    labels: list[str] = []


class DatasetIn(BaseModel):
    model_config = Body
    name: str = Field(min_length=2, max_length=120)
    description: str = Field("", max_length=500)
    items: list[Item] = Field(min_length=1, max_length=200)


@r.post("/datasets")
async def save_dataset(body: DatasetIn, u: User = Depends(admin)):
    """Creates a dataset, or a new immutable version if the name already exists."""
    for i, it in enumerate(body.items):
        if bad := [c for c in it.criteria if c.get("type") not in CRITERIA]:
            raise HTTPException(400, f"Item {i + 1}: unknown check type {bad[0].get('type')!r}.")
    items = json.dumps([x.model_dump(exclude_none=True) for x in body.items], sort_keys=True)
    async with session() as db, db.begin():
        did = (await db.execute(text("INSERT INTO datasets (name, description) VALUES (:n,:d) ON CONFLICT (name) DO UPDATE SET description = excluded.description RETURNING id"), {"n": body.name, "d": body.description})).scalar_one()
        v = (await db.execute(text("INSERT INTO dataset_versions (dataset_id, version, items, content_hash) SELECT :d, coalesce(max(version),0)+1, CAST(:i AS jsonb), :h FROM dataset_versions WHERE dataset_id = :d RETURNING version"), {"d": did, "i": items, "h": hashlib.sha256(items.encode()).hexdigest()})).scalar_one()
        await audit(db, u, "dataset.version_created", "dataset", did, {"version": v})
    return {"id": str(did), "version": v}


class VariantIn(BaseModel):
    model_config = Body
    prompt_version_id: uuid.UUID | None = None
    model: str


class RunIn(BaseModel):
    model_config = Body
    name: str = Field(min_length=2, max_length=160)
    dataset_version_id: uuid.UUID
    variants: list[VariantIn] = Field(min_length=1, max_length=6)
    temperature: float = Field(0, ge=0, le=2)
    max_tokens: int = Field(1024, ge=16, le=8192)
    json_schema: dict | None = None
    judge_model: str | None = None
    update_routing: bool = False


@r.post("/evals")
async def create_run(body: RunIn, u: User = Depends(admin)):
    if body.json_schema is not None:
        check_schema(body.json_schema)
    known = {m["id"]: m["display_name"] for m in await q.rows("SELECT id, display_name FROM provider_models")}
    vs = []
    for v in body.variants:
        if v.model not in known:
            raise HTTPException(400, f"Unknown model {v.model}.")
        d = {"model": v.model, "label": known[v.model], "prompt_version_id": None, "prompt_version": None, "prompt_name": None}
        if v.prompt_version_id:
            p = await q.one("SELECT p.name, v.version FROM prompt_versions v JOIN prompts p ON p.id = v.prompt_id WHERE v.id = :i", i=v.prompt_version_id)
            if not p:
                raise HTTPException(400, "Unknown prompt version.")
            d |= {"prompt_version_id": str(v.prompt_version_id), "prompt_version": p["version"], "prompt_name": p["name"], "label": f"{p['name']} v{p['version']} · {known[v.model]}"}
        vs.append(d)
    if body.judge_model and body.judge_model not in known:
        raise HTTPException(400, "Unknown judge model.")
    cfg = {"temperature": body.temperature, "max_tokens": body.max_tokens, "schema": body.json_schema, "judge_model": body.judge_model, "update_routing": body.update_routing}
    try:
        async with session() as db, db.begin():
            rid = (await db.execute(text("INSERT INTO eval_runs (name, dataset_version_id, variants, config, created_by) VALUES (:n,:d,CAST(:v AS jsonb),CAST(:c AS jsonb),:u) RETURNING id"), {"n": body.name, "d": body.dataset_version_id, "v": json.dumps(vs), "c": json.dumps(cfg), "u": u.email})).scalar_one()
            await audit(db, u, "eval.started", "eval_run", rid)
    except IntegrityError:
        raise HTTPException(400, "Unknown dataset version.") from None
    return {"id": str(rid)}


@r.post("/evals/{rid}/cancel")
async def cancel_run(rid: uuid.UUID, u: User = Depends(admin)):
    async with session() as db, db.begin():
        if (await db.execute(text("UPDATE eval_runs SET status='failed', note='Cancelled', finished_at=now() WHERE id=:i AND status IN ('queued','running','paused') RETURNING 1"), {"i": rid})).first() is None:
            raise HTTPException(409, "This run has already finished.")
        await audit(db, u, "eval.cancelled", "eval_run", rid)
    return {}


# --- experiments ---------------------------------------------------------------------------------
@r.get("/experiments")
async def experiments():
    out = await q.rows("SELECT e.id::text AS id, e.name, e.kind, e.team_id::text AS team_id, t.name AS team, e.control_model, e.candidate_model, e.traffic_pct, e.status, e.created_at, e.stopped_at FROM experiments e LEFT JOIN teams t ON t.id = e.team_id ORDER BY e.created_at DESC LIMIT 50")
    ab = await q.rows("SELECT experiment_id::text AS id, variant, count(*) AS requests, avg((status < 400)::int) AS success_rate, percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) AS p50_ms, percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_ms, avg(cost_inr) AS avg_cost_inr, avg(fallback_used::int) AS fallback_rate, bool_or(simulated) AS simulated "
                      "FROM traces WHERE experiment_id IS NOT NULL AND cache NOT IN ('exact','semantic') GROUP BY 1,2 ORDER BY 2 DESC")
    sh = await q.rows("SELECT experiment_id::text AS id, count(*) AS comparisons, count(*) FILTER (WHERE status='ok') AS ok, avg(similarity) AS avg_similarity, avg(tool_calls_match::int) AS tool_match_rate, avg(primary_latency_ms) FILTER (WHERE status='ok') AS primary_ms, avg(candidate_latency_ms) AS candidate_ms, avg(primary_cost_inr) FILTER (WHERE status='ok') AS primary_cost_inr, avg(candidate_cost_inr) AS candidate_cost_inr FROM shadow_results GROUP BY 1")
    for e in out:
        e["report"] = [x for x in ab if x["id"] == e["id"]] if e["kind"] == "ab" else next((x for x in sh if x["id"] == e["id"]), None)
    return out


class ExperimentIn(BaseModel):
    model_config = Body
    name: str = Field(min_length=2, max_length=120)
    kind: Literal["ab", "shadow"]
    team_id: uuid.UUID | None = None
    control_model: str | None = None
    candidate_model: str
    traffic_pct: int = Field(ge=1, le=100)


@r.post("/experiments")
async def create_experiment(body: ExperimentIn, u: User = Depends(admin)):
    known = {m["id"] for m in await q.rows("SELECT id FROM provider_models")}
    if body.candidate_model not in known or (body.control_model and body.control_model not in known):
        raise HTTPException(400, "Unknown model.")
    try:
        async with session() as db, db.begin():
            eid = (await db.execute(text("INSERT INTO experiments (name, kind, team_id, control_model, candidate_model, traffic_pct, created_by) VALUES (:name,:kind,:team_id,:control_model,:candidate_model,:traffic_pct,:u) RETURNING id"), {**body.model_dump(), "u": u.email})).scalar_one()
            await audit(db, u, "experiment.started", "experiment", eid, body.model_dump(mode="json"))
    except IntegrityError:
        raise HTTPException(400, "Unknown team.") from None
    await bump_epoch()
    return {"id": str(eid)}


@r.post("/experiments/{eid}/stop")
async def stop_experiment(eid: uuid.UUID, u: User = Depends(admin)):
    async with session() as db, db.begin():
        if (await db.execute(text("UPDATE experiments SET status='stopped', stopped_at=now() WHERE id=:i AND status='running' RETURNING 1"), {"i": eid})).first() is None:
            raise HTTPException(409, "This experiment has already stopped.")
        await audit(db, u, "experiment.stopped", "experiment", eid)
    await bump_epoch()
    return {}


@r.post("/providers/drill")
async def circuit_drill(request: Request):
    """Shows the real breaker opening and closing. It uses a throwaway key, so provider health and traffic are untouched."""
    await demo_guard(request)
    s = get_settings()
    return {"steps": await breaker.drill(), "rules": {"window_s": s.cb_window_s, "min_requests": s.cb_min_requests, "failure_threshold": s.cb_failure_threshold, "open_s": s.cb_open_s, "recovery_successes": s.cb_recovery_successes}}


# --- playground ----------------------------------------------------------------------------------
class Play(BaseModel):
    model_config = Body
    messages: list[dict] = Field(min_length=1, max_length=40)
    model: str = Field("auto", max_length=160)
    stream: bool = True
    chaos: str | None = Field(None, pattern=r"^[a-z,]{1,40}$")
    no_cache: bool = False
    json_schema: dict | None = None
    max_tokens: int = Field(600, ge=16, le=2048)


async def demo_guard(request: Request) -> None:
    await throttle(f"play:{client_ip(request)}", 40, 600, "Demo limit reached. Try again in a few minutes; provider quotas are shared.")


@r.post("/playground")
async def playground(body: Play, request: Request):
    """Sends a real request through the public gateway with the demo team's key, which never reaches the browser."""
    await demo_guard(request)
    s = get_settings()
    h = {"Authorization": f"Bearer {s.demo_api_key}", "X-Tomato-Trace-Group": f"playground:{hashlib.sha256(json.dumps(body.messages[0]).encode()).hexdigest()[:12]}"}  # one conversation keeps one experiment variant
    if body.chaos:
        h["X-Tomato-Chaos"] = f"fail-provider={body.chaos}"
    if body.no_cache:
        h["X-Tomato-Cache"] = "no-store"
    payload: dict = {"model": body.model, "messages": body.messages, "stream": body.stream, "max_tokens": body.max_tokens}
    if body.json_schema:
        payload["response_format"] = {"type": "json_schema", "json_schema": {"name": "playground", "schema": body.json_schema}}
    http: httpx.AsyncClient = request.app.state.http
    up = await http.send(http.build_request("POST", f"{s.gateway_url}/v1/chat/completions", json=payload, headers=h), stream=True)
    keep = {k: v for k, v in up.headers.items() if k.startswith("x-tomato") or k in ("x-request-id", "content-type", "retry-after")}

    async def body_iter():
        try:
            async for c in up.aiter_raw():
                yield c
        finally:
            await up.aclose()

    return StreamingResponse(body_iter(), up.status_code, headers={**keep, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# --- MCP -----------------------------------------------------------------------------------------
@r.get("/mcp/tools")
async def mcp_tools():
    return [{"name": t.name, "description": t.description, "input_schema": t.model_dump(by_alias=True).get("inputSchema")} for t in await mcp_server.list_tools()]


@r.post("/mcp/call")
async def mcp_call(body: dict):
    fn = q.MCP_TOOLS.get(str(body.get("name")))
    if fn is None:
        raise HTTPException(404, "Unknown tool.")
    args = body.get("arguments") or {}
    try:
        return await fn(**{str(k): str(v) for k, v in args.items()})
    except (TypeError, ValueError):
        raise HTTPException(400, "Check the tool arguments. Dates use YYYY-MM-DD.") from None


class Ask(BaseModel):
    model_config = Body
    question: str = Field(min_length=3, max_length=500)


@r.post("/mcp/ask")
async def mcp_ask(body: Ask, request: Request):
    """Answers a question with the read-only tools. The model sees tool results only and every call uses the gateway."""
    await demo_guard(request)
    s, http = get_settings(), request.app.state.http
    tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}} for t in await mcp_tools()]
    msgs: list[dict] = [{"role": "system", "content": "You answer questions about the Tomato Nexus AI platform for administrators. Use the tools for every fact. Never estimate. Amounts are INR metered at list price. "
                         "If the tools cannot answer, say so. Reply in at most four short sentences."}, {"role": "user", "content": body.question}]
    used, requests = [], []
    for step in range(4):
        payload = {"model": "auto", "messages": msgs, "max_tokens": 900, "temperature": 0, "tools": tools, "tool_choice": "none" if step == 3 else "auto"}
        g = await http.post(f"{s.gateway_url}/v1/chat/completions", json=payload, headers={"Authorization": f"Bearer {s.demo_api_key}", "X-Tomato-Trace-Group": "mcp-ask"})
        if g.status_code != 200:
            raise HTTPException(g.status_code, g.json()["error"]["message"])
        requests.append(g.headers.get("x-request-id"))
        m = g.json()["choices"][0]["message"]
        if not m.get("tool_calls"):
            return {"answer": m.get("content") or "", "tools_used": used, "requests": requests, "simulated": g.headers.get("x-tomato-simulated-upstream") == "true"}
        msgs.append(m)
        for c in m["tool_calls"]:
            name = c["function"]["name"]
            try:
                out = await q.MCP_TOOLS[name](**{k: str(v) for k, v in json.loads(c["function"]["arguments"] or "{}").items()})
            except (KeyError, TypeError, ValueError):
                out = {"error": "invalid tool call"}
            used.append({"name": name, "arguments": c["function"]["arguments"]})
            msgs.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(out, default=str)[:12_000]})
    raise HTTPException(502, "The model did not produce an answer.")


# --- settings ------------------------------------------------------------------------------------
@r.get("/system")
async def system(request: Request, u: User = Depends(current)):
    s = get_settings()
    http: httpx.AsyncClient = request.app.state.http

    async def probe(url: str):
        try:
            return (await http.get(url, timeout=3)).status_code == 200
        except httpx.HTTPError:
            return False

    m = {}
    try:
        m = {k.removeprefix("nexus_"): int(v) for k, v in (x.split() for x in (await http.get(f"{s.gateway_url}/metrics", timeout=3)).text.splitlines())}
    except (httpx.HTTPError, ValueError):
        pass
    try:
        beat, depth = await redis().get("nexus:worker_heartbeat") is not None, await redis().xlen(s.trace_stream)
        pend = (await redis().xpending(s.trace_stream, "workers"))["pending"]
        redis_ok = True
    except Exception:  # noqa: BLE001
        beat, depth, pend, redis_ok = False, None, None, False
    return {"services": {"gateway": await probe(f"{s.gateway_url}/health"), "refund agent": await probe(f"{s.agent_url}/api/agent/health"), "worker": beat, "redis": redis_ok, "database": True, "control plane": True},
            "gateway_metrics": m, "trace_stream": {"length": depth, "pending": pend}, "dead_letters": (await q.one("SELECT count(*) AS n FROM dead_letters"))["n"],
            "config": {"environment": s.environment, "evaluator hooks": s.eval_hooks_enabled, "public demo": s.public_demo_enabled, "billing time zone": s.billing_timezone, "trace retention (days)": s.trace_retention_days, "default max tokens": s.default_max_tokens,
                       "circuit window (s)": s.cb_window_s, "circuit minimum requests": s.cb_min_requests, "circuit failure threshold": s.cb_failure_threshold, "circuit open (s)": s.cb_open_s, "half-open probes": s.cb_half_open_probes, "recovery successes": s.cb_recovery_successes,
                       "background quota share": s.background_quota_share},
            "credentials": {"GEMINI_API_KEY": bool(s.gemini_api_key), "GROQ_API_KEY": bool(s.groq_api_key)},
            "audit": await q.rows("SELECT id, actor, action, target_type, target_id, created_at FROM audit_log ORDER BY id DESC LIMIT 60") if u.role == "admin" else []}


def create_app() -> FastAPI:
    app = FastAPI(title="Tomato Nexus Control Plane", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(APIError)
    async def _api(_: Request, e: APIError):
        return JSONResponse({"detail": e.message}, e.status)

    app.include_router(pub)
    app.include_router(r)
    app.mount("/mcp", mcp_app)
    return app


app = create_app()
