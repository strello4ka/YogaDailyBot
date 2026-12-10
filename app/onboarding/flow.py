"""Mode-free onboarding state machine."""

import asyncio
import html
import logging
import time
from datetime import datetime, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, ReplyKeyboardRemove, ReplyParameters
from telegram.ext import ApplicationHandlerStop

from app.onboarding import messages as copy
from app.config import SUBSCRIPTION_ONBOARDING_ENABLED
from app.keyboards import COMMON_REPLY_KEYBOARD_VERSION, get_common_reply_keyboard, onboarding_reply_keyboard
from app.onboarding.state import load_state, pending_states, save_state

WELCOME_BUTTONS = [["Покажи пример", "Настроить бот"]]
LEGACY_START_CALLBACK = "onboarding_legacy_start"

logger = logging.getLogger(__name__)

_TRACKED_ONBOARDING_BUTTONS = {
    "welcome": {"Покажи пример", "Настроить бот"},
    "subscription": {
        "Посмотреть тарифы",
        "Начать 14 дней бесплатно",
        "Продолжить бесплатно",
    },
    "schedule_offer": {"Пропустить", "Настроить расписание"},
    "confirmation": {"Последний шаг"},
}


async def _record_onboarding_button_click(update, step, text):
    """Record a reply-keyboard selection without affecting the user flow."""
    if text not in _TRACKED_ONBOARDING_BUTTONS.get(step, set()):
        return
    message_id = getattr(update.effective_message, "message_id", None)
    if message_id is None:
        # Telegram messages always have an id; this fallback keeps synthetic
        # updates and unusual adapters safe while retaining retry deduplication.
        message_id = f"fallback-{time.time_ns()}"
    try:
        from data.product_events import record_product_event_for_user
        await asyncio.to_thread(
            record_product_event_for_user,
            update.effective_user.id,
            "onboarding_button_clicked",
            f"{message_id}:{step}:{text}",
            metadata={"step": step, "button": text, "message_id": message_id},
        )
    except Exception:
        logger.exception(
            "Failed to record onboarding button click user=%s step=%s button=%s",
            update.effective_user.id,
            step,
            text,
        )


def _subscription_step_enabled(context, user_id):
    from app.subscription.access import repository_for
    return SUBSCRIPTION_ONBOARDING_ENABLED or repository_for(context, user_id) is not None


async def _subscription_variant(context, user_id):
    """Use durable access history, not a restarted onboarding state."""
    from app.subscription.access import AccessState, repository_for
    repository = repository_for(context, user_id)
    if repository is None:
        return "new"
    subscription = await asyncio.to_thread(repository.get, user_id)
    if subscription is None:
        return "new"
    if subscription.state(datetime.now().astimezone()) != AccessState.FREE:
        return "active"
    # Old-user gifts and past purchases are access history too. They must not
    # reopen the first-time trial screen when the user restarts onboarding.
    return "used" if any((subscription.trial, subscription.gift, subscription.paid)) else "new"


def _used_subscription_keyboard(context):
    return onboarding_reply_keyboard([["Продолжить бесплатно"]])


async def _send_onboarding_tariffs(context, chat_id):
    url = context.bot_data.get('subscription_miniapp_url', '')
    if url:
        from app.subscription.subscription_menu import tariff_keyboard
        from app.subscription.messages import TARIFF_PROMPT
        await context.bot.send_message(chat_id, TARIFF_PROMPT, reply_markup=tariff_keyboard(url))


def _lock(context, user_id):
    return context.bot_data.setdefault("onboarding_v3_locks", {}).setdefault(user_id, asyncio.Lock())


def _new_state(update):
    user = update.effective_user
    return {
        "user_id": user.id,
        "chat_id": update.effective_chat.id,
        "name": (user.first_name or "").strip(),
        "nickname": user.username,
        "step": "welcome",
        "entered_at": time.time(),
        "reminded": [],
        "screen_id": None,
    }


