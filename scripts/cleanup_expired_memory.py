"""Run expired customer-memory cleanup once.

Schedule this command every 15 minutes using the deployment platform scheduler.
"""
import asyncio
import structlog

from app.tools.customer_memory import cleanup_expired_customer_memory

logger = structlog.get_logger()


async def main() -> None:
    deleted = await cleanup_expired_customer_memory()
    logger.info("customer_memory_expiry_cleanup_completed", deleted_count=deleted)


if __name__ == "__main__":
    asyncio.run(main())
