"""The request pipeline: authenticate, limit, redact, check policy, look up cache, route, reserve, call, reconcile, trace."""
import asyncio
import hashlib
import json
import random
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from ..cache import policy as cache_policy
from ..cache import store as cache_store
from ..config import get_settings
from ..embeddings import get_embedder
from ..errors import (
    APIError,
    bad_request,
    budget_exceeded,
    policy_violation,
    rate_limited,
    unauthorized,
    unavailable,
)
from ..finops import budget
from ..finops.limits import RPM_LUA, LocalWindow
from ..finops.pricing import PriceBook, estimate_tokens
from ..privacy import topics
from ..privacy.pii import Redactor, StreamRestorer
from ..providers.base import Provider, ProviderError
from ..providers.registry import PROVIDERS, build_providers, new_http_client
from ..redis_client import redis
from ..resilience import breaker
from ..routing.engine import Candidate, Decision, Needs, decide
from ..tracing.emit import Emitter
from .normalize import normalise, render, validator
from .schemas import ChatRequest, NCall, NMessage, NRequest, NResponse, StreamEvent, Usage
from .state import State, TeamCtx

ZERO = Decimal(0)
SNAPSHOT_TTL_S = 0.1
GROUP = re.compile(r"^[A-Za-z0-9_.:\-]{1,80}$")
_PACIFIC = ZoneInfo("America/Los_Angeles")


@dataclass
class Options:
    chaos: tuple[str, ...] = ()
    no_cache: bool = False
    restore_pii: bool = False
    traffic: str = "live"
    group: str | None = None


@dataclass
class Ctx:
    team: TeamCtx
    raw: ChatRequest
    opts: Options
    request_id: str = field(default_factory=lambda: f"req_{uuid.uuid4().hex[:24]}")
    t0: float = field(default_factory=time.perf_counter)
    at: datetime = field(default_factory=lambda: datetime.now(UTC))
    spans: list[dict] = field(default_factory=list)
    provider_ms: float = 0.0  # time spent waiting on providers and deliberate back-off; excluded from overhead
    ttft_ms: float | None = None
    overhead_ms: float | None = None
    attempts: list[dict] = field(default_factory=list)
    decision: Decision | None = None
    redactor: Redactor = field(default_factory=Redactor)
    cache: str = "bypass"
    cache_note: str = ""
    similarity: float | None = None
    guardrail: str = "passed"
    schema_result: str | None = None
    prompt: tuple[str, int] | None = None
    experiment: tuple[uuid.UUID, str] | None = None
    shadow: dict | None = None
    provider: str | None = None
    model: str | None = None
    fallback: bool = False
    usage: Usage = field(default_factory=Usage)
    cost: Decimal = ZERO
    simulated: bool = False
    seq: int = 0
    done: bool = False

    @contextmanager
    def span(self, name: str):
        t = time.perf_counter()
        try:
            yield
        finally:
            self.add_span(name, t, time.perf_counter())

    def add_span(self, name: str, a: float, b: float) -> None:
        self.spans.append({"name": name, "start_ms": round((a - self.t0) * 1000, 3), "ms": round((b - a) * 1000, 3)})

    @property
    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self.t0) * 1000

    def headers(self) -> dict[str, str]:
        h = {"X-Request-Id": self.request_id, "X-Tomato-Cache": self.cache, "X-Tomato-Fallback": str(self.fallback).lower(), "X-Tomato-PII-Redacted": str(self.redactor.total)}
        if self.provider:
            h |= {"X-Tomato-Provider": self.provider, "X-Tomato-Model": self.model or ""}
        if self.decision:
            h["X-Tomato-Policy"] = self.decision.policy
        if self.opts.chaos:
            h["X-Tomato-Chaos-Injected"] = "true"
        if self.simulated:
            h["X-Tomato-Simulated-Upstream"] = "true"
        return h


@dataclass
class Prepared:
    req: NRequest
    needs: Needs
    plan: cache_policy.CachePlan
    hit: cache_store.Hit | None


@dataclass
class Route:
    chain: list[dict]
    hold: budget.Hold
    book: PriceBook


