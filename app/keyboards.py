"""Telegram keyboards for YogaDailyBot.
Contains all inline keyboards used in the bot interface.
"""

from typing import Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup

from app.by_mood.quick_filters import get_active_quick_filters
from app.practice_ref import format_practice_callback

COMMON_REPLY_KEYBOARD_VERSION = 3


def get_common_reply_keyboard():
    """Mode-free practice keyboard which the user may collapse manually."""
    buttons = [spec.label for spec in get_active_quick_filters()]
    return ReplyKeyboardMarkup(
        [buttons[index:index + 2] for index in range(0, len(buttons), 2)]
        + [["расписание"]],
        resize_keyboard=True,
        one_time_keyboard=False,
    )


def onboarding_reply_keyboard(rows):
    return ReplyKeyboardMarkup(
        rows,
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=True,
    )


def get_restart_confirm_keyboard():
    """Подтверждение повторного /start: полный сброс прогресса и избранного."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Да, перезапустить", callback_data="start_restart_yes")],
        [InlineKeyboardButton("Нет", callback_data="start_restart_no")],
    ])


def get_welcome_keyboard():
    """Клавиатура после выбора Daily: кнопка «Выбрать время»."""
    keyboard = [
        [InlineKeyboardButton("Выбрать время", callback_data="want_start")]
    ]
    return InlineKeyboardMarkup(keyboard)


def get_practice_action_keyboard(
    practice_id: int,
    is_favorited: bool,
    practice_catalog: str = "yoga",
) -> InlineKeyboardMarkup:
    """Клавиатура под практикой: избранное + «✅ Я сделал!»."""
    favorite_label = "🧡 Убрать" if is_favorited else "🧡 В избранное"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                favorite_label,
                callback_data=format_practice_callback("fav_toggle", practice_id, practice_catalog),
            ),
            InlineKeyboardButton(
                "✅ Я сделал!",
                callback_data=format_practice_callback("practice_done", practice_id, practice_catalog),
            ),
        ]
    ])


def get_practice_favorite_keyboard(
    practice_id: int,
    is_favorited: bool,
    practice_catalog: str = "yoga",
) -> InlineKeyboardMarkup:
    """Только кнопка избранного (после «Я сделал!» или новой практики)."""
    favorite_label = "🧡 Убрать" if is_favorited else "🧡 В избранное"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                favorite_label,
                callback_data=format_practice_callback("fav_toggle", practice_id, practice_catalog),
            )
        ],
    ])


def get_practice_completed_keyboard(
    practice_id: int,
    is_favorited: bool,
    practice_catalog: str = "yoga",
) -> InlineKeyboardMarkup:
    """Practice actions after completion: favorite stays active, done stays visible."""
    favorite_label = "🧡 Убрать" if is_favorited else "🧡 В избранное"
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            favorite_label,
            callback_data=format_practice_callback("fav_toggle", practice_id, practice_catalog),
        ),
        InlineKeyboardButton("✅ Я сделал!", api_kwargs={"disabled": {}}),
    ]])


def practice_id_from_action_markup(reply_markup: Optional[InlineKeyboardMarkup]) -> Optional[int]:
    """practice_id из кнопок fav_toggle / practice_done под практикой."""
    if not reply_markup or not reply_markup.inline_keyboard:
        return None
    for row in reply_markup.inline_keyboard:
        for btn in row:
            data = btn.callback_data or ""
            if data.startswith(("fav_toggle:", "practice_done:")):
                from app.practice_ref import practice_id_from_callback_data
                return practice_id_from_callback_data(data)
    return None


def message_has_done_button(reply_markup: Optional[InlineKeyboardMarkup]) -> bool:
    if not reply_markup or not reply_markup.inline_keyboard:
        return False
    for row in reply_markup.inline_keyboard:
        for btn in row:
            if (btn.callback_data or "").startswith("practice_done:"):
                return True
    return False


def message_has_completed_button(reply_markup: Optional[InlineKeyboardMarkup]) -> bool:
    if not reply_markup:
        return False
    return any(
        bool((button.api_kwargs or {}).get("disabled") is not None)
        for row in reply_markup.inline_keyboard
        for button in row
    )


def get_favorites_carousel_keyboard(
    practice_id: int,
    is_favorited: bool,
    index: int,
    total: int,
    practice_catalog: str = "yoga",
    *,
    show_done: bool = True,
) -> InlineKeyboardMarkup:
    """Карусель избранного: действия с практикой + навигация.

    show_done=False — после отметки или на следующий день (кнопка «Я сделал!» снята).
    """
    favorite_label = "🧡 Убрать" if is_favorited else "🧡 В избранное"
    action_row = [
        InlineKeyboardButton(
            favorite_label,
            callback_data=format_practice_callback("fav_toggle", practice_id, practice_catalog),
        ),
    ]
    if show_done:
        action_row.append(
            InlineKeyboardButton(
                "✅ Я сделал!",
                callback_data=format_practice_callback("practice_done", practice_id, practice_catalog),
            ),
        )
    else:
        action_row.append(InlineKeyboardButton("✅ Я сделал!", api_kwargs={"disabled": {}}))
    rows = [action_row]
    if total > 1:
        nav = []
        if index > 0:
            nav.append(InlineKeyboardButton("⬅️", callback_data=f"fav_nav:{index - 1}"))
        nav.append(InlineKeyboardButton(f"{index + 1} / {total}", callback_data="fav_noop"))
        if index < total - 1:
            nav.append(InlineKeyboardButton("➡️", callback_data=f"fav_nav:{index + 1}"))
        rows.append(nav)
    return InlineKeyboardMarkup(rows)
