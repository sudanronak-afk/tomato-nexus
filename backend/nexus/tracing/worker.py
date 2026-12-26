"""Async worker: persists traces and health events, runs shadow calls and evaluations, and does housekeeping."""
import asyncio
import json
import logging
import os
import signal
import socket
import time
import uuid
from datetime import datetime
from decimal import Decimal

import httpx
from redis.exceptions import ResponseError
from sqlalchemy import text

from .. import db as dbm
from .. import redis_client
from ..cache.store import evict
from ..config import get_settings
from ..db import session
from ..embeddings import get_embedder
from ..evals import runner
from ..finops.budget import sweep_expired
from ..redis_client import redis

log = logging.getLogger("nexus.worker")
GROUP, MAX_DELIVERIES = "workers", 5
BATCH_WAIT_S = 0.25  # lets events gather, so a busy moment costs a few large writes instead of many small ones
QUIET_AFTER_S = 330  # longer than the 5-minute lease of an evaluation, so one that a restart interrupted is picked up again
TRACE_COLS = ("request_id parent_id team_id api_key_id traffic requested_model provider model routing_policy stream status error_code input_tokens output_tokens usage_source cost_inr latency_ms overhead_ms "
              "ttft_ms cache fallback_used chaos_injected chaos_target pii_count pii_types guardrail schema_result prompt_name prompt_version experiment_id variant simulated spans decision attempts created_at").split()
JSON_COLS = {"pii_types", "spans", "decision", "attempts"}
_INSERT = text(f"INSERT INTO traces ({','.join(TRACE_COLS)}) VALUES ({','.join(f'CAST(:{c} AS jsonb)' if c in JSON_COLS else ':' + c for c in TRACE_COLS)}) ON CONFLICT (request_id) DO NOTHING")


def trace_params(e: dict) -> dict:
    p = {c: e.get(c) for c in TRACE_COLS}
    for c in JSON_COLS:
        p[c] = json.dumps(p[c])
    for c in ("team_id", "api_key_id", "experiment_id"):
        p[c] = uuid.UUID(p[c]) if p[c] else None
    p["cost_inr"], p["created_at"] = Decimal(p["cost_inr"]), datetime.fromisoformat(p["created_at"])
    return p


async def handle(kind: str, e: dict, client: httpx.AsyncClient) -> None:
    if kind == "trace":
        async with session() as db, db.begin():
            await db.execute(_INSERT, trace_params(e))
    elif kind == "health":
        async with session() as db, db.begin():
            await db.execute(text("INSERT INTO health_events (id, model_id, from_state, to_state, reason, created_at) VALUES (:id,:model_id,:from_state,:to_state,:reason,:created_at) ON CONFLICT DO NOTHING"),
                             {**e, "id": uuid.UUID(e["id"]), "created_at": datetime.fromisoformat(e["created_at"])})
    elif kind == "shadow":
        await shadow(e, client)
    else:
        raise ValueError(f"unknown event kind {kind!r}")


