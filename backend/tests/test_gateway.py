"""End-to-end gateway tests over HTTP. Providers are simulated servers that speak each vendor's wire format."""
import asyncio
import time

import httpx
import psycopg_compat as pg
import pytest
from conftest import ENV, GW

SCHEMA = {"type": "json_schema", "json_schema": {"name": "elig", "schema": {"type": "object", "properties": {"eligible": {"type": "boolean"}, "reason": {"type": "string"}}, "required": ["eligible", "reason"], "additionalProperties": False}}}
TOOL = [{"type": "function", "function": {"name": "get_order_details", "description": "Order lookup", "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}}}]
GEMINI, GROQ = {"X-Tomato-Chaos": "fail-provider=groq"}, {"X-Tomato-Chaos": "fail-provider=gemini"}
NC = {"X-Tomato-Cache": "no-store"}


# --- contract ------------------------------------------------------------------------------------
async def test_evaluator_contract(api):
    assert (await api.http.get("/api/eval/providers")).json() == {"providers": ["gemini", "groq"]}
    key = await api.team(rpm=60, budget_inr=100, blocked_topics=["restricted_topic"])
    r = await api.chat(key)
    d = r.json()
    assert r.status_code == 200 and d["object"] == "chat.completion" and d["choices"][0]["message"]["role"] == "assistant"
    assert d["choices"][0]["finish_reason"] == "stop" and d["usage"] == {"prompt_tokens": 20, "completion_tokens": 15, "total_tokens": 35}
    assert (await api.chat(key, "tell me about the restricted topic")).json()["error"]["code"] == "content_policy_violation"


async def test_openai_sdk(api):
    from openai import AsyncOpenAI

    async with AsyncOpenAI(api_key=await api.team(), base_url=f"http://127.0.0.1:{GW}/v1", http_client=httpx.AsyncClient(trust_env=False)) as c:
        r = await c.chat.completions.create(model="auto", messages=[{"role": "user", "content": "hi"}])
        assert r.choices[0].message.content and r.usage.total_tokens == 35
        chunks = [x async for x in await c.chat.completions.create(model="auto", stream=True, stream_options={"include_usage": True}, messages=[{"role": "user", "content": "hello there"}])]
        assert chunks[-1].usage.total_tokens == 35 and chunks[-1].choices == []
        s = await c.chat.completions.create(model="auto", messages=[{"role": "user", "content": "TOOL please"}], tools=TOOL)
        assert s.choices[0].message.tool_calls[0].function.name == "get_order_details"
        assert "auto" in [m.id for m in (await c.models.list()).data]


async def test_eval_hooks_can_be_disabled(monkeypatch):
    from nexus import config
    from nexus.gateway.app import create_app

    monkeypatch.setenv("TOMATO_EVAL_HOOKS_ENABLED", "false")
    config.get_settings.cache_clear()
    try:
        paths = create_app().openapi()["paths"]
        assert "/v1/chat/completions" in paths and not [p for p in paths if p.startswith("/api/eval")]
    finally:
        monkeypatch.undo()
        config.get_settings.cache_clear()


async def test_authentication(api):
    for h in ({}, {"Authorization": "Bearer nope"}, {"Authorization": "Basic abc"}):
        r = await api.http.post("/v1/chat/completions", json={"messages": []}, headers=h)
        assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_api_key"


async def test_key_is_stored_hashed(api):
    key = await api.team()
    assert not pg.query("SELECT 1 FROM api_keys WHERE key_hash = %s OR prefix = %s", key, key)


async def test_invalid_requests(api):
    key = await api.team()
    for body in ({"messages": []}, {"messages": [{"role": "tool", "content": "x", "tool_call_id": "zz"}]}, {"n": 3}, {"max_tokens": 999999}, {"response_format": {"type": "json_schema", "json_schema": {"schema": {"type": "nope"}}}},
                 {"tools": [{"type": "function", "function": {"name": "bad name!"}}]}):
        r = await api.chat(key, **body)
        assert r.status_code == 400 and r.json()["error"]["type"] == "invalid_request_error", (body, r.text)


# --- providers, streaming, tools ------------------------------------------------------------------
async def test_unknown_model_uses_policy_and_known_model_is_pinned(api):
    key = await api.team()
    for m in ("auto", "gpt-4o", "anything-else"):
        assert (await api.chat(key, f"q {m}", model=m)).status_code == 200
    r = await api.chat(key, model="gemini-3.6-flash")
    assert r.json()["model"] == "gemini-3.6-flash"


async def test_both_adapters_stream(api):
    key = await api.team()
    for h, prov in ((GEMINI, "gemini"), (GROQ, "groq")):
        r, chunks, raw = await api.stream(key, headers=h)
        assert r.headers["content-type"].startswith("text/event-stream") and r.headers["x-tomato-provider"] == prov
        assert raw[-1] == "[DONE]" and chunks[0]["choices"][0]["delta"]["role"] == "assistant"
        assert "".join(c["choices"][0]["delta"].get("content") or "" for c in chunks) == "This is a simulated reply used only for testing the gateway."
        assert chunks[-1]["choices"][0]["finish_reason"] == "stop" and chunks[-1]["usage"]["total_tokens"] == 35
        assert len(chunks) > 8


async def test_tool_calls_and_results_on_both_providers(api):
    key = await api.team()
    for h in (GEMINI, GROQ):
        r = await api.chat(key, "TOOL lookup", headers=h, tools=TOOL)
        msg = r.json()["choices"][0]["message"]
        call = msg["tool_calls"][0]
        assert r.json()["choices"][0]["finish_reason"] == "tool_calls" and call["function"]["arguments"] == '{"order_id": "ORD-1001"}' and msg["content"] is None
        _, chunks, _ = await api.stream(key, "TOOL lookup", headers=h, tools=TOOL)
        deltas = [d for c in chunks for d in c["choices"][0]["delta"].get("tool_calls", [])]
        assert deltas[0]["id"] and "".join(d["function"]["arguments"] for d in deltas) == '{"order_id": "ORD-1001"}' and chunks[-1]["choices"][0]["finish_reason"] == "tool_calls"
        r = await api.chat(key, headers=h, tools=TOOL, messages=[{"role": "user", "content": "TOOL lookup"}, msg, {"role": "tool", "tool_call_id": call["id"], "content": '{"status":"delivered"}'}])
        assert r.status_code == 200 and r.json()["choices"][0]["message"]["content"], r.text


async def test_gemini_signature_is_kept_and_foreign_history_works(api):
    key = await api.team()
    msg = (await api.chat(key, "TOOL lookup", headers=GEMINI, tools=TOOL)).json()["choices"][0]["message"]
    hist = [{"role": "user", "content": "TOOL lookup"}, msg, {"role": "tool", "tool_call_id": msg["tool_calls"][0]["id"], "content": "{}"}]
    await api.fake()
    await api.chat(key, headers=GEMINI, tools=TOOL, messages=hist)
    part = (await api.seen())[-1]["body"]["contents"][1]["parts"][0]
    assert part["thoughtSignature"] == "REAL_SIG"
    # A call made by Groq can continue on Gemini after a provider switch.
    msg = (await api.chat(key, "TOOL lookup", headers=GROQ, tools=TOOL)).json()["choices"][0]["message"]
    hist[1], hist[2]["tool_call_id"] = msg, msg["tool_calls"][0]["id"]
    assert (await api.chat(key, headers=GEMINI, tools=TOOL, messages=hist)).status_code == 200


# --- resilience ----------------------------------------------------------------------------------
async def test_chaos_header(api):
    key = await api.team()
    before = pg.query("SELECT count(*) AS n FROM health_events")[0]["n"]
    for failed, other in (("gemini", "groq"), ("groq", "gemini")):
        r = await api.chat(key, headers={"X-Tomato-Chaos": f"fail-provider={failed}"})
        assert r.status_code == 200 and r.headers["x-tomato-provider"] == other
        t = await api.trace(r.headers["x-request-id"])
        assert t["chaos_injected"] and t["chaos_target"] == failed and any(x["code"] == "chaos" for x in t["decision"]["rejected"])
    r = await api.chat(key, headers={"X-Tomato-Chaos": "fail-provider=gemini,groq"})
    assert r.status_code == 503
    import redis

    assert not list(redis.Redis.from_url(ENV["REDIS_URL"]).scan_iter("cb:*")) and pg.query("SELECT count(*) AS n FROM health_events")[0]["n"] == before
    assert (await api.chat(key, "after chaos")).headers.get("x-tomato-chaos-injected") is None


async def test_fallback_on_429_5xx_timeout(api):
    key = await api.team()
    for mode, kind, model in (("429", "rate_limit", "openai/gpt-oss-20b"), ("503", "server", "openai/gpt-oss-120b")):
        api.reset_health()  # clears the cooldown started by the previous 429
        await api.fake(groq={"mode": mode})
        r = await api.chat(key, f"case {mode}", model=model)
        assert r.status_code == 200 and r.headers["x-tomato-provider"] == "gemini" and r.headers["x-tomato-fallback"] == "true"
        t = await api.trace(r.headers["x-request-id"])
        assert kind in [a["outcome"] for a in t["attempts"]] and t["fallback_used"]
    await api.fake(groq={"mode": "hang"})
    r, chunks, raw = await api.stream(key, "case hang", model="qwen/qwen3.8-27b")
    assert r.status_code == 200 and r.headers["x-tomato-provider"] == "gemini" and raw[-1] == "[DONE]"


async def test_retry_same_provider_then_succeed(api):
    key = await api.team()
    await api.fake(groq={"mode": "503", "times": 1})
    r = await api.chat(key, model="openai/gpt-oss-120b")
    assert r.headers["x-tomato-model"] == "openai/gpt-oss-120b" and r.headers["x-tomato-fallback"] == "false"
    assert [a["outcome"] for a in (await api.trace(r.headers["x-request-id"]))["attempts"]] == ["server", "success"]


async def test_bad_request_is_not_retried_on_the_same_model(api):
    key = await api.team()
    await api.fake(groq={"mode": "400"}, gemini={"mode": "400"})
    r = await api.chat(key)
    assert r.status_code == 400 and r.json()["error"]["code"] == "provider_rejected_request"
    models = [x["body"].get("model") or x["call"] for x in await api.seen()]
    assert len(models) == len(set(models))


@pytest.mark.parametrize("groq,gemini", [("503", "400"), ("400", "badkey")])
async def test_provider_trouble_is_not_blamed_on_the_caller(api, groq, gemini):
    key = await api.team()
    await api.fake(groq={"mode": groq}, gemini={"mode": gemini})
    r = await api.chat(key)
    assert r.status_code == 503 and r.json()["error"]["code"] == "all_providers_failed"


async def test_circuit_opens_and_recovers(api):
    key = await api.team(rpm=500)
    await api.fake(groq={"mode": "503"})
    for i in range(4):
        await api.chat(key, f"n{i}", model="openai/gpt-oss-20b")
    r = await api.chat(key, "open now", model="openai/gpt-oss-20b")
    t = await api.trace(r.headers["x-request-id"])
    assert "circuit_open" in [x["code"] for x in t["decision"]["rejected"]] and r.status_code == 200
    await api.fake()
    await asyncio.sleep(1.2)
    for i in range(3):
        r = await api.chat(key, f"probe {i}", model="openai/gpt-oss-20b")
        assert r.headers["x-tomato-model"] == "openai/gpt-oss-20b"
        await asyncio.sleep(0.1)
    await asyncio.sleep(1)
    states = [e["to_state"] for e in pg.query("SELECT to_state FROM health_events WHERE model_id = 'groq:openai/gpt-oss-20b' ORDER BY created_at DESC LIMIT 3")]
    assert states == ["CLOSED", "HALF_OPEN", "OPEN"]


async def test_mid_stream_failure_is_reported_not_hidden(api):
    key = await api.team()
    await api.fake(groq={"mode": "cut"})
    r, chunks, raw = await api.stream(key, model="openai/gpt-oss-20b")
    assert raw[-1] != "[DONE]" and chunks[-1]["error"]["code"] == "stream_interrupted" and len(chunks) == 5
    t = await api.trace(r.headers["x-request-id"])
    assert t["status"] == 502 and t["usage_source"] == "estimated" and t["cost_inr"] > 0


async def test_provider_daily_quota_is_respected(api):
    key = await api.team(rpm=500)
    pg.run("UPDATE provider_models SET rpd_limit = 2 WHERE model = 'openai/gpt-oss-20b'")
    import redis

    bump = redis.Redis.from_url(ENV["REDIS_URL"])
    bump.incr("nexus:config_epoch")
    try:
        got = []
        for i in range(4):
            got.append((await api.chat(key, f"quota {i}", model="openai/gpt-oss-20b")).headers["x-tomato-model"])
            await asyncio.sleep(0.05)
        assert got[:2] == ["openai/gpt-oss-20b"] * 2 and "openai/gpt-oss-20b" not in got[2:]
    finally:
        pg.run("UPDATE provider_models SET rpd_limit = NULL")
        bump.incr("nexus:config_epoch")


# --- limits and money ----------------------------------------------------------------------------
async def test_rpm_limit(api):
    key = await api.team(rpm=3)
    codes = [(await api.chat(key, f"m{i}")).status_code for i in range(3)]
    r = await api.chat(key, "one more")
    assert codes == [200] * 3 and r.status_code == 429 and r.json()["error"]["code"] == "rate_limit_exceeded" and int(r.headers["retry-after"]) > 0
    assert (await api.chat(await api.team())).status_code == 200  # other teams are unaffected


async def test_budget_rejects_before_any_provider_call(api):
    for budget in (0, 0.0001):
        key = await api.team(budget_inr=budget)
        r = await api.chat(key)
        assert r.status_code == 429 and r.json()["error"]["code"] == "budget_exceeded"
    assert await api.seen() == []


async def test_cache_hit_still_checks_budget(api):
    key = await api.team()
    await api.chat(key, "What is your shipping policy?")
    await asyncio.sleep(0.3)
    pg.run("UPDATE teams SET monthly_budget_inr = 0 WHERE id = (SELECT team_id FROM api_keys WHERE prefix = %s)", key[:13] + "…" + key[-4:])
    r = await api.chat(key, "What is your shipping policy?")
    assert r.status_code == 429 and r.json()["error"]["code"] == "budget_exceeded"


def team_of(key):
    return pg.query("SELECT team_id FROM api_keys WHERE prefix = %s", key[:13] + "…" + key[-4:])[0]["team_id"]


async def test_concurrent_reservations_never_overspend(api):
    # max_tokens=1000 on gpt-oss-20b reserves about ₹0.034, so ₹0.1 funds at most two at once.
    key = await api.team(rpm=1000, budget_inr=0.1)
    pg.run("UPDATE teams SET routing_policy = 'CHEAPEST' WHERE id = %s", team_of(key))
    await api.fake(gemini={"mode": "429"})
    rs = await asyncio.gather(*(api.chat(key, f"c{i}", headers=NC, max_tokens=1000) for i in range(25)))
    codes = {r.status_code for r in rs}
    assert codes == {200, 429}, codes
    b = pg.query("SELECT * FROM budget_periods WHERE team_id = %s AND kind = 'month'", team_of(key))[0]
    assert 0 < b["spent_inr"] <= 0.1 and b["reserved_inr"] == 0 and b["tokens_reserved"] == 0


async def test_reconciliation_uses_actual_usage(api):
    key = await api.team()
    r = await api.chat(key, model="openai/gpt-oss-20b")
    row = pg.query("SELECT * FROM ledger WHERE request_id = %s", r.headers["x-request-id"])[0]
    assert (row["input_tokens"], row["output_tokens"], row["usage_source"]) == (20, 15, "provider")
    assert float(row["cost_inr"]) == round((20 * 0.17 + 15 * 0.36) / 1e6 * 92.65, 8)
    b = pg.query("SELECT * FROM budget_periods WHERE team_id = %s AND kind = 'month'", team_of(key))[0]
    assert b["spent_inr"] == row["cost_inr"] and b["reserved_inr"] == 0
    assert pg.query("SELECT status FROM reservations WHERE request_id = %s", r.headers["x-request-id"])[0]["status"] == "settled"


async def test_token_budget(api):
    key = await api.team()
    pg.run("UPDATE teams SET monthly_token_limit = 500 WHERE id = %s", team_of(key))
    assert (await api.chat(key, max_tokens=2000)).json()["error"]["code"] == "budget_exceeded"
    assert (await api.chat(key, max_tokens=100)).status_code == 200


async def test_failed_requests_release_funds(api):
    key = await api.team()
    await api.fake(groq={"mode": "503"}, gemini={"mode": "503"})
    assert (await api.chat(key)).status_code == 503
    await asyncio.sleep(0.3)
    b = pg.query("SELECT * FROM budget_periods WHERE team_id = %s", team_of(key))
    assert all(x["reserved_inr"] == 0 and x["spent_inr"] == 0 for x in b)


# --- cache ---------------------------------------------------------------------------------------
async def test_semantic_cache_hit_isolation_and_ttl(api):
    key, other = await api.team(), await api.team()
    assert (await api.chat(key, "What is your refund policy?")).headers["x-tomato-cache"] == "miss"
    await asyncio.sleep(0.4)
    r = await api.chat(key, "Can you explain the refund policy?")
    assert r.headers["x-tomato-cache"] == "semantic" and r.json()["usage"]["total_tokens"] == 0
    assert (await api.chat(key, "what is your refund policy")).headers["x-tomato-cache"] == "exact"
    led = pg.query("SELECT * FROM ledger WHERE request_id = %s", r.headers["x-request-id"])[0]
    assert led["kind"] == "cache_hit" and led["cost_inr"] == 0 and led["cache_saved_inr"] > 0
    assert (await api.chat(other, "What is your refund policy?")).headers["x-tomato-cache"] == "miss"
    _, chunks, raw = await api.stream(key, "What is your refund policy?")
    assert raw[-1] == "[DONE]" and "".join(c["choices"][0]["delta"].get("content") or "" for c in chunks).startswith("This is a simulated")
    pg.run("UPDATE cache_entries SET expires_at = now() - interval '1 second' WHERE team_id = %s", team_of(key))
    assert (await api.chat(key, "What is your refund policy?")).headers["x-tomato-cache"] == "miss"


async def test_cache_never_serves_personal_or_dynamic_requests(api):
    key = await api.team()
    for q in ("Where is my refund?", "What is the status of order ORD-1001?", "Is 9876543210 registered?"):
        for _ in range(2):
            assert (await api.chat(key, q)).headers["x-tomato-cache"] == "bypass"
            await asyncio.sleep(0.15)
    assert not pg.query("SELECT 1 FROM cache_entries WHERE team_id = %s", team_of(key))


# --- privacy and guardrails ----------------------------------------------------------------------
async def test_pii_never_leaves_the_gateway(api):
    key = await api.team()
    raw = ["9876543210", "customer@example.com", "1234 5678 9012", "ABCPE1234F"]
    q = f"ECHO call {raw[0]}, mail {raw[1]}, Aadhaar {raw[2]}, PAN {raw[3]}"
    for h in (GEMINI, GROQ):
        r = await api.chat(key, q, headers=h)
        assert "[PHONE_1]" in r.json()["choices"][0]["message"]["content"] and r.headers["x-tomato-pii-redacted"] == "4"
        t = await api.trace(r.headers["x-request-id"])
        assert t["pii_count"] == 4 and not any(x in str(t) for x in raw)
        _, chunks, _ = await api.stream(key, q, headers={**h, "X-Tomato-PII-Restore": "true"})
        text = "".join(c["choices"][0]["delta"].get("content") or "" for c in chunks)
        assert all(x in text for x in raw)
    seen = str(await api.seen())
    assert "[AADHAAR_1]" in seen and not any(x in seen for x in raw)
    logs = "".join(open(f"/tmp/nexus-test-{p}.log").read() for p in (GW,))
    assert not any(x in logs for x in raw)


async def test_json_schema_valid_cleaned_repaired_failed(api):
    key = await api.team()
    for q, result in (("JSON ok", "valid"), ("JSON FENCED", "cleaned"), ("JSON BROKEN", "repaired")):
        for h in (GEMINI, GROQ):
            r = await api.chat(key, q, headers=h, response_format=SCHEMA)
            assert r.status_code == 200 and r.json()["choices"][0]["message"]["content"].startswith('{"eligible"'), r.text
            assert (await api.trace(r.headers["x-request-id"]))["schema_result"] == result
    await api.fake()
    r = await api.chat(key, "JSON NEVERVALID", response_format=SCHEMA)
    assert r.status_code == 422 and r.json()["error"]["code"] == "schema_validation_failed" and "oops" not in r.text
    assert len(await api.seen()) == 2  # exactly one repair
    assert len(pg.query("SELECT 1 FROM ledger WHERE request_id = %s", r.headers["x-request-id"])) == 2
    _, chunks, raw = await api.stream(key, "JSON BROKEN", response_format=SCHEMA)
    assert raw[-1] == "[DONE]"


async def test_schema_refs_are_not_fetched(api):
    key = await api.team()
    schema = {"type": "json_schema", "json_schema": {"name": "x", "schema": {"type": "object", "properties": {"eligible": {"$ref": "http://169.254.169.254/x"}}}}}
    assert (await api.chat(key, "JSON ok", response_format=schema)).status_code in (400, 422, 500)


# --- prompts, traces -----------------------------------------------------------------------------
async def test_prompt_extension(api):
    key = await api.team()
    r = await api.chat(key, headers=GROQ, prompt={"name": "refund_resolution", "variables": {"customer_id": "CUST-7"}})
    assert r.status_code == 200 and "CUST-7" in (await api.seen())[-1]["body"]["messages"][0]["content"]
    assert (await api.chat(key, prompt={"name": "refund_resolution"})).json()["error"]["code"] == "missing_prompt_variable"
    assert (await api.chat(key, prompt={"name": "refund_resolution", "version": 2, "variables": {"customer_id": "x"}})).status_code == 400
    assert (await api.chat(key, prompt={"name": "nope"})).status_code == 404


async def test_trace_has_full_timeline_and_no_content(api):
    key = await api.team()
    r = await api.chat(key, "a very distinctive sentence", headers=NC)
    t = await api.trace(r.headers["x-request-id"])
    names = [s["name"] for s in t["spans"]]
    for n in ("authentication", "rate_limit", "pii_redaction", "routing", "budget_reservation", "usage_reconciliation", "trace_enqueue"):
        assert n in names
    assert "distinctive" not in str(t) and t["simulated"] and t["overhead_ms"] < t["latency_ms"]


async def test_gateway_serves_without_redis(stack):
    """A second gateway pointed at a dead Redis still answers, enforces limits locally and counts dropped traces."""
    import os
    import subprocess
    import sys

    from conftest import ROOT

    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "nexus.gateway.app:app", "--port", "18050", "--log-level", "error"], cwd=ROOT, env={**os.environ, "REDIS_URL": "redis://127.0.0.1:1/0"})
    try:
        async with httpx.AsyncClient(base_url="http://127.0.0.1:18050", trust_env=False, timeout=30) as c:
            for _ in range(100):
                try:
                    await c.get("/health")
                    break
                except httpx.HTTPError:
                    await asyncio.sleep(0.1)
            key = (await c.post("/api/eval/team", json={"rpm": 2})).json()["api_key"]
            t = time.time()
            codes = [(await c.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": f"hi {i}"}]}, headers={"Authorization": f"Bearer {key}"})).status_code for i in range(3)]
            assert codes == [200, 200, 429] and time.time() - t < 10
            await asyncio.sleep(0.7)
            m = dict(x.split() for x in (await c.get("/metrics")).text.splitlines())
            assert int(m["nexus_trace_events_dropped"]) >= 2 and (await c.get("/ready")).json()["status"] == "degraded"
    finally:
        p.terminate()
        p.wait(10)
