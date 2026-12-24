# ruff: noqa: ASYNC230, ASYNC240
"""Closed-loop load test: N clients, each opening the next stream as soon as the last one ends.

Gateway overhead is measured by the gateway itself (total time minus time spent waiting for a provider) and read back
from the traces, so the client's own scheduling delay does not distort it. By default the script refuses to run unless
the providers are simulated, because 50 live streams would exhaust the free quota in seconds.

  python scripts/loadtest.py --concurrency 50 --seconds 40 --out docs/benchmarks/run.json
"""
import argparse
import asyncio
import json
import os
import platform
import random
import statistics
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from nexus.config import get_settings  # noqa: E402
from nexus.db import dispose, session  # noqa: E402

MIX = [  # share, kind; every text is unique unless the kind says otherwise
    (0.60, "chat"), (0.15, "pii"), (0.10, "faq"), (0.10, "tools"), (0.05, "schema"),
]
TOOL = [{"type": "function", "function": {"name": "lookup_order", "description": "Look up an order", "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}}}}]
SCHEMA = {"type": "json_schema", "json_schema": {"name": "r", "schema": {"type": "object", "properties": {"eligible": {"type": "boolean"}}, "required": ["eligible"]}}}


def body(kind: str, n: int) -> dict:
    b: dict = {"model": "auto", "stream": True, "max_tokens": 256}
    t = {"chat": f"Write one line about topic number {n}", "pii": f"Reply to asha{n}@example.com, phone 98765{n % 100000:05d}", "faq": "What is your general policy on returns?", "tools": f"TOOL order {n}", "schema": f"JSON result {n}"}[kind]
    b["messages"] = [{"role": "system", "content": "You are a helpful assistant."}, {"role": "user", "content": t}]
    if kind == "tools":
        b["tools"] = TOOL
    if kind == "schema":
        b["response_format"] = SCHEMA
    return b


def pct(v: list[float], p: float) -> float | None:
    return round(sorted(v)[min(len(v) - 1, int(len(v) * p))], 2) if v else None


async def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("--concurrency", type=int, default=50)
    a.add_argument("--seconds", type=int, default=40)
    a.add_argument("--warmup", type=int, default=5)
    a.add_argument("--think", type=float, default=0.0, help="pause between a client's requests, in seconds")
    a.add_argument("--out")
    a.add_argument("--note", default="")
    a.add_argument("--region", default="not a cloud region")
    a.add_argument("--live", action="store_true", help="allow real providers; uses quota")
    o = a.parse_args()
    s = get_settings()
    simulated = all(s.simulated_upstreams.values())
    if not simulated and not o.live:
        sys.exit("Providers are real. Point GEMINI_BASE_URL and GROQ_BASE_URL at scripts/fake_upstream.py, or pass --live.")
    control = os.getenv("CONTROL_URL", "http://127.0.0.1:8001")
    async with httpx.AsyncClient(base_url=control + "/api/admin", headers={"X-Requested-With": "nexus"}, trust_env=False) as c:
        r = (await c.post("/login", json={"email": s.admin_email, "password": s.admin_password})).raise_for_status()
        c.headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in r.cookies.items())  # the cookie is HTTPS-only in production
        t = await c.post("/teams", json={"name": f"Load test {datetime.now(UTC):%H:%M:%S}", "rpm_limit": 100_000, "monthly_budget_inr": 100_000})
        t.raise_for_status()
        team, key = t.json()["id"], t.json()["api_key"]
        if simulated:
            for m in (await c.get("/providers")).json()["models"]:
                await c.patch(f"/providers/{m['id']}", json={"rpm_limit": None, "rpd_limit": None})
    ttft, total, codes, bad, n = [], [], {}, 0, 0
    start = time.perf_counter() + o.warmup
    stop = start + o.seconds
    rnd = random.Random(7)
    async with httpx.AsyncClient(base_url=s.gateway_url, headers={"Authorization": f"Bearer {key}"}, timeout=60, trust_env=False, limits=httpx.Limits(max_connections=o.concurrency)) as c:
        async def client(i: int) -> None:
            nonlocal n, bad
            await asyncio.sleep(i * 0.02)
            while time.perf_counter() < stop:
                n += 1
                b, t0, first, done = body(rnd.choices([k for _, k in MIX], [w for w, _ in MIX])[0], n), time.perf_counter(), None, False
                try:
                    async with c.stream("POST", "/v1/chat/completions", json=b) as r:
                        code = str(r.status_code)
                        async for chunk in r.aiter_bytes():
                            first = first or time.perf_counter()
                            done = done or b"[DONE]" in chunk
                except httpx.HTTPError as e:
                    code = type(e).__name__
                if t0 >= start:
                    codes[code] = codes.get(code, 0) + 1
                    if code == "200" and done and first:
                        ttft.append((first - t0) * 1000)
                        total.append((time.perf_counter() - t0) * 1000)
                    else:
                        bad += 1
                if o.think:
                    await asyncio.sleep(o.think)

        begun = datetime.now(UTC)
        await asyncio.gather(*(client(i) for i in range(o.concurrency)))
    await asyncio.sleep(3)
    async with session() as db:
        rows = (await db.execute(text("SELECT overhead_ms, spans, cache, simulated FROM traces WHERE team_id = CAST(:t AS uuid) AND created_at >= :b AND status = 200"), {"t": team, "b": begun + timedelta(seconds=o.warmup)})).all()
    await dispose()
    stages: dict[str, list[float]] = {}
    for r in rows:
        for sp in r.spans:
            if not sp["name"].startswith("provider"):
                stages.setdefault(sp["name"], []).append(sp["ms"])
    ov = [r.overhead_ms for r in rows]
    cpu = next((x.split(":")[1].strip() for x in open("/proc/cpuinfo") if x.startswith("model name")), platform.processor()) if Path("/proc/cpuinfo").exists() else platform.processor()
    out = {
        "started_at": begun.isoformat(), "note": o.note, "providers": "simulated" if simulated else "live", "simulated_first_token_s": os.getenv("FAKE_FIRST_TOKEN_S"), "simulated_token_gap_s": os.getenv("FAKE_TOKEN_GAP_S"), "hardware": {"cpu": cpu, "cores": os.cpu_count(), "memory_gb": round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)}, "region": o.region,
        "gateway_workers": int(os.getenv("WEB_CONCURRENCY", "1")), "concurrency": o.concurrency, "seconds": o.seconds, "think_s": o.think, "mix": {k: w for w, k in MIX}, "requests": sum(codes.values()), "requests_per_second": round(sum(codes.values()) / o.seconds, 1), "status": codes, "error_rate": round(bad / max(1, sum(codes.values())), 5),
        "client_ttft_ms": {"p50": pct(ttft, .5), "p95": pct(ttft, .95)}, "client_total_ms": {"p50": pct(total, .5), "p95": pct(total, .95)},
        "gateway_overhead_ms": {"samples": len(ov), "mean": round(statistics.fmean(ov), 2) if ov else None, "p50": pct(ov, .5), "p95": pct(ov, .95), "p99": pct(ov, .99)},
        "stages_ms": {k: {"p50": pct(v, .5), "p95": pct(v, .95)} for k, v in sorted(stages.items())}, "cache_hits": sum(r.cache in ("exact", "semantic") for r in rows)}
    print(json.dumps(out, indent=1))
    if o.out:
        Path(o.out).parent.mkdir(parents=True, exist_ok=True)
        Path(o.out).write_text(json.dumps(out, indent=1) + "\n")


asyncio.run(main())
