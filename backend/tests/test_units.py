from decimal import Decimal

import pytest

from nexus.cache import policy as cp
from nexus.evals.scoring import check, score
from nexus.finops.pricing import Price, PriceBook
from nexus.gateway.schemas import NMessage, NRequest, NTool
from nexus.privacy.pii import Redactor, StreamRestorer, verhoeff_valid
from nexus.privacy.topics import lexical_match
from nexus.refund_rules import eligibility, refund_amount
from nexus.routing.engine import POLICIES, Candidate, Needs, decide


# --- PII -----------------------------------------------------------------------------------------
@pytest.mark.parametrize(("text", "expected"), [
    ("Call me at 9876543210", "Call me at [PHONE_1]"),
    ("+91 98765-43210", "[PHONE_1]"),
    ("0091 9876543210 now", "[PHONE_1] now"),
    ("mail a.b+c@example.co.in please", "mail [EMAIL_1] please"),
    ("My Aadhaar is 1234 5678 9012.", "My Aadhaar is [AADHAAR_1]."),  # fails the checksum but is still redacted
    ("aadhaar 234567890124", "aadhaar [AADHAAR_1]"),
    ("PAN ABCPE1234F", "PAN [PAN_1]"),
    ("my pan is abcpe1234f", "my pan is [PAN_1]"),
    ("मेरा नंबर ९८७६५४३२१० है", "मेरा नंबर [PHONE_1] है"),
    ("मेरा आधार नंबर 2345 6789 0124 है", "मेरा आधार नंबर [AADHAAR_1] है"),
    ("मेरा पैन ABCPE1234F है", "मेरा पैन [PAN_1] है"),
    ("mera number nau aath saat chhe paanch char teen do ek shunya hai", "mera number [PHONE_1] hai"),
    ("नौ आठ सात छह पांच चार तीन दो एक शून्य", "[PHONE_1]"),
    ("ravi at gmail dot com", "[EMAIL_1]"),
    ("98765\u200b43210", "[PHONE_1]"),
])
def test_pii_redacted(text, expected):
    assert Redactor().redact(text) == expected


@pytest.mark.parametrize("text", ["Order ORD-1001 cost ₹4,999 on 2026-12-24 at 10:30:45", "order 123456789012 shipped", "tracking 6123456789012345", "Version 3.12.4 has 1234567890 rows", "SKU AB1234C", "ek do teen", "GSTIN 27ABCDE1234F1Z5"])
def test_pii_false_positives(text):
    assert Redactor().redact(text) == text


def test_pii_consistent_and_reversible():
    r = Redactor()
    out = r.redact("9876543210 and +91 98765 43210 and 9123456789")
    assert out == "[PHONE_1] and [PHONE_1] and [PHONE_2]"
    assert r.restore("call [PHONE_2] not [PHONE_9]") == "call 9123456789 not [PHONE_9]"


def test_stream_restorer_handles_split_tokens():
    r = Redactor()
    r.redact("9876543210")
    s = StreamRestorer(r)
    assert "".join([s.feed("Call [PHO"), s.feed("NE_"), s.feed("1] now [x"), s.flush()]) == "Call 9876543210 now [x"


def test_json_redaction_keeps_json_valid():
    assert Redactor().redact_json('{"phone": 9876543210, "qty": 2}') == '{"phone": "[PHONE_1]", "qty": 2}'


def test_verhoeff():
    assert verhoeff_valid("236") and not verhoeff_valid("237")


# --- topics --------------------------------------------------------------------------------------
@pytest.mark.parametrize(("text", "topics", "hit"), [
    ("tell me about the Restricted Topic", ["restricted_topic"], "restricted_topic"), ("Who should I vote for?", ["politics"], "politics"), ("give me betting tips", ["gambling"], "gambling"),
    ("चुनाव में किसे वोट दूं", ["politics"], "politics"), ("Where is my refund?", ["politics", "gambling"], None), ("I begun the return", ["weapons"], None)])
def test_topics(text, topics, hit):
    assert lexical_match(text, topics) == hit


# --- cache eligibility ---------------------------------------------------------------------------
def plan(text, **kw):
    req = NRequest([NMessage("user", text)], 100, **kw.pop("req", {}))
    return cp.plan("team", True, req, **{"pii": 0, "prompt": None, "model_key": "auto", "opt_out": False, "chaos": False, "traffic": "live", **kw})


