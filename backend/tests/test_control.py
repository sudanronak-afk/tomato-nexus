import asyncio
import json
import uuid

import httpx
import psycopg_compat as pg
import pytest
import redis as sync_redis
from conftest import CTL, ENV
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

R = sync_redis.Redis.from_url(ENV["REDIS_URL"], decode_responses=True)
SMALL, LARGE, LITE = "groq:openai/gpt-oss-20b", "groq:openai/gpt-oss-120b", "gemini:gemini-3.5-flash-lite"


async def until(fn, tries=80):
    for _ in range(tries):
        if (v := await fn()) is not None:
            return v
        await asyncio.sleep(0.25)
    raise AssertionError("condition was not reached")


async def make_team(admin, **kw) -> dict:
    r = await admin.post("/teams", json={"name": "Payments", **kw})
    assert r.status_code == 200, r.text
    return r.json()


# --- access ------------------------------------------------------------------
async def test_login_viewer_and_csrf(stack, viewer, admin):
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{CTL}/api/admin", trust_env=False) as c:
        assert (await c.get("/overview")).status_code == 401
        assert (await c.post("/login", json={"email": "admin@example.test", "password": "wrong"})).status_code == 401
        c.cookies = admin.cookies
        assert (await c.post("/teams", json={"name": "No header"})).status_code == 403
    assert (await viewer.get("/overview")).status_code == 200
    for method, path, body in (("POST", "/teams", {"name": "Nope"}), ("DELETE", f"/keys/{uuid.uuid4()}", None), ("POST", f"/prompt-versions/{uuid.uuid4()}/promote", None), ("POST", "/finops/fx", {"usd_inr": 90, "source": "test"}),
                               ("POST", "/cache/invalidate", {"everything": True}), ("PATCH", f"/providers/{SMALL}", {"enabled": False}), ("POST", "/evals", {})):
        assert (await viewer.request(method, path, json=body)).status_code == 403, path
    assert (await viewer.get("/system")).json()["audit"] == []


async def test_every_read_endpoint_answers_without_secrets(viewer, api):
    await api.chat(await api.team(), "hello")
    for path in ("/me", "/overview", "/traces", "/providers", "/routing", "/teams", "/finops", "/cache", "/guardrails", "/prompts", "/evals", "/experiments", "/system", "/mcp/tools"):
        r = await viewer.get(path)
        assert r.status_code == 200, f"{path}: {r.text}"
        assert not any(s in r.text for s in ("test-gemini-credential", "test-groq-credential", "dev-only-", "key_hash")), path


async def test_repeated_login_failures_are_throttled(stack):
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{CTL}/api/admin", trust_env=False) as c:
        codes = [(await c.post("/login", json={"email": "a", "password": "b"})).status_code for _ in range(12)]
    for k in R.scan_iter("login:*"):
        R.delete(k)
    assert codes[0] == 401 and codes[-1] == 429


# --- teams and keys ----------------------------------------------------------
async def test_team_lifecycle_applies_immediately(admin, api):
    t = await make_team(admin)
    assert (await api.chat(t["api_key"])).status_code == 200
    k2 = (await admin.post(f"/teams/{t['id']}/keys", json={"name": "ci"})).json()["api_key"]
    keys = (await admin.get(f"/teams/{t['id']}/keys")).json()
    assert len(keys) == 2 and k2 not in json.dumps(keys)
    assert (await admin.delete(f"/keys/{next(k['id'] for k in keys if k['name'] == 'ci')}")).status_code == 200
    assert (await api.chat(k2)).status_code == 401 and (await api.chat(t["api_key"])).status_code == 200
    assert (await admin.patch(f"/teams/{t['id']}", json={"blocked_topics": ["gambling"]})).status_code == 200
    assert (await api.chat(t["api_key"], "tell me about gambling")).status_code == 400
    assert (await admin.patch(f"/teams/{t['id']}", json={"status": "suspended"})).status_code == 200
    assert (await api.chat(t["api_key"])).status_code in (401, 403)
    assert (await admin.patch(f"/teams/{t['id']}", json={"routing_weights": {"bogus": 1}})).status_code == 400
    assert (await admin.patch(f"/teams/{t['id']}", json={"origin": "system"})).status_code == 422


