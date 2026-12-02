import asyncio
import logging
import os

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, BotCommandScopeChat, InlineKeyboardMarkup

from .access import AccessControl
from .app import build_dispatcher
from .config import load_config
from .db.engine import make_engine, make_sessionmaker
from .db.migrate import migrate
from .monitoring import AdminNotifier, Health
from .notifications import scheduler, supervise
from .services.provider import DataProvider

log = logging.getLogger(__name__)

COMMANDS = [
    BotCommand(command="menu", description="Главное меню"),
    BotCommand(command="rates", description="Курсы валют по банкам"),
    BotCommand(command="compare", description="Сравнение банков: где выгоднее"),
    BotCommand(command="metals", description="Цены на металлы НБУ"),
    BotCommand(command="crypto", description="Курсы криптовалют"),
    BotCommand(command="convert", description="Конвертер валют"),
    BotCommand(command="chart", description="График курса"),
    BotCommand(command="help", description="Что умеет бот"),
]
ADMIN_COMMANDS = COMMANDS + [
    BotCommand(command="users", description="Пользователи бота"),
    BotCommand(command="status", description="Состояние бота"),
    BotCommand(command="ping", description="Проверка связи с Telegram, базой и банками"),
    BotCommand(command="ban", description="Заблокировать: /ban ID"),
    BotCommand(command="unban", description="Разблокировать: /unban ID"),
]


def setup_logging() -> None:
    level = os.getenv("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # aiogram пишет строку на каждое обновление; оставляем только предупреждения, чтобы были видны ошибки
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)


async def set_commands(bot: Bot, admins: frozenset[int]) -> None:
    await bot.set_my_commands(COMMANDS)
    for admin_id in admins:
        try:
            await bot.set_my_commands(ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=admin_id))
        except Exception:
            log.warning("Не удалось задать меню команд админу %s (он ещё не писал боту?)", admin_id)


async def main() -> None:
    setup_logging()
    config = load_config()

    engine = make_engine(config.database_url)
    await migrate(engine)
    sessionmaker = make_sessionmaker(engine)

    bot = Bot(config.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    provider = DataProvider(config.cache_ttl)

    access = AccessControl(config.allowed_users, config.admin_ids, config.public)
    await access.load(sessionmaker)

    async def send(chat_id: int, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
        await bot.send_message(chat_id, text, reply_markup=reply_markup)

    notifier = AdminNotifier(access.admins, send)
    health = Health(hc_url=os.getenv("HC_URL", "").strip())
    dp = build_dispatcher(provider, sessionmaker, access, notifier, health, config.rate_limit_per_min)

    await set_commands(bot, access.admins)

    scheduler_task = asyncio.create_task(supervise(
        "планировщик",
        lambda: scheduler(sessionmaker, provider, send, config.alert_check_minutes, health, notifier),
        notifier,
    ))
    try:
        await dp.start_polling(bot)
    finally:
        scheduler_task.cancel()
        await provider.close()
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
