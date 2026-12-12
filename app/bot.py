import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import ErrorEvent

from app.config import get_settings
from app.handlers import (
    admin, alerts, calendar, dashboard, destination_preferences, destinations,
    fallback, gate, onboarding, payments, preferences, sessions, settings, start,
    subscription,
)
from app.middlewares.context import ContextMiddleware
from app.middlewares.logging import LoggingMiddleware
from app.middlewares.private_only import PrivateOnlyMiddleware

log = logging.getLogger(__name__)


def build_bot() -> Bot:
    return Bot(
        token=get_settings().bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


async def _on_error(event: ErrorEvent) -> bool:
    log.exception("UNHANDLED EXCEPTION while processing update", exc_info=event.exception)
    return True


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()

    private_only = PrivateOnlyMiddleware()
    context = ContextMiddleware()
    logging_mw = LoggingMiddleware()

    # Message + CallbackQuery: drop everything from non-private chats.
    # private_only runs first so blocked updates never create user rows
    # or trigger handlers.
    for observer in (dp.message, dp.callback_query):
        observer.middleware(private_only)
        observer.middleware(context)
        observer.middleware(logging_mw)

    # my_chat_member: bot add/remove in groups must still be processed.
    # No private_only here — that observer only sees bot-membership events.
    dp.my_chat_member.middleware(context)
    dp.my_chat_member.middleware(logging_mw)

    dp.errors.register(_on_error)

    dp.include_router(start.router)
    dp.include_router(onboarding.router)
    dp.include_router(gate.router)
    dp.include_router(settings.router)
    dp.include_router(calendar.router)
    dp.include_router(sessions.router)
    dp.include_router(preferences.router)
    dp.include_router(destinations.router)
    dp.include_router(destination_preferences.router)
    dp.include_router(subscription.router)
    dp.include_router(payments.router)
    dp.include_router(alerts.router)
    dp.include_router(admin.router)
    dp.include_router(dashboard.router)
    dp.include_router(fallback.router)

    return dp