async def shadow(e: dict, client: httpx.AsyncClient) -> None:
    """Replays a redacted request against the candidate model. Tool calls are compared by name and never executed."""
    s = get_settings()
    async with session() as db:
        seen = (await db.execute(text("SELECT 1 FROM shadow_results WHERE primary_request_id = :r"), {"r": e["primary_request_id"]})).first()
    if seen:
        return
    r = await client.post(f"{s.gateway_url}/v1/chat/completions", json={**e["request"], "model": e["candidate"]}, timeout=90, headers={
        "Authorization": f"Bearer {s.internal_api_key}", "X-Tomato-Traffic": "shadow", "X-Tomato-Cache": "no-store", "X-Tomato-Trace-Group": f"shadow:{e['primary_request_id']}"})
    row = {"id": uuid.uuid4(), "x": uuid.UUID(e["experiment_id"]), "r": e["primary_request_id"], "pm": e["primary_model"], "cm": e["candidate"], "pl": e["primary_latency_ms"], "pc": Decimal(e["primary_cost_inr"]),
           "st": "error", "sim": None, "tm": None, "cl": None, "cc": None}
    if r.status_code == 200:
        msg = r.json()["choices"][0]["message"]
        names = [c["function"]["name"] for c in msg.get("tool_calls") or []]
        sim = None
        if e["primary_text"] and msg.get("content"):
            a, b = await asyncio.gather(get_embedder().embed(e["primary_text"]), get_embedder().embed(msg["content"]))
            sim = float(a @ b)
        row |= {"st": "ok", "sim": sim, "tm": sorted(names) == sorted(e["primary_tools"]), "cl": r.elapsed.total_seconds() * 1000, "cc": Decimal(r.headers.get("x-tomato-cost-inr", "0"))}
    else:
        row["st"] = "skipped" if r.status_code in (429, 503) else "error"
    async with session() as db, db.begin():
        await db.execute(text("INSERT INTO shadow_results (id, experiment_id, primary_request_id, primary_model, candidate_model, status, similarity, tool_calls_match, primary_latency_ms, candidate_latency_ms, primary_cost_inr, candidate_cost_inr) "
                              "VALUES (:id,:x,:r,:pm,:cm,:st,:sim,:tm,:pl,:cl,:pc,:cc) ON CONFLICT DO NOTHING"), row)


async def dead_letter(stream_id: str, fields: dict, reason: str) -> None:
    async with session() as db, db.begin():
        await db.execute(text("INSERT INTO dead_letters (id, stream_id, reason, payload) VALUES (:i,:s,:r,:p) ON CONFLICT DO NOTHING"), {"i": uuid.uuid4(), "s": stream_id, "r": reason[:300], "p": json.dumps(fields)[:20_000]})


