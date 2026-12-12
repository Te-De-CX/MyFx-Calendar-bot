from dataclasses import dataclass, field

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


@dataclass(frozen=True)
class Option:
    value: str
    label: str


@dataclass
class MultiSelectSpec:
    key: str
    title: str
    subtitle: str
    options: list[Option]
    columns: int = 3
    done_label: str = "✅ Done"
    allow_all: bool = False
    extra_rows: list[list[InlineKeyboardButton]] = field(default_factory=list)
    cb_prefix: str = "ms"
    cb_extra: str = ""


def render_multiselect(spec: MultiSelectSpec, selected: set[str]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    cb_base = f"{spec.cb_prefix}:{spec.key}:{spec.cb_extra}"

    if spec.allow_all:
        mark = "✅" if "__all__" in selected else "▫️"
        rows.append([
            InlineKeyboardButton(text=f"{mark} 🌎 All", callback_data=f"{cb_base}__all__")
        ])

    for opt in spec.options:
        mark = "✅" if opt.value in selected else "▫️"
        row.append(
            InlineKeyboardButton(text=f"{mark} {opt.label}", callback_data=f"{cb_base}{opt.value}")
        )
        if len(row) == spec.columns:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    rows.extend(spec.extra_rows)
    rows.append([
        InlineKeyboardButton(text=spec.done_label, callback_data=f"{cb_base}__done__")
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def render_multiselect_text(spec: MultiSelectSpec, selected: set[str]) -> str:
    if not selected:
        chosen = "<i>nothing selected yet</i>"
    elif "__all__" in selected:
        chosen = "<b>All</b>"
    else:
        labels = {o.value: o.label for o in spec.options}
        chosen = " • ".join(labels.get(v, v) for v in sorted(selected))
    return f"<b>{spec.title}</b>\n\n{spec.subtitle}\n\n<b>Selected:</b> {chosen}"


# --------------------------------------------------------------- static menus
def setup_prompt() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⚙️ Set Up Alerts", callback_data="onb:start")
    ]])


def filter_mode_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💱 By Currency", callback_data="onb:mode:currency")],
        [InlineKeyboardButton(text="📈 By Instrument", callback_data="onb:mode:instrument")],
    ])


def destinations_menu(rows: list[tuple[int, str, bool]]) -> InlineKeyboardMarkup:
    kb = [
        [InlineKeyboardButton(
            text=f"{'🟢' if active else '⚪️'} {title}",
            callback_data=f"dst:view:{dest_id}",
        )]
        for dest_id, title, active in rows
    ]
    kb.append([InlineKeyboardButton(text="➕ Add Destination", callback_data="dst:add")])
    return InlineKeyboardMarkup(inline_keyboard=kb)


def add_destination_deeplink_menu(bot_username: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="📢 Add to Channel",
                url=f"https://t.me/{bot_username}?startchannel&admin=post_messages",
            ),
            InlineKeyboardButton(
                text="👥 Add to Group",
                url=f"https://t.me/{bot_username}?startgroup=join&admin=post_messages",
            ),
        ],
        [InlineKeyboardButton(text="⬅️ Back", callback_data="dst:list")],
    ])


def back(callback: str, label: str = "⬅️ Back") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=label, callback_data=callback)]]
    )


# --------------------------------------------------------------- subscription
def subscription_status_kb(
    dest_id: int,
    tier: str | None,
    in_grace: bool = False,
    from_overview: bool = False,
) -> InlineKeyboardMarkup:
    back_cb = "sub:overview" if from_overview else f"dst:view:{dest_id}"

    if tier == "trial":
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💳 Subscribe now", callback_data=f"sub:plans:{dest_id}")],
            [InlineKeyboardButton(text="📢 Switch to Free + ad", callback_data=f"sub:free_ad:{dest_id}")],
            [InlineKeyboardButton(text="⬅️ Back", callback_data=back_cb)],
        ])
    if tier == "trial_grace":
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💳 Subscribe — keep ad-free", callback_data=f"sub:grace_subscribe:{dest_id}")],
            [InlineKeyboardButton(text="📢 Switch to Free + ad now", callback_data=f"sub:grace_continue:{dest_id}")],
            [InlineKeyboardButton(text="⬅️ Back", callback_data=back_cb)],
        ])
    if tier == "paid":
        if in_grace:
            return InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="💳 Resubscribe", callback_data=f"sub:plans:{dest_id}")],
                [InlineKeyboardButton(text="📢 Switch to Free + ad", callback_data=f"sub:free_ad:{dest_id}")],
                [InlineKeyboardButton(text="⬅️ Back", callback_data=back_cb)],
            ])
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💳 Extend subscription", callback_data=f"sub:plans:{dest_id}")],
            [InlineKeyboardButton(text="⬅️ Back", callback_data=back_cb)],
        ])
    if tier in ("free_ad", "expired"):
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💳 Upgrade now", callback_data=f"sub:plans:{dest_id}")],
            [InlineKeyboardButton(text="⬅️ Back", callback_data=back_cb)],
        ])
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Back", callback_data=back_cb)],
    ])


