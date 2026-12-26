"""Circuit breakers per provider model, shared through Redis so every gateway replica sees one state.

CLOSED -> OPEN when the rolling window has enough requests and too many failures.
OPEN -> HALF_OPEN after the open duration, admitting a limited number of probes.
HALF_OPEN -> CLOSED after enough consecutive successes, or back to OPEN on any failure.
"""
import uuid
from dataclasses import dataclass

from ..config import get_settings
from ..redis_client import redis

CLOSED, OPEN, HALF_OPEN = "CLOSED", "OPEN", "HALF_OPEN"

# Called just before dispatch. Returns {admitted, state, changed_from}.
_ADMIT = """
local t = tonumber(redis.call('TIME')[1])
local s = redis.call('HMGET', KEYS[1], 'state', 'opened_at', 'probes', 'probe_at')
local state = s[1] or 'CLOSED'
if state == 'CLOSED' then return {1, state, ''} end
local from = ''
if state == 'OPEN' then
  if t - tonumber(s[2] or 0) < tonumber(ARGV[1]) then return {0, state, ''} end
  redis.call('HSET', KEYS[1], 'state', 'HALF_OPEN', 'probes', 0, 'ok', 0)
  from = 'OPEN'; state = 'HALF_OPEN'; s[3] = '0'
end
local probes = tonumber(s[3] or 0)
if probes > 0 and t - tonumber(s[4] or 0) > 60 then probes = 0 end
if probes >= tonumber(ARGV[2]) then return {0, state, from} end
redis.call('HSET', KEYS[1], 'probes', probes + 1, 'probe_at', t)
return {1, state, from}
"""

# ARGV: ok, window_s, min_requests, threshold, recovery_successes. Returns {from, to}.
_RECORD = """
local t = tonumber(redis.call('TIME')[1])
local ok = ARGV[1] == '1'
local state = redis.call('HGET', KEYS[1], 'state') or 'CLOSED'
if state == 'HALF_OPEN' then
  if ok then
    redis.call('HINCRBY', KEYS[1], 'probes', -1)
    if redis.call('HINCRBY', KEYS[1], 'ok', 1) >= tonumber(ARGV[5]) then
      redis.call('DEL', KEYS[1], KEYS[2]); return {state, 'CLOSED'}
    end
    return {state, state}
  end
  redis.call('HSET', KEYS[1], 'state', 'OPEN', 'opened_at', t, 'probes', 0, 'ok', 0)
  return {state, 'OPEN'}
end
if state == 'OPEN' then return {state, state} end
local bucket = math.floor(t / 5)
redis.call('HINCRBY', KEYS[2], bucket .. (ok and ':s' or ':f'), 1)
redis.call('EXPIRE', KEYS[2], tonumber(ARGV[2]) * 2)
local all, good, bad = redis.call('HGETALL', KEYS[2]), 0, 0
for i = 1, #all, 2 do
  local b, k = string.match(all[i], '^(%d+):(%a)$')
  if tonumber(b) * 5 < t - tonumber(ARGV[2]) then redis.call('HDEL', KEYS[2], all[i])
  elseif k == 's' then good = good + tonumber(all[i + 1]) else bad = bad + tonumber(all[i + 1]) end
end
if good + bad >= tonumber(ARGV[3]) and bad / (good + bad) >= tonumber(ARGV[4]) then
  redis.call('HSET', KEYS[1], 'state', 'OPEN', 'opened_at', t, 'probes', 0, 'ok', 0)
  redis.call('DEL', KEYS[2])
  return {'CLOSED', 'OPEN'}
end
return {'CLOSED', 'CLOSED'}
"""


@dataclass
class Transition:
    model_id: str
    from_state: str
    to_state: str
    reason: str


def _keys(model_id: str) -> list[str]:
    return [f"cb:{model_id}", f"cbw:{model_id}"]


async def admit(model_id: str) -> tuple[bool, Transition | None]:
    s = get_settings()
    try:
        ok, state, frm = await redis().eval(_ADMIT, 1, _keys(model_id)[0], s.cb_open_s, s.cb_half_open_probes)
    except Exception:  # noqa: BLE001 - without Redis, serve traffic rather than block it
        return True, None
    return bool(ok), Transition(model_id, frm, state, "open duration elapsed") if frm else None


async def record(model_id: str, ok: bool, reason: str = "") -> Transition | None:
    s = get_settings()
    try:
        frm, to = await redis().eval(_RECORD, 2, *_keys(model_id), "1" if ok else "0", s.cb_window_s, s.cb_min_requests, s.cb_failure_threshold, s.cb_recovery_successes)
    except Exception:  # noqa: BLE001
        return None
    return Transition(model_id, frm, to, reason or ("recovered" if ok else "failure")) if frm != to else None


def effective_state(h: dict, now: float) -> str:
    """State as the router should see it: an OPEN circuit whose timer has elapsed is ready to probe."""
    state = h.get("state") or CLOSED
    if state == OPEN and now - float(h.get("opened_at") or 0) >= get_settings().cb_open_s:
        return HALF_OPEN
    return state


async def drill() -> list[dict]:
    """Drives the production breaker through a full cycle on a throwaway key, so no real provider is affected.

    The only liberty is time: instead of waiting for the open duration, the opening time is moved back by that long."""
    s, mid, steps = get_settings(), f"drill:{uuid.uuid4().hex}", []
    key = _keys(mid)[0]

    async def step(event: str, admitted: bool | None = None) -> None:
        steps.append({"event": event, "admitted": admitted, "state": await redis().hget(key, "state") or CLOSED})

    try:
        while len(steps) < 50:
            admitted, _ = await admit(mid)
            if not admitted:
                await step("Request refused without calling the provider", False)
                break
            await record(mid, False, "drill")
            await step("Request sent, provider failed", True)
        await redis().hincrby(key, "opened_at", -s.cb_open_s)
        for n in range(s.cb_recovery_successes):
            admitted, _ = await admit(mid)
            if n == 0:
                await step(f"{s.cb_open_s} seconds pass, one probe is let through", admitted)
                await step("A second request during the probe", (await admit(mid))[0])
            await record(mid, True)
            await step(f"Probe {n + 1} succeeds", True)
        return steps
    finally:
        await redis().delete(*_keys(mid))
