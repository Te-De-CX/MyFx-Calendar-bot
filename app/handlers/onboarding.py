import logging
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import (
    ALL_CURRENCIES, ALL_INSTRUMENTS, CURRENCY_LABEL, DIVIDER, INSTRUMENT_LABEL,
)
from app.db.models import User
from app.keyboards.inline import (
    MultiSelectSpec, Option, filter_mode_menu, render_multiselect, render_multiselect_text,
    result_notifications_kb, timezone_popular_kb, timezone_type_back_kb,
)
from app.keyboards.reply import main_menu

log = logging.getLogger(__name__)
router = Router(name="onboarding")


class OnbForm(StatesGroup):
    typing_timezone = State()


# ------------------------------------------------------------------ specs
IMPACT_SPEC = MultiSelectSpec(
    key="imp",
    title="📊 News Impact",
    subtitle="Which impact levels do you want to receive?",
    columns=1,
    options=[
        Option("high", "🔴 High Impact"),
        Option("medium", "🟠 Medium Impact"),
        Option("low", "🟢 Low Impact"),
    ],
)

CURRENCY_SPEC = MultiSelectSpec(
    key="cur",
    title="💱 Currencies",
    subtitle="Select the currencies you trade.",
    columns=3,
    allow_all=True,
    options=[Option(code, CURRENCY_LABEL[code]) for code in ALL_CURRENCIES],
)

INSTRUMENT_SPEC = MultiSelectSpec(
    key="ins",
    title="📈 Instruments",
    subtitle="Select the markets you trade.",
    columns=2,
    options=[Option(sym, INSTRUMENT_LABEL[sym]) for sym in ALL_INSTRUMENTS],
)

TIMING_SPEC = MultiSelectSpec(
    key="tim",
    title="⏰ Alert Timing",
    subtitle="When should we alert you? Pick as many as you like.",
    columns=1,
    options=[
        Option("1h", "1 hour before"),
        Option("30m", "30 minutes before"),
        Option("15m", "15 minutes before"),
        Option("5m", "5 minutes before"),
        Option("release", "At release"),
    ],
)

SESSION_SPEC = MultiSelectSpec(
    key="ses",
    title="🌍 Trading Sessions",
    subtitle="Which session opens should we announce?",
    columns=1,
    options=[
        Option("sydney", "🇦🇺 Sydney"),
        Option("tokyo", "🇯🇵 Tokyo"),
        Option("london", "🇬🇧 London"),
        Option("new_york", "🇺🇸 New York"),
    ],
)

SUMMARY_SPEC = MultiSelectSpec(
    key="sum",
    title="📬 Market Summaries",
    subtitle="Morning previews of the day's and week's releases (7 AM local).",
    columns=1,
    options=[
        Option("daily", "📊 Daily summary (every morning)"),
        Option("weekly", "📆 Weekly summary (every Monday)"),
    ],
)

SPECS: dict[str, MultiSelectSpec] = {
    s.key: s for s in (
        IMPACT_SPEC, CURRENCY_SPEC, INSTRUMENT_SPEC, TIMING_SPEC, SESSION_SPEC, SUMMARY_SPEC,
    )
}

FIELD_ATTR = {
    "imp": None,
    "cur": ("currencies", True),
    "ins": ("instruments", True),
    "tim": None,
    "ses": None,
    "sum": None,
}

IMPACT_ATTR = {"high": "high_impact", "medium": "medium_impact", "low": "low_impact"}
TIMING_ATTR = {
    "1h": "alert_1h", "30m": "alert_30m", "15m": "alert_15m",
    "5m": "alert_5m", "release": "alert_release",
}
SESSION_ATTR = {
    "sydney": "session_sydney", "tokyo": "session_tokyo",
    "london": "session_london", "new_york": "session_new_york",
}
SUMMARY_ATTR = {"daily": "daily_summary", "weekly": "weekly_summary"}


