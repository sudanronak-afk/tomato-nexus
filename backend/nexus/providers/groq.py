"""Groq adapter (OpenAI-style wire format with Groq-specific differences)."""
from collections.abc import AsyncIterator

from ..gateway.schemas import NCall, NRequest, NResponse, StreamEvent, Usage
from .base import Provider, ProviderError

_FINISH = {"stop": "stop", "length": "length", "tool_calls": "tool_calls", "function_call": "tool_calls", "content_filter": "content_filter"}


class GroqProvider(Provider):
    name = "groq"

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}

    def _payload(self, model: str, r: NRequest, stream: bool) -> dict:
        msgs = []
        for m in r.messages:
            if m.role == "tool":
                msgs.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.text})
            elif m.role == "assistant" and m.calls:
                msgs.append({"role": "assistant", "content": m.text or None, "tool_calls": [
                    {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments or "{}"}} for c in m.calls]})
            else:
                msgs.append({"role": m.role, "content": m.text})
        p: dict = {"model": model, "messages": msgs, "max_completion_tokens": r.max_tokens, "stream": stream}
        for k in ("temperature", "top_p", "seed"):
            if (v := getattr(r, k)) is not None:
                p[k] = v
        if r.stop:
            p["stop"] = r.stop[:4]
        if r.tools:
            p["tools"] = [{"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}} for t in r.tools]
            p["tool_choice"] = r.tool_choice if r.tool_choice in ("auto", "none", "required") else {"type": "function", "function": {"name": r.tool_choice}}
            if r.parallel_tool_calls is not None:
                p["parallel_tool_calls"] = r.parallel_tool_calls
        if r.json_schema is not None:
            # Best-effort mode accepts any schema; the gateway validates the result itself.
            p["response_format"] = {"type": "json_schema", "json_schema": {"name": r.json_schema_name, "strict": False, "schema": r.json_schema}}
        elif r.json_mode and not r.tools:
            p["response_format"] = {"type": "json_object"}
        if r.reasoning_effort and "gpt-oss" in model:
            p["reasoning_effort"] = {"none": "low", "minimal": "low"}.get(r.reasoning_effort, r.reasoning_effort)
        elif "gpt-oss" in model:
            p["reasoning_effort"] = "low"
        if stream:
            p["stream_options"] = {"include_usage": True}
        return p

    @staticmethod
    def _usage(u: dict | None) -> Usage | None:
        return Usage(int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0), "provider") if u else None

    async def complete(self, model: str, req: NRequest, timeout: float) -> NResponse:
        d = await self._post(f"{self.base_url}/chat/completions", self._payload(model, req, False), self._headers(), timeout)
        try:
            ch = d["choices"][0]
            msg = ch["message"]
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError("bad_response", 200, detail="no_choices") from e
        calls = [NCall(c["id"], c["function"]["name"], c["function"].get("arguments") or "{}") for c in msg.get("tool_calls") or []]
        return NResponse(msg.get("content") or "", calls, "tool_calls" if calls else _FINISH.get(ch.get("finish_reason"), "stop"), self._usage(d.get("usage")) or Usage())

    async def stream(self, model: str, req: NRequest, timeout: float) -> AsyncIterator[StreamEvent]:
        saw_calls = False
        async for d in self._sse(f"{self.base_url}/chat/completions", self._payload(model, req, True), self._headers(), timeout):
            usage = self._usage(d.get("usage") or (d.get("x_groq") or {}).get("usage"))
            finish = None
            for ch in d.get("choices") or []:
                delta = ch.get("delta") or {}
                if delta.get("content"):
                    yield StreamEvent(text=delta["content"])
                for c in delta.get("tool_calls") or []:
                    saw_calls = True
                    f = c.get("function") or {}
                    yield StreamEvent(call_index=c.get("index", 0), call_id=c.get("id"), call_name=f.get("name"), call_args=f.get("arguments") or "")
                finish = ch.get("finish_reason") or finish
            if finish:
                yield StreamEvent(finish="tool_calls" if saw_calls and finish == "stop" else _FINISH.get(finish, "stop"))
            if usage:
                yield StreamEvent(usage=usage)
