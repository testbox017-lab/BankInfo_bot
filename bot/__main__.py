import asyncio
import logging
import os

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, BotCommandScopeChat, InlineKeyboardMarkup

from . import api, push
from .access import AccessControl
from .app import build_dispatcher
from .config import load_config
from .db.engine import make_engine, make_sessionmaker
from .db.migrate import migrate
from .feed import Feed
from .handlers import app as app_handler
from .handlers.status import read_run
from .history import seed_provider
from .i18n import LANGS, N_, tr
from .monitoring import AdminNotifier, Health
from .notifications import scheduler, supervise
from .services.provider import DataProvider

log = logging.getLogger(__name__)

# (команда, описание); описания переводятся для меню команд Telegram на украинском
COMMANDS = [
    ("menu", N_("Главное меню")),
    ("rates", N_("Курсы валют по банкам")),
    ("compare", N_("Сравнение банков: где выгоднее")),
    ("metals", N_("Цены на металлы НБУ")),
    ("crypto", N_("Курсы криптовалют")),
    ("convert", N_("Конвертер валют")),
    ("chart", N_("График курса")),
    ("language", N_("Язык / Мова")),
    ("stop", N_("Выключить сводку и уведомления")),
    ("help", N_("Что умеет бот")),
]
ADMIN_COMMANDS = COMMANDS + [
    ("users", "Пользователи бота"),
    ("user", "Карточка пользователя: /user ID"),
    ("status", "Состояние бота"),
    ("stats", "Статистика: активность, уведомления, популярное"),
    ("ping", "Проверка связи с Telegram, базой и банками"),
    ("broadcast", "Объявление всем: /broadcast текст"),
    ("app", "Приложение для Android: подключить телефон"),
    ("ban", "Заблокировать: /ban ID"),
    ("unban", "Разблокировать: /unban ID"),
]


def bot_commands(items: list[tuple[str, str]], lang: str) -> list[BotCommand]:
    return [BotCommand(command=c, description=tr(d, lang)) for c, d in items]


def setup_logging() -> None:
    level = os.getenv("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # aiogram пишет строку на каждое обновление; оставляем только предупреждения, чтобы были видны ошибки
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)


async def set_commands(bot: Bot, admins: frozenset[int]) -> None:
    # Без language_code: для всех, у кого Telegram не на украинском; uk: для украинского интерфейса
    await bot.set_my_commands(bot_commands(COMMANDS, "ru"))
    await bot.set_my_commands(bot_commands(COMMANDS, "uk"), language_code="uk")
    for admin_id in admins:
        try:
            for lang in LANGS:
                await bot.set_my_commands(bot_commands(ADMIN_COMMANDS, lang), scope=BotCommandScopeChat(chat_id=admin_id),
                                          language_code="uk" if lang == "uk" else None)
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
    try:
        log.info("Курсы из истории на случай недоступности банков: %s источников", await seed_provider(sessionmaker, provider))
    except Exception:
        log.warning("Не удалось загрузить последние курсы из истории", exc_info=True)

    access = AccessControl(config.allowed_users, config.admin_ids, config.public)
    await access.load(sessionmaker)

    pusher = push.load(config.fcm_key_file, sessionmaker, lambda uid: config.app.allowed(access, uid)) \
        if config.app.enabled else None

    feed = Feed(sessionmaker, lambda uid: config.app.allowed(access, uid), pusher) if config.app.enabled else None

    async def send(chat_id: int, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
        await bot.send_message(chat_id, text, reply_markup=reply_markup)
        if feed:
            feed.publish(chat_id, text)

    notifier = AdminNotifier(access.admins, send)
    health = Health(hc_url=os.getenv("HC_URL", "").strip())
    dp = build_dispatcher(provider, sessionmaker, access, notifier, health, config.rate_limit_per_min,
                          config.notify_new_users, config.app)

    dp["feed"] = feed

    await set_commands(bot, access.admins)
    try:
        # Для ссылок t.me/<бот>?start=…: кнопка настроек в группе ведёт в личный чат
        dp["bot_username"] = (await bot.me()).username
    except Exception:
        log.warning("Не удалось узнать имя бота", exc_info=True)

    scheduler_task = asyncio.create_task(supervise(
        "планировщик",
        lambda: scheduler(sessionmaker, provider, send, config.alert_check_minutes, health, notifier, access.allowed),
        notifier,
    ))
    background = [scheduler_task]
    api_runner = None
    if config.app.enabled:
        notices = app_handler.Notices(bot, sessionmaker)
        try:
            api_runner = await api.start(api.Deps(
                sessionmaker, provider, access, config.app, on_linked=notices.linked, on_logout=notices.logout,
                pusher=pusher,
                version=lambda: read_run("version")))
        except OSError:
            # Сам бот важнее приложения: без API он работает как обычно
            log.exception("API приложения не запустился, порт %s", config.app.port)
            await notifier.notify("api", f"🛑 API приложения не запустился: порт {config.app.port} занят?")
        background.append(asyncio.create_task(supervise(
            "очистка QR", lambda: app_handler.cleanup_loop(sessionmaker, bot), notifier)))
    elif config.app.port or config.app.url:
        log.warning("API приложения выключен: задайте в .env и API_PORT, и API_FUNNEL_URL")
    try:
        await dp.start_polling(bot)
    finally:
        for task in background:
            task.cancel()
        if api_runner:
            await api_runner.cleanup()
        if feed:
            await feed.close()
        if pusher:
            await pusher.close()
        await provider.close()
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
