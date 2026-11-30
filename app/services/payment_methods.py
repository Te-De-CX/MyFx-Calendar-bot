"""Payment method abstraction — swap-ready for Phase 5 gateways.

Adding a new payment method = 1 new class + 1 registry entry.
Handlers in app/handlers/payments.py are method-agnostic; they call
`method.render_instructions(payment, plan, dest)` and store the result.

For Phase 5 gateway integration, subclass PaymentMethod with is_manual=False,
implement a webhook handler, and register it here. No other files change.
"""

from abc import ABC, abstractmethod

from app.config import get_settings
from app.db.models import Destination, Payment, SubscriptionPlan


class PaymentMethod(ABC):
    """A payment method the bot can accept.

    is_manual=True  → user pays externally, admin confirms via buttons (Phase 3).
    is_manual=False → gateway confirms via webhook (Phase 5).
    """

    key: str
    display_name: str
    is_manual: bool

    @abstractmethod
    async def render_instructions(
        self, payment: Payment, plan: SubscriptionPlan, dest: Destination
    ) -> str:
        """Return the payment instructions body (HTML)."""
        ...


class ManualUsdtPayment(PaymentMethod):
    key = "manual_usdt"
    display_name = "🪙 USDT (TRC20)"
    is_manual = True

    def __init__(self, wallet: str) -> None:
        self.wallet = wallet

    async def render_instructions(self, payment, plan, dest):
        amount = payment.amount_cents / 100
        dest_title = dest.chat_title or dest.destination_type.title()
        return (
            f"💳 <b>{plan.name} — {payment.currency}</b>\n\n"
            f"<b>Amount:</b> <b>${amount:.2f} USD</b>\n"
            f"<b>Duration:</b> {plan.duration_days} days\n"
            f"<b>For:</b> {dest_title}\n\n"
            f"Send the equivalent in USDT (TRC20) to:\n\n"
            f"<code>{self.wallet}</code>\n\n"
            f"<i>After sending, tap ✅ I've paid and paste your transaction hash.</i>"
        )


class ManualBtcPayment(PaymentMethod):
    key = "manual_btc"
    display_name = "₿ Bitcoin"
    is_manual = True

    def __init__(self, wallet: str) -> None:
        self.wallet = wallet

    async def render_instructions(self, payment, plan, dest):
        amount = payment.amount_cents / 100
        dest_title = dest.chat_title or dest.destination_type.title()
        return (
            f"💳 <b>{plan.name} — {payment.currency}</b>\n\n"
            f"<b>Amount:</b> <b>${amount:.2f} USD</b>\n"
            f"<b>Duration:</b> {plan.duration_days} days\n"
            f"<b>For:</b> {dest_title}\n\n"
            f"Send the equivalent in BTC to:\n\n"
            f"<code>{self.wallet}</code>\n\n"
            f"<i>After sending, tap ✅ I've paid and paste your transaction hash.</i>"
        )


def get_available_methods() -> dict[str, PaymentMethod]:
    """Methods with a configured wallet. Empty dict → no payment possible."""
    settings = get_settings()
    methods: dict[str, PaymentMethod] = {}
    if settings.manual_payment_wallet_usdt:
        methods[ManualUsdtPayment.key] = ManualUsdtPayment(settings.manual_payment_wallet_usdt)
    if settings.manual_payment_wallet_btc:
        methods[ManualBtcPayment.key] = ManualBtcPayment(settings.manual_payment_wallet_btc)
    return methods


def get_method(key: str) -> PaymentMethod | None:
    return get_available_methods().get(key)