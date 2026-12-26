"""Explicit cache eligibility. Similarity alone never decides whether an answer may be reused."""
import hashlib
import json
import re
from dataclasses import dataclass

from ..gateway.schemas import NRequest

PERSONAL = re.compile(
    r"\b(my|mine|our|i|i'm|i've|me|mera|meri|mere|mujhe|hamara|hamari)\b.{0,60}\b(order|refund|account|payment|parcel|package|delivery|invoice|subscription|"
    r"wallet|balance|card|ticket|booking|address|name|paisa|paise|complaint)\b|\b(order|refund|ticket|invoice|booking|transaction|txn|awb|tracking)\s*(id|no\.?|number|#)|"
    r"\bORD[-\s]?\d+|मेरा|मेरी|मेरे|मुझे", re.I | re.S)
TIME_SENSITIVE = re.compile(r"\b(today|tonight|now|right now|currently|latest|yesterday|tomorrow|this (?:week|month|year)|live score|aaj|abhi)\b", re.I)
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
NEGATION = re.compile(r"\b(not|no|never|without|except|cannot|can't|don't|doesn't|won't|isn't|aren't|nahi|नहीं|मत|बिना)\b", re.I)
PLACEHOLDER = re.compile(r"\[(?:PHONE|EMAIL|AADHAAR|PAN)_\d+\]")
MAX_QUERY = 2000
WORD = re.compile(r"(?:[^\W\d_]|[\u0900-\u0963])+")  # includes Hindi vowel signs, which \w leaves out
FILLER = frozenset("a an the is are was were be do does did can could should would will may i we you it its this that these those your our of for in on at with about and or if then what which "
                   "there any some please tell me explain describe define give show know want need get obtain have has much many ka ki ke hai kya kaise".split())
DIRECTION = frozenset("from to by than before after over under into between".split())
SYNONYMS = {"charge": "fee", "cost": "fee", "price": "fee", "shipp": "deliver", "shipment": "deliver", "delivery": "deliver", "broken": "damag", "cancellation": "cancel",
            "option": "method", "mode": "method", "supported": "accept"}
# Phrases that are worded differently but ask the same thing. Applied in order, before words are compared.
PHRASES = [(re.compile(p), r) for p, r in (
    (r"[\u2018\u2019]", "'"), (r"'s\b", ""),
    (r"\bcustomer (?:support|care|service)\b", "helpdesk"), (r"\b(?:reach|get in touch with)\b(?= (?:the |your )?helpdesk)", "contact"),
    (r"\b(?:i )?(?:forgot|have forgotten) my password\b", "password"), (r"\bcapital city\b|\bcity is the capital\b", "capital"), (r"\bin (?:simple|easy) (?:terms|words|language)\b|\bsimply\b", "simple"),
    (r"\bwhat does (.{1,60}?) mean\b|\bmeaning of\b", r"\1"),
    (r"\bhow (?:long|many days|much time) (?:does|do|will|would) (.{1,80}?) take\b", r"xduration \1"),
    (r"\b(?:how (?:do|can|could|should|would) (?:i|we|you|one|a|an|the)|how to|(?:process|steps|procedure|way) (?:to|for|of))\b", "xhowto"),
    (r"\bhow (?=much|many|is|are)", ""))]


@dataclass
class CachePlan:
    strategy: str  # semantic | exact | none
    reason: str
    query: str = ""
    scope_hash: str = ""
    query_hash: str = ""
    guard: str = ""


def _sha(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _stem(w: str) -> str:
    if w.endswith("ies") and len(w) > 5:
        return w[:-3] + "y"
    for end in ("ing", "es", "ed", "s", "e"):
        if w.endswith(end) and len(w) - len(end) >= 3:
            w = w[: -len(end)]
            break
    return w


_SYN = {_stem(k): v for k, v in SYNONYMS.items()} | SYNONYMS


def meaning(q: str) -> str:
    """The content words of a question. Embeddings rate "open on Sunday" and "closed on Sunday" at 0.94, so an answer is
    reused only when these words match too. Similar questions may differ in filler, inflection and listed synonyms."""
    q = q.casefold()
    for pattern, r in PHRASES:
        q = pattern.sub(r, q)
    words = list(dict.fromkeys(WORD.findall(q)))
    out = [_SYN.get(_stem(w), _stem(w)) for w in words if w not in FILLER and w not in DIRECTION]
    directed = [w for w in words if w in DIRECTION]
    intent = [w for w in out if w in ("xhowto", "xduration")]  # "how do I cancel" is not "can I cancel"
    out = [w for w in out if w not in intent]
    # Order carries meaning once there are three content words or a direction: "from Delhi to Mumbai" is not the reverse.
    return " ".join((sorted(out) if len(out) <= 2 and not directed else out + ["~", *directed]) + intent)


def plan(team_id, enabled: bool, r: NRequest, *, pii: int, prompt: tuple | None, model_key: str, opt_out: bool, chaos: bool, traffic: str) -> CachePlan:
    def no(reason: str) -> CachePlan:
        return CachePlan("none", reason)

    if not enabled:
        return no("caching is disabled for this team")
    if opt_out:
        return no("client opted out")
    if traffic != "live":
        return no(f"{traffic} traffic is never cached")
    if chaos:
        return no("chaos test")
    if pii or any(PLACEHOLDER.search(m.text) for m in r.messages):
        return no("request contained personal data")
    if r.tools or any(m.calls or m.role == "tool" for m in r.messages):
        return no("tool use is dynamic")
    if any(m.images for m in r.messages):
        return no("images are not cached")
    if not r.messages or r.messages[-1].role != "user":
        return no("last message is not from the user")
    q = " ".join(r.messages[-1].text.split())
    if not q or len(q) > MAX_QUERY:
        return no("query is empty or too long")
    # Checked over the whole user side: context such as "my order" makes a later generic question personal.
    user_text = "\n".join(m.text for m in r.messages if m.role == "user")
    if PERSONAL.search(user_text):
        return no("personalised request")
    if TIME_SENSITIVE.search(user_text):
        return no("time-sensitive request")
    if (r.temperature or 0) > 1.0:
        return no("high-temperature sampling")
    context = [(m.role, m.text) for m in r.messages[:-1]]
    scope = _sha(str(team_id), prompt, context, model_key, r.temperature, r.top_p, r.seed, r.stop, r.max_tokens, r.json_mode, r.json_schema, r.reasoning_effort)
    # Numbers and negations change the meaning while barely moving the embedding, so they must match exactly. So must the content words.
    guard = "|".join(sorted(NUMBER.findall(q))) + "#" + "|".join(sorted(w.lower() for w in NEGATION.findall(q))) + "#" + _sha(meaning(q))[:32]
    strategy = "semantic" if all(m.role == "system" for m in r.messages[:-1]) else "exact"  # follow-up questions depend on context: exact only
    return CachePlan(strategy, "eligible", q, scope, _sha(q.casefold().rstrip(" ?.!")), guard if len(guard) <= 200 else _sha(guard))


def storable(text: str, finish: str, calls: list) -> bool:
    # "length" is safe to reuse: the token limit is part of the scope, so the same limit would cut the answer again.
    return bool(text.strip()) and finish in ("stop", "length") and not calls and not PLACEHOLDER.search(text)
