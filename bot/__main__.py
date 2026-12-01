import asyncio
import logging

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand

from .config import load_config
from .db.engine import create_tables, make_engine, make_sessionmaker
from .access import AccessControl
from .app import build_dispatcher
from .notifications import scheduler
from .services.provider import DataProvider


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = load_config()

    engine = make_engine(config.database_url)
    await create_tables(engine)
    sessionmaker = make_sessionmaker(engine)

    bot = Bot(config.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    provider = DataProvider(config.cache_ttl)

    access = AccessControl(config.allowed_users, config.admin_ids)
    await access.load(sessionmaker)
    dp = build_dispatcher(provider, sessionmaker, access)

    await bot.set_my_commands([
        BotCommand(command="menu", description="Главное меню"),
        BotCommand(command="rates", description="Курсы валют: Приват, Монобанк, НБУ"),
        BotCommand(command="metals", description="Цены на металлы НБУ"),
        BotCommand(command="convert", description="Конвертер валют"),
        BotCommand(command="chart", description="График курса"),
    ])

    async def send(chat_id: int, text: str) -> None:
        await bot.send_message(chat_id, text)

    scheduler_task = asyncio.create_task(
        scheduler(sessionmaker, provider, send, config.alert_check_minutes)
    )
    try:
        await dp.start_polling(bot)
    finally:
        scheduler_task.cancel()
        await provider.close()
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