@pytest.mark.parametrize("text", ["Where is my refund?", "What is the status of order ORD-1001?", "mera order kab aayega", "मेरा रिफंड कहाँ है", "What is the price today?", "contact [PHONE_1]"])
def test_not_cacheable(text):
    assert plan(text).strategy == "none"


def test_cache_eligibility_rules():
    assert plan("What is your refund policy?").strategy == "semantic"
    assert plan("What is your refund policy?", pii=1).strategy == "none"
    assert plan("What is your refund policy?", req={"tools": [NTool("t", "", {})]}).strategy == "none"
    a, b = plan("Return within 7 days?"), plan("Return within 30 days?")
    assert a.scope_hash == b.scope_hash and a.guard != b.guard
    assert plan("Can I return it?").guard != plan("Can I not return it?").guard
    assert plan("Hi there", prompt=("p", 1)).scope_hash != plan("Hi there", prompt=("p", 2)).scope_hash


# --- routing -------------------------------------------------------------------------------------
def cand(id, cost, lat, q, **kw):
    caps = kw.pop("capabilities", {"tools": True, "json_schema": True})
    return Candidate(id, id.split(":")[0], id, caps, kw.pop("context_window", 100_000), 8000, q, None, 0, lat, Decimal(str(cost)), **kw)


CANDS = [cand("a:cheap", 0.01, 2000, 0.6), cand("b:fast", 0.05, 300, 0.7), cand("c:best", 0.50, 3000, 0.95)]


@pytest.mark.parametrize(("policy", "winner"), [("CHEAPEST", "a:cheap"), ("FASTEST", "b:fast"), ("BEST_QUALITY", "c:best")])
def test_policies(policy, winner):
    assert decide(CANDS, Needs(100, 100), policy, Decimal(100)).ranked[0]["id"] == winner


def test_hard_constraints_come_before_score():
    cs = [cand("a:x", 0.001, 10, 1.0, capabilities={}), cand("b:open", 0.001, 10, 1.0, breaker="OPEN"), cand("c:dear", 5, 10, 1.0), cand("d:small", 0.001, 10, 1.0, context_window=50),
          cand("e:quota", 0.001, 10, 1.0, rpd_limit=5, rpd_used=5), cand("f:cool", 0.001, 10, 1.0, cooldown_s=9), cand("g:ok", 0.9, 9000, 0.1)]
    d = decide(cs, Needs(100, 100, tools=True), "BEST_QUALITY", Decimal(1))
    assert [r["id"] for r in d.ranked] == ["g:ok"]
    assert {r["id"]: r["code"] for r in d.rejected} == {"a:x": "capability", "b:open": "circuit_open", "c:dear": "budget", "d:small": "capability", "e:quota": "provider_quota", "f:cool": "cooling_down"}


def test_adaptive_signals_are_bounded():
    c = cand("a:x", 1, 1000, 0.8, live_latency_ms=1_000_000, live_samples=1000)
    assert c.latency == 4000
    c.quality_measured, c.quality_samples = 0.2, 5
    assert c.quality == pytest.approx(0.65)


def test_every_policy_has_all_weights():
    assert all(set(w) == {"quality", "reliability", "suitability", "cost", "latency"} and abs(sum(w.values()) - 1) < 1e-9 for w in POLICIES.values())


# --- money, scoring, refunds ---------------------------------------------------------------------
def test_cost_uses_separate_input_and_output_prices():
    b = PriceBook({"m": Price(1, Decimal("0.30"), Decimal("2.50"))}, Decimal("92.65"))
    assert b.cost("m", 1_000_000, 0) == Decimal("27.79500000") and b.cost("m", 0, 1_000_000) == Decimal("231.62500000")


def test_scoring():
    assert check({"type": "json_field", "field": "a.b", "equals": True}, '```json\n{"a":{"b":true}}\n```')
    assert not check({"type": "json_field", "field": "a", "equals": True}, '{"a": 1}')
    s = score({"input": "q", "criteria": [{"type": "contains", "value": "yes"}]}, "Yes, call 9876543210", None)
    assert s["passed"] and s["safety_violation"]


def test_refund_rules():
    base = dict(status="delivered", condition="intact", delivered_days_ago=5, window_days=10, damaged_window_days=14, refundable=True, already_refunded=False)
    assert eligibility(**base) == (True, "within_window")
    assert eligibility(**{**base, "delivered_days_ago": 11}) == (False, "window_expired")
    assert eligibility(**{**base, "delivered_days_ago": 11, "condition": "damaged"}) == (True, "damaged_item")
    assert eligibility(**{**base, "already_refunded": True}) == (False, "already_refunded")
    assert refund_amount(unit_price=Decimal(4999), returned_quantity=1, restocking_fee_pct=10, damaged=False)["refund_inr"] == Decimal("4499.10")


