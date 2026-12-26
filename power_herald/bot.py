# src/bot.py
import logging
from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat, BotCommandScopeAllChatAdministrators
from aiohttp import web
import asyncio
from sqlalchemy.orm import sessionmaker
from sqlalchemy import create_engine
from power_herald.models import Chat
from power_herald.config import get_config
from power_herald.messages import bot_greeting
from power_herald.admin import chat_is_admin, chat_is_enabled, generator_keyboard, router as admin_router
from power_herald.lifecycle import use_stop_event

config = get_config()
logger = logging.getLogger("bot")
logging.getLogger("aiohttp.access").setLevel(logging.WARNING)

engine = create_engine(config.db_url, **config.db_engine_options)
Session = sessionmaker(bind=engine)
bot = Bot(token=config.bot_token)
dp = Dispatcher()

# Import and include admin router
try:
    dp.include_router(admin_router)
except Exception as e:
    logger.warning("Admin router not loaded: %s", e)

@dp.message(CommandStart())
async def start_handler(message: types.Message):
    reply_markup = generator_keyboard() if (
        message.chat.type == "private"
        and (chat_is_enabled(message.chat.id) and not chat_is_admin(message.chat.id))
    ) else None
    await message.answer(
        bot_greeting(message.chat.id, message.message_thread_id),
        reply_markup=reply_markup,
    )


async def configure_command_menu() -> None:
    user_commands = [
        BotCommand(command="activate", description="Request chat activation"),
    ]
    activated_user_commands = [
        BotCommand(command="generator", description="Control a generator or switch its mode"),
    ]
    admin_commands = activated_user_commands + [
        BotCommand(command="approve", description="Approve a chat activation"),
        BotCommand(command="subscribe", description="Subscribe a chat to a source"),
        BotCommand(command="sources", description="List power sources"),
        BotCommand(command="chats", description="List chats"),
        BotCommand(command="maintenance", description="Toggle maintenance mode"),
        BotCommand(command="emergency", description="Toggle emergency mode"),
        BotCommand(command="publish_schedule", description="Publish outage schedule now"),
    ]

    await bot.set_my_commands(
        user_commands,
        scope=BotCommandScopeAllPrivateChats(),
    )
    await bot.set_my_commands(
        admin_commands,
        scope=BotCommandScopeAllChatAdministrators(),
    )

    with Session() as session:
        chats = session.query(Chat).filter_by(enabled=True).all()
        for chat in chats:
            await bot.set_my_commands(
                activated_user_commands if chat.is_private else [],
                scope=BotCommandScopeChat(chat_id=chat.chat_id),
            )
        for chat_id in config.admin_chat_ids:
            await bot.set_my_commands(
                admin_commands,
                scope=BotCommandScopeChat(chat_id=chat_id),
            )


async def on_startup(app):
    await configure_command_menu()
    await bot.set_webhook(config.webhook_url)
    logger.info("Webhook set to %s", config.webhook_url)

async def on_shutdown(app):
    await bot.delete_webhook()
    logger.info("Webhook deleted")

async def main(stop_event=None, ready_event=None):
    stop_event = use_stop_event(stop_event)
    logger.info("Bot webhook server starting on %s:%s%s", config.webhook_address, config.webhook_port, config.webhook_path)
    logger.info("Bot webhook URL: %s", config.webhook_url)
    app = web.Application()
    SimpleRequestHandler(dispatcher=dp, bot=bot).register(app, path=config.webhook_path)
    app.on_startup.append(on_startup)
    app.on_shutdown.append(on_shutdown)
    setup_application(app, dp, bot=bot)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, config.webhook_address, int(config.webhook_port))
    try:
        await site.start()
        logger.info("Bot webhook server started.")
        if ready_event is not None:
            ready_event.set()
        await stop_event.wait()
        logger.info("Shutdown signal received")
    finally:
        try:
            await runner.cleanup()
        finally:
            await bot.session.close()
            engine.dispose()

if __name__ == "__main__":
    asyncio.run(main())
