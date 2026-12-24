"""Google Gemini adapter using the native generateContent API.

Gemini differs from OpenAI in ways a pass-through would break: system text is a separate field, roles are user/model,
tool results are user parts matched by name and id, and Gemini 3+ rejects a tool turn that lost its thought signature.
"""
import json
import uuid
from collections.abc import AsyncIterator

from ..gateway.schemas import NCall, NRequest, NResponse, StreamEvent, Usage
from .base import Provider, ProviderError

# Documented placeholder for tool calls produced by another provider before a mid-conversation switch.
FOREIGN_SIGNATURE = "skip_thought_signature_validator"
_FINISH = {"STOP": "stop", "MAX_TOKENS": "length", "SAFETY": "content_filter", "RECITATION": "content_filter", "BLOCKLIST": "content_filter",
           "PROHIBITED_CONTENT": "content_filter", "SPII": "content_filter"}
_BROKEN = {"MALFORMED_FUNCTION_CALL", "MALFORMED_RESPONSE", "UNEXPECTED_TOOL_CALL", "TOO_MANY_TOOL_CALLS", "MISSING_THOUGHT_SIGNATURE"}


def _args(raw: str) -> dict:
    try:
        v = json.loads(raw or "{}")
    except ValueError:
        return {"_raw": raw}
    return v if isinstance(v, dict) else {"value": v}


def _result(text: str) -> dict:
    try:
        v = json.loads(text)
    except ValueError:
        return {"result": text}
    return v if isinstance(v, dict) else {"result": v}


class GeminiProvider(Provider):
    name = "gemini"

    def _headers(self) -> dict:
        return {"x-goog-api-key": self.api_key}  # header, never a query parameter: URLs end up in logs

    def _payload(self, r: NRequest) -> dict:
        system, contents, names = [], [], {}

        def push(role: str, parts: list[dict]) -> None:
            if contents and contents[-1]["role"] == role:
                contents[-1]["parts"].extend(parts)
            else:
                contents.append({"role": role, "parts": parts})

        for m in r.messages:
            if m.role == "system":
                system.append(m.text)
            elif m.role == "tool":
                push("user", [{"functionResponse": {"id": m.tool_call_id, "name": names.get(m.tool_call_id, "unknown"), "response": _result(m.text)}}])
            elif m.role == "assistant":
                parts: list[dict] = [{"text": m.text}] if m.text else []
                for i, c in enumerate(m.calls):
                    names[c.id] = c.name
                    part: dict = {"functionCall": {"id": c.id, "name": c.name, "args": _args(c.arguments)}}
                    if sig := r.signatures.get(c.id) or (FOREIGN_SIGNATURE if i == 0 else None):
                        part["thoughtSignature"] = sig
                    parts.append(part)
                push("model", parts or [{"text": ""}])
            else:
                parts = [{"text": m.text}] if m.text or not m.images else []
                for url in m.images:
                    head, _, data = url.partition(",")
                    parts.append({"inlineData": {"mimeType": head[5:].split(";")[0], "data": data}})
                push("user", parts)
        cfg: dict = {"maxOutputTokens": r.max_tokens}
        for k, v in (("temperature", r.temperature), ("topP", r.top_p), ("seed", r.seed)):
            if v is not None:
                cfg[k] = v
        if r.stop:
            cfg["stopSequences"] = r.stop[:5]
        if r.json_schema is not None:
            cfg |= {"responseMimeType": "application/json", "responseJsonSchema": r.json_schema}
        elif r.json_mode and not r.tools:
            cfg["responseMimeType"] = "application/json"
        if r.reasoning_effort:
            cfg["thinkingConfig"] = {"thinkingLevel": {"none": "MINIMAL"}.get(r.reasoning_effort, r.reasoning_effort.upper())}
        p: dict = {"contents": contents or [{"role": "user", "parts": [{"text": ""}]}], "generationConfig": cfg}
        if system:
            p["systemInstruction"] = {"parts": [{"text": "\n\n".join(system)}]}
        if r.tools:
            p["tools"] = [{"functionDeclarations": [
                {"name": t.name, "description": t.description, **({"parametersJsonSchema": t.parameters} if t.parameters.get("properties") else {})} for t in r.tools]}]
            mode = {"auto": "AUTO", "none": "NONE", "required": "ANY"}.get(r.tool_choice)
            p["toolConfig"] = {"functionCallingConfig": {"mode": mode} if mode else {"mode": "ANY", "allowedFunctionNames": [r.tool_choice]}}
        return p

    @staticmethod
    def _usage(d: dict) -> Usage | None:
        u = d.get("usageMetadata")
        if not u or u.get("promptTokenCount") is None:
            return None
        # Thinking tokens are billed as output.
        return Usage(int(u["promptTokenCount"]) + int(u.get("toolUsePromptTokenCount") or 0),
                     int(u.get("candidatesTokenCount") or 0) + int(u.get("thoughtsTokenCount") or 0), "provider")

    @staticmethod
    def _candidate(d: dict) -> dict | None:
        if d.get("candidates"):
            return d["candidates"][0]
        if (d.get("promptFeedback") or {}).get("blockReason"):
            return {"content": {"parts": []}, "finishReason": "SAFETY"}
        return None

    async def complete(self, model: str, req: NRequest, timeout: float) -> NResponse:
        d = await self._post(f"{self.base_url}/models/{model}:generateContent", self._payload(req), self._headers(), timeout)
        cand = self._candidate(d)
        if cand is None:
            raise ProviderError("bad_response", 200, detail="no_candidates")
        reason = cand.get("finishReason") or "STOP"
        if reason in _BROKEN:
            raise ProviderError("bad_response", 200, detail=reason.lower())
        out = NResponse(usage=self._usage(d) or Usage())
        for part in (cand.get("content") or {}).get("parts") or []:
            if part.get("thought"):
                continue
            if fc := part.get("functionCall"):
                cid = fc.get("id") or f"call_{uuid.uuid4().hex[:24]}"
                out.calls.append(NCall(cid, fc["name"], json.dumps(fc.get("args") or {}, ensure_ascii=False)))
                if sig := part.get("thoughtSignature"):
                    out.signatures[cid] = sig
            elif part.get("text"):
                out.text += part["text"]
        out.finish = "tool_calls" if out.calls else _FINISH.get(reason, "stop")
        return out

    async def stream(self, model: str, req: NRequest, timeout: float) -> AsyncIterator[StreamEvent]:
        idx, usage, finished = 0, None, False
        async for d in self._sse(f"{self.base_url}/models/{model}:streamGenerateContent?alt=sse", self._payload(req), self._headers(), timeout):
            usage = self._usage(d) or usage
            cand = self._candidate(d)
            if cand is None:
                continue
            for part in (cand.get("content") or {}).get("parts") or []:
                if part.get("thought"):
                    continue
                if fc := part.get("functionCall"):
                    cid = fc.get("id") or f"call_{uuid.uuid4().hex[:24]}"
                    sig = part.get("thoughtSignature")
                    yield StreamEvent(call_index=idx, call_id=cid, call_name=fc["name"], call_args=json.dumps(fc.get("args") or {}, ensure_ascii=False),
                                      signature=(cid, sig) if sig else None)
                    idx += 1
                elif part.get("text"):
                    yield StreamEvent(text=part["text"])
            if (reason := cand.get("finishReason")) and not finished:
                if reason in _BROKEN:
                    raise ProviderError("bad_response", 200, detail=reason.lower())
                finished = True
                yield StreamEvent(finish="tool_calls" if idx else _FINISH.get(reason, "stop"))
        if usage:
            yield StreamEvent(usage=usage)
