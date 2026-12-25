"""Checks a running deployment end to end through its public address. Standard library only.

  python3 scripts/smoke.py http://localhost            health, contracts and policies; calls no provider
  python3 scripts/smoke.py https://example.org --live  also sends about 15 small requests to the real providers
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

    def agent(self) -> None:
        """A whole refund on sample data. The refund counts only inside this conversation."""
        def events(path: str, body: dict) -> list[dict]:
            s, _, t = call("POST", f"{self.base}/api/agent/sessions/{sid}/{path}", body, timeout=120)
            return [json.loads(x[6:]) for x in t.split("\n\n") if x.startswith("data: ")] if s == 200 else [{"type": "error", "message": f"{s} {t[:150]}"}]

        sid = json.loads(call("POST", f"{self.base}/api/agent/sessions")[2])["id"]
        evs = events("messages", {"content": "Please refund order ORD-1001. I have decided, go ahead."})
        ask = next((e for e in evs if e["type"] == "confirmation"), None)
        for _ in range(2):  # a real model may answer with the amount first and wait for a yes
            if ask or any(e["type"] == "error" for e in evs):
                break
            time.sleep(4)
            evs += events("messages", {"content": "Yes, please go ahead with the refund."})
            ask = next((e for e in evs if e["type"] == "confirmation"), None)
        used = [e["name"] for e in evs if e["type"] == "tool"]
        errors = [e["message"] for e in evs if e["type"] == "error"]
        if not self.check("the agent checks the order and asks for confirmation", bool(ask), f"tools: {', '.join(used)} {errors or ''}"):
            return
        self.check("the amount comes from the rules", ask["amount_inr"] == 4499.1, str(ask["amount_inr"]))
        time.sleep(4)
        done = events("confirm", {"confirmation_id": ask["id"], "token": ask["token"], "accept": True})
        self.check("the refund starts only after confirmation", any(e["type"] == "tool" and e["result"].get("status") == "initiated" for e in done))
        models = {e["model"] for e in evs + done if e["type"] == "call"}
        self.check("every agent call was answered for real", bool(models) and not any(e.get("simulated") for e in evs + done), ", ".join(sorted(map(str, models))))

    def dashboard(self) -> None:
        """Signs in to the read-only demo and checks that the numbers come from the traffic above."""
        s, h, _ = call("POST", f"{self.base}/api/admin/demo", {}, {"X-Requested-With": "nexus"})
        cookie = {"Cookie": h.get("set-cookie", "").split(";")[0]}
        for _ in range(10):
            s, _, t = call("GET", f"{self.base}/api/admin/overview", None, cookie)
            if s == 200 and json.loads(t)["totals"]["requests"]:
                break
            time.sleep(1)
        totals = json.loads(t).get("totals", {}) if s == 200 else {}
        self.check("the dashboard shows stored traffic", bool(totals.get("requests")), json.dumps({k: totals.get(k) for k in ("requests", "simulated", "fallbacks", "p50_ms", "overhead_p95_ms", "cost_inr")}))
        s, _, _ = call("POST", f"{self.base}/api/admin/teams", {"name": "x"}, {**cookie, "X-Requested-With": "nexus"})
        self.check("demo visitors cannot change anything", s == 403, str(s))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("url", nargs="?", default="http://localhost")
    p.add_argument("--live", action="store_true")
    a = p.parse_args()
    smoke = Smoke(a.url)
    smoke.offline()
    if a.live:
        smoke.live()
        smoke.agent()
        smoke.dashboard()
    print(f"\n{smoke.failed} failed" if smoke.failed else "\nAll checks passed")
    sys.exit(bool(smoke.failed))
