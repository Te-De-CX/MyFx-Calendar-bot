"""Subscription status and tier-change handlers.

Namespaces:
  sub:view:{dest_id}            — status screen
  sub:plans:{dest_id}           — plan picker
  sub:choose_plan:{dest_id}:{plan_id} — plan chosen → method picker or payment
  sub:free_ad:{dest_id}         — user self-downgrades to free_ad
  sub:downgrade:{dest_id}       — legacy alias for sub:free_ad
  sub:grace_continue:{dest_id}  — trial_grace → free_ad
  sub:grace_subscribe:{dest_id} — trial_grace → plan picker
"""

import logging
from datetime import timedelta

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Destination, SubscriptionPlan, User
from app.keyboards.inline import payment_method_picker_kb, subscription_status_kb
from app.services.payment_methods import get_available_methods
from app.utils.timezones import utcnow

log = logging.getLogger(__name__)
router = Router(name="subscription")
settings = get_settings()


async def _owned(session: AsyncSession, user: User, dest_id: int) -> Destination | None:
    dest = await session.get(Destination, dest_id)
    if dest is None or dest.owner_id != user.id:
        return None
    return dest


def _fmt_dt(dt) -> str:
    if dt is None:
        return "—"
    try:
        return dt.strftime("%d %b %Y")
    except Exception:
        return "—"


