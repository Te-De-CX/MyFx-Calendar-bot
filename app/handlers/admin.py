"""Admin dashboard — gated by the is_admin flag."""

import logging
from datetime import timedelta

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import BTN, DIVIDER
from app.db.models import (
    Destination, EconomicEvent, Notification, Payment, SubscriptionPlan, User,
)
from app.utils.timezones import utcnow

log = logging.getLogger(__name__)
router = Router(name="admin")
settings = get_settings()


class PlanForm(StatesGroup):
    """FSM states for plan CRUD."""
    add_name = State()
    add_duration = State()
    add_price = State()
    edit_value = State()


# ---------------------------------------------------------------- keyboards
def _admin_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💳 Manage Plans", callback_data="admin:plans")],
    ])


def _plans_list_kb(plans: list[SubscriptionPlan]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for plan in plans:
        status = "🟢" if plan.is_active else "⚪️"
        price = plan.price_cents / 100
        rows.append([InlineKeyboardButton(
            text=f"{status} {plan.name}  ·  ${price:.2f}  ·  {plan.duration_days}d",
            callback_data=f"admin:plans:view:{plan.id}",
        )])
    rows.append([
        InlineKeyboardButton(text="➕ Add Plan", callback_data="admin:plans:add"),
    ])
    rows.append([
        InlineKeyboardButton(text="⬅️ Back to Dashboard", callback_data="admin:menu"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _plan_detail_kb(plan: SubscriptionPlan) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="✏️ Name",
                callback_data=f"admin:plans:edit:{plan.id}:name",
            ),
            InlineKeyboardButton(
                text="⏱ Duration",
                callback_data=f"admin:plans:edit:{plan.id}:duration",
            ),
            InlineKeyboardButton(
                text="💰 Price",
                callback_data=f"admin:plans:edit:{plan.id}:price",
            ),
        ],
        [
            InlineKeyboardButton(
                text="⚪️ Disable" if plan.is_active else "🟢 Enable",
                callback_data=f"admin:plans:toggle:{plan.id}",
            ),
        ],
        [
            InlineKeyboardButton(
                text="🗑 Delete",
                callback_data=f"admin:plans:delete:{plan.id}",
            ),
        ],
        [
            InlineKeyboardButton(text="⬅️ Back to plans", callback_data="admin:plans"),
        ],
    ])


def _plan_confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Create plan", callback_data="admin:plans:add_confirm")],
        [InlineKeyboardButton(text="❌ Cancel", callback_data="admin:plans")],
    ])


def _plan_delete_confirm_kb(plan_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="✅ Yes, delete permanently",
            callback_data=f"admin:plans:delete_yes:{plan_id}",
        )],
        [InlineKeyboardButton(
            text="❌ Cancel",
            callback_data=f"admin:plans:view:{plan_id}",
        )],
    ])


def _cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Cancel", callback_data="admin:plans")],
    ])


async def _require_admin(call: CallbackQuery, is_admin: bool) -> bool:
    """Guard helper for every admin callback handler."""
    if not is_admin:
        await call.answer("Not authorised.", show_alert=True)
        return False
    return True