class Worker:
    def __init__(self) -> None:
        self.s = get_settings()
        self.name = f"{socket.gethostname()}-{os.getpid()}"
        self.stop = asyncio.Event()
        self.client = httpx.AsyncClient()
        self.slow = asyncio.Semaphore(2)
        self.tasks: set[asyncio.Task] = set()
        self.last_activity = time.monotonic()

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    def quiet(self) -> bool:
        """True when a database that suspends itself should be left asleep."""
        return self.s.allow_db_sleep and time.monotonic() - self.last_activity > QUIET_AFTER_S

    async def ensure_group(self) -> None:
        try:
            await redis().xgroup_create(self.s.trace_stream, GROUP, id="0", mkstream=True)
        except ResponseError as e:
            if "BUSYGROUP" not in str(e):
                raise

    async def process(self, mid: str, f: dict, deliveries: int = 1) -> None:
        self.touch()
        try:
            await handle(f["kind"], json.loads(f["data"]), self.client)
        except (OSError, httpx.HTTPError) as e:
            if deliveries < MAX_DELIVERIES:
                log.warning("event %s will be retried: %s", mid, type(e).__name__)
                return  # stays pending; reclaim() retries it
            await dead_letter(mid, f, f"{type(e).__name__} after {deliveries} deliveries")
        except Exception as e:  # noqa: BLE001
            if deliveries < MAX_DELIVERIES and not isinstance(e, ValueError | KeyError | TypeError):
                return
            await dead_letter(mid, f, type(e).__name__)
        await redis().xack(self.s.trace_stream, GROUP, mid)

    async def _slow(self, mid: str, f: dict, n: int) -> None:
        async with self.slow:
            await self.process(mid, f, n)

    async def dispatch(self, mid: str, f: dict, n: int = 1) -> None:
        if f.get("kind") == "shadow":  # model calls must not hold up trace persistence
            t = asyncio.create_task(self._slow(mid, f, n))
            self.tasks.add(t)
            t.add_done_callback(self.tasks.discard)
        else:
            await self.process(mid, f, n)

    async def store_traces(self, msgs: list) -> bool:
        """Stores many traces in one transaction. If any of them is bad, nothing is stored and each is handled alone."""
        self.touch()
        try:
            rows = [trace_params(json.loads(f["data"])) for _, f in msgs]
            async with session() as db, db.begin():
                await db.execute(_INSERT, rows)
        except Exception:  # noqa: BLE001
            return False
        await redis().xack(self.s.trace_stream, GROUP, *[mid for mid, _ in msgs])
        return True

    async def consume(self) -> None:
        while not self.stop.is_set():
            try:
                await self.ensure_group()
                while not self.stop.is_set():
                    res = await redis().xreadgroup(GROUP, self.name, {self.s.trace_stream: ">"}, count=100, block=800)
                    for _, msgs in (res.items() if isinstance(res, dict) else res or []):
                        batch = msgs[0] if msgs and isinstance(msgs[0], list) else msgs
                        traces = [m for m in batch if m[1].get("kind") == "trace"]
                        stored = await self.store_traces(traces) if len(traces) > 1 else False
                        for m in batch:
                            if not (stored and m[1].get("kind") == "trace"):
                                await self.dispatch(m[0], m[1])
                    if res:
                        await self.sleep(BATCH_WAIT_S)
            except Exception as e:  # noqa: BLE001
                log.warning("consumer paused: %s", type(e).__name__)
                await asyncio.sleep(1)

    async def reclaim(self) -> None:
        """Retries events left pending by a failure or a dead worker."""
        res = await redis().xautoclaim(self.s.trace_stream, GROUP, self.name, min_idle_time=120_000, count=50)
        for mid, f in res[1]:
            info = await redis().xpending_range(self.s.trace_stream, GROUP, min=mid, max=mid, count=1)
            await self.dispatch(mid, f, info[0]["times_delivered"] if info else MAX_DELIVERIES)

    async def housekeeping(self) -> None:
        n = 0
        while not self.stop.is_set():
            for job, every in ((self.reclaim, 1), (sweep_expired, 1), (evict, 5), (self.retention, 60), (self.heartbeat, 1)):
                if n % every == 0 and (job == self.heartbeat or not self.quiet()):
                    try:
                        await job()
                    except Exception as e:  # noqa: BLE001
                        log.warning("%s failed: %s", job.__name__, type(e).__name__)
            n += 1
            await self.sleep(20)

    async def heartbeat(self) -> None:
        await redis().set("nexus:worker_heartbeat", str(asyncio.get_running_loop().time()), ex=90)

    async def retention(self) -> None:
        async with session() as db, db.begin():
            p = {"d": self.s.trace_retention_days}
            await db.execute(text("DELETE FROM traces WHERE created_at < now() - make_interval(days => :d)"), p)
            await db.execute(text("DELETE FROM dead_letters WHERE created_at < now() - make_interval(days => :d)"), p)
            await db.execute(text("DELETE FROM agent_sessions WHERE created_at < now() - make_interval(days => 14)"))
            await db.execute(text("DELETE FROM reservations WHERE status <> 'held' AND created_at < now() - make_interval(days => 7)"))

    async def evals(self) -> None:
        while not self.stop.is_set():
            if self.quiet():
                await self.sleep(3)
                continue
            try:
                worked = await runner.run_once(self.client)
            except Exception as e:  # noqa: BLE001
                log.warning("evaluation loop: %s", type(e).__name__)
                worked = False
            if worked:
                self.touch()
            else:
                await self.sleep(3)

    async def drain(self, timeout: float) -> None:
        """Waits until every queued event is stored. Needed when Redis itself will not survive the shutdown."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                g = next((x for x in await redis().xinfo_groups(self.s.trace_stream) if x["name"] == GROUP), None)
                if g is None or not (g["lag"] or g["pending"]):
                    return
            except Exception:  # noqa: BLE001
                return
            await asyncio.sleep(0.1)

    async def sleep(self, s: float) -> None:
        try:
            await asyncio.wait_for(self.stop.wait(), s)
        except TimeoutError:
            pass

    async def run(self, own_process: bool = True) -> None:
        if own_process:
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(sig, self.stop.set)
        log.info("worker %s started", self.name)
        tasks = [asyncio.create_task(t) for t in (self.consume(), self.housekeeping(), self.evals())]
        await self.stop.wait()
        await asyncio.wait(tasks, timeout=8)
        for t in tasks:
            t.cancel()
        await self.client.aclose()
        await redis_client.dispose()
        await dbm.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(Worker().run())
