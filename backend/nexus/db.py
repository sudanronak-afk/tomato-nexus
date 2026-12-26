from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from .config import get_settings

_engine: AsyncEngine | None = None
_maker: async_sessionmaker[AsyncSession] | None = None
_auto: AsyncEngine | None = None


def engine() -> AsyncEngine:
    global _engine, _maker, _auto
    if _engine is None:
        s = get_settings()
        _engine = create_async_engine(s.database_url, pool_size=s.db_pool_size, max_overflow=10, pool_pre_ping=s.allow_db_sleep, pool_recycle=240 if s.allow_db_sleep else 1800)
        _maker = async_sessionmaker(_engine, expire_on_commit=False)
        _auto = _engine.execution_options(isolation_level="AUTOCOMMIT")  # built once: it is slow to build per query
    return _engine


def session() -> AsyncSession:
    engine()
    assert _maker is not None
    return _maker()


def autocommit() -> AsyncSession:
    """For single-statement work on the request path: saves the BEGIN and COMMIT round trips."""
    engine()
    return AsyncSession(_auto, expire_on_commit=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with session() as s:
        yield s


async def dispose() -> None:
    global _engine, _maker, _auto
    if _engine is not None:
        await _engine.dispose()
    _engine = _maker = _auto = None
