"""Provider adapter interface, shared HTTP handling and error classification."""
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx

from ..gateway.schemas import NRequest, NResponse, StreamEvent


@dataclass
class ProviderError(Exception):
    kind: str  # rate_limit | server | timeout | network | auth | bad_request | bad_response | content_filter
    status: int | None = None
    retry_after: float | None = None
    detail: str = ""  # short machine code only; upstream bodies can echo user content

    def __str__(self) -> str:
        return f"{self.kind}:{self.status or '-'}:{self.detail}"

    @property
    def retry_same(self) -> bool:
        return self.kind in ("server", "timeout", "network", "bad_response")

    @property
    def counts_against_health(self) -> bool:
        return self.kind in ("server", "timeout", "network", "auth", "bad_response")  # a 429 starts a cooldown instead


def classify(resp: httpx.Response, body: bytes = b"") -> ProviderError:
    code = ""
    try:
        err = json.loads(body or b"{}")
        err = err[0] if isinstance(err, list) else err
        err = err.get("error", {})
        code = str(err.get("code") or err.get("status") or "")[:60] if isinstance(err, dict) else ""
    except (ValueError, AttributeError, IndexError):
        pass
    try:
        retry_after = float(resp.headers.get("retry-after", ""))
    except ValueError:
        retry_after = None
    s = resp.status_code
    if s == 429:
        return ProviderError("rate_limit", s, retry_after, code)
    if s in (401, 403) or b"API_KEY_INVALID" in body:  # Google answers a wrong key with 400
        return ProviderError("auth", s, None, code)
    if s >= 500 or s in (408, 409):
        return ProviderError("server", s, retry_after, code)
    return ProviderError("bad_request", s, None, code)


async def _lines(r: httpx.Response) -> AsyncIterator[str]:
    """Splits on newline bytes only. httpx's own line reader also splits on characters such as U+2028 inside JSON text."""
    buf = b""
    async for chunk in r.aiter_bytes():
        buf += chunk
        *lines, buf = buf.split(b"\n")
        for line in lines:
            yield line.rstrip(b"\r").decode("utf-8", "replace")
    if buf:
        yield buf.decode("utf-8", "replace")


class Provider:
    name: str

    def __init__(self, base_url: str, api_key: str, client: httpx.AsyncClient):
        self.base_url, self.api_key, self.client = base_url.rstrip("/"), api_key, client

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    async def complete(self, model: str, req: NRequest, timeout: float) -> NResponse:
        raise NotImplementedError

    def stream(self, model: str, req: NRequest, timeout: float) -> AsyncIterator[StreamEvent]:
        raise NotImplementedError

    async def _post(self, url: str, payload: dict, headers: dict, timeout: float) -> dict:
        try:
            r = await self.client.post(url, json=payload, headers=headers, timeout=httpx.Timeout(timeout, connect=5))
        except httpx.TimeoutException as e:
            raise ProviderError("timeout") from e
        except httpx.HTTPError as e:
            raise ProviderError("network", detail=type(e).__name__) from e
        if r.status_code != 200:
            raise classify(r, r.content)
        try:
            return r.json()
        except ValueError as e:
            raise ProviderError("bad_response", 200, detail="not_json") from e

    async def _sse(self, url: str, payload: dict, headers: dict, timeout: float) -> AsyncIterator[dict]:
        """Yields decoded `data:` objects. `timeout` bounds the gap between reads."""
        try:
            async with self.client.stream("POST", url, json=payload, headers=headers, timeout=httpx.Timeout(timeout, connect=5)) as r:
                if r.status_code != 200:
                    raise classify(r, await r.aread())
                async for line in _lines(r):
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    try:
                        obj = json.loads(data)
                    except ValueError as e:
                        raise ProviderError("bad_response", 200, detail="bad_sse_json") from e
                    if "error" in obj:
                        raise ProviderError("server", 200, detail="mid_stream_error")
                    yield obj
        except httpx.TimeoutException as e:
            raise ProviderError("timeout") from e
        except httpx.HTTPError as e:
            raise ProviderError("network", detail=type(e).__name__) from e
