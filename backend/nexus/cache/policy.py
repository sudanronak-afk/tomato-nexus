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
    # Numbers and negations change the meaning while barely moving the embedding, so they must match exactly.
    guard = "|".join(sorted(NUMBER.findall(q))) + "#" + "|".join(sorted(w.lower() for w in NEGATION.findall(q)))
    strategy = "semantic" if all(m.role == "system" for m in r.messages[:-1]) else "exact"  # follow-up questions depend on context: exact only
    return CachePlan(strategy, "eligible", q, scope, _sha(q.casefold().rstrip(" ?.!")), guard[:200])


def storable(text: str, finish: str, calls: list) -> bool:
    return bool(text.strip()) and finish == "stop" and not calls and not PLACEHOLDER.search(text)
