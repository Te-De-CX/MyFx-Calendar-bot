"""Fallback router — MUST be registered last in app/bot.py.

Any callback that reaches this handler means: no other router matched its
callback_data. That's a bug (either a stale keyboard was rendered, or a
router registration is missing).

We log at WARNING so the terminal prints it under the default INFO level,
and we send a toast to the user so they know the button was received.
"""

import logging

from aiogram import Router
from aiogram.types import CallbackQuery

log = logging.getLogger(__name__)

router = Router(name="fallback")


@router.callback_query()
async def unhandled_callback(call: CallbackQuery) -> None:
    log.warning(
        "UNHANDLED CALLBACK data=%r user=%s message_id=%s",
        call.data,
        call.from_user.id if call.from_user else "?",
        call.message.message_id if call.message else "?",
    )
    try:
        await call.answer(
            f"⚠️ Unhandled button: {call.data!r}\n"
            "This is a bug — please report it.",
            show_alert=True,
        )
    except Exception:
        log.exception("failed to send unhandled-callback toast")