async def test_overview_traces_and_filters_match_requests(admin, api):
    t = await make_team(admin, name="Metrics team")
    ok = await api.chat(t["api_key"], "count me", headers={"X-Tomato-Chaos": "fail-provider=groq"})
    await api.trace(ok.headers["x-request-id"])
    o = (await admin.get("/overview", params={"team_id": t["id"]})).json()["totals"]
    assert (o["requests"], o["successes"], o["tokens"]) == (1, 1, 35) and o["cost_inr"] > 0
    assert (await admin.get("/overview", params={"team_id": t["id"], "provider": "groq"})).json()["totals"]["requests"] == 0
    rows = (await admin.get("/traces", params={"team_id": t["id"], "flag": "chaos"})).json()
    assert [x["request_id"] for x in rows] == [ok.headers["x-request-id"]]
    d = (await admin.get(f"/traces/{rows[0]['request_id']}")).json()
    assert d["ledger"][0]["cost_inr"] == pytest.approx(d["cost_inr"]) and d["decision"]["ranked"]
    fin = (await admin.get("/finops")).json()
    assert next(x for x in fin["by_team"] if x["team_id"] == t["id"])["cost_inr"] == pytest.approx(o["cost_inr"])
    assert (await admin.get("/traces/nope")).status_code == 404


async def test_routing_preview_uses_live_constraints(viewer, admin):
    t = await make_team(admin)
    base = {"team_id": t["id"], "policy": "CHEAPEST"}
    r = (await viewer.post("/routing/preview", json=base)).json()
    assert r["ranked"][0]["id"] == SMALL
    r = (await viewer.post("/routing/preview", json={**base, "fail_provider": "groq"})).json()
    assert r["ranked"][0]["provider"] == "gemini" and any(x["code"] == "chaos" for x in r["rejected"])
    r = (await viewer.post("/routing/preview", json={**base, "tools": True, "json_schema": True})).json()
    assert {x["provider"] for x in r["ranked"]} == {"gemini"}
    r = (await viewer.post("/routing/preview", json={**base, "input_tokens": 500_000, "max_output_tokens": 100})).json()
    assert {x["provider"] for x in r["ranked"]} == {"gemini"}


async def test_disabling_a_model_and_changing_prices(admin, api):
    key = (await make_team(admin, routing_policy="CHEAPEST"))["api_key"]
    assert (await admin.patch(f"/providers/{SMALL}", json={"enabled": False})).status_code == 200
    try:
        assert (await api.chat(key, "a")).headers["x-tomato-model"] != "openai/gpt-oss-20b"
    finally:
        await admin.patch(f"/providers/{SMALL}", json={"enabled": True})
    before = [p for p in (await admin.get("/providers")).json()["prices"] if p["model_id"] == LARGE]
    assert (await admin.post("/finops/prices", json={"model_id": LARGE, "input_per_m_usd": 0.33, "output_per_m_usd": 0.71, "source": "test"})).status_code == 200
    after = [p for p in (await admin.get("/providers")).json()["prices"] if p["model_id"] == LARGE]
    assert len(after) == len(before) + 1 and sum(p["effective_until"] is None for p in after) == 1


