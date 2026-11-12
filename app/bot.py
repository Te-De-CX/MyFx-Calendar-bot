import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import ErrorEvent

from app.config import get_settings
from app.handlers import (
    admin,
    alerts,
    calendar,
    dashboard,
    destination_preferences,
    destinations,
    fallback,
    gate,
    onboarding,
    preferences,
    sessions,
    settings,
    start,
)
from app.middlewares.context import ContextMiddleware
from app.middlewares.logging import LoggingMiddleware

log = logging.getLogger(__name__)


def build_bot() -> Bot:
    return Bot(
        token=get_settings().bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


async def _on_error(event: ErrorEvent) -> bool:
    log.exception(
        "UNHANDLED EXCEPTION while processing update",
        exc_info=event.exception,
    )
    return True


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()

    context = ContextMiddleware()
    logging_mw = LoggingMiddleware()
    for observer in (dp.message, dp.callback_query, dp.my_chat_member):
        observer.middleware(context)
        observer.middleware(logging_mw)

    dp.errors.register(_on_error)

    # Order matters. `destination_preferences` is registered after
    # `destinations` so the `dst:*` callbacks reach the right handler first.
    # `dpm:*` and `dpms:*` namespaces only exist in destination_preferences.
    dp.include_router(start.router)
    dp.include_router(onboarding.router)
    dp.include_router(gate.router)
    dp.include_router(settings.router)
    dp.include_router(calendar.router)
    dp.include_router(sessions.router)
    dp.include_router(preferences.router)
    dp.include_router(destinations.router)
    dp.include_router(destination_preferences.router)
    dp.include_router(alerts.router)
    dp.include_router(admin.router)
    dp.include_router(dashboard.router)
    dp.include_router(fallback.router)

    return dp