from dataclasses import dataclass, field

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


@dataclass(frozen=True)
class Option:
    value: str
    label: str


@dataclass
class MultiSelectSpec:
    key: str                       # short callback namespace, e.g. "imp"
    title: str
    subtitle: str
    options: list[Option]
    columns: int = 3
    done_label: str = "✅ Done"
    allow_all: bool = False        # renders a single "All" toggle
    extra_rows: list[list[InlineKeyboardButton]] = field(default_factory=list)


CB = "ms"


def render_multiselect(spec: MultiSelectSpec, selected: set[str]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []

    # Optional "All" toggle — always shown first when the spec allows it.
    if spec.allow_all:
        mark = "✅" if "__all__" in selected else "▫️"
        rows.append([
            InlineKeyboardButton(
                text=f"{mark} 🌎 All",
                callback_data=f"{CB}:{spec.key}:__all__",
            )
        ])

    # Individual options — always rendered, whether or not allow_all is set.
    #
    # BUG FIX: previously this loop was inside the `else` branch of
    # `if spec.allow_all`. When allow_all=True (which is the case for
    # CURRENCY_SPEC), the loop never ran, so users could only ever tap
    # "All" — never a specific currency. Every user in the DB ended up
    # with currencies={__all__} because it was the only choice.
    for opt in spec.options:
        mark = "✅" if opt.value in selected else "▫️"
        row.append(
            InlineKeyboardButton(
                text=f"{mark} {opt.label}",
                callback_data=f"{CB}:{spec.key}:{opt.value}",
            )
        )
        if len(row) == spec.columns:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    rows.extend(spec.extra_rows)
    rows.append([
        InlineKeyboardButton(text=spec.done_label, callback_data=f"{CB}:{spec.key}:__done__")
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


def destination_actions(dest_id: int, active: bool) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🔕 Disable" if active else "🔔 Enable",
            callback_data=f"dst:toggle:{dest_id}",
        )],
        [InlineKeyboardButton(text="🎯 Filters", callback_data=f"dst:filter:{dest_id}")],
        [InlineKeyboardButton(text="🗑 Remove", callback_data=f"dst:remove:{dest_id}")],
        [InlineKeyboardButton(text="⬅️ Back", callback_data="dst:list")],
    ])


def back(callback: str, label: str = "⬅️ Back") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=label, callback_data=callback)]]
    )