# --- prompts -----------------------------------------------------------------
async def test_prompt_versions_promotion_and_rollback(admin, api):
    name = f"greeting_{uuid.uuid4().hex[:6]}"
    pid = (await admin.post("/prompts", json={"name": name, "content": "VERSION-ONE for {{who}}"})).json()["id"]
    t = await make_team(admin)
    ask = lambda: api.chat(t["api_key"], "hi", prompt={"name": name, "variables": {"who": "Asha"}})  # noqa: E731
    assert (await ask()).status_code == 404  # a draft is not served
    get = lambda ps: next(p for p in ps if p["id"] == pid)["versions"]  # noqa: E731
    v1 = get((await admin.get("/prompts")).json())[0]
    assert v1["variables"] == ["who"]
    assert (await admin.post(f"/prompt-versions/{v1['id']}/promote")).status_code == 200
    assert (await ask()).status_code == 200 and "VERSION-ONE for Asha" in str(await api.seen())
    await admin.post(f"/prompts/{pid}/versions", json={"content": "VERSION-TWO"})
    v2 = get((await admin.get("/prompts")).json())[0]
    assert v2["version"] == 2 and v2["status"] == "draft"
    await admin.post(f"/prompt-versions/{v2['id']}/promote")
    await api.fake()
    assert (await ask()).status_code == 200 and "VERSION-TWO" in str(await api.seen())
    assert (await admin.post(f"/prompts/{pid}/rollback")).status_code == 200
    vs = get((await admin.get("/prompts")).json())
    assert [(v["version"], v["status"]) for v in vs] == [(2, "archived"), (1, "active")]
    assert (await admin.patch(f"/prompt-versions/{v1['id']}", json={"status": "archived"})).status_code == 409
    with pytest.raises(Exception, match="immutable"):
        pg.run(f"UPDATE prompt_versions SET content = 'x' WHERE id = '{v1['id']}'")
    # Permissions
    await admin.put(f"/prompts/{pid}/access", json={"restricted": True, "team_ids": []})
    assert (await ask()).status_code == 404
    await admin.put(f"/prompts/{pid}/access", json={"restricted": True, "team_ids": [t["id"]]})
    assert (await ask()).status_code == 200


async def test_concurrent_promotions_leave_one_active(admin):
    pid = (await admin.post("/prompts", json={"name": f"race_{uuid.uuid4().hex[:6]}", "content": "a"})).json()["id"]
    for c in "bcd":
        await admin.post(f"/prompts/{pid}/versions", json={"content": c})
    vs = next(p for p in (await admin.get("/prompts")).json() if p["id"] == pid)["versions"]
    rs = await asyncio.gather(*(admin.post(f"/prompt-versions/{v['id']}/promote") for v in vs))
    assert all(r.status_code == 200 for r in rs)
    assert pg.query("SELECT count(*) AS n FROM prompt_versions WHERE prompt_id = %s AND status = 'active'", pid)[0]["n"] == 1


# --- evaluations -------------------------------------------------------------
async def test_evaluation_compares_prompts_and_providers(admin, api):
    crit = lambda ok: [{"type": "json_field", "field": "eligible", "equals": ok}]  # noqa: E731
    ds = (await admin.post("/datasets", json={"name": f"ds-{uuid.uuid4().hex[:6]}", "items": [{"input": "JSON one", "expected": True, "criteria": crit(True)}, {"input": "JSON two", "expected": False, "criteria": crit(False)}]})).json()
    ev = (await admin.get("/evals")).json()
    d = next(x for x in ev["datasets"] if x["id"] == ds["id"])
    vs = next(p for p in (await admin.get("/prompts")).json() if p["name"] == "refund_eligibility")["versions"]
    variants = [{"prompt_version_id": v["id"], "model": m} for v in vs for m in (LITE, SMALL)]
    r = await admin.post("/evals", json={"name": "v1 vs v2", "dataset_version_id": d["version_id"], "variants": variants, "update_routing": True})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]

    async def done():
        x = next(x for x in (await admin.get("/evals")).json()["runs"] if x["id"] == rid)
        assert x["status"] != "failed", x["note"]
        return x if x["status"] == "completed" else None

    run = await until(done)
    s = run["summary"]["variants"]
    # The simulated server always answers "eligible: true", so exactly half of the labels match.
    assert [v["accuracy"] for v in s] == [0.5] * 4 and all(v["simulated"] for v in s) and run["dataset_version"] == 1
    detail = (await admin.get(f"/evals/{rid}")).json()
    assert len(detail) == 8 and detail[0]["cost_inr"] > 0
    assert not pg.query("SELECT 1 FROM provider_models WHERE quality_measured IS NOT NULL")  # simulated results never steer routing
    assert any(e["run_id"] == rid for p in (await admin.get("/prompts")).json() for v in p["versions"] for e in v["evaluations"])


