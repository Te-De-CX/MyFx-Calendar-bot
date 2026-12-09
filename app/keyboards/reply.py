from aiogram.types import (
    ChatAdministratorRights,
    KeyboardButton,
    KeyboardButtonRequestChat,
    ReplyKeyboardMarkup,
)

from app.constants import BTN

# Used as the request_id in KeyboardButtonRequestChat. Echoed back in
# ChatShared.request_id so we can validate that a chat_shared message came
# from our own picker (not some other bot feature).
CHAT_PICKER_REQUEST_ID = 1


def main_menu(*, is_admin: bool = False) -> ReplyKeyboardMarkup:
    """Persistent dashboard. Layout is deliberate: calendar row, then
    monitoring row, then configuration row, then utility row, then
    subscription (and admin slot for admins)."""
    rows = [
        [KeyboardButton(text=BTN.TODAY), KeyboardButton(text=BTN.TOMORROW), KeyboardButton(text=BTN.WEEK)],
        [KeyboardButton(text=BTN.ALERTS), KeyboardButton(text=BTN.SESSIONS)],
        [KeyboardButton(text=BTN.DESTINATIONS), KeyboardButton(text=BTN.PREFERENCES)],
        [KeyboardButton(text=BTN.SETTINGS), KeyboardButton(text=BTN.HELP)],
    ]
    if is_admin:
        rows.append([KeyboardButton(text=BTN.ADMIN), KeyboardButton(text=BTN.SUBSCRIPTION)])
    else:
        rows.append([KeyboardButton(text=BTN.SUBSCRIPTION)])

    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Choose an option…",
    )


def cancel_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="✖️ Cancel")]],
        resize_keyboard=True,
        is_persistent=True,
    )


def chat_picker_keyboard(chat_type: str) -> ReplyKeyboardMarkup:
    """Reply keyboard with a native Telegram chat picker button.

    chat_type="channel"
      → picker filtered to channels the user created.
      → bot requests can_post_messages admin right (required to post in channels).
      → Telegram prompts user: "Add bot + grant Post Messages" in one flow.

    chat_type="group"
      → picker filtered to groups/supergroups the user created.
      → no admin rights requested (regular members can post by default).
      → Telegram prompts user: "Add bot to this group".
    """
    is_channel = chat_type == "channel"

    # aiogram 3.15.0's ChatAdministratorRights has no defaults for the three
    # story-related fields added in Bot API 7.x. All 15 fields must be
    # specified explicitly or the constructor raises ValidationError.
    bot_rights = (
        ChatAdministratorRights(
            is_anonymous=False,
            can_manage_chat=False,
            can_delete_messages=False,
            can_manage_video_chats=False,
            can_restrict_members=False,
            can_promote_members=False,
            can_change_info=False,
            can_invite_users=False,
            can_post_messages=True,
            can_edit_messages=False,
            can_pin_messages=False,
            can_manage_topics=False,
            can_post_stories=False,      # NEW — Bot API 7.x, no aiogram default
            can_edit_stories=False,      # NEW — Bot API 7.x, no aiogram default
            can_delete_stories=False,    # NEW — Bot API 7.x, no aiogram default
        )
        if is_channel
        else None
    )

    request_chat = KeyboardButtonRequestChat(
        request_id=CHAT_PICKER_REQUEST_ID,
        chat_is_channel=is_channel,
        chat_is_created=True,
        bot_administrator_rights=bot_rights,
        bot_is_member=False,
        request_title=True,
        request_username=False,
    )

    label = "📢 Choose Channel" if is_channel else "👥 Choose Group"

    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=label, request_chat=request_chat)],
            [KeyboardButton(text="✖️ Cancel")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )