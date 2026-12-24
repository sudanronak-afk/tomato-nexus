"""Refund resolution agent. A client of the gateway like any other team: it holds a Nexus key and no provider key."""
import json
import logging
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from .. import db as dbm
from .. import redis_client
from ..config import get_settings
from ..db import session
from ..gateway.eval_hooks import client_ip
from ..privacy.pii import Redactor
from ..redis_client import redis
from .tools import SPECS, Tools

log = logging.getLogger("nexus.agent")
CUSTOMER = "CUST-1"  # the demo has one signed-in customer; identity never comes from the chat
MAX_STEPS, MAX_TURNS = 6, 30


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.http = httpx.AsyncClient(base_url=get_settings().gateway_url, timeout=httpx.Timeout(90, connect=5))
    yield
    await app.state.http.aclose()
    await redis_client.dispose()
    await dbm.dispose()


app = FastAPI(title="Tomato Refund Agent", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/api/agent/health")
async def health():
    return {"status": "ok"}


@app.get("/api/agent/scenarios")
async def scenarios():
    async with session() as db:
        rows = (await db.execute(text("SELECT id, product, category, scenario, customer_id FROM orders ORDER BY id"))).mappings().all()
    return [{**{k: r[k] for k in ("id", "product", "category", "scenario")}, "own": r["customer_id"] == CUSTOMER} for r in rows] + [{"id": "ORD-9999", "product": "", "category": "", "scenario": "Order not found", "own": True}]


async def limit(request: Request, name: str, n: int, seconds: int) -> None:
    key = f"agent:{name}:{client_ip(request)}"
    try:
        c = await redis().incr(key)
        if c == 1:
            await redis().expire(key, seconds)
    except Exception:  # noqa: BLE001
        return
    if c > n:
        raise HTTPException(429, "Demo limit reached. Try again in a few minutes; provider quotas are shared.")


@app.post("/api/agent/sessions")
async def create_session(request: Request):
    await limit(request, "sessions", 30, 3600)
    async with session() as db, db.begin():
        sid = (await db.execute(text("INSERT INTO agent_sessions (customer_id) VALUES (:c) RETURNING id"), {"c": CUSTOMER})).scalar_one()
    return {"id": str(sid), "customer_id": CUSTOMER}


async def history(sid: uuid.UUID) -> tuple[str, list[dict]]:
    async with session() as db:
        cust = (await db.execute(text("SELECT customer_id FROM agent_sessions WHERE id = :s"), {"s": sid})).scalar()
        if cust is None:
            raise HTTPException(404, "Conversation not found.")
        return cust, list((await db.execute(text("SELECT message FROM agent_messages WHERE session_id = :s ORDER BY id"), {"s": sid})).scalars())


async def save(sid: uuid.UUID, *msgs: dict) -> None:
    async with session() as db, db.begin():
        for m in msgs:
            await db.execute(text("INSERT INTO agent_messages (session_id, message) VALUES (:s, CAST(:m AS jsonb))"), {"s": sid, "m": json.dumps(m, ensure_ascii=False)})


@app.get("/api/agent/sessions/{sid}")
async def read_session(sid: uuid.UUID):
    """Conversation history and the complete execution trace of this conversation."""
    _, msgs = await history(sid)
    async with session() as db:
        calls = (await db.execute(text("SELECT request_id, provider, model, status, latency_ms, input_tokens, output_tokens, cost_inr::float AS cost_inr, fallback_used, chaos_injected, pii_count, prompt_name, prompt_version, simulated, created_at FROM traces WHERE parent_id = :p ORDER BY created_at"), {"p": str(sid)})).mappings().all()
        refunds = (await db.execute(text("SELECT order_id, amount_inr::float AS amount_inr, status, created_at FROM refunds WHERE session_id = :s"), {"s": sid})).mappings().all()
    return {"messages": msgs, "llm_calls": [dict(c) for c in calls], "refunds": [dict(x) for x in refunds]}


def sse(kind: str, **data) -> bytes:
    return f"data: {json.dumps({'type': kind, **data}, ensure_ascii=False)}\n\n".encode()


class GatewayFailure(Exception):
    pass


async def model_turn(http: httpx.AsyncClient, tools: Tools, msgs: list[dict], chaos: str | None, final: bool, out: dict):
    """One streamed gateway call. Yields text events and leaves the assembled assistant message in `out`."""
    headers = {"Authorization": f"Bearer {get_settings().demo_api_key}", "X-Tomato-Trace-Group": str(tools.sid)}
    if chaos:
        headers["X-Tomato-Chaos"] = f"fail-provider={chaos}"
    body = {"model": "auto", "stream": True, "messages": msgs, "tools": SPECS, "tool_choice": "none" if final else "auto", "temperature": 0.2, "max_tokens": 1200,
            "prompt": {"name": "refund_resolution", "variables": {"customer_id": tools.customer}}}
    content, calls, done = "", {}, False
    async with http.stream("POST", "/v1/chat/completions", json=body, headers=headers) as r:
        if r.status_code != 200:
            await r.aread()
            try:
                raise GatewayFailure(r.json()["error"]["message"])
            except (ValueError, KeyError, TypeError):
                raise GatewayFailure("The gateway is unavailable.") from None
        h = r.headers
        yield sse("call", request_id=h.get("x-request-id"), provider=h.get("x-tomato-provider"), model=h.get("x-tomato-model"), fallback=h.get("x-tomato-fallback") == "true",
                  chaos=h.get("x-tomato-chaos-injected") == "true", pii=int(h.get("x-tomato-pii-redacted") or 0), simulated=h.get("x-tomato-simulated-upstream") == "true")
        buf = b""
        async for raw in r.aiter_bytes():
            buf += raw
            *events, buf = buf.split(b"\n\n")
            for ev in events:
                if not ev.startswith(b"data: "):
                    continue
                if ev == b"data: [DONE]":
                    done = True
                    continue
                doc = json.loads(ev[6:])
                if "error" in doc:
                    raise GatewayFailure(doc["error"].get("message", "The reply was interrupted."))
                for ch in doc.get("choices", []):
                    d = ch.get("delta") or {}
                    if d.get("content"):
                        content += d["content"]
                        yield sse("text", text=d["content"])
                    for c in d.get("tool_calls") or []:
                        t = calls.setdefault(c["index"], {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                        t["id"] = c.get("id") or t["id"]
                        f = c.get("function") or {}
                        t["function"]["name"] += f.get("name") or ""
                        t["function"]["arguments"] += f.get("arguments") or ""
    if not done:
        raise GatewayFailure("The reply was interrupted.")
    out["message"] = {"role": "assistant", "content": content or None, **({"tool_calls": [calls[i] for i in sorted(calls)]} if calls else {})}


async def run(http: httpx.AsyncClient, tools: Tools, msgs: list[dict], chaos: str | None):
    """Agent loop: model, tools, model, until it answers in text."""
    for step in range(MAX_STEPS):
        out: dict = {}
        async for ev in model_turn(http, tools, msgs, chaos, step == MAX_STEPS - 1, out):
            yield ev
        m = out["message"]
        batch = [m]
        for c in m.get("tool_calls", []):
            try:
                args = json.loads(c["function"]["arguments"] or "{}")
            except ValueError:
                args = None
            result = await tools.call(c["function"]["name"], args)
            yield sse("tool", name=c["function"]["name"], arguments=args, result=result)
            batch.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(result, ensure_ascii=False)})
        # A call is stored together with its results, so history is always a valid conversation.
        await save(tools.sid, *batch)
        msgs += batch
        if not m.get("tool_calls"):
            return


def respond(request: Request, sid: uuid.UUID, work) -> StreamingResponse:
    async def body():
        lock = f"agent:lock:{sid}"
        if not await redis().set(lock, "1", nx=True, ex=180):
            yield sse("error", message="The previous message is still being answered.")
            return
        try:
            async for ev in work():
                yield ev
        except GatewayFailure as e:
            yield sse("error", message=str(e))
        except httpx.HTTPError:
            yield sse("error", message="The gateway is unavailable. Try again.")
        except Exception:
            log.exception("agent turn failed")
            yield sse("error", message="Something went wrong. Try again.")
        finally:
            await redis().delete(lock)
        yield sse("done")

    return StreamingResponse(body(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=2000)
    chaos: str | None = Field(None, pattern=r"^[a-z]{1,20}$")


@app.post("/api/agent/sessions/{sid}/messages")
async def send(sid: uuid.UUID, body: Message, request: Request):
    await limit(request, "messages", 40, 600)
    cust, past = await history(sid)
    if sum(m["role"] == "user" for m in past) >= MAX_TURNS:
        raise HTTPException(409, "This conversation is full. Start a new one.")
    tools = Tools(sid, cust)

    async def work():
        await save(sid, {"role": "user", "content": Redactor().redact(body.content)})  # stored without identifiers
        async for ev in run(request.app.state.http, tools, [*past, {"role": "user", "content": body.content}], body.chaos):
            yield ev
        if tools.confirmation:
            yield sse("confirmation", **tools.confirmation)

    return respond(request, sid, work)


class Confirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: uuid.UUID
    token: str = Field(max_length=100)
    accept: bool


@app.post("/api/agent/sessions/{sid}/confirm")
async def confirm(sid: uuid.UUID, body: Confirm, request: Request):
    """The customer's button press. The refund runs here, in code; the model only words the reply afterwards."""
    await limit(request, "messages", 40, 600)
    cust, past = await history(sid)
    tools = Tools(sid, cust)

    async def work():
        order_id = await tools.confirm(body.confirmation_id, body.token, body.accept)
        if order_id is None:
            yield sse("error", message="This confirmation has expired or was already used. Ask for the refund again.")
            return
        result = await tools.initiate_refund(order_id, body.token) if body.accept else {"status": "declined_by_customer", "order_id": order_id}
        yield sse("tool", name="initiate_refund", arguments={"order_id": order_id, "confirmation_token": "supplied by the customer's click"}, result=result)
        cid = f"call_confirm_{uuid.uuid4().hex[:12]}"
        pair = [{"role": "assistant", "content": None, "tool_calls": [{"id": cid, "type": "function", "function": {"name": "initiate_refund", "arguments": json.dumps({"order_id": order_id, "confirmation_token": "supplied-by-customer"})}}]},
                {"role": "tool", "tool_call_id": cid, "content": json.dumps(result)}]
        await save(sid, *pair)
        async for ev in run(request.app.state.http, tools, [*past, *pair], None):
            yield ev

    return respond(request, sid, work)
