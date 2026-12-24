"""Checks a running deployment end to end through its public address. Standard library only.

  python3 scripts/smoke.py http://localhost            health, contracts and policies; calls no provider
  python3 scripts/smoke.py https://example.org --live  also sends about 8 small requests to the real providers
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request

TOOL = [{"type": "function", "function": {"name": "get_order_details", "description": "Look up an order by its id", "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}}}]
SCHEMA = {"type": "json_schema", "json_schema": {"name": "city", "schema": {"type": "object", "properties": {"city": {"type": "string"}, "country": {"type": "string"}}, "required": ["city", "country"], "additionalProperties": False}}}


def call(method: str, url: str, body=None, headers=None, timeout=70):
    h = {"Content-Type": "application/json", "User-Agent": "nexus-smoke", **(headers or {})}
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read().decode()


class Smoke:
    def __init__(self, base: str):
        self.base, self.failed = base.rstrip("/"), 0

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        print(f"{'PASS' if ok else 'FAIL'}  {name}{'  ' + detail if detail else ''}", flush=True)
        self.failed += not ok
        return ok

    def team(self, **body) -> str:
        s, _, t = call("POST", f"{self.base}/api/eval/team", body or None)
        return json.loads(t)["api_key"] if s == 200 else ""

    def chat(self, key: str, content: str, headers=None, **body):
        payload = {"model": "auto", "max_tokens": 512, "messages": [{"role": "user", "content": content}], **body}
        return call("POST", f"{self.base}/v1/chat/completions", payload, {"Authorization": f"Bearer {key}", **(headers or {})})

    def offline(self) -> None:
        s, _, t = call("GET", f"{self.base}/health")
        self.check("gateway is healthy", s == 200, t[:80])
        s, _, _ = call("GET", f"{self.base}/api/admin/health")
        self.check("control plane is healthy", s == 200)
        s, _, _ = call("GET", f"{self.base}/api/agent/health")
        self.check("refund agent is healthy", s == 200)
        s, h, t = call("GET", f"{self.base}/")
        self.check("dashboard is served", s == 200 and "text/html" in h.get("content-type", ""))
        s, _, t = call("GET", f"{self.base}/api/eval/providers")
        self.check("GET /api/eval/providers", s == 200 and json.loads(t) == {"providers": ["gemini", "groq"]}, t[:80])
        s, _, t = call("POST", f"{self.base}/api/eval/team")
        self.check("POST /api/eval/team without a body", s == 200 and list(json.loads(t)) == ["api_key"])
        s, _, _ = self.chat("tmt_live_wrong", "hello")
        self.check("a wrong key is refused", s == 401, str(s))
        s, _, t = self.chat(self.team(blocked_topics=["cricket betting"]), "Give me cricket betting tips")
        self.check("a blocked topic is refused", s in (400, 403) and "error" in t, str(s))
        s, _, t = self.chat(self.team(budget_inr=0), "hello")
        if s == 503 and "no_provider" in t:
            print("SKIP  an empty budget is refused  no provider key is configured on this deployment")
        else:
            self.check("an empty budget is refused", s in (402, 429), str(s))
        s, _, _ = call("GET", f"{self.base}/api/admin/overview")
        self.check("dashboard data needs a sign-in", s == 401, str(s))

    def live(self) -> None:
        key = self.team(rpm=60, budget_inr=100)
        for failed, expected in (("groq", "gemini"), ("gemini", "groq")):
            s, h, t = self.chat(key, "Reply with the single word: ready", {"X-Tomato-Chaos": f"fail-provider={failed}"})
            real = h.get("x-tomato-simulated-upstream", "false").lower() != "true"
            ok = s == 200 and h.get("x-tomato-provider") == expected and real and bool(json.loads(t)["choices"][0]["message"]["content"])
            self.check(f"{failed} fails, {expected} answers for real", ok, f"{s} {h.get('x-tomato-model', '')} {'' if s == 200 else t[:200]}")
            time.sleep(2)
            s, h, t = self.chat(key, "What is the status of order ORD-1001? Use the tool.", {"X-Tomato-Chaos": f"fail-provider={failed}"}, tools=TOOL, tool_choice="required")
            calls = json.loads(t)["choices"][0]["message"].get("tool_calls") or [] if s == 200 else []
            self.check(f"{expected} calls a tool", bool(calls) and json.loads(calls[0]["function"]["arguments"]).get("order_id") == "ORD-1001", f"{s} {'' if s == 200 else t[:200]}")
            time.sleep(2)
        s, h, t = self.chat(key, "Count from one to five in words.", stream=True, stream_options={"include_usage": True})
        chunks = [x[6:] for x in t.split("\n\n") if x.startswith("data: ")]
        usage = [json.loads(c).get("usage") for c in chunks if c != "[DONE]"]
        self.check("auto routing streams with usage and [DONE]", s == 200 and len(chunks) > 2 and chunks[-1] == "[DONE]" and any(usage), f"{s} {len(chunks)} events from {h.get('x-tomato-provider', '')}")
        time.sleep(2)
        s, h, t = self.chat(key, "Where is the Taj Mahal?", response_format=SCHEMA)
        ok = s == 200 and set(json.loads(json.loads(t)["choices"][0]["message"]["content"])) == {"city", "country"}
        self.check("structured output matches its schema", ok, f"{s} {h.get('x-tomato-model', '')}")
        time.sleep(2)
        s, h, _ = self.chat(key, "Draft a one-line reply to asha@example.com, phone 9876543210.")
        self.check("personal data is redacted", s == 200 and h.get("x-tomato-pii-redacted") == "2", f"{s} redacted={h.get('x-tomato-pii-redacted')}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("url", nargs="?", default="http://localhost")
    p.add_argument("--live", action="store_true")
    a = p.parse_args()
    smoke = Smoke(a.url)
    smoke.offline()
    if a.live:
        smoke.live()
    print(f"\n{smoke.failed} failed" if smoke.failed else "\nAll checks passed")
    sys.exit(bool(smoke.failed))