def _grace_hours_left(dest: Destination) -> int:
    if not dest.trial_expires_at:
        return 0
    grace_end = dest.trial_expires_at + timedelta(hours=settings.trial_grace_hours)
    return max(0, int((grace_end - utcnow()).total_seconds() // 3600))


def _status_text(dest: Destination) -> str:
    tier = dest.subscription_tier
    title = dest.chat_title or dest.destination_type.title()

    if tier is None:
        return (
            f"💳 <b>SUBSCRIPTION</b>\n\n"
            f"<b>{title}</b>\n\n"
            f"This destination has no subscription — legacy pass-through."
        )

    if tier == "trial":
        days_left = 0
        if dest.trial_expires_at:
            try:
                days_left = max(0, (dest.trial_expires_at - utcnow()).days)
            except Exception:
                pass
        return (
            f"💳 <b>MY SUBSCRIPTION</b>\n\n"
            f"<b>{title}</b>\n\n"
            f"<b>Current plan:</b> 🎁 Free trial\n"
            f"<b>Expires:</b> {_fmt_dt(dest.trial_expires_at)} ({days_left} day(s) left)\n\n"
            f"<i>Trial is ad-free. Upgrade or switch to Free + ad anytime.</I>"
        )

    if tier == "trial_grace":
        return (
            f"💳 <b>MY SUBSCRIPTION</b>\n\n"
            f"<b>{title}</b>\n\n"
            f"<b>Status:</b> ⏰ Trial ended — grace period\n"
            f"<b>Grace ends in:</b> {_grace_hours_left(dest)} hour(s)\n\n"
            f"Choose now to avoid auto-downgrade:\n"
            f"• 💳 Subscribe (ad-free)\n"
            f"• 📢 Free + ad"
        )

    if tier == "paid":
        days_left = 0
        if dest.paid_until:
            try:
                days_left = max(0, (dest.paid_until - utcnow()).days)
            except Exception:
                pass
        return (
            f"💳 <b>MY SUBSCRIPTION</b>\n\n"
            f"<b>{title}</b>\n\n"
            f"<b>Current plan:</b> 💳 Paid (ad-free)\n"
            f"<b>Expires:</b> {_fmt_dt(dest.paid_until)} ({days_left} day(s) left)\n\n"
            f"<i>Thank you for subscribing.</I>"
        )

    if tier in ("free_ad", "expired"):
        return (
            f"💳 <b>MY SUBSCRIPTION</b>\n\n"
            f"<b>{title}</b>\n\n"
            f"<b>Current plan:</b> 📢 Free + ad\n\n"
            f"A small ad appears below each alert. "
            f"Subscribe to remove ads and support the bot."
        )

    return (
        f"💳 <b>SUBSCRIPTION</b>\n\n"
        f"<b>{title}</b>\n\n"
        f"Unknown tier state: <code>{tier}</code>"
    )


@router.callback_query(F.data.startswith("sub:view:"))
async def view_subscription(
    call: CallbackQuery, session: AsyncSession, user: User
) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    await call.answer()
    try:
        await call.message.edit_text(
            _status_text(dest),
            reply_markup=subscription_status_kb(dest.id, dest.subscription_tier),
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


async def _apply_free_ad(
    call: CallbackQuery, session: AsyncSession, dest: Destination
) -> None:
    dest.subscription_tier = "free_ad"
    dest.trial_expires_at = None
    dest.paid_until = None
    await session.commit()
    await call.answer("Switched to Free + ad")
    try:
        await call.message.edit_text(
            _status_text(dest),
            reply_markup=subscription_status_kb(dest.id, dest.subscription_tier),
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.callback_query(F.data.startswith("sub:free_ad:"))
async def free_ad(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    # Paid users whose paid_until is still in the future cannot self-downgrade.
    # They paid for that time and the UI no longer offers a downgrade button
    # (see subscription_status_kb paid branch), but this guard also protects
    # against stale inline buttons in chat history. Grace DM path (paid_until
    # in past) still allows downgrade — that's the legitimate "subscription
    # expired, choose" moment.
    if dest.subscription_tier == "paid":
        if dest.paid_until and dest.paid_until > utcnow():
            await call.answer(
                "Your subscription is still active. "
                "You'll be able to switch after it expires.",
                show_alert=True,
            )
            return
    elif dest.subscription_tier not in ("trial", "trial_grace", "expired"):
        await call.answer("Nothing to downgrade", show_alert=True)
        return
    await _apply_free_ad(call, session, dest)


@router.callback_query(F.data.startswith("sub:downgrade:"))
async def downgrade_legacy(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    """Legacy alias for sub:free_ad."""
    await free_ad(call, session, user)


@router.callback_query(F.data.startswith("sub:grace_continue:"))
async def grace_continue(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    if dest.subscription_tier != "trial_grace":
        await call.answer("Grace period already ended", show_alert=True)
        return
    await _apply_free_ad(call, session, dest)


@router.callback_query(F.data.startswith("sub:grace_subscribe:"))
async def grace_subscribe(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    await _render_plan_picker(call, session, dest)


async def _render_plan_picker(
    call: CallbackQuery, session: AsyncSession, dest: Destination
) -> None:
    plans = list(
        (
            await session.execute(
                select(SubscriptionPlan)
                .where(SubscriptionPlan.is_active.is_(True))
                .order_by(SubscriptionPlan.display_order, SubscriptionPlan.id)
            )
        ).scalars().all()
    )

    await call.answer()

    if not plans:
        try:
            await call.message.edit_text(
                "💳 <b>PLANS</b>\n\n"
                "No plans available yet. Please try again later.",
                reply_markup=subscription_status_kb(dest.id, dest.subscription_tier),
            )
        except TelegramBadRequest:
            pass
        return

    lines = [
        "💳 <b>CHOOSE A PLAN</b>",
        "",
        f"<b>{dest.chat_title or dest.destination_type.title()}</b>",
        "",
    ]
    for p in plans:
        price = p.price_cents / 100
        lines.append(f"• {p.name} — <b>${price:.2f}</b> ({p.duration_days} days)")

    lines += ["", "<i>Tap a plan to continue to payment.</I>"]

    buttons: list[list[InlineKeyboardButton]] = []
    for p in plans:
        price = p.price_cents / 100
        buttons.append([InlineKeyboardButton(
            text=f"{p.name} — ${price:.2f}",
            callback_data=f"sub:choose_plan:{dest.id}:{p.id}",
        )])
    buttons.append([InlineKeyboardButton(
        text="⬅️ Back",
        callback_data=f"sub:view:{dest.id}",
    )])

    try:
        await call.message.edit_text(
            "\n".join(lines),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.callback_query(F.data.startswith("sub:plans:"))
async def show_plans(
    call: CallbackQuery, session: AsyncSession, user: User
) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    await _render_plan_picker(call, session, dest)


@router.callback_query(F.data.startswith("sub:choose_plan:"))
async def choose_plan(
    call: CallbackQuery, session: AsyncSession, user: User
) -> None:
    parts = call.data.split(":")
    if len(parts) != 4:
        await call.answer("Malformed callback", show_alert=True)
        return
    dest_id = int(parts[2])
    plan_id = int(parts[3])

    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    plan = await session.get(SubscriptionPlan, plan_id)
    if plan is None or not plan.is_active:
        await call.answer("Plan no longer available", show_alert=True)
        return

    methods = get_available_methods()
    if not methods:
        await call.answer(
            "No payment method is configured yet. Please contact support.",
            show_alert=True,
        )
        return

    # Single method → skip picker, go straight to instructions
    if len(methods) == 1:
        key = next(iter(methods.keys()))
        await call.answer()
        from app.handlers.payments import create_and_show_payment
        await create_and_show_payment(call, session, user, dest, plan, key)
        return

    # Multiple methods → show picker
    price = plan.price_cents / 100
    text = (
        f"💳 <b>{plan.name} — {plan.currency}</b>\n\n"
        f"<b>Amount:</b> ${price:.2f}\n"
        f"<b>Duration:</b> {plan.duration_days} days\n"
        f"<b>For:</b> {dest.chat_title or dest.destination_type.title()}\n\n"
        f"Choose how you'd like to pay:"
    )
    await call.answer()
    try:
        await call.message.edit_text(
            text,
            reply_markup=payment_method_picker_kb(dest.id, plan.id, methods),
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise