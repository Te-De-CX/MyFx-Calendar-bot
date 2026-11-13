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
            InlineKeyboardButton(
                text=f"{mark} 🌎 All",
                callback_data=f"{cb_base}__all__",
            )
        ])

    for opt in spec.options:
        mark = "✅" if opt.value in selected else "▫️"
        row.append(
            InlineKeyboardButton(
                text=f"{mark} {opt.label}",
                callback_data=f"{cb_base}{opt.value}",
            )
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


def add_destination_type_menu() -> InlineKeyboardMarkup:
    """Type chooser shown after tapping ➕ Add Destination."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📢 Channel", callback_data="dst:add:channel"),
            InlineKeyboardButton(text="👥 Group", callback_data="dst:add:group"),
        ],
        [InlineKeyboardButton(text="✖️ Cancel", callback_data="dst:list")],
    ])


def back(callback: str, label: str = "⬅️ Back") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=label, callback_data=callback)]]
    )