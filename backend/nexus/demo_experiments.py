"""Starts one A/B test and one shadow test on the demo team, so visitors see both features with real traffic. Safe to repeat.

  docker compose exec control python -m nexus.demo_experiments
"""
import asyncio

from sqlalchemy import text

from .db import session
from .gateway.state import bump_epoch

TESTS = [("Flash-Lite 3.1 or 3.5 for the demo team", "ab", "gemini:gemini-3.1-flash-lite", "gemini:gemini-3.5-flash-lite", 50),
         ("GPT-OSS 20B in the shadow of the demo team", "shadow", None, "groq:openai/gpt-oss-20b", 50)]


async def main() -> None:
    async with session() as db, db.begin():
        for name, kind, control, candidate, pct in TESTS:
            made = await db.execute(text(
                "INSERT INTO experiments (name, kind, team_id, control_model, candidate_model, traffic_pct, created_by) "
                "SELECT CAST(:n AS varchar), :k, t.id, :c, m.id, :p, 'setup' FROM teams t, provider_models m WHERE t.slug = 'refund-resolution' AND m.id = :m "
                "AND NOT EXISTS (SELECT 1 FROM experiments e WHERE e.name = CAST(:n AS varchar) AND e.status = 'running') RETURNING id"),
                {"n": name, "k": kind, "c": control, "m": candidate, "p": pct})
            print(name, "started" if made.first() else "unchanged")
    await bump_epoch()


if __name__ == "__main__":
    asyncio.run(main())
