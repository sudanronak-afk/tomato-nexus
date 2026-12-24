import asyncio

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

from nexus.config import get_settings
from nexus.models import Base


def do_run(connection):
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def main():
    eng = create_async_engine(get_settings().database_url)
    async with eng.connect() as conn:
        await conn.run_sync(do_run)
        await conn.commit()
    await eng.dispose()


asyncio.run(main())
