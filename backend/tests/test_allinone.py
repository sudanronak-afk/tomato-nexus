"""The single-container version for free hosts serves every part of the platform on one port."""
import os
import signal
import time

import httpx
import psycopg_compat as pg
import pytest
from conftest import ROOT, launch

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
