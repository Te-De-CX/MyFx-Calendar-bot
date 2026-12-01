"""Payment flow handlers (Phase 3 Batch A).

Namespaces:
  pay:new:{dest_id}:{plan_id}:{method}  — create payment + show instructions
  pay:claim:{payment_id}                — user taps "I've paid" → FSM asks for tx hash
  pay:cancel:{payment_id}               — user cancels pending payment
  admin:pay:confirm:{payment_id}        — admin confirms → upgrade destination
  admin:pay:reject:{payment_id}         — admin rejects → FSM asks for reason
"""

import logging
from datetime import timedelta

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Destination, Payment, SubscriptionPlan, User
from app.db.repo import (
    cancel_prior_pending, confirm_payment_and_upgrade, create_pending_payment,
    get_payment, mark_payment_awaiting_admin, reject_payment,
)
from app.keyboards.inline import (
    admin_payment_dm_kb, payment_instructions_kb, payment_method_picker_kb,
)
from app.services.payment_methods import get_method
from app.utils.timezones import utcnow

log = logging.getLogger(__name__)
router = Router(name="payments")
settings = get_settings()


class PaymentFlow(StatesGroup):
    awaiting_tx_hash = State()
    awaiting_reject_reason = State()


async def _owned_dest(
    session: AsyncSession, user: User, dest_id: int
) -> Destination | None:
    dest = await session.get(Destination, dest_id)
    if dest is None or dest.owner_id != user.id:
        return None
    return dest


def _fmt_amount(cents: int, currency: str) -> str:
    return f"${cents / 100:.2f} {currency}"


async def create_and_show_payment(
    call: CallbackQuery,
    session: AsyncSession,
    user: User,
    dest: Destination,
    plan: SubscriptionPlan,
    method_key: str,
) -> None:
    """Create a pending payment row + render instructions. Caller must have
    already answered the callback."""
    method = get_method(method_key)
    if method is None:
        await call.answer("Payment method unavailable", show_alert=True)
        return

    await cancel_prior_pending(session, dest.id)

    now = utcnow()
    payment = await create_pending_payment(
        session,
        user_id=user.id,
        dest_id=dest.id,
        plan_id=plan.id,
        amount_cents=plan.price_cents,
        currency=plan.currency,
        payment_method=method_key,
        expires_at=now + timedelta(hours=settings.payment_expiry_hours),
    )

    text = await method.render_instructions(payment, plan, dest)
    try:
        await call.message.edit_text(text, reply_markup=payment_instructions_kb(payment.id))
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


# ---------------------------------------------------------------- user flow
@router.callback_query(F.data.startswith("pay:new:"))
async def new_payment(
    call: CallbackQuery, session: AsyncSession, user: User
) -> None:
    parts = call.data.split(":")
    if len(parts) != 5:
        await call.answer("Malformed callback", show_alert=True)
        return
    dest_id = int(parts[2])
    plan_id = int(parts[3])
    method_key = parts[4]

    dest = await _owned_dest(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    plan = await session.get(SubscriptionPlan, plan_id)
    if plan is None or not plan.is_active:
        await call.answer("Plan no longer available", show_alert=True)
        return

    await call.answer()
    await create_and_show_payment(call, session, user, dest, plan, method_key)


@router.callback_query(F.data.startswith("pay:claim:"))
async def claim_paid(
    call: CallbackQuery, session: AsyncSession, user: User, state: FSMContext
) -> None:
    payment_id = int(call.data.split(":")[2])
    payment = await get_payment(session, payment_id)
    if payment is None or payment.user_id != user.id:
        await call.answer("Payment not found", show_alert=True)
        return
    if payment.status != "pending":
        await call.answer(f"Payment is {payment.status} — cannot claim", show_alert=True)
        return

    await state.set_state(PaymentFlow.awaiting_tx_hash)
    await state.update_data(payment_id=payment_id)
    await call.answer()
    try:
        await call.message.edit_text(
            "📝 <b>Send your transaction hash</b>\n\n"
            "Paste the transaction hash (TX ID) from your wallet, "
            "or send <code>sent</code> if you don't have it handy.\n\n"
            "<i>Admin will verify and confirm your subscription shortly.</i>",
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.message(PaymentFlow.awaiting_tx_hash)
async def receive_tx_hash(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
    bot: Bot,
) -> None:
    data = await state.get_data()
    payment_id = data.get("payment_id")
    await state.clear()
    if payment_id is None:
        await message.answer("Session expired. Please start again from 💳 Subscription.")
        return

    tx_hash = (message.text or "").strip()
    if not tx_hash or len(tx_hash) > 128:
        await message.answer("Invalid tx hash. Please start again from 💳 Subscription.")
        return

    payment = await mark_payment_awaiting_admin(session, payment_id, tx_hash)
    if payment is None:
        await message.answer("Payment not found or already processed.")
        return

    try:
        await bot.send_message(
            message.chat.id,
            "✅ <b>Payment submitted</b>\n\n"
            "Admin will verify and confirm your subscription shortly. "
            "You'll be notified here once it's active.",
        )
    except Exception:
        log.warning("could not DM user %s about payment submission", message.chat.id)

    plan = await session.get(SubscriptionPlan, payment.plan_id)
    dest = await session.get(Destination, payment.destination_id)
    user_obj = await session.get(User, payment.user_id)
    plan_name = plan.name if plan else "?"
    dest_title = (dest.chat_title or dest.destination_type.title()) if dest else "?"
    method_label = {
        "manual_usdt": "USDT (TRC20)",
        "manual_btc": "BTC",
    }.get(payment.payment_method, payment.payment_method)

    admin_text = (
        f"💰 <b>New payment claim</b>\n\n"
        f"<b>User:</b> @{user_obj.username or '—'} "
        f"(id <code>{user_obj.telegram_id}</code>)\n"
        f"<b>Plan:</b> {plan_name} — {_fmt_amount(payment.amount_cents, payment.currency)}\n"
        f"<b>Destination:</b> {dest_title} (id {payment.destination_id})\n"
        f"<b>Method:</b> {method_label}\n"
        f"<b>TX hash:</b> <code>{tx_hash}</code>\n\n"
        f"Payment ID: <code>{payment.id}</code>"
    )

    for admin_id in settings.admin_id_set:
        try:
            await bot.send_message(
                admin_id, admin_text, reply_markup=admin_payment_dm_kb(payment.id),
            )
        except Exception:
            log.warning("could not DM admin %s about payment %s", admin_id, payment.id)


@router.callback_query(F.data.startswith("pay:cancel:"))
async def cancel_payment(
    call: CallbackQuery, session: AsyncSession, user: User
) -> None:
    payment_id = int(call.data.split(":")[2])
    payment = await get_payment(session, payment_id)
    if payment is None or payment.user_id != user.id:
        await call.answer("Payment not found", show_alert=True)
        return
    if payment.status != "pending":
        await call.answer("Payment already processed", show_alert=True)
        return
    payment.status = "cancelled"
    await session.commit()
    await call.answer("Cancelled")
    try:
        await call.message.edit_text(
            "❌ <b>Payment cancelled</b>\n\n"
            "You can retry anytime from 💳 Subscription.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(
                    text="⬅️ Back",
                    callback_data=f"sub:view:{payment.destination_id}",
                ),
            ]]),
        )
    except TelegramBadRequest:
        pass


