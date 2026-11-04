import asyncio
import logging
import sys

from app.bot import build_bot, build_dispatcher
from app.config import get_settings
from app.db.base import engine, init_models
from app.workers.scheduler import NotificationScheduler

log = logging.getLogger(__name__)


async def run() -> None:
    settings = get_settings()
    await init_models()

    bot = build_bot()
    dp = build_dispatcher()

    scheduler = NotificationScheduler(bot)
    scheduler.start()

    log.info(" starting — polling")
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await scheduler.stop()
        await bot.session.close()
        await engine.dispose()
        log.info(" stopped")


def main() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        stream=sys.stdout,
    )
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    asyncio.run(run())


if __name__ == "__main__":
    main()