async def _send_step(context, state):
    step = state["step"]
    if step == "welcome":
        text = copy.welcome(html.escape(state.get("name") or ""))
        keyboard = onboarding_reply_keyboard(WELCOME_BUTTONS)
    elif step == "subscription":
        if await _subscription_variant(context, state["user_id"]) == "used":
            text = copy.SUBSCRIPTION_USED
            if not context.bot_data.get("subscription_miniapp_url"):
                text = text.replace("\n\nСмотри тарифы ниже 👇", "")
            keyboard = _used_subscription_keyboard(context)
        else:
            text, keyboard = copy.SUBSCRIPTION, onboarding_reply_keyboard([["Начать 14 дней бесплатно"]])
    elif step == "schedule_offer":
        text = copy.SCHEDULE_OFFER
        keyboard = onboarding_reply_keyboard([["Пропустить", "Настроить расписание"]])
    elif step == "time_input":
        text, keyboard = copy.TIME_INPUT, ReplyKeyboardRemove()
    elif step == "confirmation":
        text = copy.confirmation(state["time"])
        keyboard = onboarding_reply_keyboard([["Последний шаг"]])
    elif step == "location":
        text, keyboard = copy.LOCATION, ReplyKeyboardRemove()
    else:
        raise ValueError(f"Unknown onboarding step: {step}")
    message = await context.bot.send_message(state["chat_id"], text, parse_mode="HTML", reply_markup=keyboard)
    if step == 'subscription' and isinstance(keyboard, ReplyKeyboardMarkup):
        if any(button.text == 'Продолжить бесплатно' for row in keyboard.keyboard for button in row):
            await _send_onboarding_tariffs(context, state['chat_id'])
    state["screen_id"] = message.message_id
    save_state(state)


async def _transition(context, state, step, *, schedule_time=None):
    state.update(step=step, entered_at=time.time(), reminded=[])
    if step in ("subscription", "schedule_offer") and not state.get("deadline_at"):
        state["deadline_at"] = time.time() + 72 * 3600
    save_state(state, schedule_time=schedule_time)
    await _send_step(context, state)


async def _next_setup_step(context, state):
    if (_subscription_step_enabled(context, state["user_id"])
            and await _subscription_variant(context, state["user_id"]) != "active"):
        return "subscription"
    return "schedule_offer"


async def _finish_second_message(context, state):
    async with _lock(context, state["user_id"]):
        latest = load_state(state["user_id"])
        if not latest or latest.get("step") != "location":
            return
        from app.subscription.access import AccessState, current_subscription
        subscription = await asyncio.to_thread(current_subscription, context, latest['user_id'])
        free = subscription is not None and subscription.state(datetime.now().astimezone()) == AccessState.FREE
        if free:
            from app.subscription.free import reply_keyboard
            text, keyboard = copy.COMPLETE_FREE, reply_keyboard()
        else:
            text, keyboard = copy.COMPLETE, get_common_reply_keyboard()
        message = await context.bot.send_message(
            latest["chat_id"], text, parse_mode="HTML", reply_markup=keyboard
        )
        latest.update(step="complete", screen_id=message.message_id, completed_at=time.time())
        save_state(latest, complete=True)
        from data.db import mark_reply_keyboard_version
        mark_reply_keyboard_version(latest["user_id"], COMMON_REPLY_KEYBOARD_VERSION)
        await _start_pending_challenge(context, latest)


async def _finish_job(context):
    state = load_state(context.job.data["user_id"])
    if state and state.get("step") == "location":
        await _finish_second_message(context, state)