# ---------------------------------------------------------------- admin flow
async def _require_admin(call: CallbackQuery, is_admin: bool) -> bool:
    if not is_admin:
        await call.answer("Not authorised.", show_alert=True)
        return False
    return True


@router.callback_query(F.data.startswith("admin:pay:confirm:"))
async def admin_confirm_payment(
    call: CallbackQuery,
    session: AsyncSession,
    user: User,
    is_admin: bool,
    bot: Bot,
) -> None:
    if not await _require_admin(call, is_admin):
        return
    payment_id = int(call.data.split(":")[3])
    payment = await confirm_payment_and_upgrade(session, payment_id, user.id)
    if payment is None:
        await call.answer("Payment not found or already processed", show_alert=True)
        return
    await call.answer("Payment confirmed")

    dest = await session.get(Destination, payment.destination_id)
    target_user = await session.get(User, payment.user_id)
    dest_title = (dest.chat_title or dest.destination_type.title()) if dest else "destination"

    # Total remaining days reflects the stacked paid_until
    # (any prior remaining time + this plan's duration). For fresh
    # subscriptions with no prior paid time, this equals plan.duration_days.
    total_days = 0
    expiry_str = "—"
    if dest and dest.paid_until:
        try:
            total_days = max(0, (dest.paid_until - utcnow()).days)
            expiry_str = dest.paid_until.strftime("%d %b %Y")
        except Exception:
            pass

    if target_user:
        try:
            await bot.send_message(
                target_user.telegram_id,
                f"🎉 <b>Subscription active!</b>\n\n"
                f"<b>{dest_title}</b> is now on the <b>💳 Paid</b> plan.\n\n"
                f"<b>Expires:</b> {expiry_str} ({total_days} day(s) left)\n\n"
                f"Ads are off. Thank you for subscribing!",
            )
        except Exception:
            log.warning(
                "could not DM user %s about payment confirmation",
                target_user.telegram_id,
            )

    try:
        await call.message.edit_text(
            (call.message.html_text or "") + "\n\n✅ <b>Confirmed</b>",
        )
    except TelegramBadRequest:
        pass


@router.callback_query(F.data.startswith("admin:pay:reject:"))
async def admin_reject_payment(
    call: CallbackQuery,
    session: AsyncSession,
    user: User,
    is_admin: bool,
    state: FSMContext,
) -> None:
    if not await _require_admin(call, is_admin):
        return
    payment_id = int(call.data.split(":")[3])
    payment = await get_payment(session, payment_id)
    if payment is None or payment.status != "awaiting_admin":
        await call.answer("Payment not found or already processed", show_alert=True)
        return

    await state.set_state(PaymentFlow.awaiting_reject_reason)
    await state.update_data(payment_id=payment_id)
    await call.answer()
    await call.message.answer(
        "❌ <b>Reject payment</b>\n\n"
        "Send a reason (will be shown to the user), "
        "or send <code>-</code> for no reason given.",
    )


@router.message(PaymentFlow.awaiting_reject_reason)
async def receive_reject_reason(
    message: Message,
    session: AsyncSession,
    user: User,
    is_admin: bool,
    state: FSMContext,
    bot: Bot,
) -> None:
    data = await state.get_data()
    payment_id = data.get("payment_id")
    await state.clear()
    if payment_id is None or not is_admin:
        await message.answer("Session expired.")
        return

    reason = (message.text or "").strip()
    if reason == "-":
        reason = "No reason given"

    payment = await reject_payment(session, payment_id, user.id, reason)
    if payment is None:
        await message.answer("Payment not found or already processed.")
        return

    target_user = await session.get(User, payment.user_id)
    if target_user:
        try:
            await bot.send_message(
                target_user.telegram_id,
                f"❌ <b>Payment rejected</b>\n\n"
                f"Reason: {reason}\n\n"
                f"<i>Please contact support if you believe this is an error.</i>",
            )
        except Exception:
            log.warning(
                "could not DM user %s about payment rejection",
                target_user.telegram_id,
            )

    await message.answer("✅ Payment rejected. User has been notified.")