# ------------------------------------------------------------------ entry
@router.callback_query(F.data == "onb:start")
async def begin(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    try:
        await call.answer()
    except TelegramNetworkError:
        pass
    await _show(call, session, user, IMPACT_SPEC)
    user.onboarding_step = "imp"
    await session.commit()


@router.callback_query(F.data.startswith("onb:mode:"))
async def choose_filter_mode(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    mode = call.data.split(":")[2]
    user.preferences.filter_type = mode
    await session.commit()
    await call.answer()
    spec = CURRENCY_SPEC if mode == "currency" else INSTRUMENT_SPEC
    await _show(call, session, user, spec)


# ------------------------------------------------------------------ multiselect engine
@router.callback_query(F.data.startswith("ms:"))
async def handle_multiselect(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    _, field, value = call.data.split(":", 2)
    spec = SPECS.get(field)
    if spec is None:
        log.warning("unknown multiselect spec: %r", field)
        await call.answer("Unknown option", show_alert=False)
        return

    prefs = user.preferences

    if value == "__done__":
        await call.answer()
        await _advance(call, session, user, field)
        return

    _apply_toggle(prefs, field, value)
    await session.commit()

    selected = _selected(prefs, field)
    await call.answer()

    from app.handlers.preferences import render_cur_ins_with_mode
    text, markup = render_cur_ins_with_mode(spec, selected, prefs.filter_type)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        raise


def _apply_toggle(prefs, field: str, value: str) -> None:
    if field == "imp":
        attr = IMPACT_ATTR[value]
        setattr(prefs, attr, not getattr(prefs, attr))
        return

    if field == "tim":
        attr = TIMING_ATTR[value]
        setattr(prefs, attr, not getattr(prefs, attr))
        return

    if field == "ses":
        attr = SESSION_ATTR[value]
        setattr(prefs, attr, not getattr(prefs, attr))
        return

    if field == "sum":
        attr = SUMMARY_ATTR[value]
        setattr(prefs, attr, not getattr(prefs, attr))
        return

    attr, _ = FIELD_ATTR[field]
    current = set(getattr(prefs, attr) or [])

    if value == "__all__":
        current = set() if current else {"__all__"}
    elif "__all__" in current:
        current.discard("__all__")
        current.add(value)
    elif value in current:
        current.discard(value)
    else:
        current.add(value)

    setattr(prefs, attr, sorted(current))


def _selected(prefs, field: str) -> set[str]:
    if field == "imp":
        return {v for v, a in IMPACT_ATTR.items() if getattr(prefs, a)}
    if field == "tim":
        return {v for v, a in TIMING_ATTR.items() if getattr(prefs, a)}
    if field == "ses":
        return {v for v, a in SESSION_ATTR.items() if getattr(prefs, a)}
    if field == "sum":
        return {v for v, a in SUMMARY_ATTR.items() if getattr(prefs, a)}
    attr, _ = FIELD_ATTR[field]
    return set(getattr(prefs, attr) or [])


# ------------------------------------------------------------------ flow
async def _show(call: CallbackQuery, session, user: User, spec: MultiSelectSpec) -> None:
    selected = _selected(user.preferences, spec.key)
    from app.handlers.preferences import render_cur_ins_with_mode
    text, markup = render_cur_ins_with_mode(
        spec, selected, user.preferences.filter_type,
    )
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        log.warning("edit_text failed in _show, sending new message: %s", exc)
        await call.message.answer(text, reply_markup=markup)


async def _show_via_message(message: Message, user: User, spec: MultiSelectSpec) -> None:
    selected = _selected(user.preferences, spec.key)
    from app.handlers.preferences import render_cur_ins_with_mode
    text, markup = render_cur_ins_with_mode(
        spec, selected, user.preferences.filter_type,
    )
    await message.answer(text, reply_markup=markup)


async def _advance(call: CallbackQuery, session, user: User, field: str) -> None:
    prefs = user.preferences

    if field == "imp":
        if not any(getattr(prefs, a) for a in IMPACT_ATTR.values()):
            await call.answer("Pick at least one impact level.", show_alert=True)
            return
    elif field in ("cur", "ins"):
        if field == "cur" and not prefs.currencies:
            await call.answer("Select at least one currency.", show_alert=True)
            return
        if field == "ins" and not prefs.instruments:
            await call.answer("Select at least one instrument.", show_alert=True)
            return
    elif field == "tim":
        if not any(getattr(prefs, a) for a in TIMING_ATTR.values()):
            await call.answer("Pick at least one alert timing.", show_alert=True)
            return

    if user.is_onboarded:
        await _return_to_preferences(call, user)
        return

    if field == "imp":
        user.onboarding_step = "filter_mode"
        await session.commit()
        await call.message.edit_text(
            "🎯 <b>WHAT DO YOU TRADE?</b>\n\n"
            "To send you relevant alerts, we need to know what "
            "to watch. Two ways to tell us:\n\n"
            f"{DIVIDER}\n\n"
            "💱 <b>CURRENCIES</b>\n"
            "<i>\"I follow news by currency\"</i>\n"
            "→ You select USD, EUR, GBP...\n"
            "→ We alert you to US, Euro, UK economic events\n\n"
            "📈 <b>INSTRUMENTS</b>\n"
            "<i>\"I follow specific pairs\"</i>\n"
            "→ You select XAUUSD, EURUSD...\n"
            "→ We alert you to anything that moves them\n\n"
            f"{DIVIDER}\n\n"
            "💡 Not sure? Pick Currencies — most traders start there.\n"
            "You can switch anytime without losing selections.",
            reply_markup=filter_mode_menu(),
        )
        return

    if field in ("cur", "ins"):
        user.onboarding_step = "tim"
        await session.commit()
        await _show(call, session, user, TIMING_SPEC)
        return

    if field == "tim":
        user.onboarding_step = "ses"
        await session.commit()
        await _show(call, session, user, SESSION_SPEC)
        return

    if field == "ses":
        user.onboarding_step = "result"
        await session.commit()
        await _show_result_notifications(call, session, user)
        return

    if field == "sum":
        await _finish(call, session, user)


async def _return_to_preferences(call: CallbackQuery, user: User) -> None:
    from app.handlers.preferences import build_preferences_message

    try:
        await call.answer("✅ Preferences updated")
    except Exception:
        pass

    text, markup = build_preferences_message(user)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        await call.message.answer(text, reply_markup=markup)


async def _finish(call: CallbackQuery, session, user: User) -> None:
    if user.is_onboarded:
        return

    user.onboarding_step = "gate"
    await session.commit()

    from app.handlers.gate import show_gate_screen

    await show_gate_screen(call.message, user)


# ------------------------------------------------------------------ result notifications step
async def _show_result_notifications(
    call: CallbackQuery, session, user: User,
) -> None:
    text = (
        "📢 <b>RESULT NOTIFICATIONS</b>\n\n"
        "Receive the actual number — i.e. the result of that "
        "news event — after it releases?\n\n"
        "For example: <i>\"CAD CPI m/m — Actual: 0.3%\"</i>\n\n"
        "You can change this anytime in 📊 Preferences."
    )
    try:
        await call.message.edit_text(text, reply_markup=result_notifications_kb())
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.callback_query(F.data.startswith("onb:result:"))
async def result_choice(
    call: CallbackQuery, session: AsyncSession, user: User,
) -> None:
    choice = call.data.split(":")[2]
    if choice not in ("enable", "skip"):
        await call.answer("Unknown choice", show_alert=True)
        return

    user.preferences.alert_result = (choice == "enable")
    user.onboarding_step = "tz"
    await session.commit()
    await call.answer()
    await _show_timezone(call, session, user)


# ------------------------------------------------------------------ timezone step
async def _show_timezone(
    call: CallbackQuery, session, user: User,
) -> None:
    text = (
        "🌍 <b>YOUR TIMEZONE</b>\n\n"
        "All times in alerts, calendar, and summaries will be "
        "shown in your local timezone.\n\n"
        f"Current timezone: <code>{user.timezone}</code>\n\n"
        f"{DIVIDER}\n\n"
        "Pick from popular choices, or type any IANA timezone:"
    )
    try:
        await call.message.edit_text(
            text, reply_markup=timezone_popular_kb(user.timezone),
        )
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        raise


@router.callback_query(F.data.startswith("onb:tz:set:"))
async def tz_preset_choice(
    call: CallbackQuery, session: AsyncSession, user: User, state: FSMContext,
) -> None:
    await state.clear()
    iana = call.data.split(":", 3)[3]
    try:
        ZoneInfo(iana)
    except (ZoneInfoNotFoundError, ValueError):
        await call.answer("Invalid timezone preset", show_alert=True)
        return

    user.timezone = iana
    user.onboarding_step = "sum"
    await session.commit()
    await call.answer(f"Set to {iana}")
    await _show(call, session, user, SUMMARY_SPEC)


@router.callback_query(F.data == "onb:tz:keep")
async def tz_keep(
    call: CallbackQuery, session: AsyncSession, user: User, state: FSMContext,
) -> None:
    await state.clear()
    user.onboarding_step = "sum"
    await session.commit()
    await call.answer()
    await _show(call, session, user, SUMMARY_SPEC)


@router.callback_query(F.data == "onb:tz:type")
async def tz_type_start(
    call: CallbackQuery, user: User, state: FSMContext,
) -> None:
    await state.set_state(OnbForm.typing_timezone)
    await call.answer()
    try:
        await call.message.edit_text(
            "🌍 <b>TYPE YOUR TIMEZONE</b>\n\n"
            "Send a valid IANA timezone name. Examples:\n"
            "• <code>Africa/Lagos</code>\n"
            "• <code>Europe/London</code>\n"
            "• <code>America/New_York</code>\n\n"
            "Or tap below to pick from the popular list.",
            reply_markup=timezone_type_back_kb(),
        )
    except TelegramBadRequest:
        pass


@router.callback_query(F.data == "onb:tz:back")
async def tz_back(
    call: CallbackQuery, session: AsyncSession, user: User, state: FSMContext,
) -> None:
    await state.clear()
    await call.answer()
    await _show_timezone(call, session, user)


@router.message(OnbForm.typing_timezone)
async def tz_type_received(
    message: Message, session: AsyncSession, user: User, state: FSMContext,
) -> None:
    tz_input = (message.text or "").strip()
    try:
        ZoneInfo(tz_input)
    except (ZoneInfoNotFoundError, ValueError):
        await message.answer(
            f"❌ <code>{tz_input or '(empty)'}</code> isn't a valid timezone.\n\n"
            f"Try again (e.g. <code>Africa/Lagos</code>), or tap below to pick from the list.",
            reply_markup=timezone_type_back_kb(),
        )
        return

    await state.clear()
    user.timezone = tz_input
    user.onboarding_step = "sum"
    await session.commit()
    await message.answer(f"✅ Timezone set to <code>{tz_input}</code>")
    await _show_via_message(message, user, SUMMARY_SPEC)


# ------------------------------------------------------------------ guard
@router.message(F.text == "✖️ Cancel")
async def cancel(
    message: Message, session: AsyncSession, user: User, state: FSMContext, is_admin: bool,
) -> None:
    await state.clear()
    await message.answer("Cancelled.", reply_markup=main_menu(is_admin=is_admin))