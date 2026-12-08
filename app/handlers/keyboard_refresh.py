"""One-time delivery of the current reply keyboard to existing users."""

import asyncio
import logging

from telegram import Update
from telegram.ext import ContextTypes

from app.keyboards import COMMON_REPLY_KEYBOARD_VERSION, get_common_reply_keyboard
from data.db import mark_reply_keyboard_version, needs_reply_keyboard_refresh

logger = logging.getLogger(__name__)

OLD_REPLY_BUTTONS = ("Изменить время", "Советы", "Еще практики", "Ещё практики")
OLD_FILTER_CALLBACKS = ("extra_mood:", "extra_self_time:", "extra_self_teg:", "extra_self_difficulty:")


async def refresh_old_user_keyboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Refresh an old completed user's keyboard, then let the original action continue."""
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return

    message_text = (update.effective_message.text or "") if update.effective_message else ""
    callback_data = (update.callback_query.data or "") if update.callback_query else ""
    old_callback = callback_data.startswith(OLD_FILTER_CALLBACKS)
    old_button = old_callback or message_text in OLD_REPLY_BUTTONS
    if old_button:
        from data.db import is_user_onboarding_required
        if is_user_onboarding_required(user.id):
            if old_callback:
                await update.callback_query.answer()
            return
    if old_callback:
        await update.callback_query.answer()

    from app.subscription.access import AccessState, current_subscription
    from app.subscription.tariff import MOSCOW
    from datetime import datetime
    subscription = await asyncio.to_thread(current_subscription, context, user.id)
    keyboard = get_common_reply_keyboard
    if subscription is not None and subscription.state(datetime.now(MOSCOW)) == AccessState.FREE:
        if not old_button:
            return
        from app.subscription.free import reply_keyboard
        keyboard = reply_keyboard

    # /start сам запускает актуальный сценарий и в итоге устанавливает новую
    # клавиатуру. Не дублируем уведомление перед вопросом о перезапуске и при
    # нажатии его кнопок подтверждения.
    command = message_text.split(maxsplit=1)[0].split("@", 1)[0].lower() if message_text.strip() else ""
    if command == "/start":
        return
    if callback_data.startswith("start_restart_"):
        return

    if not old_button and not needs_reply_keyboard_refresh(user.id, COMMON_REPLY_KEYBOARD_VERSION):
        return

    try:
        await context.bot.send_message(
            chat_id=chat.id,
            text="Я обновился — теперь все практики и расписание всегда под рукой 🧡",
            reply_markup=keyboard(),
        )
    except Exception:
        logger.exception("Не удалось обновить reply-клавиатуру user=%s", user.id)
        return
    mark_reply_keyboard_version(user.id, COMMON_REPLY_KEYBOARD_VERSION)
