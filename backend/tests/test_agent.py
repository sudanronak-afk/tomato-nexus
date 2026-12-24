import json
import uuid
from decimal import Decimal

import httpx
import psycopg_compat as pg
import pytest
from conftest import AGT

from nexus.agent.tools import Tools


@pytest.fixture
async def agent(api):
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{AGT}/api/agent", timeout=30, trust_env=False) as c:
        yield c


async def start(agent) -> str:
    return (await agent.post("/sessions")).json()["id"]


async def say(agent, sid, content, **kw) -> list[dict]:
    r = await agent.post(f"/sessions/{sid}/messages", json={"content": content, **kw})
    assert r.status_code == 200, r.text
    return [json.loads(x[6:]) for x in r.text.split("\n\n") if x]


async def press(agent, sid, c, accept=True, token=None) -> list[dict]:
    r = await agent.post(f"/sessions/{sid}/confirm", json={"confirmation_id": c["id"], "token": token or c["token"], "accept": accept})
    return [json.loads(x[6:]) for x in r.text.split("\n\n") if x]


def of(evs, kind):
    return [e for e in evs if e["type"] == kind]


async def test_end_to_end_refund_with_confirmation(agent, api):
    sid = await start(agent)
    evs = await say(agent, sid, "PLAN:initiate_refund:ORD-1001 my phone is 9876543210")
    assert of(evs, "tool")[0]["result"]["status"] == "confirmation_required"
    c = of(evs, "confirmation")[0]
    assert c["amount_inr"] == 4499.1
    assert not pg.query("SELECT 1 FROM refunds WHERE session_id = %s", sid)
    # Neither the token nor the phone number reached a provider, the history or a trace.
    seen, doc = str(await api.seen()), (await agent.get(f"/sessions/{sid}")).text
    assert "[PHONE_1]" in seen
    assert not any(x in blob for x in (c["token"], "9876543210") for blob in (seen, doc))
    done = await press(agent, sid, c)
    assert of(done, "tool")[0]["result"]["status"] == "initiated" and of(done, "text")
    assert pg.query("SELECT amount_inr FROM refunds WHERE session_id = %s", sid)[0]["amount_inr"] == Decimal("4499.10")
    # Replay does nothing.
    assert of(await press(agent, sid, c), "error")
    assert len(pg.query("SELECT 1 FROM refunds WHERE session_id = %s", sid)) == 1
    again = await say(agent, sid, "PLAN:check_refund_eligibility:ORD-1001")
    assert of(again, "tool")[0]["result"]["reason"] == "already_refunded"


async def test_wrong_token_decline_and_foreign_session(agent):
    sid, other = await start(agent), await start(agent)
    c = of(await say(agent, sid, "PLAN:initiate_refund:ORD-1003"), "confirmation")[0]
    assert of(await press(agent, sid, c, token="guess"), "error")
    assert of(await press(agent, other, c), "error")
    assert of(await press(agent, sid, c, accept=False), "tool")[0]["result"]["status"] == "declined_by_customer"
    assert of(await press(agent, sid, c), "error")
    assert not pg.query("SELECT 1 FROM refunds WHERE session_id IN (%s, %s)", sid, other)


@pytest.mark.parametrize(("order", "expected"), [("ORD-1002", "window_expired"), ("ORD-1004", "already_refunded"), ("ORD-1006", "manual_review"), ("ORD-1007", "not_delivered"), ("ORD-1008", "non_refundable")])
async def test_ineligible_orders_never_reach_confirmation(agent, order, expected):
    evs = await say(agent, await start(agent), f"PLAN:initiate_refund:{order}")
    assert of(evs, "tool")[0]["result"]["reason"] == expected and not of(evs, "confirmation")


@pytest.mark.parametrize("order", ["ORD-2001", "ORD-9999"])
async def test_other_customers_orders_look_like_missing_orders(agent, order):
    evs = await say(agent, await start(agent), f"PLAN:get_order_details:{order}")
    assert of(evs, "tool")[0]["result"]["error"] == "order_not_found"


async def test_amounts_and_forged_arguments(stack):
    t = Tools(uuid.uuid4(), "CUST-1")
    assert (await t.calculate_refund_amount("ORD-1005"))["refund_inr"] == 1140  # 2 of 4 towels, 5% fee
    assert (await t.calculate_refund_amount("ORD-1003"))["refund_inr"] == 3200  # damaged, no fee
    assert (await t.call("initiate_refund", {"order_id": "ORD-1001", "amount": "99999"}))["error"] == "invalid_arguments"
    assert (await t.call("_order", {}))["error"] == "unknown_tool"


async def test_agent_survives_provider_failure_and_groups_traces(agent, api):
    sid = await start(agent)
    evs = await say(agent, sid, "PLAN:get_order_details:ORD-1001", chaos="gemini")
    calls = of(evs, "call")
    assert len(calls) == 2 and all(c["provider"] == "groq" and c["chaos"] for c in calls) and evs[-1]["type"] == "done"
    for c in calls:
        assert (await api.trace(c["request_id"]))["parent_id"] == sid
    doc = (await agent.get(f"/sessions/{sid}")).json()
    assert [m["role"] for m in doc["messages"]] == ["user", "assistant", "tool", "assistant"] and doc["llm_calls"][0]["prompt_name"] == "refund_resolution"


async def test_agent_has_no_provider_access():
    import pathlib

    src = "".join(p.read_text() for p in pathlib.Path("nexus/agent").glob("*.py"))
    assert "providers" not in src.replace("provider quotas", "") and "gemini_api_key" not in src and "groq_api_key" not in src
