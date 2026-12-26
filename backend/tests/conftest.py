"""Runs the real services as processes against PostgreSQL, Redis and simulated provider servers."""
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
GW, CTL, AGT, FAKE = 18000, 18001, 18002, 19900
ENV = {
    "DATABASE_URL": os.getenv("TEST_DATABASE_URL", "postgresql+asyncpg://nexus:nexus@localhost:5432/nexus_test"),
    "REDIS_URL": os.getenv("TEST_REDIS_URL", "redis://localhost:6379/15"),
    "GEMINI_API_KEY": "test-gemini-credential", "GROQ_API_KEY": "test-groq-credential",
    "GEMINI_BASE_URL": f"http://127.0.0.1:{FAKE}/v1beta", "GROQ_BASE_URL": f"http://127.0.0.1:{FAKE}/openai/v1",
    "GATEWAY_URL": f"http://127.0.0.1:{GW}", "AGENT_URL": f"http://127.0.0.1:{AGT}", "ENVIRONMENT": "test", "TOMATO_EVAL_HOOKS_ENABLED": "true",
    "CB_OPEN_S": "1", "CB_MIN_REQUESTS": "5", "FIRST_EVENT_TIMEOUT_S": "1", "BACKOFF_BASE_S": "0.02", "EVAL_TEAM_CREATIONS_PER_HOUR": "100000",
    "ADMIN_EMAIL": "admin@example.test", "ADMIN_PASSWORD": "correct-horse-battery", "NO_PROXY": "localhost,127.0.0.1",
}
os.environ.update(ENV)  # before nexus.config is imported anywhere

import psycopg_compat as pg  # noqa: E402


def launch(args: list[str]) -> subprocess.Popen:
    log = open(f"/tmp/nexus-test-{args[-1].replace('/', '_')}.log", "w")  # noqa: SIM115
    return subprocess.Popen([sys.executable, *args], cwd=ROOT, env={**os.environ, "PYTHONPATH": f"{ROOT}:{ROOT.parent / 'scripts'}"}, stdout=log, stderr=log)


def uvicorn(app: str, port: int) -> subprocess.Popen:
    return launch(["-m", "uvicorn", app, "--host", "127.0.0.1", "--log-level", "warning", "--port", str(port)])


@pytest.fixture(scope="session")
def stack():
    pg.run("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, check=True)
    subprocess.run([sys.executable, "-m", "nexus.seed"], cwd=ROOT, check=True)
    pg.run("UPDATE provider_models SET rpm_limit = NULL, rpd_limit = NULL")  # quota behaviour has its own test
    import redis

    redis.Redis.from_url(ENV["REDIS_URL"]).flushdb()
    procs = [uvicorn("fake_upstream:app", FAKE), uvicorn("nexus.gateway.app:app", GW), uvicorn("nexus.control.app:app", CTL), uvicorn("nexus.agent.app:app", AGT), launch(["-m", "nexus.tracing.worker"])]
    try:
        for port, path in ((FAKE, "/_seen"), (GW, "/health"), (CTL, "/api/admin/health"), (AGT, "/api/agent/health")):
            for _ in range(150):
                try:
                    if httpx.get(f"http://127.0.0.1:{port}{path}", timeout=1).status_code == 200:
                        break
                except httpx.HTTPError:
                    time.sleep(0.1)
            else:
                raise RuntimeError(f"service on port {port} did not start; see /tmp/nexus-test-*.log")
        yield
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()


class Api:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http

    async def team(self, **body) -> str:
        r = await self.http.post("/api/eval/team", json=body or None)
        assert r.status_code == 200, r.text
        assert list(r.json()) == ["api_key"]
        return r.json()["api_key"]

    async def chat(self, key: str, content="hello", headers=None, **body):
        body.setdefault("model", "auto")
        body.setdefault("messages", [{"role": "user", "content": content}])
        return await self.http.post("/v1/chat/completions", json=body, headers={"Authorization": f"Bearer {key}", **(headers or {})})

    async def stream(self, key: str, content="hello", headers=None, **body) -> tuple[httpx.Response, list, list[str]]:
        r = await self.chat(key, content, headers, stream=True, **body)
        data = [x[6:] for x in r.text.split("\n\n") if x.startswith("data: ")]
        return r, [json.loads(d) for d in data if d != "[DONE]"], data

    async def fake(self, **modes):
        await self.http.post(f"http://127.0.0.1:{FAKE}/_control", json=modes)

    def reset_health(self) -> None:
        import redis

        r = redis.Redis.from_url(ENV["REDIS_URL"], decode_responses=True)
        for pat in ("cb:*", "cbw:*", "perf:*", "cool:*", "pq:*"):
            for k in r.scan_iter(pat):
                r.delete(k)
        r.incr("nexus:config_epoch")  # the gateway drops its short-lived copy of these values

    async def seen(self) -> list[dict]:
        return (await self.http.get(f"http://127.0.0.1:{FAKE}/_seen")).json()

    async def trace(self, request_id: str) -> dict:
        for _ in range(60):
            if rows := pg.query("SELECT * FROM traces WHERE request_id = %s", request_id):
                return rows[0]
            await asyncio.sleep(0.1)
        raise AssertionError("trace was not persisted")


@pytest.fixture
async def api(stack):
    async with httpx.AsyncClient(base_url=ENV["GATEWAY_URL"], timeout=30, trust_env=False) as c:
        a = Api(c)
        a.reset_health()
        await a.fake()
        yield a


@pytest.fixture
async def admin(stack):
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{CTL}/api/admin", timeout=30, trust_env=False, headers={"X-Requested-With": "nexus"}) as c:
        r = await c.post("/login", json={"email": ENV["ADMIN_EMAIL"], "password": ENV["ADMIN_PASSWORD"]})
        assert r.status_code == 200, r.text
        yield c


@pytest.fixture
async def viewer(stack):
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{CTL}/api/admin", timeout=30, trust_env=False, headers={"X-Requested-With": "nexus"}) as c:
        assert (await c.post("/demo")).status_code == 200
        yield c
