import logging

from aiogram import F, Router
from aiogram.types import Message

from app.constants import MAIN_MENU_TEXTS

log = logging.getLogger(__name__)
router = Router(name="dashboard")


@router.message(F.text)
async def fallback(message: Message) -> None:
    if message.text in MAIN_MENU_TEXTS:
        log.warning("UNHANDLED MENU BUTTON text=%r", message.text)
        await message.answer(
            "⚠️ This button isn't wired up yet.\n\n"
            "Please report it. The dashboard still works — try another option."
        )
        return

    await message.answer(
        "I didn't recognise that.\n\n"
        "Use the dashboard below, or /start to reset."
    )