async def test_dataset_versions_and_bad_checks(admin):
    body = {"name": f"ds-{uuid.uuid4().hex[:6]}", "items": [{"input": "x", "criteria": [{"type": "contains", "value": "a"}]}]}
    assert [(await admin.post("/datasets", json=body)).json()["version"] for _ in range(2)] == [1, 2]
    body["items"][0]["criteria"] = [{"type": "exec"}]
    assert (await admin.post("/datasets", json=body)).status_code == 400


# --- experiments -------------------------------------------------------------
async def test_ab_split_is_deterministic_and_reported(admin, api):
    t = await make_team(admin, rpm_limit=1000)
    eid = (await admin.post("/experiments", json={"name": "ab", "kind": "ab", "team_id": t["id"], "control_model": SMALL, "candidate_model": LARGE, "traffic_pct": 50})).json()["id"]
    try:
        first = {u: (await api.chat(t["api_key"], f"q {u}", user=f"user-{u}")).headers["x-tomato-model"] for u in range(16)}
        again = {u: (await api.chat(t["api_key"], f"q2 {u}", user=f"user-{u}")).headers["x-tomato-model"] for u in range(16)}
        assert first == again and len(set(first.values())) == 2

        async def report():
            e = next(e for e in (await admin.get("/experiments")).json() if e["id"] == eid)
            return e["report"] if sum(x["requests"] for x in e["report"]) == 32 else None

        assert {x["variant"] for x in await until(report)} == {"control", "candidate"}
    finally:
        assert (await admin.post(f"/experiments/{eid}/stop")).status_code == 200
    assert (await admin.post(f"/experiments/{eid}/stop")).status_code == 409


