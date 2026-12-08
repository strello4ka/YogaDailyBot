"""Reply keyboard handlers for YogaDailyBot.
Обработчики для Reply-клавиатуры с основными функциями бота.
"""

import asyncio
from pathlib import Path

from telegram import Update
from telegram.ext import ContextTypes

from app.by_mood.quick_filters import (
    get_active_quick_filter_by_label,
    get_quick_filter,
    record_quick_filter_click,
    select_and_deliver_quick_filter,
)
from data.db import get_user_bot_mode

PRACTICE_KEYBOARD_HINT = "разверни кнопки клавиатуры, чтобы выбрать практику под настроение"
PRACTICE_KEYBOARD_TUTORIAL = (
    Path(__file__).resolve().parent.parent / "content" / "practice_keyboard_tutorial.mp4"
)


async def get_practice_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from app.subscription.access import AccessState, current_subscription
    from app.subscription.tariff import MOSCOW
    from datetime import datetime
    user = getattr(update, "effective_user", None)
    subscription = (await asyncio.to_thread(current_subscription, context, user.id)
                    if user is not None else None)
    if subscription is not None and subscription.state(datetime.now(MOSCOW)) == AccessState.FREE:
        from app.subscription.free import reply_keyboard
        await update.effective_message.reply_text(
            "Разверни кнопки клавиатуры, чтобы выбрать практику.",
            reply_markup=reply_keyboard(),
        )
        return
    else:
        from app.keyboards import get_common_reply_keyboard
        keyboard = get_common_reply_keyboard()
    cached_file_id = context.bot_data.get("practice_keyboard_tutorial_file_id")
    configured_video = context.bot_data.get("practice_keyboard_tutorial_video")
    video = cached_file_id or configured_video

    if video:
        message = await update.effective_message.reply_video(
            video=video,
            caption=PRACTICE_KEYBOARD_HINT,
            supports_streaming=True,
            reply_markup=keyboard,
        )
    elif PRACTICE_KEYBOARD_TUTORIAL.is_file():
        with PRACTICE_KEYBOARD_TUTORIAL.open("rb") as video_file:
            message = await update.effective_message.reply_video(
                video=video_file,
                caption=PRACTICE_KEYBOARD_HINT,
                supports_streaming=True,
                reply_markup=keyboard,
            )
    else:
        await update.effective_message.reply_text(PRACTICE_KEYBOARD_HINT, reply_markup=keyboard)
        return

    if message.video:
        context.bot_data["practice_keyboard_tutorial_file_id"] = message.video.file_id


async def handle_reply_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обрабатывает кнопки онбординга, расписания и быстрых фильтров."""
    from app.onboarding.flow import handle_reply as handle_onboarding_reply
    if await handle_onboarding_reply(update, context):
        return

    message_text = update.message.text
    user_id = update.effective_user.id if update.effective_user else None

    # Любая постоянная reply-кнопка означает, что пользователь ушёл из
    # незавершённого ввода времени в разделе расписания.
    from app.handlers.schedule import cancel_schedule_menu_time
    cancel_schedule_menu_time(context)

    from app.handlers.keyboard_refresh import OLD_REPLY_BUTTONS
    if message_text in OLD_REPLY_BUTTONS:
        return

    if message_text == "расписание":
        from app.handlers.schedule import schedule_command
        await schedule_command(update, context)
        return

    if user_id and get_user_bot_mode(user_id) in ("by_mood", "daily", "challenge") and (
        message_text == "Практика дня"
        or get_active_quick_filter_by_label(message_text) is not None
    ):
        await _dispatch_by_mood_button(update, context, message_text)
        return

    context.user_data.pop('waiting_for_practice_suggestion', None)


async def _dispatch_by_mood_button(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str):
    user = update.effective_user
    chat = update.effective_chat
    spec = get_active_quick_filter_by_label(text)
    if spec is None and user and text == "Практика дня":
        from datetime import datetime
        from app.subscription.access import AccessState, current_subscription
        from app.subscription.tariff import MOSCOW
        subscription = await asyncio.to_thread(current_subscription, context, user.id)
        if subscription is not None and subscription.state(datetime.now(MOSCOW)) == AccessState.FREE:
            spec = get_quick_filter("day")
    if not spec or not user or not chat:
        return

    if spec.pool == "flow":
        record_quick_filter_click(user.id, spec, "by_mood", None)
        from app.by_mood.self_decide import start_flow

        await start_flow(update, context)
        return

    result = await select_and_deliver_quick_filter(
        context,
        user.id,
        chat.id,
        spec,
        "by_mood",
    )
    if result == "empty":
        await update.message.reply_text(spec.empty_message)
    elif result == "failed":
        await update.message.reply_text("Не удалось отправить практику. Попробуй ещё раз.")
