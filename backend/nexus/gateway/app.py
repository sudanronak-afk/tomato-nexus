"""Gateway service (data plane). Runs and scales independently of the dashboard and control plane."""
import asyncio
import gc
import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from .. import db, redis_client
from ..config import get_settings
from ..errors import APIError, bad_request, unavailable
from .eval_hooks import router as eval_router
from .pipeline import GROUP, Ctx, Gateway, Options
from .schemas import ChatRequest

log = logging.getLogger("nexus.gateway")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.gw = Gateway()
    await app.state.gw.start()
    # Start-up objects live forever, so the garbage collector need not scan them. Rarer full scans mean fewer pauses under load.
    gc.collect()
    gc.freeze()
    gc.set_threshold(20_000, 20, 50)
    yield
    await app.state.gw.stop()
    await redis_client.dispose()
    await db.dispose()


def options(request: Request, system: bool) -> Options:
    h = request.headers
    chaos: tuple[str, ...] = ()
    if raw := h.get("x-tomato-chaos"):
        k, _, v = raw.partition("=")
        if k.strip().lower() == "fail-provider":
            chaos = tuple(x.strip().lower() for x in v.split(",") if x.strip())[:5]
    group = h.get("x-tomato-trace-group")
    traffic = h.get("x-tomato-traffic", "live") if system else "live"
    return Options(chaos, h.get("x-tomato-cache", "").lower() in ("no-store", "bypass", "off"), h.get("x-tomato-pii-restore", "").lower() == "true",
                   traffic if traffic in ("live", "eval", "shadow") else "live", group if group and GROUP.match(group) else None)


def error_response(e: APIError, request_id: str | None = None, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(e.body(request_id), e.status, headers={**(headers or {}), **e.headers})


def failure(e: Exception) -> APIError:
    """Without the ledger a request cannot be paid for, so it is refused rather than served for free."""
    if isinstance(e, (OperationalError, InterfaceError, PoolTimeout, OSError)):
        return unavailable("The spending ledger is unavailable. Try again shortly.", "ledger_unavailable")
    return APIError(500, "Internal error.", "api_error", "internal_error")


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="Tomato Nexus Gateway", version="0.1.0", lifespan=lifespan, docs_url="/v1/docs", openapi_url="/v1/openapi.json")

    @app.exception_handler(APIError)
    async def _api_error(_: Request, e: APIError):
        return error_response(e)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, e: RequestValidationError):
        return error_response(validation_error(e.errors()))

    @app.exception_handler(Exception)
    async def _crash(_: Request, e: Exception):
        log.error("unhandled %s", type(e).__name__)  # no message: it could quote request data
        return error_response(failure(e))

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/ready")
    async def ready():
        async def pg():
            async with db.session() as x:
                await x.execute(text("SELECT 1"))

        res = await asyncio.gather(asyncio.wait_for(pg(), 2), asyncio.wait_for(redis_client.redis().ping(), 2), return_exceptions=True)
        ok_db, ok_redis = (not isinstance(r, BaseException) for r in res)
        # Redis loss degrades limits and traces but the gateway keeps serving.
        return JSONResponse({"status": "ok" if ok_db and ok_redis else "degraded" if ok_db else "down", "database": ok_db, "redis": ok_redis}, 200 if ok_db else 503)

    @app.get("/metrics")
    async def metrics(request: Request):
        gw: Gateway = request.app.state.gw
        rows = {**gw.counters, "trace_events_sent": gw.emitter.sent, "trace_events_dropped": gw.emitter.dropped, "trace_queue_depth": gw.emitter.queue.qsize()}
        return PlainTextResponse("".join(f"nexus_{k} {v}\n" for k, v in rows.items()))

    @app.get("/v1/models")
    async def models(request: Request):
        gw: Gateway = request.app.state.gw
        await gw.authenticate(request.headers.get("authorization"))
        rows = [m for m in await gw.state.models() if m["enabled"]]
        return {"object": "list", "data": [{"id": "auto", "object": "model", "created": 0, "owned_by": "tomato-nexus"}]
                + [{"id": m["model"], "object": "model", "created": int(m["created_at"].timestamp()), "owned_by": m["provider"]} for m in rows]}

    @app.post("/v1/chat/completions")
    async def chat(request: Request):
        gw: Gateway = request.app.state.gw
        t0 = time.perf_counter()
        team = await gw.authenticate(request.headers.get("authorization"))
        t1 = time.perf_counter()
        if int(request.headers.get("content-length") or 0) > s.max_body_bytes:
            raise APIError(413, "Request body is too large.", "invalid_request_error", "request_too_large")
        body = await request.body()
        if len(body) > s.max_body_bytes:
            raise APIError(413, "Request body is too large.", "invalid_request_error", "request_too_large")
        try:
            raw = ChatRequest.model_validate_json(body)
        except ValidationError as e:
            raise validation_error(e.errors()) from None
        ctx = Ctx(team, raw, options(request, team.is_system), t0=t0)
        ctx.add_span("authentication", t0, t1)
        try:
            p = await gw.prepare(ctx)
            whole = p.hit is not None or p.req.json_mode or p.req.json_schema is not None
            if raw.stream and not whole:
                opened = await gw.open_stream(ctx, p)
                return StreamingResponse(gw.relay(ctx, p, opened), media_type="text/event-stream", headers={**ctx.headers(), "Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
            doc = await gw.complete(ctx, p)
            if raw.stream:
                return StreamingResponse(gw.replay(ctx, doc), media_type="text/event-stream", headers={**ctx.headers(), "Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
            gw.finish(ctx, 200)
            return JSONResponse(doc, headers={**ctx.headers(), "X-Tomato-Cost-INR": f"{ctx.cost:.8f}"})
        except APIError as e:
            gw.finish(ctx, e.status, e.code)
            return error_response(e, ctx.request_id, ctx.headers())
        except asyncio.CancelledError:
            gw.finish(ctx, 499, "client_disconnected")
            raise
        except Exception as e:  # noqa: BLE001
            ref = uuid.uuid4().hex[:8]
            log.error("request %s failed: %s ref=%s", ctx.request_id, type(e).__name__, ref, exc_info=s.environment != "production")
            gw.finish(ctx, 500, "internal_error")
            return error_response(failure(e), ctx.request_id, ctx.headers())

    if s.eval_hooks_enabled:
        app.include_router(eval_router)
    return app


def validation_error(errors) -> APIError:
    e = errors[0]
    loc = ".".join(str(x) for x in e["loc"] if x != "body")
    return bad_request(f"{loc or 'body'}: {e['msg']}"[:300], "invalid_request", loc or None)


app = create_app()
