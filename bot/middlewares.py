from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Chat, Message, TelegramObject, User
from sqlalchemy.ext.asyncio import async_sessionmaker

from .db import repo


class DbMiddleware(BaseMiddleware):
    """Открывает сессию БД на каждое обновление и регистрирует пользователя."""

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
                await repo.upsert_user(session, user.id, chat.id, user.username)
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
