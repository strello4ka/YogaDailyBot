"""Меню команд Telegram (список слева от поля ввода)."""

from telegram import BotCommand, BotCommandScopeAllPrivateChats


async def setup_bot_commands(application) -> None:
    commands = [
        BotCommand("donate", "💰 Подписка"),
        BotCommand("schedule", "🕐 Расписание"),
        BotCommand("favorite", "🧡 Избранное"),
        BotCommand("progress", "🔋 Мой прогресс"),
        BotCommand("challenge_info", "🌀 Челлендж"),
        BotCommand("help", "🫂 Помощь и советы"),
        BotCommand("practice", "🧘‍♀️ Получить практику"),
    ]
    await application.bot.set_my_commands(commands)
    await application.bot.set_my_commands(commands, scope=BotCommandScopeAllPrivateChats())
