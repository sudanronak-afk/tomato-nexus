"""The single-container version for free hosts serves every part of the platform on one port."""
import asyncio
import os
import signal
import time
from datetime import UTC, date, datetime

import httpx
import psycopg_compat as pg
import pytest
from conftest import ROOT, launch

from nexus import allinone
from nexus import db as dbm
from nexus.config import get_settings
from nexus.seed import seed

PORT = 18060


@pytest.fixture
def one(stack, tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("home")
    (tmp_path / "overview.html").write_text("overview")
    (tmp_path / "404.html").write_text("missing")
    for k, v in {"WEB_ROOT": str(tmp_path), "GATEWAY_URL": f"http://127.0.0.1:{PORT}", "AGENT_URL": f"http://127.0.0.1:{PORT}", "ALLOW_DB_SLEEP": "true",
                 "CLIENT_IP_HEADER": "cf-connecting-ip", "RENDER_GIT_COMMIT": "test", "REDIS_URL": "redis://localhost:6379/14", "EVAL_TEAM_CREATIONS_PER_HOUR": "2"}.items():
        monkeypatch.setenv(k, v)
    import redis

    redis.Redis.from_url("redis://localhost:6379/14").flushdb()
    p = launch(["-m", "uvicorn", "nexus.allinone:app", "--host", "127.0.0.1", "--log-level", "warning", "--port", str(PORT)])
    for _ in range(200):
        try:
            if httpx.get(f"http://127.0.0.1:{PORT}/health", trust_env=False).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    yield p
    p.send_signal(signal.SIGTERM)
    p.wait(20)


def test_one_container_serves_everything(one):
    assert os.path.isdir(ROOT)
    with httpx.Client(base_url=f"http://127.0.0.1:{PORT}", trust_env=False, timeout=30) as c:
        assert [c.get(p).text for p in ("/", "/overview", "/nope")] == ["home", "overview", "missing"]
        assert c.get("/nope").status_code == 404 and "content-security-policy" in c.get("/").headers
        for p in ("/api/admin/health", "/api/agent/health", "/api/agent/scenarios", "/api/eval/providers"):
            assert c.get(p).status_code == 200, p
        assert c.get("/metrics", headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 404
        assert c.post("/mcp/").status_code == 401
        # The address limit uses the proxy's header. A caller's own X-Real-IP must not reset it.
        made = [c.post("/api/eval/team", headers={"CF-Connecting-IP": "9.9.9.9", "X-Real-IP": f"1.1.1.{i}"}) for i in range(3)]
        assert [r.status_code for r in made] == [200, 200, 429]
        r = c.post("/v1/chat/completions", headers={"Authorization": f"Bearer {made[0].json()['api_key']}"}, json={"model": "auto", "messages": [{"role": "user", "content": "one container"}]})
        assert r.status_code == 200
        rid = r.headers["x-request-id"]
    one.send_signal(signal.SIGTERM)  # traces must be stored before Redis disappears with the container
    one.wait(20)
    assert pg.query("SELECT 1 FROM traces WHERE request_id = %s", rid)


async def test_first_evaluation_is_queued_once_and_runs(stack, monkeypatch):
    monkeypatch.setattr(get_settings(), "first_evaluation", True)
    pg.run("DELETE FROM eval_results; DELETE FROM eval_runs;")
    try:
        await seed()
        await seed()
    finally:
        await dbm.dispose()
    for _ in range(300):
        runs = pg.query("SELECT status, summary FROM eval_runs")
        if runs[0]["status"] in ("completed", "failed"):
            break
        await asyncio.sleep(0.1)
    assert len(runs) == 1 and runs[0]["status"] == "completed"
    assert len(runs[0]["summary"]["variants"]) == 4


async def test_keep_awake_survives_failures_and_ends_on_its_date(monkeypatch):
    seen = []

    def answer(request):
        seen.append(str(request.url))
        if len(seen) == 1:
            raise httpx.ConnectError("down")
        return httpx.Response(200)

    client = httpx.AsyncClient
    monkeypatch.setattr(allinone.httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(answer), **kw))
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(allinone.keep_awake("https://site.test", date(9999, 1, 1), every_s=0.01), 0.3)
    assert len(seen) > 1 and set(seen) == {"https://site.test/health"}
    seen.clear()
    await allinone.keep_awake("https://site.test", date(2020, 1, 1), every_s=0.01)
    assert not seen


@pytest.mark.parametrize(("at", "pause", "expected"), [("20:29", "20:30-00:30", False), ("20:30", "20:30-00:30", True), ("00:29", "20:30-00:30", True), ("00:30", "20:30-00:30", False), ("03:00", "02:00-04:00", True), ("04:00", "02:00-04:00", False), ("03:00", "", False)])
def test_daily_pause(at, pause, expected):
    assert allinone.resting(datetime.fromisoformat(f"2027-01-05T{at}:00").replace(tzinfo=UTC), pause) is expected
