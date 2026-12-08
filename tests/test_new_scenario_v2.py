import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.onboarding import messages
from app.keyboards import (
    get_common_reply_keyboard,
    get_practice_completed_keyboard,
    onboarding_reply_keyboard,
)
from app.challenge.flow.start_flow import build_challenge_welcome_text, handle_challenge_time_input
from app.challenge.flow.exit_flow import build_challenge_finished_text
from app.handlers.progress import _progress_blocks
from app.handlers.help import (
    _documents_blocks,
    _faq_blocks,
    _root_blocks,
    _suggest_blocks,
    _tips_blocks,
    help_section_callback,
)
from app.onboarding.messages import AGREEMENT_URL, OFFER_URL, PRIVACY_URL
from app.challenge.flow.post_challenge import (
    keyboard as post_challenge_keyboard,
    offer_text,
    offer_without_subscription_text,
    subscription_keyboard,
)
from app.onboarding.flow import (
    _finish,
    _record_onboarding_button_click,
    _send_step,
    handle_reply,
    start_command,
)
from app.handlers.reply_handlers import get_practice_command
from app.handlers.keyboard_refresh import refresh_old_user_keyboard
from app.onboarding.state import save_state as save_onboarding_state
from app.handlers.schedule import (
    FIRST_SETUP_TEXT,
    SCHEDULE_MENU_TIME_KEY,
    TIME_INPUT_TEXT,
    handle_schedule_menu_time_input,
    schedule_command,
    schedule_pick_time_callback,
    schedule_resume_setup_callback,
)