# ---------------------------------------------------------------- dashboard
@router.message(F.text == BTN.ADMIN)
async def admin_dashboard(message: Message, session: AsyncSession, is_admin: bool) -> None:
    if not is_admin:
        log.warning(
            "non-admin tapped Admin button: user_id=%s",
            message.from_user.id if message.from_user else "?",
        )
        await message.answer("Not authorised.")
        return

    now = utcnow()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_ahead = now + timedelta(hours=24)

    total_users = (await session.execute(select(func.count(User.id)))).scalar_one()
    active_users = (
        await session.execute(
            select(func.count(User.id)).where(User.is_blocked.is_(False))
        )
    ).scalar_one()
    onboarded_users = (
        await session.execute(
            select(func.count(User.id)).where(User.onboarded_at.is_not(None))
        )
    ).scalar_one()

    total_dest = (await session.execute(select(func.count(Destination.id)))).scalar_one()
    active_dest = (
        await session.execute(
            select(func.count(Destination.id)).where(Destination.is_active.is_(True))
        )
    ).scalar_one()
    channels = (
        await session.execute(
            select(func.count(Destination.id)).where(
                Destination.destination_type == "channel",
                Destination.is_active.is_(True),
            )
        )
    ).scalar_one()
    groups = (
        await session.execute(
            select(func.count(Destination.id)).where(
                Destination.destination_type == "group",
                Destination.is_active.is_(True),
            )
        )
    ).scalar_one()

    total_events = (await session.execute(select(func.count(EconomicEvent.id)))).scalar_one()
    upcoming_24h = (
        await session.execute(
            select(func.count(EconomicEvent.id)).where(
                EconomicEvent.event_time >= now,
                EconomicEvent.event_time <= day_ahead,
            )
        )
    ).scalar_one()
    with_actual = (
        await session.execute(
            select(func.count(EconomicEvent.id)).where(
                EconomicEvent.actual.is_not(None)
            )
        )
    ).scalar_one()

    sent_today = (
        await session.execute(
            select(func.count(Notification.id)).where(
                Notification.status == "sent",
                Notification.sent_at >= day_start,
            )
        )
    ).scalar_one()
    pending = (
        await session.execute(
            select(func.count(Notification.id)).where(Notification.status == "pending")
        )
    ).scalar_one()
    failed_total = (
        await session.execute(
            select(func.count(Notification.id)).where(Notification.status == "failed")
        )
    ).scalar_one()

    await message.answer(
        "🛠 <b>ADMIN DASHBOARD</b>\n"
        "<i>Live snapshot · updates on each tap</i>\n\n"
        f"{DIVIDER}\n\n"
        f"👥 <b>Users</b>\n"
        f"   Total: {total_users}  ·  Active: {active_users}\n"
        f"   Onboarded: {onboarded_users}\n\n"
        f"📩 <b>Destinations</b>\n"
        f"   Active: {active_dest} / {total_dest} total\n"
        f"   Groups: {groups}  ·  Channels: {channels}\n\n"
        f"📅 <b>Events</b>\n"
        f"   Total: {total_events}  ·  Next 24h: {upcoming_24h}\n"
        f"   With actual: {with_actual}\n\n"
        f"📢 <b>Notifications</b>\n"
        f"   Sent today: {sent_today}\n"
        f"   Pending: {pending}\n"
        f"   Failed (all-time): {failed_total}\n\n"
        f"{DIVIDER}\n\n"
        f"⚙️ <b>Sync</b>\n"
        f"   Bulk calendar: every {settings.event_sync_interval // 3600}h\n"
        f"   Changes feed: every {settings.actual_refresh_interval // 60}m\n"
        f"   Scheduler tick: every {settings.scheduler_tick}s",
        reply_markup=_admin_menu_kb(),
    )


@router.callback_query(F.data == "admin:menu")
async def admin_menu_callback(call: CallbackQuery, is_admin: bool) -> None:
    if not await _require_admin(call, is_admin):
        return
    await call.answer()
    # Re-render the dashboard as an edit of the message the inline button was on.
    # Fall back to fresh message if edit fails.
    try:
        await call.message.edit_text(
            "🏠 <b>Admin Dashboard</b>\n\n"
            "Tap <b>🛠 Admin</b> in the reply keyboard to refresh statistics.",
            reply_markup=_admin_menu_kb(),
        )
    except Exception:
        await call.message.answer(
            "🏠 <b>Admin Dashboard</b>",
            reply_markup=_admin_menu_kb(),
        )


# ---------------------------------------------------------------- plan list
@router.callback_query(F.data == "admin:plans")
async def list_plans(
    call: CallbackQuery, session: AsyncSession, is_admin: bool
) -> None:
    if not await _require_admin(call, is_admin):
        return
    await call.answer()

    plans = list(
        (await session.execute(
            select(SubscriptionPlan).order_by(SubscriptionPlan.display_order, SubscriptionPlan.id)
        )).scalars().all()
    )

    if not plans:
        text = (
            "💳 <b>SUBSCRIPTION PLANS</b>\n\n"
            "No plans yet. Tap <b>➕ Add Plan</b> to create your first one."
        )
    else:
        lines = ["💳 <b>SUBSCRIPTION PLANS</b>", "", f"<i>{len(plans)} plan(s)</i>", ""]
        for p in plans:
            status = "🟢 active" if p.is_active else "⚪️ disabled"
            price = p.price_cents / 100
            lines.append(f"<b>{p.name}</b> — ${price:.2f} / {p.duration_days} days · {status}")
        text = "\n".join(lines)

    try:
        await call.message.edit_text(text, reply_markup=_plans_list_kb(plans))
    except Exception:
        await call.message.answer(text, reply_markup=_plans_list_kb(plans))