async def continue_after_subscription_payment(context, user_id):
    """Resume only the current subscription screen from durable terminal orders."""
    from app.subscription.access import repository_for
    repository = repository_for(context, user_id)
    if repository is None:
        return
    async with _lock(context, user_id):
        state = await asyncio.to_thread(load_state, user_id)
        if not state or state.get('step') != 'subscription':
            return
        since = datetime.fromtimestamp(state['entered_at']).astimezone()
        results = await asyncio.to_thread(repository.onboarding_payment_results, user_id, since)
        # A successful retry takes precedence over earlier cancellations.
        successful = [order_id for order_id, status in results if status == 'succeeded']
        if successful:
            if not any([await asyncio.to_thread(repository.notification_sent, user_id,
                                               'payment_success:' + order_id)
                        for order_id in successful]):
                return  # Confirmation must be delivered before the next screen.
            subscription = await asyncio.to_thread(repository.get, user_id)
            if not subscription or not subscription.paid:
                return
            next_state = dict(state, step='schedule_offer', entered_at=time.time(), reminded=[],
                              subscription_paid_period_token=str(int(subscription.paid.starts_at.timestamp())))
            # _send_step persists only after Telegram accepts the screen, so a
            # failed send leaves the subscription screen available for retry.
            await _send_step(context, next_state)
            return
        # Cancellations keep the onboarding subscription step open. Their single,
        # idempotent Telegram notice is delivered by the payment worker for every
        # checkout entry point, not only onboarding.


async def _finish(context, state):
    state["step"] = "location"
    state["reminded"] = []
    save_state(state)
    await _send_step(context, state)
    context.job_queue.run_once(_finish_job, timedelta(seconds=5), data={"user_id": state["user_id"]})


async def _start_pending_challenge(context, state):
    practice_id = state.pop("pending_challenge_practice_id", None)
    if practice_id is None:
        return
    save_state(state)
    from app.challenge.flow.start_flow import send_challenge_welcome_dm
    await send_challenge_welcome_dm(
        context, user_id=state["user_id"], chat_id=state["chat_id"], practice_id=practice_id,
        user_name=state.get("name"), user_nickname=state.get("nickname"),
    )


async def begin(update, context):
    """Запускает актуальный онбординг для подготовленной записи пользователя."""
    for key in (
        "waiting_for_practice_suggestion", "waiting_for_time", "is_time_change",
        "waiting_for_challenge_time", "pending_challenge_practice_id",
        "onboarding_keyboard_chat_id", "onboarding_keyboard_message_id", "onboarding_keyboard_kind",
    ):
        context.user_data.pop(key, None)
    from app.handlers.done import cancel_done_reminders, dismiss_done_reminders
    await cancel_done_reminders(context, update.effective_user.id)
    dismiss_done_reminders(update.effective_user.id)
    state = _new_state(update)
    save_state(state)
    await _send_step(context, state)


def needs_legacy_onboarding(user_id):
    from data.db import get_user_bot_mode, is_user_onboarding_required

    return (
        is_user_onboarding_required(user_id)
        and get_user_bot_mode(user_id) in ("pending", "daily")
        and load_state(user_id) is None
    )


async def send_legacy_start_prompt(context, chat_id):
    await context.bot.send_message(
        chat_id=chat_id,
        text="Я обновился — теперь все практики и расписание всегда под рукой 🧡\n\n"
             "Нажми «Старт», чтобы настроить бота.",
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("Старт", callback_data=LEGACY_START_CALLBACK)]]
        ),
    )


async def prompt_legacy_onboarding(update, context):
    user = update.effective_user
    if not user or not await asyncio.to_thread(needs_legacy_onboarding, user.id):
        return
    from data.db import clear_user_blocked_if_needed
    await asyncio.to_thread(clear_user_blocked_if_needed, user.id)
    await send_legacy_start_prompt(context, update.effective_chat.id)
    raise ApplicationHandlerStop


async def start_legacy_onboarding(update, context):
    query = update.callback_query
    await query.answer()
    if await asyncio.to_thread(needs_legacy_onboarding, update.effective_user.id):
        context.user_data.pop("just_unblocked", None)
        await begin(update, context)


