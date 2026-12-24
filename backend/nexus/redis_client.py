import redis.asyncio as aioredis

from .config import get_settings

_client: aioredis.Redis | None = None


def redis() -> aioredis.Redis:
    global _client
    if _client is None:
        # Short timeouts: a sick Redis must degrade the gateway, never hang it.
        _client = aioredis.from_url(
            get_settings().redis_url, decode_responses=True, socket_timeout=1.0, socket_connect_timeout=0.5, max_connections=200
        )
    return _client


async def dispose() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
    _client = None
