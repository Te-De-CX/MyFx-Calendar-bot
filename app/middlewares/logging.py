"""Logs every incoming Telegram update before dispatch.

Set LOG_LEVEL=DEBUG in .env to also see the per-update lines. At the
default INFO level, only fallback/unhandled warnings and errors surface.

The purpose of this middleware is diagnosis, not audit: it exists so that
when a button "does nothing", you can see in the terminal whether the
callback even arrived, and if so, what its data string was.
"""

import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

log = logging.getLogger("econalert.updates")


class LoggingMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user = data.get("event_from_user")
        uid = getattr(tg_user, "id", "?")

        if isinstance(event, CallbackQuery):
            log.info("[CB] user=%s data=%r", uid, event.data)
        elif isinstance(event, Message):
            text = (event.text or "")[:80]
            log.info("[MSG] user=%s text=%r", uid, text)
        else:
            log.info("[UPD] type=%s", type(event).__name__)

        return await handler(event, data)