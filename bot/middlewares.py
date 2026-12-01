from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import Chat, TelegramObject, User
from sqlalchemy.ext.asyncio import async_sessionmaker

from .db import repo


class AllowlistMiddleware(BaseMiddleware):
    """Пропускает только пользователей из ALLOWED_USERS. Пустой список = все."""

    def __init__(self, allowed: frozenset[int]):
        self.allowed = allowed

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user: User | None = data.get("event_from_user")
        if self.allowed and (user is None or user.id not in self.allowed):
            return None
        return await handler(event, data)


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
