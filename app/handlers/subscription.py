"""Subscription status and tier-change handlers (Task 2 UI redesign).

Card styles:
  Trial           — progress bar + benefits + auto-switch warning
  Trial grace     — urgent + "what happens next" breakdown
  Paid            — expiry date + "extend stacks" note
  Paid grace      — urgent + 2-button choice
  Free + ad       — upsell with visible pricing from active plans
  NULL            — legacy pass-through

Namespaces:
  sub:view:{dest_id}
  sub:plans:{dest_id}
  sub:choose_plan:{dest_id}:{plan_id}
  sub:free_ad:{dest_id}
  sub:grace_continue:{dest_id}
  sub:grace_subscribe:{dest_id}
"""

import logging
from datetime import timedelta

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import DIVIDER
from app.db.models import Destination, SubscriptionPlan, User
from app.keyboards.inline import payment_method_picker_kb, subscription_status_kb
from app.services.payment_methods import get_available_methods
from app.utils.timezones import utcnow

log = logging.getLogger(__name__)
router = Router(name="subscription")
settings = get_settings()


# ------------------------------------------------------------ helpers
def _fmt_dt(dt) -> str:
    if dt is None:
        return "—"
    try:
        return dt.strftime("%d %b %Y")
    except Exception:
        return "—"


def _fmt_price(cents: int) -> str:
    """$15 if whole dollars, $4.99 if cents needed."""
    if cents % 100 == 0:
        return f"${cents // 100}"
    return f"${cents / 100:.2f}"


def _days_remaining_float(target_dt) -> float:
    if target_dt is None:
        return 0.0
    try:
        delta = target_dt - utcnow()
        return max(0.0, delta.total_seconds() / 86400)
    except Exception:
        return 0.0


def _progress_bar(remaining: float, total: float, width: int = 16) -> str:
    """Bar shows REMAINING (filled = time you still have)."""
    if total <= 0:
        return "░" * width
    ratio = max(0.0, min(1.0, remaining / total))
    filled = round(ratio * width)
    return "█" * filled + "░" * (width - filled)


async def _load_active_plans(session: AsyncSession) -> list[SubscriptionPlan]:
    result = await session.execute(
        select(SubscriptionPlan)
        .where(SubscriptionPlan.is_active.is_(True))
        .order_by(SubscriptionPlan.display_order, SubscriptionPlan.id)
    )
    return list(result.scalars().all())


async def _owned(session: AsyncSession, user: User, dest_id: int) -> Destination | None:
    dest = await session.get(Destination, dest_id)
    if dest is None or dest.owner_id != user.id:
        return None
    return dest


def _baseline_plan(plans: list[SubscriptionPlan]) -> SubscriptionPlan | None:
    """Shortest duration plan = reference for savings calculation."""
    if not plans:
        return None
    return min(plans, key=lambda p: p.duration_days)


def _savings_pct(plan: SubscriptionPlan, baseline: SubscriptionPlan | None) -> int:
    """How much cheaper per-day vs baseline plan (the short one)."""
    if baseline is None or baseline.duration_days <= 0:
        return 0
    baseline_per_day = baseline.price_cents / baseline.duration_days
    if baseline_per_day <= 0:
        return 0
    per_day = plan.price_cents / plan.duration_days
    return max(0, round((1 - per_day / baseline_per_day) * 100))


async def _render_pricing_block(session: AsyncSession) -> str:
    """Compact pricing block for the free_ad card (Q2=A — always visible)."""
    plans = await _load_active_plans(session)
    if not plans:
        return ""

    baseline = _baseline_plan(plans)
    lines = []
    for p in plans[:3]:
        price = _fmt_price(p.price_cents)
        savings = _savings_pct(p, baseline)
        label = f"•  {p.name}  ·  {price}"
        if savings > 0:
            label += f"  (save {savings}%)"
        lines.append(label)
    return "\n".join(lines)