# ---------------------------------------------------------------- plan detail
@router.callback_query(F.data.startswith("admin:plans:view:"))
async def view_plan(
    call: CallbackQuery, session: AsyncSession, is_admin: bool
) -> None:
    if not await _require_admin(call, is_admin):
        return
    plan_id = int(call.data.split(":")[3])
    plan = await session.get(SubscriptionPlan, plan_id)
    if plan is None:
        await call.answer("Plan not found", show_alert=True)
        return

    await call.answer()
    price = plan.price_cents / 100
    text = (
        f"💳 <b>{plan.name}</b>\n\n"
        f"⏱ Duration: <b>{plan.duration_days} days</b>\n"
        f"💰 Price: <b>${price:.2f} {plan.currency}</b>\n"
        f"📊 Display order: {plan.display_order}\n"
        f"📡 Status: <b>{'🟢 active' if plan.is_active else '⚪️ disabled'}</b>\n\n"
        f"<i>Plan ID: {plan.id}</i>"
    )
    try:
        await call.message.edit_text(text, reply_markup=_plan_detail_kb(plan))
    except Exception:
        await call.message.answer(text, reply_markup=_plan_detail_kb(plan))


# ---------------------------------------------------------------- toggle active
@router.callback_query(F.data.startswith("admin:plans:toggle:"))
async def toggle_plan(
    call: CallbackQuery, session: AsyncSession, is_admin: bool
) -> None:
    if not await _require_admin(call, is_admin):
        return
    plan_id = int(call.data.split(":")[3])
    plan = await session.get(SubscriptionPlan, plan_id)
    if plan is None:
        await call.answer("Plan not found", show_alert=True)
        return

    plan.is_active = not plan.is_active
    await session.commit()
    await call.answer("Enabled" if plan.is_active else "Disabled")

    # Re-render detail
    price = plan.price_cents / 100
    text = (
        f"💳 <b>{plan.name}</b>\n\n"
        f"⏱ Duration: <b>{plan.duration_days} days</b>\n"
        f"💰 Price: <b>${price:.2f} {plan.currency}</b>\n"
        f"📊 Display order: {plan.display_order}\n"
        f"📡 Status: <b>{'🟢 active' if plan.is_active else '⚪️ disabled'}</b>\n\n"
        f"<i>Plan ID: {plan.id}</i>"
    )
    try:
        await call.message.edit_text(text, reply_markup=_plan_detail_kb(plan))
    except Exception:
        pass


# ---------------------------------------------------------------- delete
@router.callback_query(F.data.startswith("admin:plans:delete:"))
async def delete_plan_prompt(
    call: CallbackQuery, session: AsyncSession, is_admin: bool
) -> None:
    if not await _require_admin(call, is_admin):
        return
    # Guard against matching "delete_yes:" — that's handled below
    if call.data.startswith("admin:plans:delete_yes:"):
        return
    plan_id = int(call.data.split(":")[3])
    plan = await session.get(SubscriptionPlan, plan_id)
    if plan is None:
        await call.answer("Plan not found", show_alert=True)
        return

    # Check for payment history — refuse hard delete if any
    payment_count = (
        await session.execute(
            select(func.count(Payment.id)).where(Payment.plan_id == plan_id)
        )
    ).scalar_one()

    if payment_count > 0:
        await call.answer(
            f"This plan has {payment_count} payment(s) referencing it. "
            "Disable it instead of deleting.",
            show_alert=True,
        )
        return

    await call.answer()
    text = (
        f"🗑 <b>Delete plan?</b>\n\n"
        f"<b>{plan.name}</b> — ${plan.price_cents / 100:.2f} / {plan.duration_days} days\n\n"
        f"This is permanent. No payments reference this plan, so deletion is safe."
    )
    try:
        await call.message.edit_text(
            text, reply_markup=_plan_delete_confirm_kb(plan_id)
        )
    except Exception:
        await call.message.answer(
            text, reply_markup=_plan_delete_confirm_kb(plan_id)
        )


@router.callback_query(F.data.startswith("admin:plans:delete_yes:"))
async def delete_plan_confirm(
    call: CallbackQuery, session: AsyncSession, is_admin: bool
) -> None:
    if not await _require_admin(call, is_admin):
        return
    plan_id = int(call.data.split(":")[3])
    plan = await session.get(SubscriptionPlan, plan_id)
    if plan is None:
        await call.answer("Plan already deleted", show_alert=True)
        return

    await session.delete(plan)
    await session.commit()
    await call.answer("Plan deleted")
    await list_plans(call, session, is_admin)


# ---------------------------------------------------------------- add flow (FSM)
@router.callback_query(F.data == "admin:plans:add")
async def add_plan_start(
    call: CallbackQuery, state: FSMContext, is_admin: bool
) -> None:
    if not await _require_admin(call, is_admin):
        return
    await state.clear()
    await call.answer()
    await state.set_state(PlanForm.add_name)
    await call.message.answer(
        "➕ <b>NEW PLAN</b>\n\n"
        "<b>Step 1 of 3 — Name</b>\n\n"
        "Send the plan name (e.g. <i>1 Month</i>, <i>Quarterly</i>).",
        reply_markup=_cancel_kb(),
    )


@router.message(PlanForm.add_name)
async def add_plan_name(message: Message, state: FSMContext, is_admin: bool) -> None:
    if not is_admin:
        await state.clear()
        return
    name = (message.text or "").strip()
    if not name or len(name) > 64:
        await message.answer(
            "Name must be 1–64 characters. Try again.",
            reply_markup=_cancel_kb(),
        )
        return
    await state.update_data(name=name)
    await state.set_state(PlanForm.add_duration)
    await message.answer(
        f"<b>Name:</b> {name}\n\n"
        f"<b>Step 2 of 3 — Duration</b>\n\n"
        f"Send the duration in days (e.g. <code>30</code>, <code>90</code>, <code>365</code>).",
        reply_markup=_cancel_kb(),
    )


@router.message(PlanForm.add_duration)
async def add_plan_duration(message: Message, state: FSMContext, is_admin: bool) -> None:
    if not is_admin:
        await state.clear()
        return
    try:
        duration = int((message.text or "").strip())
        if duration < 1 or duration > 3650:
            raise ValueError
    except (ValueError, TypeError):
        await message.answer(
            "Duration must be a whole number between 1 and 3650 days. Try again.",
            reply_markup=_cancel_kb(),
        )
        return
    await state.update_data(duration_days=duration)
    await state.set_state(PlanForm.add_price)
    await message.answer(
        f"<b>Duration:</b> {duration} days\n\n"
        f"<b>Step 3 of 3 — Price</b>\n\n"
        f"Send the price in <b>USD cents</b> (e.g. <code>1500</code> for $15.00, "
        f"<code>4000</code> for $40.00).",
        reply_markup=_cancel_kb(),
    )


@router.message(PlanForm.add_price)
async def add_plan_price(
    message: Message, state: FSMContext, session: AsyncSession, is_admin: bool
) -> None:
    if not is_admin:
        await state.clear()
        return
    try:
        price_cents = int((message.text or "").strip())
        if price_cents < 1 or price_cents > 10_000_000:
            raise ValueError
    except (ValueError, TypeError):
        await message.answer(
            "Price must be a whole number of cents (e.g. 1500). Try again.",
            reply_markup=_cancel_kb(),
        )
        return

    data = await state.get_data()
    name = data.get("name")
    duration = data.get("duration_days")
    if not name or not duration:
        await state.clear()
        await message.answer("Session expired. Start again.", reply_markup=_admin_menu_kb())
        return

    # Suggest display_order = max+1
    max_order = (
        await session.execute(
            select(func.coalesce(func.max(SubscriptionPlan.display_order), 0))
        )
    ).scalar_one()
    next_order = max_order + 1

    await state.update_data(price_cents=price_cents, display_order=next_order)

    price_str = f"${price_cents / 100:.2f}"
    await message.answer(
        "📋 <b>CONFIRM NEW PLAN</b>\n\n"
        f"<b>Name:</b> {name}\n"
        f"<b>Duration:</b> {duration} days\n"
        f"<b>Price:</b> {price_str} USD\n"
        f"<b>Display order:</b> {next_order}\n\n"
        f"Create this plan?",
        reply_markup=_plan_confirm_kb(),
    )