async def test_shadow_compares_without_side_effects(admin, api):
    t = await make_team(admin, routing_policy="CHEAPEST")
    eid = (await admin.post("/experiments", json={"name": "sh", "kind": "shadow", "team_id": t["id"], "candidate_model": LITE, "traffic_pct": 100})).json()["id"]
    try:
        tool = {"type": "function", "function": {"name": "initiate_refund", "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}}}}
        n = len(pg.query("SELECT 1 FROM refunds"))
        a = await api.chat(t["api_key"], "TOOL call", tools=[tool])
        await api.chat(t["api_key"], "TOOL call 9876543210", tools=[tool])  # personal data is never duplicated to a second model
        await api.chat(t["api_key"], "plain question")

        async def report():
            e = next(e for e in (await admin.get("/experiments")).json() if e["id"] == eid)
            return e["report"] if e["report"] and e["report"]["ok"] == 2 else None

        rep = await until(report)
        assert rep["comparisons"] == 2
        assert rep["tool_match_rate"] == 1 and rep["avg_similarity"] > 0.99 and rep["candidate_cost_inr"] > 0
        assert len(pg.query("SELECT 1 FROM refunds")) == n and "9876543210" not in str(await api.seen())
        # The shadow call is not billed to the team.
        async def traced():  # traces are stored in batches, a moment after the comparison
            return pg.query("SELECT team_id::text AS t, traffic FROM traces WHERE parent_id = %s", f"shadow:{a.headers['x-request-id']}") or None

        rows = await until(traced)
        assert rows[0]["traffic"] == "shadow" and rows[0]["t"] != t["id"]
    finally:
        await admin.post(f"/experiments/{eid}/stop")


# --- trace pipeline ----------------------------------------------------------
async def test_duplicate_trace_events_are_stored_once_and_bad_ones_dead_lettered(admin, api):
    r = await api.chat(await api.team(), "dup")
    rid = r.headers["x-request-id"]
    await api.trace(rid)
    ev = next(f for _, f in R.xrevrange("nexus:traces", count=50) if rid in f["data"])
    R.xadd("nexus:traces", ev)
    R.xadd("nexus:traces", {"kind": "trace", "data": '{"request_id": "broken"}'})

    async def dead():
        return True if pg.query("SELECT 1 FROM dead_letters WHERE payload LIKE '%broken%'") else None

    await until(dead)
    assert len(pg.query("SELECT 1 FROM traces WHERE request_id = %s", rid)) == 1


async def test_circuit_drill_runs_a_full_cycle_and_leaves_health_alone(viewer):
    before = {m["id"]: m["circuit"] for m in (await viewer.get("/providers")).json()["models"]}
    d = (await viewer.post("/providers/drill", json={})).json()
    assert [s["state"] for s in d["steps"]] == ["CLOSED"] * 4 + ["OPEN"] * 2 + ["HALF_OPEN"] * 3 + ["CLOSED"]
    assert [s["admitted"] for s in d["steps"]] == [True] * 5 + [False, True, False, True, True]
    assert {m["id"]: m["circuit"] for m in (await viewer.get("/providers")).json()["models"]} == before


async def test_demo_experiments_start_once(viewer, admin):
    from nexus.demo_experiments import TESTS, main

    await main()
    await main()
    mine = [e for e in (await viewer.get("/experiments")).json() if e["name"] in {t[0] for t in TESTS}]
    assert sorted((e["kind"], e["team"], e["status"]) for e in mine) == [("ab", "Refund Resolution Agent", "running"), ("shadow", "Refund Resolution Agent", "running")]
    for e in mine:
        await admin.post(f"/experiments/{e['id']}/stop")


# --- guardrail tester, cache, playground, MCP --------------------------------
async def test_guardrail_tester_and_cache_admin(viewer, admin, api):
    r = (await viewer.post("/guardrails/test", json={"text": "PAN ABCPE1234F, call 98765 43210 about lottery", "blocked_topics": ["lottery"]})).json()
    assert "[PAN_1]" in r["redacted"] and "[PHONE_1]" in r["redacted"] and r["blocked_topic"] == "lottery"
    t = await make_team(admin)
    for _ in range(2):
        last = await api.chat(t["api_key"], "What is the refund policy for shoes?")
        await asyncio.sleep(0.4)  # the cache is filled after the reply
    assert last.headers["x-tomato-cache"] == "exact"
    assert (await admin.post("/cache/invalidate", json={"team_id": t["id"]})).json()["deleted"] == 1
    assert (await api.chat(t["api_key"], "What is the refund policy for shoes?")).headers["x-tomato-cache"] == "miss"


async def test_playground_streams_through_the_gateway(viewer):
    r = await viewer.post("/playground", json={"messages": [{"role": "user", "content": "hello"}], "chaos": "groq"})
    assert r.headers["x-tomato-provider"] == "gemini" and r.text.endswith("data: [DONE]\n\n") and "tmt_" not in str(r.headers)


async def test_mcp_client_reads_platform_data(admin, api):
    t = await make_team(admin, name="MCP team")
    await api.trace((await api.chat(t["api_key"], "spend")).headers["x-request-id"])
    url = f"http://127.0.0.1:{CTL}/mcp/"
    async with httpx.AsyncClient(trust_env=False) as c:
        assert (await c.post(url, json={})).status_code == 401
    async with httpx.AsyncClient(trust_env=False, headers={"Authorization": "Bearer dev-only-mcp-token"}, timeout=20) as h:
        async with streamable_http_client(url, http_client=h) as streams, ClientSession(streams[0], streams[1]) as s:
            await s.initialize()
            assert {x.name for x in (await s.list_tools()).tools} == {"get_team_spending", "get_provider_health", "get_team_budget_status", "get_top_expensive_requests", "get_cache_hit_rate"}
            out = await s.call_tool("get_team_budget_status", {"team_id": t["id"]})
            assert json.loads(out.content[0].text)["spent_inr"] > 0
            out = await s.call_tool("get_team_spending", {"date": "today"})
            assert any(x["team_id"] == t["id"] for x in json.loads(out.content[0].text)["teams"])
    assert (await admin.post("/mcp/call", json={"name": "get_team_spending", "arguments": {"date": "not-a-date"}})).status_code == 400
