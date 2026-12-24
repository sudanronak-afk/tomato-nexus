"""Validates the public request and converts it to the internal representation."""
import re

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from referencing import Registry

from ..config import get_settings
from ..errors import bad_request
from .schemas import ChatRequest, NCall, NMessage, NRequest, NTool

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]{0,63}$")
_VAR = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


def render(content: str, variables: dict) -> str:
    missing = sorted({v for v in _VAR.findall(content) if v not in variables})
    if missing:
        raise bad_request(f"Missing prompt variables: {', '.join(missing)}", "missing_prompt_variable", "prompt.variables")
    return _VAR.sub(lambda m: str(variables[m.group(1)]), content)


def _content(c, i: int) -> tuple[str, list[str]]:
    if c is None:
        return "", []
    if isinstance(c, str):
        return c, []
    text, images = [], []
    for part in c:
        t = part.get("type")
        if t == "text":
            text.append(str(part.get("text") or ""))
        elif t == "image_url":
            url = (part.get("image_url") or {}).get("url", "")
            if not url.startswith("data:image/"):
                raise bad_request("Images must be sent as data: URLs.", "unsupported_image", f"messages[{i}].content")
            images.append(url)
        else:
            raise bad_request(f"Unsupported content part type: {str(t)[:40]!r}", "unsupported_content", f"messages[{i}].content")
    return "\n".join(text), images


def check_schema(schema: dict) -> None:
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as e:
        raise bad_request(f"Invalid JSON schema: {e.message[:200]}", "invalid_json_schema", "response_format") from e


def validator(schema: dict) -> Draft202012Validator:
    # An empty registry blocks remote $ref retrieval.
    return Draft202012Validator(schema, registry=Registry())


def normalise(r: ChatRequest, system_prefix: str | None = None) -> NRequest:
    s = get_settings()
    msgs: list[NMessage] = [NMessage("system", system_prefix)] if system_prefix else []
    known: set[str] = set()
    for i, m in enumerate(r.messages):
        text, images = _content(m.content, i)
        if m.role == "function":
            raise bad_request("The legacy 'function' role is not supported; use 'tool'.", "unsupported_role", f"messages[{i}].role")
        if m.role == "tool":
            if not m.tool_call_id or m.tool_call_id not in known:
                raise bad_request("A tool message must answer a preceding tool call.", "invalid_tool_call_id", f"messages[{i}].tool_call_id")
            msgs.append(NMessage("tool", text, tool_call_id=m.tool_call_id))
        elif m.role == "assistant":
            calls = [NCall(c.id, c.function.name, c.function.arguments) for c in m.tool_calls or []]
            known |= {c.id for c in calls}
            msgs.append(NMessage("assistant", text, calls=calls))
        else:
            if images and m.role != "user":
                raise bad_request("Only user messages may contain images.", "unsupported_content", f"messages[{i}].content")
            msgs.append(NMessage("system" if m.role in ("system", "developer") else "user", text, images))

    tools = []
    for i, t in enumerate(r.tools or []):
        f = t.get("function") if t.get("type") == "function" else None
        if not isinstance(f, dict) or not _NAME.match(str(f.get("name", ""))):
            raise bad_request("Each tool needs type 'function' and a valid function name.", "invalid_tool", f"tools[{i}]")
        params = f.get("parameters") or {"type": "object", "properties": {}}
        if not isinstance(params, dict):
            raise bad_request("Tool parameters must be a JSON schema object.", "invalid_tool", f"tools[{i}].function.parameters")
        tools.append(NTool(f["name"], str(f.get("description") or ""), params))

    choice = r.tool_choice or "auto"
    if isinstance(choice, dict):
        choice = (choice.get("function") or {}).get("name") or ""
        if choice not in {t.name for t in tools}:
            raise bad_request("tool_choice names a tool that was not supplied.", "invalid_tool_choice", "tool_choice")
    elif choice not in ("auto", "none", "required"):
        raise bad_request("tool_choice must be auto, none, required or a named function.", "invalid_tool_choice", "tool_choice")

    json_mode, schema, schema_name = False, None, "response"
    if r.response_format:
        kind = r.response_format.get("type")
        if kind == "json_object":
            json_mode = True
        elif kind == "json_schema":
            js = r.response_format.get("json_schema") or {}
            schema = js.get("schema")
            if not isinstance(schema, dict):
                raise bad_request("response_format.json_schema.schema is required.", "invalid_json_schema", "response_format")
            check_schema(schema)
            schema_name = re.sub(r"[^A-Za-z0-9_-]", "_", str(js.get("name") or "response"))[:64]
        elif kind != "text":
            raise bad_request("Unsupported response_format type.", "unsupported_response_format", "response_format")

    limit = r.max_completion_tokens or r.max_tokens or s.default_max_tokens
    if limit > s.max_max_tokens:
        raise bad_request(f"max_tokens may not exceed {s.max_max_tokens}.", "max_tokens_too_large", "max_tokens")
    stop = [r.stop] if isinstance(r.stop, str) else list(r.stop or [])
    return NRequest(msgs, limit, r.temperature, r.top_p, stop, r.seed, tools, choice, r.parallel_tool_calls, json_mode, schema, schema_name, r.reasoning_effort)
