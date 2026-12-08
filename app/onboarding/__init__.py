"""/start and onboarding handler for YogaDailyBot.
старт и онбординг.
"""

import re
from typing import Optional
from telegram import Update
from telegram.ext import ContextTypes
from data.db import get_yoga_practice_by_video_id

ONBOARDING_EXAMPLE_VIDEO_URL = "https://youtu.be/2s0T9z9v-aQ?si=cdK69rPKdQXTu0l4"
ONBOARDING_EXAMPLE_VIDEO_ID = "2s0T9z9v-aQ"

START_RESTART_WARNING = (
    "🚨 Точно хочешь перезапустить бота?\n"
    "Твой прогресс и избранное обнулятся"
)
START_RESTART_CANCELLED = (
    "Понял, оставляем всё как есть 🧡\n"
    "Если есть вопросы, жми кнопку \"Помощь\" в меню ↙️ или пиши @strello4ka"
)

# Параметр из t.me/Bot?start=метка (ограничения Telegram deep link)
_TRAFFIC_SOURCE_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _parse_traffic_source(context: ContextTypes.DEFAULT_TYPE) -> Optional[str]:
    """Метка источника из /start args или None, если нет / невалидна."""
    args = getattr(context, "args", None) or []
    if not args:
        return None
    raw = (args[0] or "").strip()
    if not raw or not _TRAFFIC_SOURCE_RE.fullmatch(raw):
        return None
    return raw


def _time_pick_job_names(user_id: int) -> list[str]:
    return [f"time_pick_reminder_1h_{user_id}", f"time_pick_reminder_24h_{user_id}"]


def _time_input_job_names(user_id: int) -> list[str]:
    return [f"time_input_reminder_1h_{user_id}", f"time_input_reminder_24h_{user_id}"]


async def _cancel_named_jobs(context: ContextTypes.DEFAULT_TYPE, job_names: list[str]) -> None:
    if not hasattr(context, "job_queue") or context.job_queue is None:
        return
    job_queue = context.job_queue
    for job_name in job_names:
        try:
            for job in job_queue.get_jobs_by_name(job_name):
                job.schedule_removal()
        except Exception as e:
            print(f"Ошибка отмены задачи '{job_name}': {e}")
    try:
        scheduler = job_queue.scheduler
        for job_name in job_names:
            try:
                if scheduler.get_job(job_name):
                    scheduler.remove_job(job_name)
            except Exception:
                pass
    except Exception as e:
        print(f"Ошибка доступа к scheduler: {e}")


async def strip_inline_keyboard(
    context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: Optional[int]
) -> None:
    if not message_id:
        return
    try:
        await context.bot.edit_message_reply_markup(
            chat_id=chat_id, message_id=message_id, reply_markup=None
        )
    except Exception as e:
        print(f"Не удалось снять inline-кнопки с сообщения {message_id}: {e}")


async def cancel_reminders(context: ContextTypes.DEFAULT_TYPE, user_id: int):
    """Отменяет все напоминания о выборе времени в онбординге."""
    await _cancel_named_jobs(
        context, _time_pick_job_names(user_id) + _time_input_job_names(user_id)
    )
    # Старые имена задач (до рефакторинга)
    await _cancel_named_jobs(
        context, [f"reminder_1h_{user_id}", f"reminder_24h_{user_id}"]
    )


async def remove_callback_keyboard(query):
    """Убирает inline-кнопки с сообщения, по которому пользователь уже сделал выбор."""
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except Exception as e:
        print(f"Не удалось убрать inline-кнопки после callback {query.data}: {e}")


async def start_restart_no_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Отмена повторного /start: ничего не меняем."""
    query = update.callback_query
    if not query:
        return
    await query.answer()
    await query.edit_message_text(START_RESTART_CANCELLED)


def _get_onboarding_example_practice():
    """Возвращает фиксированную практику-пример для онбординга (из каталога, если есть)."""
    return get_yoga_practice_by_video_id(ONBOARDING_EXAMPLE_VIDEO_ID)