class Gateway:
    def __init__(self) -> None:
        self.s = get_settings()
        self.client = new_http_client()
        self.providers: dict[str, Provider] = build_providers(self.client)
        self.state = State()
        self.local = LocalWindow()
        self.snap: tuple[float, list[str], list[tuple], str | None] | None = None
        self.emitter = Emitter()
        self.bg: set[asyncio.Task] = set()
        self.counters = {"requests": 0, "errors": 0, "rate_limiter_fallback": 0, "inflight_streams": 0}

    async def start(self) -> None:
        self.emitter.start()
        await asyncio.to_thread(get_embedder().encode, ["warm up"])

    async def stop(self) -> None:
        if self.bg:
            await asyncio.wait(self.bg, timeout=5)
        await self.emitter.stop()
        await self.client.aclose()

    def spawn(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self.bg.add(t)
        t.add_done_callback(self.bg.discard)
        return t

    # --- stages ------------------------------------------------------------------------------------
    async def authenticate(self, header: str | None) -> TeamCtx:
        await self.state.sync()
        scheme, _, key = (header or "").partition(" ")
        if scheme.lower() != "bearer" or not key.strip():
            raise unauthorized()
        team = await self.state.team(key.strip())
        if team is None:
            raise unauthorized()
        return team

    async def limit(self, ctx: Ctx) -> None:
        t = ctx.team
        pairs = [(f"rpm:t:{t.team_id}", t.rpm_limit)]
        if t.key_rpm is not None:
            pairs.append((f"rpm:k:{t.key_id}", t.key_rpm))
        try:
            ok, wait, lim = await redis().eval(RPM_LUA, len(pairs), *[k for k, _ in pairs], *[v for _, v in pairs], ctx.request_id)
        except Exception:  # noqa: BLE001 - per-replica limits are better than none, and better than an outage
            self.counters["rate_limiter_fallback"] += 1
            ok, wait, lim = 1, 0, 0
            for k, v in pairs:
                good, w = self.local.allow(k, v)
                if not good:
                    ok, wait, lim = 0, w, v
        if not ok:
            raise rate_limited(-(-int(wait) // 1000), int(lim))

    async def prepare(self, ctx: Ctx) -> Prepared:
        team, raw = ctx.team, ctx.raw
        with ctx.span("rate_limit"):
            await self.limit(ctx)
        with ctx.span("prompt_resolution"):
            prefix = None
            if raw.prompt:
                if raw.prompt.version is not None and not team.is_system:
                    raise bad_request("Only the active prompt version may be used by applications.", "prompt_version_not_allowed", "prompt.version")
                p = await self.state.prompt(team, raw.prompt.name, raw.prompt.version)
                if p is None:
                    raise APIError(404, "Prompt not found, not active, or not granted to this team.", "invalid_request_error", "prompt_not_found", "prompt.name")
                ctx.prompt = (p.name, p.version)
                prefix = render(p.content, raw.prompt.variables)
            req = normalise(raw, prefix)
        with ctx.span("pii_redaction"):
            red = ctx.redactor
            for m in req.messages:
                m.text = red.redact_json(m.text) if m.role == "tool" else red.redact(m.text)
                for c in m.calls:
                    c.arguments = red.redact_json(c.arguments)
            for t in req.tools:
                t.description = red.redact(t.description)
        if team.blocked_topics:
            with ctx.span("content_policy"):
                users = "\n".join(m.text for m in req.messages if m.role == "user")
                blocked = topics.lexical_match(users, list(team.blocked_topics))
                if blocked is None:
                    last = next((m.text for m in reversed(req.messages) if m.role == "user"), "")
                    blocked = await topics.semantic_match(last, list(team.blocked_topics), get_embedder(), self.s.topic_similarity_threshold)
                if blocked:
                    ctx.guardrail = "blocked_topic"
                    raise policy_violation(blocked)
        chars = sum(len(m.text) + sum(len(c.arguments) + len(c.name) for c in m.calls) + 1500 * len(m.images) for m in req.messages)
        chars += sum(len(t.name) + len(t.description) + len(json.dumps(t.parameters)) for t in req.tools) + (len(json.dumps(req.json_schema)) if req.json_schema else 0)
        needs = Needs(estimate_tokens(chars) + 4 * len(req.messages), req.max_tokens, bool(req.tools), req.json_schema is not None, req.json_mode,
                      any(m.images for m in req.messages), raw.stream)
        plan = cache_policy.plan(team.team_id, team.cache_enabled, req, pii=ctx.redactor.total, prompt=ctx.prompt, model_key=raw.model if self.resolve(raw.model, await self.state.models()) else "auto",
                                 opt_out=ctx.opts.no_cache, chaos=bool(ctx.opts.chaos), traffic=ctx.opts.traffic)
        ctx.cache_note = plan.reason
        hit = None
        if plan.strategy != "none":
            with ctx.span("cache_lookup"):
                try:
                    hit, ctx.similarity = await asyncio.wait_for(cache_store.lookup(team.team_id, plan, team.cache_threshold), 2)
                    ctx.cache = hit.kind if hit else "miss"
                except Exception as e:  # noqa: BLE001 - a broken cache must not fail the request
                    ctx.cache, ctx.cache_note = "bypass", f"cache unavailable ({type(e).__name__})"
            if hit is not None:
                room = await budget.headroom(team.team_id)
                if room.inr <= 0 or (room.tokens is not None and room.tokens <= 0):
                    raise budget_exceeded("Team budget exceeded: no monthly or daily budget remains.")
        return Prepared(req, needs, plan, hit)

    @staticmethod
    def resolve(name: str, models: list[dict]) -> str | None:
        """An exact registered model pins that model. Anything else, including "auto", means: use the team's policy."""
        n = name.strip()
        for m in models:
            if n in (m["id"], m["model"], f"{m['provider']}/{m['model']}"):
                return m["id"]
        return None

    async def _snapshot(self, models: list[dict]) -> list[tuple]:
        """Live health and quota of every model. Requests within 100 ms share one read, which matters only under load."""
        ids = [m["id"] for m in models]
        if self.snap and self.snap[1] == ids and self.snap[3] == self.state.epoch and time.monotonic() - self.snap[0] < SNAPSHOT_TTL_S:
            return self.snap[2]
        epoch = self.state.epoch
        rows = await self._read_snapshot(models)
        self.snap = (time.monotonic(), ids, rows, epoch)
        return rows

    async def _read_snapshot(self, models: list[dict]) -> list[tuple]:
        now = datetime.now(UTC)
        minute = int(now.timestamp() // 60)
        try:
            async with redis().pipeline(transaction=False) as p:
                for m in models:
                    p.hgetall(f"cb:{m['id']}")
                    p.hgetall(f"perf:{m['id']}")
                    p.get(f"pq:{m['id']}:m:{minute}")
                    p.get(self._day_key(m))
                    p.pttl(f"cool:{m['id']}")
                rows = await p.execute()
            return [tuple(rows[i : i + 5]) for i in range(0, len(rows), 5)]
        except Exception:  # noqa: BLE001
            return [({}, {}, None, None, -2)] * len(models)

    @staticmethod
    def _day_key(m: dict) -> str:
        tz = _PACIFIC if m["provider"] == "gemini" else UTC  # Gemini daily quotas reset at midnight Pacific
        return f"pq:{m['id']}:d:{datetime.now(tz):%Y%m%d}"

    async def candidates(self, team_id, needs: Needs) -> tuple[list[Candidate], budget.Headroom]:
        models, book = await self.state.models(), await self.state.prices()
        snap, room = await asyncio.gather(self._snapshot(models), budget.headroom(team_id))
        now, out = time.time(), []
        for m, (cb, perf, rpm, rpd, cool) in zip(models, snap, strict=True):
            if m["id"] not in book.prices or m["provider"] not in self.providers:
                continue
            out.append(Candidate(
                id=m["id"], provider=m["provider"], model=m["model"], capabilities=m["capabilities"], context_window=m["context_window"], max_output=m["max_output_tokens"],
                quality_prior=m["quality_prior"], quality_measured=m["quality_measured"], quality_samples=m["quality_samples"], latency_prior_ms=m["latency_prior_ms"],
                est_cost=book.cost(m["id"], needs.input_tokens, needs.max_output_tokens), credential=self.providers[m["provider"]].configured, enabled=m["enabled"],
                breaker=breaker.effective_state(cb, now), live_latency_ms=float(perf["lat"]) if perf.get("lat") else None, live_success=float(perf["ok"]) if perf.get("ok") else None,
                live_samples=int(perf.get("n") or 0), rpm_used=int(rpm or 0), rpm_limit=m["rpm_limit"], rpd_used=int(rpd or 0), rpd_limit=m["rpd_limit"], cooldown_s=max(0, int(cool or 0)) / 1000))
        return out, room

    async def route(self, ctx: Ctx, req: NRequest, needs: Needs) -> Route:
        with ctx.span("routing"):
            book, exps = await self.state.prices(), await self.state.experiments()
            models, (cands, room) = await self.state.models(), await self.candidates(ctx.team.team_id, needs)
            pinned = self.resolve(ctx.raw.model, models)
            if pinned is None and ctx.opts.traffic == "live" and not ctx.opts.chaos:
                pinned = self._experiment(ctx, req, exps)
            d = decide(cands, needs, ctx.team.policy, room.inr, ctx.team.weights, pinned, 1.0 if ctx.opts.traffic == "live" else self.s.background_quota_share)
            if ctx.experiment:
                d.experiment = {"id": str(ctx.experiment[0]), "variant": ctx.experiment[1]}
            if ctx.opts.chaos:
                self._inject_chaos(ctx, d)
            if ctx.opts.traffic != "live" and pinned:  # evaluations and shadows must measure the named model only
                d.ranked = [r for r in d.ranked if r["id"] == pinned]
            ctx.decision = d
            if room.tokens is not None and needs.input_tokens + needs.max_output_tokens > room.tokens:
                raise budget_exceeded("Team token budget exceeded: lower max_tokens or raise the monthly token limit.")
            if not d.ranked:
                raise self._no_route(d)
            chain = d.ranked[: self.s.max_models_per_request]
        with ctx.span("budget_reservation"):
            amount = max(Decimal(str(r["est_cost_inr"])) for r in chain)
            hold = await budget.reserve(ctx.team.team_id, ctx.request_id, amount, needs.input_tokens + needs.max_output_tokens)
        return Route(chain, hold, book)

    @staticmethod
    def _no_route(d: Decision) -> APIError:
        codes = {r["code"] for r in d.rejected} - {"disabled"}
        if "budget" in codes:
            return budget_exceeded("Team budget exceeded: no eligible model fits the remaining budget.")
        if codes == {"capability"}:
            return bad_request("No registered model can fulfil this request: " + "; ".join(sorted({r["reason"] for r in d.rejected if r["code"] == "capability"})), "no_capable_model")
        if codes & {"provider_quota", "cooling_down"}:
            return unavailable("All eligible providers have used their current quota. Try again later.", "provider_quota_exhausted")
        return unavailable("No healthy provider is available for this request.")

    def _inject_chaos(self, ctx: Ctx, d: Decision) -> None:
        """Fails the named providers for this request only. Breaker and health data are untouched."""
        targets = set(ctx.opts.chaos)
        if d.ranked and d.ranked[0]["provider"] in targets:
            ctx.fallback = True
            ctx.attempts.append({"provider": d.ranked[0]["provider"], "model": d.ranked[0]["model"], "outcome": "chaos_injected", "ms": 0})
        for r in d.ranked:
            if r["provider"] in targets:
                d.rejected.append({"id": r["id"], "provider": r["provider"], "model": r["model"], "code": "chaos", "reason": "failure injected by X-Tomato-Chaos for this request"})
        d.ranked = [r for r in d.ranked if r["provider"] not in targets]

    def _experiment(self, ctx: Ctx, req: NRequest, exps: list[dict]) -> str | None:
        first = next((m.text for m in req.messages if m.role == "user"), "")
        subject = ctx.raw.user or ctx.opts.group or first  # sticky per user or conversation
        for e in exps:
            if ctx.team.is_system or (e["team_id"] and e["team_id"] != ctx.team.team_id):
                continue
            bucket = int(hashlib.sha256(f"{e['id']}:{ctx.team.team_id}:{subject}".encode()).hexdigest()[:8], 16) % 100
            if e["kind"] == "shadow":
                if ctx.shadow is None and bucket < e["traffic_pct"] and ctx.redactor.total == 0:
                    ctx.shadow = {"experiment_id": str(e["id"]), "candidate": e["candidate_model"]}
            elif ctx.experiment is None:
                variant = "candidate" if bucket < e["traffic_pct"] else "control"
                ctx.experiment = (e["id"], variant)
        if ctx.experiment:
            e = next(x for x in exps if x["id"] == ctx.experiment[0])
            return e["candidate_model"] if ctx.experiment[1] == "candidate" else e["control_model"]
        return None

    # --- provider calls ----------------------------------------------------------------------------
    async def _load_signatures(self, ctx: Ctx, req: NRequest) -> None:
        ids = [c.id for m in req.messages for c in m.calls]
        if ids and not req.signatures:
            try:
                vals = await redis().mget([f"sig:{ctx.team.team_id}:{i}" for i in ids])
                req.signatures = {i: v for i, v in zip(ids, vals, strict=True) if v}
            except Exception:  # noqa: BLE001 - the adapter falls back to the documented placeholder
                pass

    async def _save_signatures(self, ctx: Ctx, sigs: dict[str, str]) -> None:
        try:
            async with redis().pipeline(transaction=False) as p:
                for i, v in sigs.items():
                    p.set(f"sig:{ctx.team.team_id}:{i}", v, ex=6 * 3600)
                await p.execute()
        except Exception:  # noqa: BLE001
            pass

    def _transition(self, t: breaker.Transition | None) -> None:
        if t:
            self.snap = None
            self.emitter.emit("health", {"id": str(uuid.uuid4()), "model_id": t.model_id, "from_state": t.from_state, "to_state": t.to_state, "reason": t.reason[:200], "created_at": datetime.now(UTC).isoformat()})

    async def _count_quota(self, r: dict) -> None:
        if self.snap and r["id"] in self.snap[1]:  # this process sees its own calls at once
            i = self.snap[1].index(r["id"])
            cb, perf, rpm, rpd, cool = self.snap[2][i]
            self.snap[2][i] = (cb, perf, int(rpm or 0) + 1, int(rpd or 0) + 1, cool)
        minute = int(time.time() // 60)
        m = {"id": r["id"], "provider": r["provider"]}
        try:
            async with redis().pipeline(transaction=False) as p:
                p.incr(f"pq:{r['id']}:m:{minute}")
                p.expire(f"pq:{r['id']}:m:{minute}", 120)
                p.incr(self._day_key(m))
                p.expire(self._day_key(m), 90_000)
                await p.execute()
        except Exception:  # noqa: BLE001
            pass

    async def _observe(self, r: dict, ok: bool, ms: float, reason: str = "") -> None:
        self._transition(await breaker.record(r["id"], ok, reason))
        key, a = f"perf:{r['id']}", 0.1
        try:
            old = await redis().hgetall(key)
            n = int(old.get("n") or 0)
            new = {"n": n + 1, "ok": round((1 - a) * float(old.get("ok", 1)) + a * (1 if ok else 0), 5)}
            if ok:
                new["lat"] = round((1 - a) * float(old["lat"]) + a * ms, 1) if old.get("lat") else round(ms, 1)
            async with redis().pipeline(transaction=False) as p:
                p.hset(key, mapping=new)
                p.expire(key, 7 * 86400)
                await p.execute()
        except Exception:  # noqa: BLE001
            pass

    async def _failover(self, ctx: Ctx, chain: list[dict], call):
        """Runs `call(entry, timeout)` against each model in turn. Client errors are not retried on the same model."""
        kinds: set[str] = set()  # the caller is blamed only when every provider called says the request is invalid
        first = (ctx.decision.pinned if ctx.decision else None) or chain[0]["id"]
        for r in chain:
            for attempt in range(self.s.max_attempts_per_model):
                left = self.s.request_deadline_s - ctx.elapsed_ms / 1000
                if left < 1:
                    raise unavailable("The request deadline passed while trying providers.", "deadline_exceeded")
                admitted, moved = await breaker.admit(r["id"])
                self._transition(moved)
                if not admitted:
                    ctx.attempts.append({"provider": r["provider"], "model": r["model"], "outcome": "circuit_open", "ms": 0})
                    break
                self.spawn(self._count_quota(r))
                t = time.perf_counter()
                try:
                    out = await call(r, left)
                except ProviderError as e:
                    end = time.perf_counter()
                    ms = (end - t) * 1000
                    ctx.provider_ms += ms
                    ctx.add_span(f"provider:{r['provider']}", t, end)
                    ctx.attempts.append({"provider": r["provider"], "model": r["model"], "outcome": e.kind, "status": e.status, "code": e.detail, "ms": round(ms, 1)})
                    kinds.add(e.kind)
                    if e.counts_against_health:
                        await self._observe(r, False, ms, str(e))
                    else:
                        self.spawn(self._release_probe(r["id"]))
                    if e.kind == "rate_limit":
                        await self._cooldown(r["id"], e.retry_after)
                    if e.retry_same and attempt + 1 < self.s.max_attempts_per_model:
                        pause = self.s.backoff_base_s * (2**attempt) * (0.5 + random.random())  # noqa: S311 - jitter
                        ctx.provider_ms += pause * 1000
                        await asyncio.sleep(pause)
                        continue
                    break
                except BaseException:
                    self.spawn(self._release_probe(r["id"]))
                    raise
                ctx.provider, ctx.model = r["provider"], r["model"]
                ctx.simulated = self.s.simulated_upstreams.get(r["provider"], False)
                ctx.fallback = ctx.fallback or r["id"] != first
                return r, out, t
        if kinds == {"bad_request"}:
            raise bad_request("Every eligible provider rejected this request as invalid.", "provider_rejected_request")
        if kinds == {"rate_limit"}:
            raise unavailable("Every eligible provider is rate limited. Try again shortly.", "provider_quota_exhausted")
        raise unavailable("Every eligible provider failed for this request.", "all_providers_failed")

    @staticmethod
    async def _release_probe(model_id: str) -> None:
        try:
            if await redis().hget(f"cb:{model_id}", "state") == breaker.HALF_OPEN:
                await redis().hincrby(f"cb:{model_id}", "probes", -1)
        except Exception:  # noqa: BLE001
            pass

    async def _cooldown(self, model_id: str, retry_after: float | None) -> None:
        self.snap = None
        try:
            await redis().set(f"cool:{model_id}", "1", px=int(min(max(retry_after or 15, 1), 3600) * 1000))
        except Exception:  # noqa: BLE001
            pass

    def _ledger(self, ctx: Ctx, route: Route, r: dict, u: Usage) -> dict:
        cost = route.book.cost(r["id"], u.input, u.output)
        dearest = max(route.book.cost(x["id"], u.input, u.output) for x in (ctx.decision.ranked if ctx.decision else [r]))
        row = {"request_id": ctx.request_id, "seq": ctx.seq, "team_id": ctx.team.team_id, "api_key_id": ctx.team.key_id, "kind": "provider", "traffic": ctx.opts.traffic,
               "provider": r["provider"], "model": r["model"], "price_id": route.book.prices[r["id"]].id, "usd_inr": route.book.usd_inr, "input_tokens": u.input,
               "output_tokens": u.output, "usage_source": u.source, "cost_inr": cost, "cache_saved_inr": ZERO, "routing_saved_inr": max(ZERO, dearest - cost), "simulated": ctx.simulated}
        ctx.seq += 1
        ctx.cost += cost
        ctx.usage = Usage(ctx.usage.input + u.input, ctx.usage.output + u.output, u.source if ctx.usage.source in ("none", u.source) else "estimated")
        return row

    @staticmethod
    def _usage_or_estimate(u: Usage | None, needs: Needs, out_chars: int) -> Usage:
        return u if u and u.source == "provider" else Usage(needs.input_tokens, estimate_tokens(out_chars), "estimated")

    async def generate(self, ctx: Ctx, req: NRequest, needs: Needs) -> NResponse:
        """One complete, budgeted model call. The repair attempt uses this same path."""
        route = await self.route(ctx, req, needs)
        settled = False
        try:
            await self._load_signatures(ctx, req)
            r, out, t = await self._failover(ctx, route.chain, lambda e, left: self.providers[e["provider"]].complete(e["model"], req, min(left, 45)))
            end = time.perf_counter()
            ctx.provider_ms += (end - t) * 1000
            ctx.add_span(f"provider:{r['provider']}", t, end)
            ctx.attempts.append({"provider": r["provider"], "model": r["model"], "outcome": "success", "ms": round((end - t) * 1000, 1)})
            self.spawn(self._observe(r, True, (end - t) * 1000))
            if out.signatures:
                await self._save_signatures(ctx, out.signatures)
            u = self._usage_or_estimate(out.usage, needs, len(out.text) + sum(len(c.arguments) for c in out.calls))
            with ctx.span("usage_reconciliation"):
                await asyncio.shield(budget.settle(route.hold, self._ledger(ctx, route, r, u)))
                settled = True
            return out
        finally:
            if not settled:
                self.spawn(budget.settle(route.hold, None))

    # --- structured output -------------------------------------------------------------------------
    @staticmethod
    def _check_json(req: NRequest, text: str) -> tuple[str | None, list[str], bool]:
        """Returns (clean JSON text or None, safe error descriptions, whether local clean-up was needed)."""
        body, cleaned = text.strip(), False
        if m := re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", body, re.S):
            body, cleaned = m.group(1), True
        try:
            doc = json.loads(body)
        except ValueError:
            return None, ["output is not valid JSON"], cleaned
        if req.json_schema is None:
            return (body, [], cleaned) if isinstance(doc, dict | list) else (None, ["output is not a JSON object"], cleaned)
        # Paths and rule names only: error messages from the validator would quote model output.
        errs = [f"{'/'.join(map(str, e.absolute_path)) or '(root)'}: fails '{e.validator}'" for e in list(validator(req.json_schema).iter_errors(doc))[:8]]
        return (None if errs else body), errs, cleaned

    async def structured(self, ctx: Ctx, req: NRequest, needs: Needs, out: NResponse) -> NResponse:
        if out.calls or not (req.json_mode or req.json_schema is not None) or out.finish == "content_filter":
            return out
        with ctx.span("schema_validation"):
            body, errs, cleaned = self._check_json(req, out.text)
        if body is not None:
            ctx.schema_result = "cleaned" if cleaned else "valid"
            return replace(out, text=body)
        ctx.schema_result = "invalid"
        want = f"JSON schema:\n{json.dumps(req.json_schema)}" if req.json_schema is not None else "Return one JSON object."
        fix = replace(req, messages=[*req.messages, NMessage("assistant", ctx.redactor.redact(out.text) or "(empty)"), NMessage("user", "Your previous reply failed validation:\n- "
                      + "\n- ".join(errs) + f"\nReply again with only the corrected JSON, no commentary and no code fences.\n{want}")])
        fixed = await self.generate(ctx, fix, replace(needs, input_tokens=needs.input_tokens + estimate_tokens(len(out.text) + len(want) + 200)))
        with ctx.span("schema_validation"):
            body, errs, _ = self._check_json(req, fixed.text)
        if body is None:
            ctx.schema_result, ctx.guardrail = "failed", "schema_failed"
            raise APIError(422, "Model output failed JSON validation after one automatic repair attempt.", "output_validation_error", "schema_validation_failed", extra={"violations": errs})
        ctx.schema_result = "repaired"
        return replace(fixed, text=body)

    # --- entry points ------------------------------------------------------------------------------
    async def complete(self, ctx: Ctx, p: Prepared) -> dict:
        if p.hit:
            return await self._from_cache(ctx, p)
        out = await self.structured(ctx, p.req, p.needs, await self.generate(ctx, p.req, p.needs))
        ctx.overhead_ms = ctx.elapsed_ms - ctx.provider_ms
        self._after(ctx, p, out)
        return self.response(ctx, out)

    def _after(self, ctx: Ctx, p: Prepared, out: NResponse) -> None:
        """Background work that must not delay the reply: cache fill and shadow job."""
        if p.plan.strategy != "none" and cache_policy.storable(out.text, out.finish, out.calls):
            self.spawn(self._store(ctx, p, out))
        if ctx.shadow and f"{ctx.provider}:{ctx.model}" != ctx.shadow["candidate"]:
            r = ctx.raw.model_dump(exclude_none=True, exclude={"prompt", "stream", "stream_options", "user", "model"})
            r["messages"] = [self._public_message(m) for m in p.req.messages]
            self.emitter.emit("shadow", {**ctx.shadow, "request": r, "primary_request_id": ctx.request_id, "primary_model": f"{ctx.provider}:{ctx.model}", "primary_text": ctx.redactor.redact(out.text)[:8000],
                                         "primary_tools": [c.name for c in out.calls], "primary_latency_ms": round(ctx.provider_ms, 1), "primary_cost_inr": str(ctx.cost)})

    @staticmethod
    def _public_message(m: NMessage) -> dict:
        d: dict = {"role": m.role, "content": m.text}
        if m.calls:
            d["tool_calls"] = [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}} for c in m.calls]
        if m.tool_call_id:
            d["tool_call_id"] = m.tool_call_id
        return d

    async def _store(self, ctx: Ctx, p: Prepared, out: NResponse) -> None:
        red = Redactor()
        # A request with personal data never gets here, so an email or phone number in the answer is a public contact such as a help desk.
        if red.redact(out.text) and red.counts.keys() & {"AADHAAR", "PAN"}:
            return
        await cache_store.store(ctx.team.team_id, p.plan, {"text": out.text, "finish": out.finish}, ctx.provider or "", ctx.model or "", ctx.usage.input, ctx.usage.output, ctx.cost, ctx.team.cache_ttl_s)

    async def _from_cache(self, ctx: Ctx, p: Prepared) -> dict:
        h = p.hit
        assert h is not None
        ctx.provider, ctx.model = h.provider, h.model
        ctx.usage = Usage(0, 0, "none")
        with ctx.span("usage_reconciliation"):
            book = await self.state.prices()
            await budget.record_free({
                "request_id": ctx.request_id, "seq": 0, "team_id": ctx.team.team_id, "api_key_id": ctx.team.key_id, "kind": "cache_hit", "traffic": ctx.opts.traffic, "provider": h.provider, "model": h.model,
                "price_id": None, "usd_inr": book.usd_inr, "input_tokens": 0, "output_tokens": 0, "usage_source": "none", "cost_inr": ZERO, "cache_saved_inr": h.cost, "routing_saved_inr": ZERO, "simulated": False})
        self.spawn(cache_store.mark_hit(h.id))
        ctx.overhead_ms = ctx.elapsed_ms
        return self.response(ctx, NResponse(h.response["text"], finish=h.response["finish"]))

    def response(self, ctx: Ctx, out: NResponse) -> dict:
        fix = ctx.redactor.restore if ctx.opts.restore_pii else (lambda s: s)
        msg: dict = {"role": "assistant", "content": fix(out.text) if out.text or not out.calls else None}
        if out.calls:
            msg["tool_calls"] = [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": fix(c.arguments)}} for c in out.calls]
        return {"id": "chatcmpl-" + ctx.request_id[4:], "object": "chat.completion", "created": int(ctx.at.timestamp()), "model": ctx.model,
                "choices": [{"index": 0, "message": msg, "logprobs": None, "finish_reason": out.finish}], "usage": self._usage_json(ctx.usage)}

    @staticmethod
    def _usage_json(u: Usage) -> dict:
        return {"prompt_tokens": u.input, "completion_tokens": u.output, "total_tokens": u.input + u.output}

    # --- streaming ---------------------------------------------------------------------------------
    async def open_stream(self, ctx: Ctx, p: Prepared):
        """Connects and waits for the first useful event. Failover is only possible before this returns."""
        route = await self.route(ctx, p.req, p.needs)
        ok = False
        try:
            await self._load_signatures(ctx, p.req)

            async def call(e: dict, left: float):
                it = self.providers[e["provider"]].stream(e["model"], p.req, self.s.idle_stream_timeout_s)
                early: list[StreamEvent] = []
                try:
                    async with asyncio.timeout(min(left, self.s.first_event_timeout_s)):
                        async for ev in it:
                            early.append(ev)
                            if ev.is_content:
                                return it, early
                except TimeoutError as err:
                    await it.aclose()
                    raise ProviderError("timeout", detail="first_event") from err
                except BaseException:
                    await it.aclose()
                    raise
                raise ProviderError("bad_response", 200, detail="empty_stream")

            r, (it, early), t = await self._failover(ctx, route.chain, call)
            ctx.provider_ms += (time.perf_counter() - t) * 1000
            ok = True
            return route, r, it, early, t
        finally:
            if not ok:
                self.spawn(budget.settle(route.hold, None))

    def _chunk(self, ctx: Ctx, delta: dict, finish: str | None = None, **extra) -> bytes:
        body = {"id": "chatcmpl-" + ctx.request_id[4:], "object": "chat.completion.chunk", "created": int(ctx.at.timestamp()), "model": ctx.model,
                "choices": [{"index": 0, "delta": delta, "logprobs": None, "finish_reason": finish}], **extra}
        return b"data: " + json.dumps(body, ensure_ascii=False).encode() + b"\n\n"

    def _tail(self, ctx: Ctx, finish: str) -> list[bytes]:
        """Finish chunk, usage and terminator. Without include_usage, usage rides on the finish chunk so that
        strict clients never see a chunk with an empty choices list they did not ask for."""
        want = bool(ctx.raw.stream_options and ctx.raw.stream_options.include_usage)
        usage = self._usage_json(ctx.usage)
        out = [self._chunk(ctx, {}, finish, **({} if want else {"usage": usage}))]
        if want:
            body = {"id": "chatcmpl-" + ctx.request_id[4:], "object": "chat.completion.chunk", "created": int(ctx.at.timestamp()), "model": ctx.model, "choices": [], "usage": usage}
            out.append(b"data: " + json.dumps(body).encode() + b"\n\n")
        out.append(b"data: [DONE]\n\n")
        return out

    async def replay(self, ctx: Ctx, doc: dict) -> AsyncIterator[bytes]:
        """Streams an answer that had to be complete first: a cache hit or schema-validated output."""
        ch = doc["choices"][0]
        yield self._chunk(ctx, {"role": "assistant", "content": ""})
        text = ch["message"].get("content") or ""
        for i in range(0, len(text), 60):
            yield self._chunk(ctx, {"content": text[i : i + 60]})
        for i, c in enumerate(ch["message"].get("tool_calls") or []):
            yield self._chunk(ctx, {"tool_calls": [{"index": i, **c}]})
        for b in self._tail(ctx, ch["finish_reason"]):
            yield b
        self.finish(ctx, 200)

    async def relay(self, ctx: Ctx, p: Prepared, opened) -> AsyncIterator[bytes]:
        route, r, it, early, t = opened
        finish: str | None = None
        text: list[str] = []
        usage: Usage | None = None
        restorer = StreamRestorer(ctx.redactor) if ctx.opts.restore_pii else None
        names: dict[int, str] = {}
        args: dict[int, list[str]] = {}
        sigs: dict[str, str] = {}
        state = "client_disconnected"
        self.counters["inflight_streams"] += 1

        async def close(status: int, code: str | None) -> None:
            u = self._usage_or_estimate(usage, p.needs, len("".join(text)) + sum(len(a) for v in args.values() for a in v))
            a = time.perf_counter()
            await budget.settle(route.hold, self._ledger(ctx, route, r, u))
            ctx.add_span("usage_reconciliation", a, time.perf_counter())
            if sigs:
                await self._save_signatures(ctx, sigs)
            ms = (a - t) * 1000
            ctx.attempts.append({"provider": r["provider"], "model": r["model"], "outcome": "success" if code is None else code, "ms": round(ms, 1)})
            ctx.add_span(f"provider:{r['provider']}", t, a)
            if code != "client_disconnected":
                await self._observe(r, code is None, ms, code or "")
            else:
                await self._release_probe(r["id"])
            self.finish(ctx, status, code)

        try:
            yield self._chunk(ctx, {"role": "assistant", "content": ""})
            ctx.ttft_ms = ctx.elapsed_ms
            ctx.overhead_ms = ctx.ttft_ms - ctx.provider_ms

            async def events():
                for ev in early:
                    yield ev
                async for ev in it:
                    yield ev

            async for ev in events():
                if ev.text:
                    text.append(ev.text)
                    if piece := (restorer.feed(ev.text) if restorer else ev.text):
                        yield self._chunk(ctx, {"content": piece})
                if ev.call_index is not None:
                    d: dict = {"index": ev.call_index, "function": {"arguments": ev.call_args}}
                    if ev.call_index not in names:
                        names[ev.call_index] = ev.call_name or ""
                        d |= {"id": ev.call_id or f"call_{uuid.uuid4().hex[:24]}", "type": "function", "function": {"name": ev.call_name or "", "arguments": ev.call_args}}
                    args.setdefault(ev.call_index, []).append(ev.call_args)
                    if restorer:
                        d["function"]["arguments"] = ctx.redactor.restore(d["function"]["arguments"])
                    yield self._chunk(ctx, {"tool_calls": [d]})
                if ev.signature:
                    sigs[ev.signature[0]] = ev.signature[1]
                finish = ev.finish or finish
                usage = ev.usage or usage
            if finish is None:
                raise ProviderError("bad_response", 200, detail="stream_ended_early")
            if restorer and (rest := restorer.flush()):
                yield self._chunk(ctx, {"content": rest})
            state = "done"
            await asyncio.shield(close(200, None))
            calls = [NCall("", n, "".join(args.get(i, []))) for i, n in names.items()]
            self._after(ctx, p, NResponse("".join(text), calls, finish))
            for b in self._tail(ctx, finish):
                yield b
        except ProviderError as e:
            # Output is already committed, so switching provider would corrupt it. Tell the client explicitly.
            state = "done"
            await asyncio.shield(close(502, f"stream_interrupted_{e.kind}"))
            err = APIError(502, "The provider stream was interrupted. The partial output is incomplete.", "upstream_error", "stream_interrupted")
            yield b"data: " + json.dumps(err.body(ctx.request_id)).encode() + b"\n\n"
        finally:
            self.counters["inflight_streams"] -= 1
            if state != "done":
                # Runs outside the cancelled request task.
                self.spawn(close(499, "client_disconnected"))
                self.spawn(it.aclose())

    # --- trace -------------------------------------------------------------------------------------
    def finish(self, ctx: Ctx, status: int, code: str | None = None) -> None:
        if ctx.done:
            return
        ctx.done = True
        latency = ctx.elapsed_ms
        if ctx.overhead_ms is None:
            ctx.overhead_ms = max(0.0, latency - ctx.provider_ms)
        ctx.spans.append({"name": "trace_enqueue", "start_ms": round(latency, 3), "ms": 0.0})
        self.counters["requests"] += 1
        self.counters["errors"] += status >= 400
        d = ctx.decision.as_dict() if ctx.decision else {}
        d["cache"] = {"note": ctx.cache_note, "best_similarity": ctx.similarity, "threshold": ctx.team.cache_threshold}
        self.emitter.emit("trace", {
            "request_id": ctx.request_id, "parent_id": ctx.opts.group, "team_id": str(ctx.team.team_id), "api_key_id": str(ctx.team.key_id), "traffic": ctx.opts.traffic,
            "requested_model": ctx.redactor.redact(ctx.raw.model), "provider": ctx.provider, "model": ctx.model, "routing_policy": ctx.team.policy, "stream": ctx.raw.stream, "status": status, "error_code": code,
            "input_tokens": ctx.usage.input, "output_tokens": ctx.usage.output, "usage_source": ctx.usage.source, "cost_inr": str(ctx.cost), "latency_ms": round(latency, 2),
            "overhead_ms": round(ctx.overhead_ms, 2), "ttft_ms": round(ctx.ttft_ms, 2) if ctx.ttft_ms else None, "cache": ctx.cache, "fallback_used": ctx.fallback,
            "chaos_injected": any(c in PROVIDERS for c in ctx.opts.chaos), "chaos_target": ",".join(ctx.opts.chaos)[:80] or None, "pii_count": ctx.redactor.total, "pii_types": ctx.redactor.counts,
            "guardrail": ctx.guardrail, "schema_result": ctx.schema_result, "prompt_name": ctx.prompt[0] if ctx.prompt else None, "prompt_version": ctx.prompt[1] if ctx.prompt else None,
            "experiment_id": str(ctx.experiment[0]) if ctx.experiment else None, "variant": ctx.experiment[1] if ctx.experiment else None, "simulated": ctx.simulated,
            "spans": sorted(ctx.spans, key=lambda s: s["start_ms"]), "decision": d, "attempts": ctx.attempts, "created_at": ctx.at.isoformat()})
