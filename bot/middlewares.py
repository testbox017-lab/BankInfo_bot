from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Chat, Message, TelegramObject, User
from sqlalchemy.ext.asyncio import async_sessionmaker

from .db import repo
from .i18n import detect, set_lang


class DbMiddleware(BaseMiddleware):
    """Открывает сессию БД на каждое обновление, регистрирует пользователя и ставит его язык."""

    def __init__(self, sessionmaker: async_sessionmaker):
        self.sessionmaker = sessionmaker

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
                chat_id = chat.id
                if chat.type != "private":
                    saved = await repo.get_user(session, user.id)  # из identity map, upsert_user не спросит базу снова
                    chat_id = saved.chat_id if saved else user.id
                row = await repo.upsert_user(session, user.id, chat_id, user.username, detect(user.language_code))
                if row.lang:
                    set_lang(row.lang)  # язык, выбранный в настройках, важнее языка Telegram
            elif user:  # inline-запрос: чата нет, язык берём из базы, если пользователь там есть
                saved = await repo.get_user(session, user.id)
                if saved and saved.lang:
                    set_lang(saved.lang)
            data["session"] = session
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
