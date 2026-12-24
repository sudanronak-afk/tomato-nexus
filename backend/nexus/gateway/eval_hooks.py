"""Evaluator endpoints. Mounted only when TOMATO_EVAL_HOOKS_ENABLED is true; the response shapes are a fixed contract."""
import secrets
from decimal import Decimal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ..config import get_settings
from ..db import session
from ..errors import APIError
from ..models import ApiKey, Team
from ..providers.registry import provider_names
from ..redis_client import redis
from ..security import display_prefix, hash_key, new_api_key

router = APIRouter(prefix="/api/eval", tags=["evaluator"])


class EvalTeam(BaseModel):
    rpm: int = Field(60, ge=0, le=10_000)
    budget_inr: Decimal = Field(Decimal(100), ge=0, le=100_000)
    blocked_topics: list[str] = Field(default=[], max_length=50)


def client_ip(request: Request) -> str:
    # The bundled reverse proxy overwrites X-Real-IP, so callers cannot choose it.
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")


@router.post("/team")
async def create_team(request: Request, body: EvalTeam | None = None):
    body = body or EvalTeam()
    limit = get_settings().eval_team_creations_per_hour
    try:
        k = f"evalteam:{client_ip(request)}"
        n = await redis().incr(k)
        if n == 1:
            await redis().expire(k, 3600)
        if n > limit:
            raise APIError(429, "Too many evaluator teams created from this address. Try again later.", "rate_limit_error", "rate_limit_exceeded", headers={"Retry-After": "600"})
    except APIError:
        raise
    except Exception:  # noqa: BLE001 - keep the contract working if Redis is down
        pass
    key, tag = new_api_key(), secrets.token_hex(4)
    async with session() as db, db.begin():
        team = Team(name=f"Evaluator {tag}", slug=f"evaluator-{tag}", origin="evaluator", rpm_limit=body.rpm, monthly_budget_inr=body.budget_inr, blocked_topics=[t.strip()[:80] for t in body.blocked_topics if t.strip()])
        db.add(team)
        await db.flush()
        db.add(ApiKey(team_id=team.id, name="evaluator key", key_hash=hash_key(key), prefix=display_prefix(key)))
    return {"api_key": key}


@router.get("/providers")
async def providers():
    return {"providers": provider_names()}