async def start_command(update, context):
    from data.db import clear_user_blocked_if_needed, user_exists
    from app.keyboards import get_restart_confirm_keyboard
    from app.onboarding import START_RESTART_WARNING
    user_id = update.effective_user.id
    just_unblocked = bool(context.user_data.pop("just_unblocked", False))
    was_stale_blocked = clear_user_blocked_if_needed(user_id)
    if await asyncio.to_thread(needs_legacy_onboarding, user_id):
        if was_stale_blocked:
            await send_legacy_start_prompt(context, update.effective_chat.id)
        else:
            await begin(update, context)
        return
    if just_unblocked or was_stale_blocked:
        await update.effective_message.reply_text(
            "С возвращением 🧡",
            reply_markup=get_common_reply_keyboard(),
        )
        return
    if user_exists(user_id):
        await update.effective_message.reply_text(START_RESTART_WARNING, reply_markup=get_restart_confirm_keyboard())
        return
    from data.db import set_user_onboarding_required
    from app.onboarding import _parse_traffic_source
    set_user_onboarding_required(
        update.effective_user.id, update.effective_chat.id,
        user_name=update.effective_user.first_name, user_nickname=update.effective_user.username,
        traffic_source=_parse_traffic_source(context),
    )
    await begin(update, context)


async def restart_yes(update, context):
    query = update.callback_query
    await query.answer()
    from data.db import set_user_onboarding_required
    user = update.effective_user
    set_user_onboarding_required(user.id, update.effective_chat.id, user_name=user.first_name, user_nickname=user.username)
    try:
        await query.message.delete()
    except Exception:
        pass
    await begin(update, context)


async def guard_command(update, context):
    state = load_state(update.effective_user.id) if update.effective_user else None
    text = update.effective_message.text or ""
    if state and state.get("step") != "complete" and not text.startswith("/start"):
        await update.effective_message.reply_text("Сначала закончи настройку бота 🧡")
        raise ApplicationHandlerStop


async def guard_callback(update, context):
    state = load_state(update.effective_user.id) if update.effective_user else None
    data = update.callback_query.data or ""
    if state and state.get("step") != "complete" and not data.startswith("start_restart_"):
        from app.subscription.old_users.messages import (FEEDBACK_CALLBACK, FREE_DETAILS_CALLBACK,
                                                         SUBSCRIPTION_DETAILS_CALLBACK)
        if data in (FEEDBACK_CALLBACK, FREE_DETAILS_CALLBACK, SUBSCRIPTION_DETAILS_CALLBACK):
            from app.subscription.access import current_subscription
            subscription = await asyncio.to_thread(current_subscription, context, update.effective_user.id)
            if subscription is not None and subscription.gift is not None:
                return  # Launch messages also belong to old users mid-onboarding.
        await update.callback_query.answer("Сначала закончи настройку бота.", show_alert=True)
        raise ApplicationHandlerStop


