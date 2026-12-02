import logging
from collections.abc import Awaitable, Callable
from html import escape
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Chat, Message, TelegramObject, User
from sqlalchemy.ext.asyncio import async_sessionmaker

from .db import repo
from .i18n import detect, set_lang

log = logging.getLogger(__name__)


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
                                             full_name(user) or None)
                if saved is None:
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
        try:
            total = (await repo.stats(session))["users"]
            await notifier.notify("new_user", new_user_text(user, total), force=True)
        except Exception:
            log.warning("Не удалось сообщить админам о новом пользователе %s", user.id, exc_info=True)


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
