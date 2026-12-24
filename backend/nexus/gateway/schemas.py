"""Public request contract (OpenAI Chat Completions) and the provider-neutral internal representation."""
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class FunctionCall(BaseModel):
    name: str
    arguments: str = "{}"


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    type: Literal["function"] = "function"
    function: FunctionCall


class Message(BaseModel):
    model_config = ConfigDict(extra="ignore")
    role: Literal["system", "developer", "user", "assistant", "tool", "function"]
    content: str | list[dict[str, Any]] | None = None
    name: str | None = None
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None


class StreamOptions(BaseModel):
    include_usage: bool = False


class PromptRef(BaseModel):
    """Extension: `{"prompt": {"name": "...", "variables": {...}}}` resolves the active registry version."""
    name: str = Field(max_length=120)
    version: int | None = None
    variables: dict[str, str | int | float | bool] = {}


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    model: str = Field("auto", max_length=160)
    messages: list[Message] = Field(min_length=1, max_length=400)
    temperature: float | None = Field(None, ge=0, le=2)
    top_p: float | None = Field(None, gt=0, le=1)
    max_tokens: int | None = Field(None, ge=1)
    max_completion_tokens: int | None = Field(None, ge=1)
    n: int | None = Field(None, ge=1, le=1)
    stop: str | list[str] | None = None
    seed: int | None = None
    stream: bool = False
    stream_options: StreamOptions | None = None
    tools: list[dict[str, Any]] | None = Field(None, max_length=64)
    tool_choice: str | dict[str, Any] | None = None
    parallel_tool_calls: bool | None = None
    response_format: dict[str, Any] | None = None
    reasoning_effort: Literal["none", "minimal", "low", "medium", "high"] | None = None
    user: str | None = Field(None, max_length=200)
    prompt: PromptRef | None = None


# --- internal representation ----------------------------------------------------------------------
@dataclass
class NCall:
    id: str
    name: str
    arguments: str


@dataclass
class NMessage:
    role: str  # system | user | assistant | tool
    text: str = ""
    images: list[str] = field(default_factory=list)  # data: URLs
    calls: list[NCall] = field(default_factory=list)
    tool_call_id: str | None = None


@dataclass
class NTool:
    name: str
    description: str
    parameters: dict


@dataclass
class NRequest:
    messages: list[NMessage]
    max_tokens: int
    temperature: float | None = None
    top_p: float | None = None
    stop: list[str] = field(default_factory=list)
    seed: int | None = None
    tools: list[NTool] = field(default_factory=list)
    tool_choice: str = "auto"  # auto | none | required | <function name>
    parallel_tool_calls: bool | None = None
    json_mode: bool = False
    json_schema: dict | None = None
    json_schema_name: str = "response"
    reasoning_effort: str | None = None
    signatures: dict[str, str] = field(default_factory=dict)  # tool-call id -> Gemini thought signature


@dataclass
class Usage:
    input: int = 0
    output: int = 0
    source: str = "none"  # provider | estimated | none


@dataclass
class NResponse:
    text: str = ""
    calls: list[NCall] = field(default_factory=list)
    finish: str = "stop"  # stop | length | tool_calls | content_filter
    usage: Usage = field(default_factory=Usage)
    signatures: dict[str, str] = field(default_factory=dict)


@dataclass
class StreamEvent:
    """One normalised increment. A tool call opens with id and name; later events carry argument fragments."""
    text: str = ""
    call_index: int | None = None
    call_id: str | None = None
    call_name: str | None = None
    call_args: str = ""
    finish: str | None = None
    usage: Usage | None = None
    signature: tuple[str, str] | None = None

    @property
    def is_content(self) -> bool:
        return bool(self.text or self.call_index is not None or self.finish)