def subscription_overview_kb(
    destinations: list[tuple[int, str, str]],
) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(
            text=label,
            callback_data=f"sub:view:{dest_id}:o",
        )]
        for dest_id, label, _name in destinations
    ]
    rows.append([InlineKeyboardButton(
        text="➕ Add destination",
        callback_data="dst:add",
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def trial_grace_kb(dest_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💳 Subscribe — keep ad-free", callback_data=f"sub:grace_subscribe:{dest_id}")],
        [InlineKeyboardButton(text="📢 Switch to Free + ad now", callback_data=f"sub:grace_continue:{dest_id}")],
    ])


def paid_expiry_kb(dest_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💳 Resubscribe", callback_data=f"sub:plans:{dest_id}")],
        [InlineKeyboardButton(text="📢 Switch to Free + ad", callback_data=f"sub:free_ad:{dest_id}")],
    ])


# --------------------------------------------------------------- filter mode
def mode_switch_confirm_kb(target: str) -> InlineKeyboardMarkup:
    label = "Instrument" if target == "instrument" else "Currency"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=f"✅ Switch to {label} mode",
            callback_data=f"pref:mode_apply:{target}",
        )],
        [InlineKeyboardButton(
            text="❌ Cancel",
            callback_data="pref:mode_cancel",
        )],
    ])


# --------------------------------------------------------------- onboarding: result + timezone
def result_notifications_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Enable", callback_data="onb:result:enable"),
            InlineKeyboardButton(text="▫️ Skip for now", callback_data="onb:result:skip"),
        ],
    ])


def timezone_popular_kb(current_tz: str) -> InlineKeyboardMarkup:
    from app.constants import TIMEZONE_PRESETS

    rows: list[list[InlineKeyboardButton]] = []
    for i in range(0, len(TIMEZONE_PRESETS), 2):
        pair = TIMEZONE_PRESETS[i:i + 2]
        rows.append([
            InlineKeyboardButton(
                text=label,
                callback_data=f"onb:tz:set:{iana}",
            )
            for iana, label in pair
        ])
    rows.append([InlineKeyboardButton(
        text="🔍 Type my timezone",
        callback_data="onb:tz:type",
    )])
    keep_label = f"✅ Keep current ({current_tz})" if current_tz else "✅ Keep current"
    rows.append([InlineKeyboardButton(
        text=keep_label,
        callback_data="onb:tz:keep",
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def timezone_type_back_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="⬅️ Back to popular list",
            callback_data="onb:tz:back",
        ),
    ]])


# --------------------------------------------------------------- payments
def payment_method_picker_kb(dest_id: int, plan_id: int, methods: dict) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(
            text=method.display_name,
            callback_data=f"pay:new:{dest_id}:{plan_id}:{key}",
        )]
        for key, method in methods.items()
    ]
    rows.append([InlineKeyboardButton(
        text="⬅️ Back",
        callback_data=f"sub:plans:{dest_id}",
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def payment_instructions_kb(payment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="✅ I've paid",
            callback_data=f"pay:claim:{payment_id}",
        )],
        [InlineKeyboardButton(
            text="❌ Cancel",
            callback_data=f"pay:cancel:{payment_id}",
        )],
    ])


def admin_payment_dm_kb(payment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="✅ Confirm",
                callback_data=f"admin:pay:confirm:{payment_id}",
            ),
            InlineKeyboardButton(
                text="❌ Reject",
                callback_data=f"admin:pay:reject:{payment_id}",
            ),
        ],
    ])


# --------------------------------------------------------------- admin: payments
def admin_payments_list_kb(payments: list) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(
            text=f"💰 #{p.id}",
            callback_data=f"admin:pay:view:{p.id}",
        )]
        for p in payments
    ]
    rows.append([InlineKeyboardButton(text="⬅️ Back", callback_data="admin:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_payment_view_kb(payment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="✅ Confirm",
                callback_data=f"admin:pay:confirm:{payment_id}",
            ),
            InlineKeyboardButton(
                text="❌ Reject",
                callback_data=f"admin:pay:reject:{payment_id}",
            ),
        ],
        [InlineKeyboardButton(text="⬅️ Back to list", callback_data="admin:payments")],
    ])