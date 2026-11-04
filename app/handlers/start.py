from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import BTN, DIVIDER
from app.db.models import User
from app.handlers.gate import show_gate_screen
from app.keyboards.inline import setup_prompt
from app.keyboards.reply import main_menu

router = Router(name="start")

WELCOME = (
    "👋 <b>Welcome to MyFx Calendar</b>\n"
    "<b>Created by @AutogramLab_bot</b>\n\n"
    "Your personal economic-news and trading-session assistant, "
    "right inside Telegram.\n\n"
    f"{DIVIDER}\n\n"
    "📅 <b>Personalised calendar</b>\n"
    "Filter by impact, currency, or instrument.\n\n"
    "🔔 <b>Timely alerts</b>\n"
    "Get notified before major releases and when results drop.\n\n"
    "🕐 <b>Session opens</b>\n"
    "Sydney, Tokyo, London, and New York.\n\n"
    "📩 <b>Your destinations</b>\n"
    "Personal chat, groups, or channels.\n\n"
    f"{DIVIDER}\n\n"
    "📡 <b>Coverage</b>\n"
    "US, UK, Euro-area aggregate, Japan, China, South Korea, "
    "Australia, Canada, Switzerland, New Zealand, and others — "
    "covering the core releases that drive <b>XAUUSD, EURUSD, GBPUSD, "
    "USDJPY, US indices and BTC</b>.\n\n"
    "<i>National eurozone releases (France, Italy, Spain) and most "
    "emerging-market countries are not currently included.</i>\n\n"
    f"{DIVIDER}\n\n"
    "🛠 <b>Built by AutoGramLab</b>\n\n"
    "🤖 <a href=\"https://t.me/AutogramLab_bot\">@AutogramLab_bot</a>\n"
    "📢 <a href=\"https://t.me/autogramlab\">@autogramlab</a>\n"
    "🌐 <a href=\"https://autogramlab.com\">autogramlab.com</a>\n\n"
    f"{DIVIDER}\n\n"
    "Let's set up your alerts."
)


@router.message(CommandStart())
async def cmd_start(message: Message, session: AsyncSession, user: User, is_admin: bool) -> None:
    if user.is_onboarded:
        await message.answer(
            "🏠 <b>Dashboard</b>\n\n"
            "Everything's one tap away. Pick an option below.",
            reply_markup=main_menu(is_admin=is_admin),
        )
        return

    if user.onboarding_step == "gate":
        await show_gate_screen(message, user)
        return

    await message.answer(WELCOME, reply_markup=setup_prompt())


@router.message(F.text == BTN.DASHBOARD)
async def dashboard(message: Message, user: User, is_admin: bool) -> None:
    if not user.is_onboarded:
        await show_gate_screen(message, user)
        return

    await message.answer(
        "🏠 <b>Dashboard</b>\n\n"
        "Everything's one tap away. Pick an option below.",
        reply_markup=main_menu(is_admin=is_admin),
    )