# ------------------------------------------------------------ card renderers
def _card_trial(dest: Destination, header: str) -> str:
    days_left_f = _days_remaining_float(dest.trial_expires_at)
    days_left_int = max(0, round(days_left_f))
    total = settings.trial_days
    bar = _progress_bar(days_left_f, total)
    pct = round(days_left_f / max(total, 1) * 100)

    return (
        f"{header}"
        f"🎁 <b>Free trial</b>\n"
        f"Ends {_fmt_dt(dest.trial_expires_at)} · {days_left_int} days remaining\n\n"
        f"{bar} {pct}%\n"
        f"({days_left_int} of {total} days remaining)\n\n"
        f"Your trial includes:\n"
        f"✅ Ad-free alerts\n"
        f"✅ All features unlocked\n\n"
        f"After the trial:\n"
        f"📢 Auto-switch to Free + ad\n"
        f"   → or 💳 upgrade to keep it ad-free"
    )


def _card_trial_grace(dest: Destination, header: str) -> str:
    if dest.trial_expires_at:
        grace_end = dest.trial_expires_at + timedelta(hours=settings.trial_grace_hours)
        grace_h = max(0, int((grace_end - utcnow()).total_seconds() // 3600))
    else:
        grace_h = 0

    return (
        f"{header}"
        f"⏰ <b>Trial ended</b>\n"
        f"⏳ Grace period — {grace_h} hours remaining\n"
        f"After that, ads begin automatically.\n\n"
        f"{DIVIDER}\n\n"
        f"<b>What happens next?</b>\n\n"
        f"📢 <b>If you do nothing</b>\n"
        f"   → Alerts continue, ads start appearing\n\n"
        f"💳 <b>If you subscribe now</b>\n"
        f"   → Ad-free alerts continue"
    )


def _card_paid(dest: Destination, header: str) -> str:
    days_left = max(0, round(_days_remaining_float(dest.paid_until)))

    return (
        f"{header}"
        f"💳 <b>Paid subscription — active</b>\n"
        f"✅ Ad-free alerts enabled\n\n"
        f"📅 Expires {_fmt_dt(dest.paid_until)} · {days_left} days remaining\n\n"
        f"{DIVIDER}\n\n"
        f"Extend anytime — you won't lose remaining days.\n"
        f"New plans stack on top of current expiry."
    )


def _card_paid_grace(dest: Destination, header: str) -> str:
    if dest.paid_until:
        grace_end = dest.paid_until + timedelta(hours=settings.paid_grace_hours)
        grace_h = max(0, int((grace_end - utcnow()).total_seconds() // 3600))
    else:
        grace_h = 0

    return (
        f"{header}"
        f"⏰ <b>Subscription expired</b>\n"
        f"⏳ Grace period — {grace_h} hours remaining\n"
        f"After that, ads begin automatically.\n\n"
        f"{DIVIDER}\n\n"
        f"Choose:"
    )


async def _card_free_ad(
    dest: Destination, header: str, session: AsyncSession,
) -> str:
    pricing = await _render_pricing_block(session)
    pricing_section = ""
    if pricing:
        pricing_section = (
            f"\n\n{DIVIDER}\n\n"
            f"💳 <b>WHY GO PAID?</b>\n\n"
            f"✅  Ad-free alerts\n"
            f"✅  Cleaner messages — no sponsored blocks\n"
            f"✅  Priority support\n\n"
            f"<b>Pricing:</b>\n"
            f"{pricing}"
        )

    return (
        f"{header}"
        f"📢 <b>Free + ad — active</b>\n"
        f"You receive all alerts, each with a small sponsored message below."
        f"{pricing_section}"
    )


async def _status_text(dest: Destination, session: AsyncSession) -> str:
    tier = dest.subscription_tier
    title = dest.chat_title or dest.destination_type.title()
    header = f"💳 <b>YOUR SUBSCRIPTION</b>\n\n📩 <b>{title}</b>\n\n"

    if tier is None:
        return header + "This destination has no subscription — legacy pass-through."

    if tier == "trial":
        return _card_trial(dest, header)

    if tier == "trial_grace":
        return _card_trial_grace(dest, header)

    if tier == "paid":
        # Paid tier keeps tier='paid' even through grace (flag pattern).
        # Show grace card when paid_until has elapsed.
        if dest.paid_until and dest.paid_until <= utcnow():
            return _card_paid_grace(dest, header)
        return _card_paid(dest, header)

    if tier in ("free_ad", "expired"):
        return await _card_free_ad(dest, header, session)

    return header + f"Unknown tier state: <code>{tier}</code>"


def _is_paid_in_grace(dest: Destination) -> bool:
    return (
        dest.subscription_tier == "paid"
        and dest.paid_until is not None
        and dest.paid_until <= utcnow()
    )


# ------------------------------------------------------------ handlers
@router.callback_query(F.data.startswith("sub:view:"))
async def view_subscription(
    call: CallbackQuery, session: AsyncSession, user: User,
) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    await call.answer()
    try:
        await call.message.edit_text(
            await _status_text(dest, session),
            reply_markup=subscription_status_kb(
                dest.id, dest.subscription_tier, in_grace=_is_paid_in_grace(dest),
            ),
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


async def _apply_free_ad(
    call: CallbackQuery, session: AsyncSession, dest: Destination,
) -> None:
    dest.subscription_tier = "free_ad"
    dest.trial_expires_at = None
    dest.paid_until = None
    await session.commit()
    await call.answer("Switched to Free + ad")
    try:
        await call.message.edit_text(
            await _status_text(dest, session),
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
    """Legacy alias for sub:free_ad — old DM buttons in chat history."""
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


# ------------------------------------------------------------ plan picker
async def _render_plan_picker(
    call: CallbackQuery, session: AsyncSession, dest: Destination,
) -> None:
    plans = await _load_active_plans(session)
    await call.answer()

    if not plans:
        try:
            await call.message.edit_text(
                "💳 <b>PLANS</b>\n\nNo plans available yet. Please try again later.",
                reply_markup=subscription_status_kb(dest.id, dest.subscription_tier),
            )
        except TelegramBadRequest:
            pass
        return

    baseline = _baseline_plan(plans)
    most_popular = max(plans, key=lambda p: p.duration_days)

    title = dest.chat_title or dest.destination_type.title()
    lines = [
        "💳 <b>CHOOSE A PLAN</b>",
        "",
        f"📩 <b>{title}</b>",
        "",
        DIVIDER,
        "",
    ]

    for p in plans:
        price = _fmt_price(p.price_cents)
        savings = _savings_pct(p, baseline)

        lines.append(f"<b>{p.name}</b>  ·  {price}")

        details = [f"{p.duration_days} days"]
        if savings > 0:
            details.append(f"save {savings}% vs monthly")
        if p.id == most_popular.id and savings > 0:
            details.append("most popular")

        lines.append("   " + " · ".join(details))
        lines.append("")

    lines.append(DIVIDER)

    buttons: list[list[InlineKeyboardButton]] = []
    for p in plans:
        price = _fmt_price(p.price_cents)
        buttons.append([InlineKeyboardButton(
            text=f"💳 {p.name} — {price}",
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
    call: CallbackQuery, session: AsyncSession, user: User,
) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    await _render_plan_picker(call, session, dest)


@router.callback_query(F.data.startswith("sub:choose_plan:"))
async def choose_plan(
    call: CallbackQuery, session: AsyncSession, user: User,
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

    if len(methods) == 1:
        key = next(iter(methods.keys()))
        await call.answer()
        from app.handlers.payments import create_and_show_payment
        await create_and_show_payment(call, session, user, dest, plan, key)
        return

    price = _fmt_price(plan.price_cents)
    text = (
        f"💳 <b>{plan.name} — {plan.currency}</b>\n\n"
        f"<b>Amount:</b> {price}\n"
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