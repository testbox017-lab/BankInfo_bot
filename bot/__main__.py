import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand

from .config import load_config
from .handlers.common import router
from .middlewares import AllowlistMiddleware
from .services.provider import DataProvider


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = load_config()

    bot = Bot(config.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    provider = DataProvider(config.cache_ttl)

    dp = Dispatcher(provider=provider)
    allowlist = AllowlistMiddleware(config.allowed_users)
    dp.message.outer_middleware(allowlist)
    dp.callback_query.outer_middleware(allowlist)
    dp.include_router(router)

    await bot.set_my_commands([
        BotCommand(command="menu", description="Главное меню"),
        BotCommand(command="rates", description="Курсы валют ПриватБанка"),
        BotCommand(command="metals", description="Цены на металлы НБУ"),
    ])
    try:
        await dp.start_polling(bot)
    finally:
        await provider.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
