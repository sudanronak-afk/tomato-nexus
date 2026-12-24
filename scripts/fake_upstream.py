"""Simulated Gemini and Groq servers for tests and load tests. NOT a provider.

Point GEMINI_BASE_URL and GROQ_BASE_URL here to measure gateway overhead without spending provider quota. The gateway
notices the non-vendor host and marks every resulting trace, ledger row and response header as simulated.

Behaviour is driven by control calls: POST /_control {"gemini": {"mode": "ok|429|503|hang|cut|badjson", "times": 3}}
and by the last user message (see `answer`).
"""
import asyncio
import json
import os
import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
MODES: dict[str, dict] = {}
SEEN: list[dict] = []
FIRST = float(os.getenv("FAKE_FIRST_TOKEN_S", "0"))
GAP = float(os.getenv("FAKE_TOKEN_GAP_S", "0"))
KEEP = os.getenv("FAKE_RECORD", "1") == "1"


@app.post("/_control")
async def control(r: Request):
    MODES.clear()
    MODES.update(await r.json())
    SEEN.clear()
    return {}


@app.get("/_seen")
async def seen():
    return SEEN


def take(provider: str) -> str:
    m = MODES.get(provider)
    if not m or m.get("times") == 0:
        return "ok"
    if "times" in m:
        m["times"] -= 1
    return m["mode"]


def answer(user: str, tools: list[str], schema: dict | None, has_result: bool, repair: bool) -> tuple[str, tuple[str, dict] | None]:
    if "initiate_refund" in tools and (m := re.search(r"PLAN:(\w+):(\S+)", user)):  # scripted agent turns
        return ("Done.", None) if has_result else ("", (m[1], {"order_id": m[2], **({"confirmation_token": "pending"} if m[1] == "initiate_refund" else {})}))
    if tools and not has_result and "TOOL" in user:
        return "", (tools[0], {"order_id": "ORD-1001"})
    if schema is not None or "JSON" in user:
        if "NEVERVALID" in user or ("BROKEN" in user and not repair):
            return "Sure! here you go: {oops", None
        if "FENCED" in user:
            return '```json\n{"eligible": true, "reason": "within_window"}\n```', None
        return '{"eligible": true, "reason": "within_window"}', None
    if "ECHO" in user:
        return user, None
    return "This is a simulated reply used only for testing the gateway.", None


async def fail(mode: str):
    if mode == "429":
        return JSONResponse({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota"}}, 429, headers={"retry-after": "2"})
    if mode == "400":
        return JSONResponse({"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "bad"}}, 400)
    if mode == "badkey":
        return JSONResponse({"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "API key not valid.", "details": [{"reason": "API_KEY_INVALID"}]}}, 400)
    if mode == "503":
        return JSONResponse({"error": {"code": 503, "status": "UNAVAILABLE", "message": "down"}}, 503)
    if mode == "hang":
        await asyncio.sleep(30)
    return None


def pieces(t: str) -> list[str]:
    return re.findall(r"\S+\s*", t) or [""]


@app.post("/v1beta/models/{call:path}")
async def gemini(call: str, r: Request):
    b = await r.json()
    if KEEP:
        SEEN.append({"provider": "gemini", "call": call, "body": b})
    mode = take("gemini")
    if (f := await fail(mode)) is not None:
        return f
    parts = [p for c in b["contents"] for p in c["parts"]]
    users = [p["text"] for c in b["contents"] if c["role"] == "user" for p in c["parts"] if "text" in p]
    tools = [t["name"] for g in b.get("tools", []) for t in g["functionDeclarations"]]
    last = b["contents"][-1]["parts"]
    text, fc = answer(users[-1] if len(users) == 1 else " ".join(users), tools, b["generationConfig"].get("responseJsonSchema"), any("functionResponse" in p for p in last), "failed validation" in users[-1])
    # Real Gemini 3+ rejects a tool turn without a signature; so does this one.
    for p in parts:
        if "functionCall" in p and not p.get("thoughtSignature"):
            return JSONResponse({"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "missing a thought_signature"}}, 400)
    usage = {"promptTokenCount": 20, "candidatesTokenCount": 10, "thoughtsTokenCount": 5, "totalTokenCount": 35}
    if FIRST:
        await asyncio.sleep(FIRST)
    if call.endswith("streamGenerateContent"):
        async def gen():
            def ev(parts, **k):
                return "data: " + json.dumps({"candidates": [{"content": {"role": "model", "parts": parts}, **k}], "usageMetadata": usage}) + "\r\n\r\n"

            if fc:
                yield ev([{"functionCall": {"id": "fc_1", "name": fc[0], "args": fc[1]}, "thoughtSignature": "REAL_SIG"}])
            for i, p in enumerate(pieces(text) if not fc else []):
                if mode == "cut" and i == 3:
                    return
                yield ev([{"text": p}])
                if GAP:
                    await asyncio.sleep(GAP)
            yield ev([{"text": ""}], finishReason="STOP")

        return StreamingResponse(gen(), media_type="text/event-stream")
    part = {"functionCall": {"id": "fc_1", "name": fc[0], "args": fc[1]}, "thoughtSignature": "REAL_SIG"} if fc else {"text": text}
    return {"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}], "usageMetadata": usage}


@app.post("/openai/v1/chat/completions")
async def groq(r: Request):
    b = await r.json()
    if KEEP:
        SEEN.append({"provider": "groq", "body": b})
    mode = take("groq")
    if (f := await fail(mode)) is not None:
        return f
    users = [m["content"] for m in b["messages"] if m["role"] == "user"]
    tools = [t["function"]["name"] for t in b.get("tools", [])]
    rf = b.get("response_format") or {}
    text, fc = answer(" ".join(users), tools, (rf.get("json_schema") or {}).get("schema"), b["messages"][-1]["role"] == "tool", "failed validation" in users[-1])
    usage = {"prompt_tokens": 20, "completion_tokens": 15, "total_tokens": 35}
    if FIRST:
        await asyncio.sleep(FIRST)
    if b.get("stream"):
        async def gen():
            def ev(delta, finish=None, **k):
                return "data: " + json.dumps({"id": "x", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}], **k}) + "\n\n"

            yield ev({"role": "assistant"})
            if fc:
                a = json.dumps(fc[1])
                yield ev({"tool_calls": [{"index": 0, "id": "call_g1", "type": "function", "function": {"name": fc[0], "arguments": a[:7]}}]})
                yield ev({"tool_calls": [{"index": 0, "function": {"arguments": a[7:]}}]})
            for i, p in enumerate(pieces(text) if not fc else []):
                if mode == "cut" and i == 3:
                    return
                yield ev({"content": p})
                if GAP:
                    await asyncio.sleep(GAP)
            yield ev({}, "tool_calls" if fc else "stop")
            yield "data: " + json.dumps({"id": "x", "choices": [], "usage": usage}) + "\n\ndata: [DONE]\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")
    msg = {"role": "assistant", "content": text or None}
    if fc:
        msg["tool_calls"] = [{"id": "call_g1", "type": "function", "function": {"name": fc[0], "arguments": json.dumps(fc[1])}}]
    return {"id": "x", "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if fc else "stop"}], "usage": usage}
