"""Sliding-window RPM limits in Redis, with an in-process fallback when Redis is unavailable."""
import time
from collections import defaultdict, deque

# Returns {allowed, retry_after_ms}. Uses Redis time so several gateway replicas agree.
RPM_LUA = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
for i = 1, #KEYS do
  local limit = tonumber(ARGV[i])
  redis.call('ZREMRANGEBYSCORE', KEYS[i], 0, now - 60000)
  if redis.call('ZCARD', KEYS[i]) >= limit then
    local oldest = redis.call('ZRANGE', KEYS[i], 0, 0, 'WITHSCORES')
    local wait = 60000
    if oldest[2] then wait = tonumber(oldest[2]) + 60000 - now end
    return {0, wait, limit}
  end
end
for i = 1, #KEYS do
  redis.call('ZADD', KEYS[i], now, ARGV[#ARGV])
  redis.call('PEXPIRE', KEYS[i], 61000)
end
return {1, 0, 0}
"""


class LocalWindow:
    def __init__(self) -> None:
        self.hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str, limit: int) -> tuple[bool, int]:
        now, q = time.monotonic(), self.hits[key]
        while q and q[0] < now - 60:
            q.popleft()
        if len(q) >= limit:
            return False, int((q[0] + 60 - now) * 1000) if q else 60_000
        q.append(now)
        return True, 0
