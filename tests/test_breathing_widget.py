import asyncio
import unittest
from types import SimpleNamespace

from telegram.error import BadRequest

from app.handlers.breathing import breathing_command
from app.handlers.secret import ADMIN_USER_ID


class FakeBot:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    async def _post(self, method, payload):
        self.calls.append((method, payload))
        if self.error:
            raise self.error


class BreathingWidgetTests(unittest.TestCase):
    def test_ignores_non_admin_in_private_chat(self):
        bot = FakeBot()
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=ADMIN_USER_ID + 1),
            effective_chat=SimpleNamespace(id=42, type="private"),
            effective_message=SimpleNamespace(is_topic_message=False, message_thread_id=None),
        )

        asyncio.run(breathing_command(update, SimpleNamespace(bot=bot)))

        self.assertEqual(bot.calls, [])

    def test_sends_square_mvp_widget(self):
        bot = FakeBot()
        message = SimpleNamespace(is_topic_message=False, message_thread_id=None)
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=ADMIN_USER_ID),
            effective_chat=SimpleNamespace(id=42, type="private"),
            effective_message=message,
        )

        asyncio.run(breathing_command(update, SimpleNamespace(bot=bot)))

        method, payload = bot.calls[0]
        self.assertEqual(method, "sendWidget")
        self.assertEqual(payload["chat_id"], 42)
        self.assertIn("aspect-ratio:1", payload["html"])
        self.assertIn('data-min="5"', payload["html"])
        self.assertIn('data-pattern="46"', payload["html"])
        self.assertLessEqual(len(payload["html"].encode()), 32 * 1024)

    def test_falls_back_when_widget_is_unavailable(self):
        replies = []

        async def reply_text(text):
            replies.append(text)

        message = SimpleNamespace(
            is_topic_message=False,
            message_thread_id=None,
            reply_text=reply_text,
        )
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=ADMIN_USER_ID),
            effective_chat=SimpleNamespace(id=42, type="private"),
            effective_message=message,
        )

        asyncio.run(
            breathing_command(
                update,
                SimpleNamespace(bot=FakeBot(BadRequest("unsupported"))),
            )
        )

        self.assertEqual(len(replies), 1)
        self.assertIn("Не удалось отправить", replies[0])


if __name__ == "__main__":
    unittest.main()