async def handle_reply(update, context):
    """Return True when a reply belongs to an active onboarding."""
    state = load_state(update.effective_user.id)
    if not state or state.get("step") == "complete":
        return False
    text = update.effective_message.text
    step = state["step"]
    await _record_onboarding_button_click(update, step, text)
    # Старые незавершённые состояния продолжаются с актуального шага.
    if step in ("agreement", "declined"):
        await _transition(context, state, await _next_setup_step(context, state))
        return True
    if step == 'subscription' and text == 'Посмотреть тарифы':
        await _send_step(context, state)
        return True
    # Мягко переносим дальше тех, кто остановился здесь до скрытия шага.
    if step == "subscription" and not _subscription_step_enabled(context, state["user_id"]):
        await _transition(context, state, "schedule_offer")
        return True
    if step == "welcome" and text == "Покажи пример":
        from app.onboarding import _get_onboarding_example_practice, ONBOARDING_EXAMPLE_VIDEO_URL
        from app.schedule.scheduler import format_practice_message
        sample = _get_onboarding_example_practice()
        if sample:
            _, _, _, duration, channel, _, description, difficulty, *_ = sample
        else:
            duration, channel, description, difficulty = 0, "YouTube", "", None
        body = format_practice_message("Практика дня", description, duration, difficulty, channel, ONBOARDING_EXAMPLE_VIDEO_URL)
        await update.effective_message.reply_text(
            body, parse_mode="Markdown", disable_web_page_preview=False,
            reply_markup=onboarding_reply_keyboard([["Настроить бот"]]),
        )
        return True
    if step == "welcome" and text == "Настроить бот":
        await _transition(context, state, await _next_setup_step(context, state))
        return True
    if step == "subscription" and text == "Начать 14 дней бесплатно":
        variant = await _subscription_variant(context, state["user_id"])
        if variant == "used":
            await _send_step(context, state)
            return True
        from app.subscription.access import repository_for
        repository = repository_for(context, state["user_id"])
        if repository is not None:
            if variant == 'active':
                current = await asyncio.to_thread(repository.get, state['user_id'])
                if current and current.paid:
                    from app.subscription.jobs import reconcile_payments
                    await reconcile_payments(context, user_ids={state['user_id']}, check_pending=False)
                    return True
            await asyncio.to_thread(
                repository.begin_trial, state["user_id"], datetime.now().astimezone())
        await _transition(context, state, "schedule_offer")
        return True
    if step == "subscription" and text == "Продолжить бесплатно":
        variant = await _subscription_variant(context, state["user_id"])
        if variant == "used":
            await _finish(context, state)
        elif variant == "active":
            # A grant alone cannot skip the payment confirmation. The shared
            # delivery path retries the notice and then resumes onboarding.
            from app.subscription.jobs import reconcile_payments
            await reconcile_payments(context, user_ids={state['user_id']}, check_pending=False)
        return True
    if step == "schedule_offer" and text == "Пропустить":
        await _finish(context, state)
        return True
    if step == "schedule_offer" and text == "Настроить расписание":
        await _transition(context, state, "time_input")
        return True
    if step == "time_input":
        from app.daily.set_time import validate_time_format
        valid, value = validate_time_format(text)
        if not valid:
            await update.effective_message.reply_text(f"🚨 {value}\n\nПопробуй еще раз в формате ЧЧ.ММ")
            return True
        state["time"] = value
        await _transition(context, state, "confirmation", schedule_time=value)
        return True
    if step == "confirmation" and text == "Последний шаг":
        await _finish(context, state)
        return True
    return True


async def reminders_job(context):
    from app.reminder_hours import within_reminder_hours

    now = time.time()
    for state in pending_states():
        if state.get("step") == "subscription" and not _subscription_step_enabled(context, state["user_id"]):
            await _transition(context, state, "schedule_offer")
            continue
        if state.get("step") == "location":
            await _finish_second_message(context, state)
            continue
        if state.get("step") in ("agreement", "declined"):
            await _transition(context, state, await _next_setup_step(context, state))
            continue
        if state.get("step") == "complete":
            continue
        if state.get("deadline_at") and now >= state["deadline_at"]:
            await _finish(context, state)
            continue
        if state.get("step") in ("time_input", "confirmation"):
            continue
        due = [i for i, hours in enumerate((1, 24)) if now >= state["entered_at"] + hours * 3600 and i not in state.get("reminded", [])]
        if not due or not within_reminder_hours():
            continue
        index = max(due)
        await context.bot.send_message(
            state["chat_id"], copy.GENERAL_REMINDERS[index],
            reply_parameters=ReplyParameters(message_id=state.get("screen_id"), allow_sending_without_reply=True),
        )
        state["reminded"] = sorted(set(state.get("reminded", []) + due))
        save_state(state)


def schedule_onboarding_reminders(application):
    application.job_queue.run_repeating(reminders_job, interval=60, first=10, name="onboarding_v3_reminders")