@router.callback_query(F.data == "admin:plans:add_confirm")
async def add_plan_confirm(
    call: CallbackQuery, state: FSMContext, session: AsyncSession, is_admin: bool
) -> None:
    if not await _require_admin(call, is_admin):
        return

    data = await state.get_data()
    name = data.get("name")
    duration = data.get("duration_days")
    price_cents = data.get("price_cents")
    display_order = data.get("display_order")

    if not (name and duration and price_cents and display_order is not None):
        await state.clear()
        await call.answer("Session expired. Start again.", show_alert=True)
        await list_plans(call, session, is_admin)
        return

    plan = SubscriptionPlan(
        name=name,
        duration_days=duration,
        price_cents=price_cents,
        currency="USD",
        is_active=True,
        display_order=display_order,
    )
    session.add(plan)
    await session.commit()
    await state.clear()

    await call.answer(f"✅ Created: {name}")
    await list_plans(call, session, is_admin)


# ---------------------------------------------------------------- edit flow
@router.callback_query(F.data.startswith("admin:plans:edit:"))
async def edit_plan_start(
    call: CallbackQuery, state: FSMContext, session: AsyncSession, is_admin: bool
) -> None:
    if not await _require_admin(call, is_admin):
        return
    parts = call.data.split(":")
    if len(parts) != 5:
        await call.answer("Malformed callback", show_alert=True)
        return
    plan_id = int(parts[3])
    field = parts[4]

    if field not in {"name", "duration", "price"}:
        await call.answer("Invalid field", show_alert=True)
        return

    plan = await session.get(SubscriptionPlan, plan_id)
    if plan is None:
        await call.answer("Plan not found", show_alert=True)
        return

    await state.clear()
    await state.set_state(PlanForm.edit_value)
    await state.update_data(plan_id=plan_id, field=field)
    await call.answer()

    prompts = {
        "name": "Send the new name.",
        "duration": "Send the new duration in days (whole number).",
        "price": "Send the new price in USD cents (e.g. 1500 for $15.00).",
    }
    await call.message.answer(
        f"✏️ <b>EDIT {field.upper()}</b>\n\n"
        f"Current plan: <b>{plan.name}</b>\n\n"
        f"{prompts[field]}",
        reply_markup=_cancel_kb(),
    )


@router.message(PlanForm.edit_value)
async def edit_plan_value(
    message: Message, state: FSMContext, session: AsyncSession, is_admin: bool
) -> None:
    if not is_admin:
        await state.clear()
        return

    data = await state.get_data()
    plan_id = data.get("plan_id")
    field = data.get("field")
    if plan_id is None or field is None:
        await state.clear()
        await message.answer("Session expired.", reply_markup=_admin_menu_kb())
        return

    plan = await session.get(SubscriptionPlan, plan_id)
    if plan is None:
        await state.clear()
        await message.answer("Plan no longer exists.", reply_markup=_admin_menu_kb())
        return

    text = (message.text or "").strip()

    if field == "name":
        if not text or len(text) > 64:
            await message.answer("Name must be 1–64 characters. Try again.", reply_markup=_cancel_kb())
            return
        plan.name = text
    elif field == "duration":
        try:
            duration = int(text)
            if duration < 1 or duration > 3650:
                raise ValueError
        except (ValueError, TypeError):
            await message.answer("Duration must be a whole number 1–3650. Try again.", reply_markup=_cancel_kb())
            return
        plan.duration_days = duration
    elif field == "price":
        try:
            price_cents = int(text)
            if price_cents < 1 or price_cents > 10_000_000:
                raise ValueError
        except (ValueError, TypeError):
            await message.answer("Price must be a whole number of cents. Try again.", reply_markup=_cancel_kb())
            return
        plan.price_cents = price_cents

    await session.commit()
    await state.clear()

    # Re-render detail
    price = plan.price_cents / 100
    detail_text = (
        f"💳 <b>{plan.name}</b>\n\n"
        f"⏱ Duration: <b>{plan.duration_days} days</b>\n"
        f"💰 Price: <b>${price:.2f} {plan.currency}</b>\n"
        f"📊 Display order: {plan.display_order}\n"
        f"📡 Status: <b>{'🟢 active' if plan.is_active else '⚪️ disabled'}</b>\n\n"
        f"<i>Plan ID: {plan.id}</i>"
    )
    await message.answer(
        f"✅ Plan updated.\n\n{detail_text}",
        reply_markup=_plan_detail_kb(plan),
    )