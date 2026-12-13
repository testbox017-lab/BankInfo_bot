import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from html import escape
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Chat, InlineQuery, Message, TelegramObject, User
from sqlalchemy.ext.asyncio import async_sessionmaker

from .db import repo
from .i18n import detect, set_lang

log = logging.getLogger(__name__)


def utcnow() -> datetime:
    """UTC без часового пояса: так в базе хранятся created_at и last_seen."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def full_name(user: User) -> str:
    return " ".join(x for x in (user.first_name, user.last_name) if x)


def new_user_text(user: User, total: int) -> str:
    who = escape(full_name(user) or str(user.id)) + (f" (@{escape(user.username)})" if user.username else "")
    return f"👤 <b>Новый пользователь</b>: {who}, ID <code>{user.id}</code>\nВсего пользователей: {total}. Список: /users"


class DbMiddleware(BaseMiddleware):
    """Открывает сессию БД на каждое обновление, регистрирует пользователя и ставит его язык."""

    def __init__(self, sessionmaker: async_sessionmaker, notify_new_users: bool = False):
        self.sessionmaker = sessionmaker
        # Открытый бот: писать админам о каждом новом пользователе (в закрытом о новых и так приходит запрос доступа)
        self.notify_new_users = notify_new_users

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        async with self.sessionmaker() as session:
            user: User | None = data.get("event_from_user")
            chat: Chat | None = data.get("event_chat")
            if user and chat:
                # Сводку и уведомления шлём в личку. Кнопка или команда в группе не должна
                # перенаправить их в группу: там chat.id это id группы, а у лички он равен id пользователя
                saved = await repo.get_user(session, user.id)  # upsert_user возьмёт его из identity map без запроса
                chat_id = chat.id
                if chat.type != "private":
                    chat_id = saved.chat_id if saved else user.id
                row = await repo.upsert_user(session, user.id, chat_id, user.username, detect(user.language_code),
                                             full_name(user) or None, seen=utcnow())
                if saved is None and not session.info.get("user_existed"):
                    await self._announce(user, session, data)
                if row.lang:
                    set_lang(row.lang)  # язык, выбранный в настройках, важнее языка Telegram
            elif user:  # inline-запрос: чата нет, язык берём из базы, если пользователь там есть
                saved = await repo.get_user(session, user.id)
                if saved and saved.lang:
                    set_lang(saved.lang)
            data["session"] = session
            return await handler(event, data)

    async def _announce(self, user: User, session, data: dict[str, Any]) -> None:
        notifier, access = data.get("notifier"), data.get("access")
        if not (self.notify_new_users and notifier and access and access.public) or access.is_admin(user.id):
            return
        if user.id in FORGOTTEN:
            # Сам удалил свои данные (/deleteme) и вернулся: это не новый пользователь
            FORGOTTEN.discard(user.id)
            return
        try:
            total = (await repo.stats(session))["users"]
            await notifier.notify("new_user", new_user_text(user, total), force=True)
        except Exception:
            log.warning("Не удалось сообщить админам о новом пользователе %s", user.id, exc_info=True)


# Кто удалил свои данные через /deleteme: при следующем сообщении админам не пишем «Новый пользователь».
# В памяти, до перезапуска: в базе после удаления о человеке ничего не храним
FORGOTTEN: set[int] = set()


def usage_key(event: TelegramObject) -> str | None:
    """Что нажали или вызвали: «/rates», «nav:metals», «set:alerts». Для /stats, без данных пользователя."""
    if isinstance(event, Message) and event.text and event.text.startswith("/"):
        return event.text.split()[0].split("@")[0].lower()[:32]
    if isinstance(event, Message) and event.text:
        return "текст"
    if isinstance(event, CallbackQuery) and event.data:
        return ":".join(event.data.split(":")[:2])[:32]
    if isinstance(event, InlineQuery):
        return "inline"
    return None


class Usage(BaseMiddleware):
    """Счётчик команд и кнопок с запуска бота (в памяти, сбрасывается при перезапуске)."""

    def __init__(self) -> None:
        self.counts: Counter[str] = Counter()
        self.since = datetime.now(timezone.utc)

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        key = usage_key(event)
        if key and (key in self.counts or len(self.counts) < 500):  # чужие команды не раздувают счётчик
            self.counts[key] += 1
        return await handler(event, data)


class ConverterStateReset(BaseMiddleware):
    """Выходит из режима «введите сумму», когда пользователь ушёл из конвертера.

    Иначе после /convert любое сообщение (хоть через день) читалось бы как сумма.
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        state = data.get("state")
        if state is not None and await state.get_state() is not None:
            if isinstance(event, CallbackQuery):
                left = not (event.data or "").startswith("cv:")
            elif isinstance(event, Message):
                left = bool(event.text and event.text.startswith("/") and not event.text.startswith("/convert"))
            else:
                left = False
            if left:
                await state.clear()
        return await handler(event, data)
