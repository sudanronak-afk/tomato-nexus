"""Every service in one process, for a free host with a single 512 MB container.

The services keep their own code and still talk to each other over HTTP, so the refund agent goes through the gateway
here too. `compose.yaml` remains the full deployment, with one container for each service.
"""
import asyncio
import contextlib
import hashlib
import logging
import os
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, PlainTextResponse, Response
from starlette.staticfiles import StaticFiles

from . import db
from .agent.app import app as agent
from .config import get_settings
from .control.app import app as control
from .gateway.app import app as gateway
from .tracing.worker import Worker

log = logging.getLogger("nexus.allinone")
GATEWAY = ("/v1/", "/api/eval/", "/health")
CONTROL = ("/api/admin/", "/mcp")
AGENT = ("/api/agent/",)
HEADERS = {  # the same set as deploy/Caddyfile
    "Strict-Transport-Security": "max-age=31536000", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin", "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
}
RAW_HEADERS = [(k.lower().encode(), v.encode()) for k, v in HEADERS.items()]


class Pages(StaticFiles):
    """The exported dashboard: /overview is overview.html, and unknown pages get the dashboard's own 404."""

    async def get_response(self, path: str, scope) -> Response:
        for candidate in (path, f"{path}.html"):
            try:
                r = await super().get_response(candidate, scope)
            except HTTPException as e:
                if e.status_code != 404:
                    raise
                continue
            if r.status_code != 404:
                if path.startswith("_next/static/"):
                    r.headers["Cache-Control"] = "public, max-age=31536000, immutable"
                return r
        return FileResponse(Path(str(self.directory)) / "404.html", 404)


def release_id() -> str:
    """Changes with the code and with the seeded keys, because both need the database to be prepared again."""
    s = get_settings()
    return hashlib.sha256("|".join([os.getenv("RENDER_GIT_COMMIT", ""), s.key_pepper, s.internal_api_key, s.demo_api_key]).encode()).hexdigest()


async def prepare_database() -> None:
    rid = release_id()
    with contextlib.suppress(ProgrammingError):  # no such table on the first start
        async with db.session() as s:
            if os.getenv("RENDER_GIT_COMMIT") and (await s.execute(text("SELECT value FROM platform_meta WHERE key = 'release'"))).scalar() == rid:
                return
    log.info("preparing the database for this release")
    for args in (["-m", "alembic", "upgrade", "head"], ["-m", "nexus.seed"]):
        await asyncio.to_thread(subprocess.run, [sys.executable, *args], check=True)
    async with db.session() as s, s.begin():
        await s.execute(text("INSERT INTO platform_meta VALUES ('release', :v) ON CONFLICT (key) DO UPDATE SET value = :v"), {"v": rid})


def resting(now: datetime, pause: str) -> bool:
    """Whether `now` is inside a daily UTC window such as "20:30-00:30"."""
    if not pause:
        return False
    start, end = pause.split("-")
    t = now.strftime("%H:%M")
    return start <= t < end if start <= end else t >= start or t < end


async def keep_awake(address: str, until: date, pause: str = "", every_s: float = 600) -> None:
    """Visits the public address so that a free host does not put the service to sleep. /health does not touch the database.

    Render gives a workspace 750 free hours a month, shared by all its free services. A service that never sleeps uses 744,
    so the visits stop during a daily pause and end on a fixed date.
    """
    async with httpx.AsyncClient(timeout=60) as c:
        while datetime.now(UTC).date() < until:
            await asyncio.sleep(every_s)
            if resting(datetime.now(UTC), pause):
                continue
            try:
                await c.get(f"{address}/health")
            except httpx.HTTPError as e:
                log.warning("keep-awake visit failed: %s", type(e).__name__)


class AllInOne:
    def __init__(self) -> None:
        self.worker = Worker()
        self.pages = Pages(directory=os.getenv("WEB_ROOT", "/srv"), html=True)
        self.ip_header = os.getenv("CLIENT_IP_HEADER", "").lower().encode()  # one that the host's proxy overwrites

    async def lifespan(self, receive, send) -> None:
        await receive()
        try:
            await prepare_database()
            job = asyncio.create_task(self.worker.run(own_process=False))
            address, until = os.getenv("RENDER_EXTERNAL_URL"), os.getenv("KEEP_AWAKE_UNTIL")
            awake = asyncio.create_task(keep_awake(address, date.fromisoformat(until), os.getenv("KEEP_AWAKE_PAUSE_UTC", ""))) if address and until else None
            async with gateway.router.lifespan_context(gateway), control.router.lifespan_context(control), agent.router.lifespan_context(agent):
                await send({"type": "lifespan.startup.complete"})
                await receive()
            if awake:
                awake.cancel()
            await self.worker.drain(5)  # the gateway has flushed its traces by now, and Redis stops with this container
            self.worker.stop.set()
            await job
            await send({"type": "lifespan.shutdown.complete"})
        except Exception as e:  # noqa: BLE001
            log.error("start or stop failed: %s", type(e).__name__)  # the message could contain the database address
            await send({"type": "lifespan.startup.failed", "message": type(e).__name__})

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            return await self.lifespan(receive, send)
        if scope["type"] != "http":
            return
        path, headers = scope["path"], dict(scope["headers"])
        caller = headers.get(self.ip_header) if self.ip_header else None
        if caller or b"x-real-ip" in headers:  # callers cannot choose their own address
            scope["headers"] = [h for h in scope["headers"] if h[0] != b"x-real-ip"] + ([(b"x-real-ip", caller)] if caller else [])

        async def secured(message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [h for h in message.get("headers", []) if h[0].lower() != b"server"] + RAW_HEADERS
            await send(message)

        internal = scope["client"] and scope["client"][0] == "127.0.0.1" and b"x-forwarded-for" not in headers
        if path == "/metrics" and internal:
            app = gateway
        elif path.startswith(GATEWAY):
            app = gateway
        elif path.startswith(CONTROL):
            app = control
        elif path.startswith(AGENT):
            app = agent
        elif path == "/metrics":
            app = PlainTextResponse("Not found", 404)
        else:
            app = self.pages
        if path not in ("/health", "/api/admin/health", "/api/agent/health", "/metrics") and app is not self.pages:
            self.worker.touch()
        await app(scope, receive, secured)


app = AllInOne()
