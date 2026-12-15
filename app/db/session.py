from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings

engine_options = {"pool_pre_ping": True}
if settings.app_env.lower() == "test":
    # Avoid reusing asyncpg connections across pytest event loops.
    engine_options["poolclass"] = NullPool
else:
    engine_options.update(pool_size=10, max_overflow=20, pool_recycle=1800)

engine = create_async_engine(settings.database_url, **engine_options)
SessionFactory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionFactory() as session:
        yield session


async def set_tenant_context(session: AsyncSession, tenant_id: str) -> None:
    """Set transaction-local tenant identity for PostgreSQL RLS policies."""
    if not tenant_id or len(tenant_id) > 120:
        raise ValueError("A valid tenant ID is required for database access")
    await session.execute(
        text("SELECT set_config('app.tenant_id', :tenant_id, true)"),
        {"tenant_id": tenant_id},
    )
