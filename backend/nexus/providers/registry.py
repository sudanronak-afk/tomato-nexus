"""Registered providers. These names are used everywhere: routing, traces, chaos header and evaluator endpoint."""
import httpx

from ..config import get_settings
from .base import Provider
from .gemini import GeminiProvider
from .groq import GroqProvider

PROVIDERS: dict[str, type[Provider]] = {"gemini": GeminiProvider, "groq": GroqProvider}


def provider_names() -> list[str]:
    return list(PROVIDERS)


def build_providers(client: httpx.AsyncClient) -> dict[str, Provider]:
    s = get_settings()
    return {n: cls(getattr(s, f"{n}_base_url"), getattr(s, f"{n}_api_key"), client) for n, cls in PROVIDERS.items()}


def new_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(http2=True, limits=httpx.Limits(max_connections=200, max_keepalive_connections=50, keepalive_expiry=90))
