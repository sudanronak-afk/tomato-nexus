"""Hot-path configuration snapshots.

The control plane bumps a counter in Redis on every change. The gateway reads it once per request, so edits such as a
key revocation or prompt promotion apply on the next request without a restart. If Redis is down, snapshots expire after
a few seconds instead.
"""
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import text

from ..db import autocommit
from ..finops.pricing import PriceBook, load_price_book
from ..redis_client import redis
from ..security import hash_key

EPOCH_KEY = "nexus:config_epoch"
TTL_ONLINE, TTL_OFFLINE = 30.0, 3.0


async def bump_epoch() -> None:
    try:
        await redis().incr(EPOCH_KEY)
    except Exception:  # noqa: BLE001 - snapshots still expire on their own
        pass


@dataclass(frozen=True)
class TeamCtx:
    team_id: uuid.UUID
    key_id: uuid.UUID
    team_name: str
    origin: str
    rpm_limit: int
    key_rpm: int | None
    blocked_topics: tuple[str, ...]
    policy: str
    weights: dict | None
    cache_enabled: bool
    cache_ttl_s: int
    cache_threshold: float

    @property
    def is_system(self) -> bool:
        return self.origin == "system"


@dataclass
class PromptText:
    name: str
    version: int
    content: str
    variables: list


class State:
    def __init__(self) -> None:
        self.epoch: str | None = None
        self.items: dict[tuple, tuple[float, object]] = {}
        self.online = True

    async def sync(self) -> None:
        try:
            epoch = await redis().get(EPOCH_KEY) or "0"
            self.online = True
        except Exception:  # noqa: BLE001
            self.online = False
            return
        if epoch != self.epoch:
            self.items.clear()
            self.epoch = epoch

    async def _get(self, key: tuple, load):
        hit = self.items.get(key)
        if hit and time.monotonic() - hit[0] < (TTL_ONLINE if self.online else TTL_OFFLINE):
            return hit[1]
        value = await load()
        if value is None:
            return None  # never cache a miss: a key or prompt may be created a moment later
        if len(self.items) > 5000:
            self.items.clear()
        self.items[key] = (time.monotonic(), value)
        return value

    async def team(self, api_key: str) -> TeamCtx | None:
        h = hash_key(api_key)

        async def load():
            async with autocommit() as db:
                r = (await db.execute(text(
                    "SELECT k.id AS key_id, k.rpm_limit AS key_rpm, t.* FROM api_keys k JOIN teams t ON t.id = k.team_id "
                    "WHERE k.key_hash = :h AND k.revoked_at IS NULL AND t.status = 'active'"), {"h": h})).mappings().first()
            if r is None:
                return None
            return TeamCtx(r["id"], r["key_id"], r["name"], r["origin"], r["rpm_limit"], r["key_rpm"], tuple(r["blocked_topics"]), r["routing_policy"],
                           r["routing_weights"], r["cache_enabled"], r["cache_ttl_s"], r["cache_threshold"])

        return await self._get(("team", h), load)

    async def models(self) -> list[dict]:
        async def load():
            async with autocommit() as db:
                rows = (await db.execute(text("SELECT * FROM provider_models ORDER BY id"))).mappings().all()
            return [dict(r) for r in rows]

        return await self._get(("models",), load)

    async def prices(self) -> PriceBook:
        async def load():
            async with autocommit() as db:
                return await load_price_book(db)

        return await self._get(("prices",), load)

    async def experiments(self) -> list[dict]:
        async def load():
            async with autocommit() as db:
                rows = (await db.execute(text("SELECT * FROM experiments WHERE status = 'running' ORDER BY created_at DESC"))).mappings().all()
            return [dict(r) for r in rows]

        return await self._get(("experiments",), load)

    async def prompt(self, team: TeamCtx, name: str, version: int | None) -> PromptText | None:
        """Active version, or an explicit version for evaluation traffic. Restricted prompts need a grant."""

        async def load():
            async with autocommit() as db:
                r = (await db.execute(text(
                    "SELECT p.name, v.version, v.content, v.variables FROM prompts p JOIN prompt_versions v ON v.prompt_id = p.id "
                    "WHERE p.name = :n AND (CASE WHEN CAST(:v AS int) IS NULL THEN v.status = 'active' ELSE v.version = CAST(:v AS int) END) "
                    "AND (:sys OR NOT p.restricted OR EXISTS (SELECT 1 FROM prompt_permissions g WHERE g.prompt_id = p.id AND g.team_id = :t))"),
                    {"n": name, "v": version, "t": team.team_id, "sys": team.is_system})).first()
            return PromptText(r.name, r.version, r.content, r.variables) if r else None

        return await self._get(("prompt", name, version, team.team_id), load)


ZERO = Decimal(0)
