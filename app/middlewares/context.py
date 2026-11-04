from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.config import get_settings
from app.db.base import SessionFactory
from app.db.repo import get_or_create_user

settings = get_settings()


class ContextMiddleware(BaseMiddleware):
    """Opens one session per update and injects user/session/is_admin."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user = data.get("event_from_user")
        if tg_user is None or tg_user.is_bot:
            return await handler(event, data)

        async with SessionFactory() as session:
            user = await get_or_create_user(session, tg_user)
            data["session"] = session
            data["user"] = user
            data["is_admin"] = tg_user.id in settings.admin_id_set
            data["tz"] = user.timezone

            # New users must finish onboarding before touching anything else
            if not user.is_onboarded and not _is_onboarding_exempt(event):
                data["needs_onboarding"] = True

            return await handler(event, data)


def _is_onboarding_exempt(event: TelegramObject) -> bool:
    if isinstance(event, Message):
        text = event.text or ""
        return text.startswith("/start") or text == "✖️ Cancel"
    if isinstance(event, CallbackQuery):
        return (event.data or "").startswith(("onb:", "ms:"))
    return False