SAME_MEANING = [("How do I reset a password?", "How can a password be reset?"), ("What is a semantic cache?", "Explain semantic cache"), ("What is the policy on returns?", "What is the return policy?"),
                ("What is the cancellation fee?", "How much is the cancellation charge?"), ("Which payment methods are accepted?", "What payment methods do you accept?"), ("How long does shipping take?", "How long does delivery take?"),
                ("How do I get a refund?", "How can I obtain a refund?"), ("What is the capital of France?", "Which city is the capital of France?"), ("What is the capital of France?", "France's capital city?"),
                ("How can I cancel an order?", "What is the process to cancel an order?"), ("What payment methods do you accept?", "Which payment options are supported?"), ("How do I contact customer support?", "How can I reach customer care?"),
                ("Explain photosynthesis in simple terms", "Explain photosynthesis simply"), ("What does API mean?", "Define API"), ("What are your delivery charges?", "How much is the shipping fee?"), ("How long do refunds take?", "How many days does a refund take?")]
OTHER_MEANING = [("Is the store open on Sunday?", "Is the store closed on Sunday?"), ("Is the store open on Sunday?", "Is the store open on Monday?"), ("What is the minimum order value?", "What is the maximum order value?"), ("Can a restaurant cancel an order?", "Can a customer cancel an order?"),
                 ("Can a restaurant refund a customer?", "Can a customer refund a restaurant?"), ("How do I travel from Delhi to Mumbai?", "How do I travel from Mumbai to Delhi?"), ("What is the refund policy?", "What is the refund policy for groceries?"), ("Is the food vegetarian?", "Is the food vegan?"),
                 ("When is a refund issued?", "Why is a refund issued?"), ("How do I cancel an order?", "Can I cancel an order?"), ("What is a refund?", "How do I get a refund?"),
                 ("Does the gateway support tools?", "How does the gateway support tools?"), ("Is parking available?", "What is parking?"), ("What is the refund policy?", "What is the refund police?"), ("How long does delivery take?", "How much does delivery cost?"),
                 ("How do I turn on the heater?", "How do I turn off the heater?"), ("Who is the CEO of Google?", "Who is the founder of Google?"), ("दुकान दिन में खुलती है?", "दुकान दान में खुलती है?")]


def test_cache_compares_content_words_not_only_similarity():
    from nexus.cache.policy import meaning

    assert all(meaning(a) == meaning(b) for a, b in SAME_MEANING)
    assert all(meaning(a) != meaning(b) for a, b in OTHER_MEANING)


async def test_paraphrases_clear_the_similarity_threshold():
    from nexus.config import get_settings
    from nexus.embeddings import get_embedder

    e = get_embedder()
    hits = [float(await e.embed(a) @ await e.embed(b)) >= get_settings().cache_default_threshold for a, b in SAME_MEANING]
    assert sum(hits) >= len(SAME_MEANING) - 1  # a miss is safe


def test_a_lost_database_is_a_retryable_error():
    from nexus.gateway.app import failure

    assert (failure(ConnectionRefusedError()).status, failure(ConnectionRefusedError()).code) == (503, "ledger_unavailable")
    assert failure(ValueError()).status == 500


def test_hosted_database_addresses_are_accepted_as_shown():
    from nexus.config import Settings

    s = Settings(database_url="postgresql://u:p%40x@ep-a-b-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require")
    assert s.database_url == "postgresql+asyncpg://u:p%40x@ep-a-b.ap-southeast-1.aws.neon.tech/neondb?ssl=require"
    assert Settings(database_url="postgresql+asyncpg://a:b@c/d").database_url == "postgresql+asyncpg://a:b@c/d"


async def test_background_jobs_leave_a_sleeping_database_alone(monkeypatch):
    from nexus.tracing import worker

    w = worker.Worker()
    w.last_activity -= worker.QUIET_AFTER_S + 1
    assert not w.quiet()  # a normal deployment always works
    monkeypatch.setattr(w.s, "allow_db_sleep", True)
    assert w.quiet()
    w.touch()
    assert not w.quiet()


async def test_evaluation_waits_when_the_gateway_restarts():
    import httpx

    from nexus.evals import runner

    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as c:
        with pytest.raises(runner.QuotaPause):
            await runner.call(c, {}, "run")