class NewScenarioCopyTest(unittest.TestCase):
    @patch("data.product_events.record_product_event_for_user")
    def test_onboarding_button_click_records_step_and_button(self, record_event):
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1),
            effective_message=SimpleNamespace(message_id=42),
        )

        __import__("asyncio").run(
            _record_onboarding_button_click(update, "welcome", "Покажи пример")
        )

        record_event.assert_called_once_with(
            1,
            "onboarding_button_clicked",
            "42:welcome:Покажи пример",
            metadata={"step": "welcome", "button": "Покажи пример", "message_id": 42},
        )

    @patch("data.product_events.record_product_event_for_user")
    def test_onboarding_free_text_is_not_recorded_as_button(self, record_event):
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1),
            effective_message=SimpleNamespace(message_id=43),
        )

        __import__("asyncio").run(
            _record_onboarding_button_click(update, "time_input", "9.30")
        )

        record_event.assert_not_called()

    @patch("app.onboarding.flow.SUBSCRIPTION_ONBOARDING_ENABLED", False)
    @patch("app.onboarding.flow._record_onboarding_button_click", new_callable=AsyncMock)
    @patch("app.onboarding.flow._transition", new_callable=AsyncMock)
    @patch(
        "app.onboarding.flow.load_state",
        return_value={"user_id": 1, "chat_id": 10, "step": "welcome"},
    )
    def test_setup_skips_agreement_and_opens_schedule_when_subscription_hidden(
        self, _load, transition, _record_click
    ):
        message = SimpleNamespace(text="Настроить бот", reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1), effective_message=message
        )

        handled = __import__("asyncio").run(
            handle_reply(update, SimpleNamespace(bot_data={}))
        )

        self.assertTrue(handled)
        self.assertEqual(transition.await_args.args[2], "schedule_offer")

    @patch("app.onboarding.flow.SUBSCRIPTION_ONBOARDING_ENABLED", True)
    @patch("app.onboarding.flow._record_onboarding_button_click", new_callable=AsyncMock)
    @patch("app.onboarding.flow._subscription_variant", new_callable=AsyncMock, return_value="new")
    @patch("app.onboarding.flow._transition", new_callable=AsyncMock)
    @patch(
        "app.onboarding.flow.load_state",
        return_value={"user_id": 1, "chat_id": 10, "step": "welcome"},
    )
    def test_setup_opens_subscription_without_agreement(
        self, _load, transition, _variant, _record_click
    ):
        message = SimpleNamespace(text="Настроить бот", reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1), effective_message=message
        )

        handled = __import__("asyncio").run(
            handle_reply(update, SimpleNamespace(bot_data={}))
        )

        self.assertTrue(handled)
        self.assertEqual(transition.await_args.args[2], "subscription")

    @patch("app.onboarding.flow.needs_legacy_onboarding", return_value=False)
    @patch("data.db.clear_user_blocked_if_needed", return_value=False)
    @patch("data.db.user_exists", return_value=True)
    def test_start_after_unblock_restores_menu_without_restart_warning(self, _exists, _clear, _legacy):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1),
            effective_message=message,
        )
        context = SimpleNamespace(user_data={"just_unblocked": True})

        __import__("asyncio").run(start_command(update, context))

        self.assertEqual(message.reply_text.await_args.args[0], "С возвращением 🧡")
        self.assertNotIn("just_unblocked", context.user_data)

    @patch("app.onboarding.flow.needs_legacy_onboarding", return_value=False)
    @patch("data.db.clear_user_blocked_if_needed", return_value=True)
    @patch("data.db.user_exists", return_value=True)
    def test_start_with_stale_block_restores_menu(self, _exists, _clear, _legacy):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1),
            effective_message=message,
        )

        __import__("asyncio").run(start_command(update, SimpleNamespace(user_data={})))

        self.assertEqual(message.reply_text.await_args.args[0], "С возвращением 🧡")

    @patch("app.onboarding.flow.needs_legacy_onboarding", return_value=False)
    @patch("data.db.clear_user_blocked_if_needed", return_value=False)
    @patch("data.db.user_exists", return_value=True)
    def test_regular_repeated_start_keeps_restart_confirmation(self, _exists, _clear, _legacy):
        from app.onboarding import START_RESTART_WARNING

        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1),
            effective_message=message,
        )

        __import__("asyncio").run(start_command(update, SimpleNamespace(user_data={})))

        self.assertEqual(message.reply_text.await_args.args[0], START_RESTART_WARNING)

    @patch("app.onboarding.flow.begin", new_callable=AsyncMock)
    @patch("app.onboarding.flow.needs_legacy_onboarding", return_value=True)
    @patch("data.db.clear_user_blocked_if_needed", return_value=False)
    def test_legacy_start_enters_onboarding_without_reset(self, _clear, _legacy, begin):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(effective_user=SimpleNamespace(id=1), effective_message=message)
        context = SimpleNamespace(user_data={})
        with patch("data.db.set_user_onboarding_required") as reset:
            __import__("asyncio").run(start_command(update, context))
        begin.assert_awaited_once_with(update, context)
        reset.assert_not_called()
        message.reply_text.assert_not_awaited()

    @patch("app.onboarding.flow.needs_legacy_onboarding", return_value=True)
    @patch("data.db.clear_user_blocked_if_needed", return_value=False)
    def test_legacy_user_gets_one_start_button_on_any_message(self, _clear, _legacy):
        from telegram.ext import ApplicationHandlerStop
        from app.onboarding.flow import LEGACY_START_CALLBACK, prompt_legacy_onboarding

        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1),
            effective_chat=SimpleNamespace(id=10),
            effective_message=SimpleNamespace(text="Привет"),
        )
        context = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
        with self.assertRaises(ApplicationHandlerStop):
            __import__("asyncio").run(prompt_legacy_onboarding(update, context))
        markup = context.bot.send_message.await_args.kwargs["reply_markup"]
        self.assertEqual(
            [[(button.text, button.callback_data) for button in row] for row in markup.inline_keyboard],
            [[("Старт", LEGACY_START_CALLBACK)]],
        )

    @patch("app.onboarding.flow.begin", new_callable=AsyncMock)
    @patch("app.onboarding.flow.needs_legacy_onboarding", side_effect=[True, False])
    def test_legacy_start_button_only_starts_onboarding_once(self, _legacy, begin):
        from app.onboarding.flow import start_legacy_onboarding

        query = SimpleNamespace(answer=AsyncMock())
        update = SimpleNamespace(effective_user=SimpleNamespace(id=1), callback_query=query)
        context = SimpleNamespace(user_data={"just_unblocked": True})

        async def click_twice():
            await start_legacy_onboarding(update, context)
            await start_legacy_onboarding(update, context)

        __import__("asyncio").run(click_twice())
        begin.assert_awaited_once_with(update, context)
        self.assertNotIn("just_unblocked", context.user_data)

    @patch("app.onboarding.flow._send_step", new_callable=AsyncMock)
    @patch("app.onboarding.flow.save_state")
    def test_final_onboarding_messages_are_five_seconds_apart(self, _save, _send):
        job_queue = SimpleNamespace(run_once=unittest.mock.Mock())
        context = SimpleNamespace(job_queue=job_queue)
        state = {"user_id": 1}

        __import__("asyncio").run(_finish(context, state))

        delay = job_queue.run_once.call_args.args[1]
        self.assertEqual(delay.total_seconds(), 5)

    def test_onboarding_time_note_follows_example_without_blank_line(self):
        self.assertIn("(например, 9.30)\nPS. Время учитывается по МСК", messages.TIME_INPUT)
        self.assertNotIn("(например, 9.30)\n\nPS. Время учитывается по МСК", messages.TIME_INPUT)

    def test_onboarding_schedule_offer_uses_updated_regular_quote(self):
        self.assertIn("<blockquote>", messages.SCHEDULE_OFFER)
        self.assertNotIn("<blockquote expandable>", messages.SCHEDULE_OFFER)
        self.assertIn("заниматься регулярно и прочувствовать все разнообразие каталога",
                      messages.SCHEDULE_OFFER)

    @patch("data.db.mark_reply_keyboard_version")
    @patch("app.challenge.flow.start_flow._should_send_challenge_practice_immediately", return_value=False)
    @patch("app.challenge.flow.start_flow.complete_user_challenge_setup", return_value=True)
    @patch("app.onboarding.cancel_reminders", new_callable=AsyncMock)
    def test_challenge_time_input_sends_confirmation(
        self, _cancel, _complete, _send_now, _mark_keyboard
    ):
        message = SimpleNamespace(text="7.00", reply_text=AsyncMock())
        update = SimpleNamespace(
            message=message,
            effective_user=SimpleNamespace(id=1, first_name="Катя", username="katya"),
            effective_chat=SimpleNamespace(id=10),
        )
        context = SimpleNamespace(
            user_data={
                "waiting_for_time": True,
                "waiting_for_challenge_time": True,
                "pending_challenge_practice_id": 7,
            }
        )

        __import__("asyncio").run(handle_challenge_time_input(update, context))

        message.reply_text.assert_awaited_once()
        confirmation = message.reply_text.await_args.args[0]
        self.assertIn("Готово ✅", confirmation)
        self.assertIn("07:00", confirmation)
        self.assertIn("<blockquote>", confirmation)
        self.assertNotIn("waiting_for_time", context.user_data)

    @patch("app.onboarding.state.get_connection")
    def test_onboarding_completion_without_schedule_clears_stale_time(self, get_connection):
        from unittest.mock import MagicMock

        cursor = MagicMock()
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        get_connection.return_value = connection

        save_onboarding_state({"user_id": 1, "step": "complete"}, complete=True)

        completion_sql = cursor.execute.call_args_list[0].args[0]
        self.assertIn("notify_time=CASE WHEN bot_mode='pending' THEN '00:00'", completion_sql)
        self.assertIn("daily_schedule_enabled=CASE WHEN bot_mode='pending' THEN FALSE", completion_sql)

    @patch("app.handlers.keyboard_refresh.mark_reply_keyboard_version")
    @patch("app.handlers.keyboard_refresh.needs_reply_keyboard_refresh", return_value=True)
    def test_old_user_gets_current_keyboard_once_on_activity(self, _needs, mark):
        bot = SimpleNamespace(send_message=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1),
            effective_chat=SimpleNamespace(id=10),
            effective_message=None,
            callback_query=None,
        )

        __import__("asyncio").run(refresh_old_user_keyboard(update, SimpleNamespace(bot=bot)))

        bot.send_message.assert_awaited_once()
        self.assertEqual(
            bot.send_message.await_args.kwargs["reply_markup"].keyboard[-1][0].text,
            "расписание",
        )
        mark.assert_called_once()

    @patch("app.handlers.keyboard_refresh.needs_reply_keyboard_refresh")
    def test_start_does_not_send_keyboard_refresh(self, needs_refresh):
        bot = SimpleNamespace(send_message=AsyncMock())
        message = SimpleNamespace(text="/start")
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1),
            effective_chat=SimpleNamespace(id=10),
            effective_message=message,
            callback_query=None,
        )

        __import__("asyncio").run(refresh_old_user_keyboard(update, SimpleNamespace(bot=bot)))

        needs_refresh.assert_not_called()
        bot.send_message.assert_not_awaited()

    @patch("data.db.is_user_onboarding_required", return_value=False)
    @patch("app.handlers.keyboard_refresh.mark_reply_keyboard_version")
    @patch("app.handlers.keyboard_refresh.needs_reply_keyboard_refresh", return_value=False)
    def test_old_filter_button_refreshes_already_current_keyboard(self, _needs, mark, _pending):
        bot = SimpleNamespace(send_message=AsyncMock())
        query = SimpleNamespace(data="extra_self_time:t10", answer=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1),
            effective_chat=SimpleNamespace(id=10),
            effective_message=None,
            callback_query=query,
        )

        __import__("asyncio").run(refresh_old_user_keyboard(update, SimpleNamespace(bot=bot)))

        query.answer.assert_awaited_once()
        bot.send_message.assert_awaited_once()
        mark.assert_called_once()

    @patch("app.handlers.keyboard_refresh.needs_reply_keyboard_refresh")
    def test_restart_confirmation_does_not_send_keyboard_refresh(self, needs_refresh):
        bot = SimpleNamespace(send_message=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1),
            effective_chat=SimpleNamespace(id=10),
            effective_message=SimpleNamespace(text=None),
            callback_query=SimpleNamespace(data="start_restart_no"),
        )

        __import__("asyncio").run(refresh_old_user_keyboard(update, SimpleNamespace(bot=bot)))

        needs_refresh.assert_not_called()
        bot.send_message.assert_not_awaited()

    @patch("app.onboarding.flow.time.time", return_value=1000)
    @patch("app.onboarding.flow._send_step", new_callable=AsyncMock)
    @patch("app.onboarding.flow.save_state")
    def test_skipping_subscription_keeps_three_day_deadline(self, _save, _send, _time):
        from app.onboarding.flow import _transition

        state = {"step": "welcome"}
        __import__("asyncio").run(_transition(SimpleNamespace(), state, "schedule_offer"))

        self.assertEqual(state["deadline_at"], 1000 + 72 * 3600)

    @patch("app.handlers.schedule.get_user_schedule_settings", return_value={"notify_time": "00:00", "enabled": False})
    def test_schedule_without_saved_time_shows_first_setup(self, _settings):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1),
            effective_message=message,
        )
        context = SimpleNamespace(user_data={})

        __import__("asyncio").run(schedule_command(update, context))

        kwargs = message.reply_text.await_args.kwargs
        self.assertEqual(message.reply_text.await_args.args[0], FIRST_SETUP_TEXT)
        self.assertIn("<blockquote>", FIRST_SETUP_TEXT)
        self.assertNotIn("<blockquote expandable>", FIRST_SETUP_TEXT)
        self.assertIn("<b>Давай настроим удобное время для практик 🧡</b>",
                      FIRST_SETUP_TEXT)
        self.assertIn("Каждая неделя содержит практики:", FIRST_SETUP_TEXT)
        self.assertEqual(kwargs["reply_markup"].inline_keyboard[0][0].text, "Выбрать время")

    @patch(
        "app.handlers.schedule.get_user_schedule_settings",
        return_value={
            "notify_time": "07:00", "enabled": True, "paused": False,
            "bot_mode": "daily", "challenge_start_id": None, "challenge_day": 0,
        },
    )
    def test_configured_schedule_shows_management_actions(self, _settings):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(effective_user=SimpleNamespace(id=1), effective_message=message)

        __import__("asyncio").run(schedule_command(update, SimpleNamespace(user_data={})))

        self.assertIn("Рассылка активна", message.reply_text.await_args.args[0])
        rows = message.reply_text.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual([row[0].text for row in rows], [
            "Остановить рассылку", "Изменить время",
        ])

    @patch(
        "app.handlers.schedule.get_user_schedule_settings",
        return_value={
            "notify_time": "07:00", "enabled": True, "paused": False,
            "bot_mode": "challenge", "challenge_start_id": 7, "challenge_day": 3,
        },
    )
    def test_challenge_schedule_adds_week_action_and_exit_hint(self, _settings):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(effective_user=SimpleNamespace(id=1), effective_message=message)

        __import__("asyncio").run(schedule_command(update, SimpleNamespace(user_data={})))

        text = message.reply_text.await_args.args[0]
        self.assertIn("Сейчас ты в челлендже", text)
        self.assertIn("Твоё время — 07:00", text)
        self.assertNotIn("/challenge_off", text)
        rows = message.reply_text.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual(rows[0][0].text, "Остановить рассылку")
        self.assertEqual(rows[2][0].text, "Расписание челленджа")

    @patch(
        "app.handlers.schedule.get_user_schedule_settings",
        return_value={
            "notify_time": "07:00", "paused": False, "bot_mode": "challenge",
            "challenge_start_id": 7, "challenge_day": 3,
        },
    )
    @patch("app.handlers.schedule.disable_daily_schedule")
    def test_challenge_stop_button_explains_exit_without_stopping(self, disable, _settings):
        query = SimpleNamespace(answer=AsyncMock(), message=SimpleNamespace(reply_text=AsyncMock()))
        update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=1))

        from app.handlers.schedule import schedule_toggle_callback
        __import__("asyncio").run(schedule_toggle_callback(update, SimpleNamespace()))

        disable.assert_not_called()
        explanation = query.message.reply_text.await_args.args[0]
        self.assertIn("Когда челлендж закончится", explanation)
        self.assertIn("/challenge_off", explanation)

    @patch("app.handlers.schedule.get_user_schedule_settings", return_value={
        "notify_time": "07:00", "enabled": True, "paused": False,
        "bot_mode": "daily", "challenge_start_id": None,
    })
    @patch("app.handlers.schedule.disable_daily_schedule", return_value=True)
    def test_stopping_removes_management_buttons_and_offers_setup(self, _disable, _settings):
        query = SimpleNamespace(
            answer=AsyncMock(),
            edit_message_reply_markup=AsyncMock(),
            message=SimpleNamespace(reply_text=AsyncMock()),
        )
        update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=1))

        from app.handlers.schedule import schedule_toggle_callback
        __import__("asyncio").run(schedule_toggle_callback(update, SimpleNamespace()))

        query.edit_message_reply_markup.assert_awaited_once_with(reply_markup=None)
        call = query.message.reply_text.await_args
        self.assertIn("Остановил ежедневную рассылку", call.args[0])
        self.assertEqual(call.kwargs["reply_markup"].inline_keyboard[0][0].text,
                         "Возобновить рассылку")

    def test_resume_button_opens_unconfigured_schedule_flow(self):
        query = SimpleNamespace(
            answer=AsyncMock(),
            edit_message_reply_markup=AsyncMock(),
            message=SimpleNamespace(reply_text=AsyncMock()),
        )
        update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=1))
        context = SimpleNamespace(user_data={})

        __import__("asyncio").run(schedule_resume_setup_callback(update, context))

        query.edit_message_reply_markup.assert_awaited_once_with(reply_markup=None)
        self.assertEqual(query.message.reply_text.await_args.args[0], FIRST_SETUP_TEXT)

    def test_schedule_pick_time_removes_button_and_starts_waiting(self):
        query = SimpleNamespace(answer=AsyncMock(), edit_message_reply_markup=AsyncMock())
        bot = SimpleNamespace(send_message=AsyncMock())
        context = SimpleNamespace(user_data={}, bot=bot)
        update = SimpleNamespace(callback_query=query, effective_chat=SimpleNamespace(id=10))

        __import__("asyncio").run(schedule_pick_time_callback(update, context))

        query.edit_message_reply_markup.assert_awaited_once_with(reply_markup=None)
        self.assertTrue(context.user_data[SCHEDULE_MENU_TIME_KEY])
        self.assertTrue(context.user_data["waiting_for_time"])
        self.assertEqual(TIME_INPUT_TEXT, bot.send_message.await_args.kwargs["text"])
        self.assertIn("<b>Введи время в формате ЧЧ.ММ</b>", TIME_INPUT_TEXT)
        self.assertIn("(например, 09.30)\n\nPS. Время учитывается по МСК", TIME_INPUT_TEXT)

    @patch("app.handlers.schedule.save_user_time", return_value=True)
    def test_schedule_time_is_normalized_saved_without_progress_reset(self, save_time):
        message = SimpleNamespace(text="7.00", reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_message=message,
            effective_user=SimpleNamespace(id=1, first_name="Катя", username="katya"),
            effective_chat=SimpleNamespace(id=10),
        )
        context = SimpleNamespace(user_data={SCHEDULE_MENU_TIME_KEY: True, "waiting_for_time": True})

        handled = __import__("asyncio").run(handle_schedule_menu_time_input(update, context))

        self.assertTrue(handled)
        self.assertNotIn(SCHEDULE_MENU_TIME_KEY, context.user_data)
        self.assertEqual(save_time.call_args.args[2], "07:00")
        self.assertFalse(save_time.call_args.kwargs["reset_days"])
        self.assertIn("07:00", message.reply_text.await_args.args[0])

    @patch("app.handlers.schedule.save_user_time")
    def test_invalid_schedule_time_keeps_waiting(self, save_time):
        message = SimpleNamespace(text="25:00", reply_text=AsyncMock())
        update = SimpleNamespace(effective_message=message)
        context = SimpleNamespace(user_data={SCHEDULE_MENU_TIME_KEY: True, "waiting_for_time": True})

        handled = __import__("asyncio").run(handle_schedule_menu_time_input(update, context))

        self.assertTrue(handled)
        self.assertTrue(context.user_data[SCHEDULE_MENU_TIME_KEY])
        save_time.assert_not_called()

    def test_practice_menu_sends_tutorial_video_and_caches_file_id(self):
        sent = SimpleNamespace(video=SimpleNamespace(file_id="telegram-video-id"))
        effective_message = SimpleNamespace(reply_video=AsyncMock(return_value=sent))
        context = SimpleNamespace(bot_data={"practice_keyboard_tutorial_video": "source-video"})
        update = SimpleNamespace(effective_message=effective_message)

        __import__("asyncio").run(get_practice_command(update, context))

        effective_message.reply_video.assert_awaited_once()
        self.assertTrue(effective_message.reply_video.await_args.kwargs["supports_streaming"])
        self.assertEqual(context.bot_data["practice_keyboard_tutorial_file_id"], "telegram-video-id")

    @patch('app.subscription.access.current_subscription')
    def test_free_practice_menu_sends_hint_without_video(self, current):
        from app.subscription.access import Subscription
        current.return_value = Subscription()
        sent = SimpleNamespace(video=SimpleNamespace(file_id='video-id'))
        message = SimpleNamespace(reply_video=AsyncMock(return_value=sent), reply_text=AsyncMock())
        update = SimpleNamespace(effective_message=message, effective_user=SimpleNamespace(id=1))
        context = SimpleNamespace(bot_data={'practice_keyboard_tutorial_video': 'source-video'})
        __import__('asyncio').run(get_practice_command(update, context))
        message.reply_video.assert_not_awaited()
        message.reply_text.assert_awaited_once()
        self.assertEqual(message.reply_text.await_args.args[0],
                         'Разверни кнопки клавиатуры, чтобы выбрать практику.')
        self.assertEqual(message.reply_text.await_args.kwargs['reply_markup'].keyboard[0][0].text,
                         'Практика дня')

    def test_permanent_keyboard_has_final_layout_and_labels(self):
        keyboard = get_common_reply_keyboard()
        rows = [[button.text for button in row] for row in keyboard.keyboard]
        self.assertEqual(rows, [
            ["ленивые дни", "без коврика"],
            ["здоровая спина", "расслабление"],
            ["мини", "strello4ka"],
            ["хард", "длинные"],
            ["практика дня", "САМ решу"],
            ["расписание"],
        ])
        self.assertFalse(keyboard.is_persistent)

    def test_onboarding_keyboard_is_persistent_only_during_onboarding(self):
        self.assertTrue(onboarding_reply_keyboard([["Дальше"]]).is_persistent)

    @patch("app.by_mood.quick_filters.QUICK_PRACTICE_FILTERS", "day,self")
    def test_disabled_filters_are_absent_from_keyboard_and_dispatch_lookup(self):
        from app.by_mood.quick_filters import get_active_quick_filter_by_label

        rows = [[button.text for button in row] for row in get_common_reply_keyboard().keyboard]
        self.assertEqual(rows, [["практика дня", "САМ решу"], ["расписание"]])
        self.assertIsNone(get_active_quick_filter_by_label("длинные"))

    def test_completed_practice_keeps_visible_noop_button(self):
        keyboard = get_practice_completed_keyboard(7, False)
        self.assertEqual(keyboard.inline_keyboard[0][1].text, "✅ Я сделал!")
        self.assertEqual(keyboard.inline_keyboard[0][1].api_kwargs, {"disabled": {}})

    def test_only_long_reference_copy_is_expandable(self):
        self.assertIn("<blockquote>", messages.welcome("Катя"))
        self.assertNotIn("<blockquote expandable>", messages.welcome("Катя"))
        self.assertIn("<blockquote>", messages.SCHEDULE_OFFER)
        self.assertNotIn("<blockquote expandable>", messages.SCHEDULE_OFFER)
        self.assertIn("<blockquote expandable>", messages.TIME_INPUT)
        self.assertIn("В какое время хочешь получать", messages.TIME_INPUT)
        self.assertIn("ОТПРАВЬ МНЕ ВРЕМЯ В ФОРМАТЕ", messages.TIME_INPUT)
        self.assertIn("<blockquote expandable>", messages.COMPLETE)

    @patch("app.challenge.flow.start_flow.get_challenge_start_date")
    def test_challenge_welcome_contains_date_range_and_week_quote(self, get_start):
        from datetime import date
        get_start.return_value = date(2026, 9, 14)
        text = build_challenge_welcome_text()
        self.assertIn("14.09", text)
        self.assertIn("11.10", text)
        self.assertIn("<blockquote expandable>", text)

    @patch("app.handlers.progress.get_user_bot_mode", return_value="by_mood")
    def test_progress_stats_are_paragraphs_not_disabled_buttons(self, _mode):
        blocks = _progress_blocks(1, 4, 1, "")
        self.assertTrue(all(block.get("type") != "buttons" for block in blocks[:-1]))
        self.assertFalse(any("disabled" in str(block) for block in blocks))

    def test_post_challenge_actions_keep_expected_layout(self):
        rows = [[button.text for button in row] for row in post_challenge_keyboard("07:00").inline_keyboard]
        self.assertEqual(rows, [["Не хочу", "Изменить время"], ["Продолжить в 07:00"]])
        self.assertTrue(offer_text("07:00").startswith("🕐"))
        finished = build_challenge_finished_text(12)
        self.assertIn("*12/28*", finished)
        self.assertNotIn("Продолжай пользоваться", finished)

    def test_post_challenge_without_subscription_has_tariffs_and_decline(self):
        text = offer_without_subscription_text()
        self.assertIn('как во время челленджа', text)
        self.assertIn('доступна только по подписке', text)
        rows = [[button.text for button in row]
                for row in subscription_keyboard("https://example.org").inline_keyboard]
        self.assertEqual(rows, [["Посмотреть тарифы"], ["Не хочу"]])

    @patch("app.onboarding.flow.SUBSCRIPTION_ONBOARDING_ENABLED", False)
    @patch("app.onboarding.flow._transition", new_callable=AsyncMock)
    @patch("app.onboarding.flow.load_state", return_value={"user_id": 1, "step": "declined"})
    def test_legacy_declined_state_continues_without_agreement(self, _state, transition):
        message = SimpleNamespace(text="09.30", reply_text=AsyncMock())
        update = SimpleNamespace(effective_user=SimpleNamespace(id=1), effective_message=message)
        handled = __import__("asyncio").run(handle_reply(update, SimpleNamespace(bot_data={})))
        self.assertTrue(handled)
        self.assertEqual(transition.await_args.args[2], "schedule_offer")

    def test_help_uses_bold_paragraph_instead_of_heading(self):
        blocks = _root_blocks()
        self.assertEqual(blocks[0]["type"], "paragraph")
        self.assertEqual(blocks[0]["text"]["type"], "bold")
        self.assertTrue(blocks[1]["text"].startswith("\n"))
        self.assertFalse(blocks[1]["text"].startswith("\n\n"))

        tips = _tips_blocks()
        self.assertTrue(tips[1]["text"].startswith("\n"))
        self.assertFalse(tips[1]["text"].startswith("\n\n"))

    def test_help_documents_link_to_all_legal_pages(self):
        root = _root_blocks()
        self.assertIn("help_documents", str(root))

        blocks = _documents_blocks()
        links = [
            button
            for block in blocks
            for button in block.get("buttons", [])
            if "url" in button
        ]
        self.assertEqual(
            [(button["text"], button["url"]) for button in links],
            [
                ("🌀 Пользовательское соглашение", AGREEMENT_URL),
                ("🌀 Политика конфиденциальности", PRIVACY_URL),
                ("🌀 Публичная оферта", OFFER_URL),
            ],
        )
        self.assertIn("help_back", str(blocks))

    def test_practice_suggestion_starts_with_question_and_uses_static_quote(self):
        blocks = _suggest_blocks()
        self.assertEqual(blocks[0]["type"], "paragraph")
        self.assertEqual(
            blocks[0]["text"][0]["text"],
            "Хочешь, чтобы твоя любимая практика появилась в YogaDailyBot?",
        )
        self.assertTrue(blocks[1]["text"][0].startswith("\n"))
        self.assertEqual(blocks[2]["type"], "blockquote")

    def test_faq_reuses_onboarding_filter_and_week_copy(self):
        blocks = _faq_blocks()
        free = next(
            block for block in blocks
            if block.get("summary") == "Что доступно в бесплатном режиме?"
        )
        subscription = next(
            block for block in blocks
            if block.get("summary") == "Что входит в подписку?"
        )
        self.assertIn("Практика дня", str(free))
        self.assertIn("направления", str(subscription))
        self.assertNotIn("пробного периода", str(subscription))
        self.assertIn("Что означают кнопки-фильтры?", str(blocks))
        self.assertIn("Как составляется неделя?", str(blocks))
        self.assertIn("ленивые дни", str(blocks))
        week = next(block for block in blocks if block.get("summary") == "Как составляется неделя?")
        week_text = "".join(week["blocks"][0]["text"])
        self.assertIn("🌀 2–3 бодрые, 5–15 минут\n", week_text)

        sleep_tip = next(
            block for block in _tips_blocks()
            if block.get("summary") == "Почему плохо выполнять активные практики перед сном?"
        )
        sleep_tip_text = "".join(
            part if isinstance(part, str) else part["text"]
            for part in sleep_tip["blocks"][0]["text"]
        )
        self.assertIn("активируется симпатическая нервная система", sleep_tip_text)
        self.assertNotIn("Как строится неделя", str(_tips_blocks()))

    @patch("app.handlers.help.edit_rich_message", new_callable=AsyncMock)
    def test_help_section_edits_same_message_and_has_back_button(self, edit):
        query = SimpleNamespace(
            data="help_faq",
            answer=AsyncMock(),
            message=SimpleNamespace(chat_id=10, message_id=20),
        )
        context = SimpleNamespace(bot=object(), user_data={})
        update = SimpleNamespace(callback_query=query)

        __import__("asyncio").run(help_section_callback(update, context))

        blocks = edit.await_args.args[3]
        self.assertIn("help_back", str(blocks))
        self.assertEqual(edit.await_args.args[1:3], (10, 20))

    @patch("app.onboarding.flow.save_state")
    def test_welcome_screen_does_not_require_time(self, save_state):
        bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=42)))
        state = {"step": "welcome", "chat_id": 10, "name": "Катя"}

        __import__("asyncio").run(_send_step(SimpleNamespace(bot=bot), state))

        bot.send_message.assert_awaited_once()
        self.assertEqual(state["screen_id"], 42)
        save_state.assert_called_once_with(state)


if __name__ == "__main__":
    unittest.main()
