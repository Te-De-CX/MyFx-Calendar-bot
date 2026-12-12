"""Middleware that silently drops updates from non-private chats.

Rationale: the bot should never respond to messages or button taps coming
from a group or channel. Group members who type "📊 Preferences" in the
group must NOT trigger a preferences UI. Alerts destined for groups are
sent outbound via bot.send_message from the scheduler, not in response to
user messages — so blocking inbound updates here has no effect on alert
delivery.

Order matters: this middleware is registered FIRST on dp.message and
dp.callback_query so blocked updates never reach ContextMiddleware (which
would otherwise create a User row for the sender) or any handler.

dp.my_chat_member is a separate observer and does NOT register this
middleware — bot add/remove events from groups must still be processed
so destinations get created and deactivated properly.
"""

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject


class PrivateOnlyMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if isinstance(event, Message):
            # Only process messages sent in a private chat
            if event.chat.type != "private":
                return None
        elif isinstance(event, CallbackQuery):
            # Only process callback queries from private chats.
            # event.message may be None for inline-mode callbacks — allow those
            # (bot doesn't use inline mode today, but defensive).
            if event.message is not None and event.message.chat.type != "private":
                return None

        return await handler(event, data)