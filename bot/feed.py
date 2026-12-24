"""Всё, что бот шлёт сам, в приложения: в ленту для ПК (таблица app_messages, её отдаёт GET /api/v1/events) и push
на телефоны. Telegram этого не ждёт."""
import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import async_sessionmaker

from . import quiet
from .constants import KYIV
from .db import app_repo
from .db.models import AppMessage
from .push import Msg, Pusher, plain, split_title

log = logging.getLogger(__name__)


class Feed:
    def __init__(self, sessionmaker: async_sessionmaker, allowed: Callable[[int], bool], pusher: Pusher | None = None):
        self.sessionmaker, self.allowed, self.pusher = sessionmaker, allowed, pusher
        self.background: set[asyncio.Task] = set()

    def publish(self, chat_id: int, text: str) -> None:
        """Сообщение ушло в Telegram: то же в приложения. Обычные строки (не Msg) туда не идут."""
        if not isinstance(text, Msg):
            return
        if self.pusher:
            self.pusher.publish(chat_id, text)
        task = asyncio.create_task(self._store(chat_id, text, datetime.now(timezone.utc)))
        self.background.add(task)
        task.add_done_callback(self.background.discard)

    async def _store(self, chat_id: int, msg: Msg, at: datetime) -> None:
        title, body = split_title(msg.kind, plain(msg))
        try:
            async with self.sessionmaker() as s:
                for r in await app_repo.feed_readers(s, chat_id):
                    if self.allowed(r.user_id):
                        await app_repo.add_message(s, AppMessage(
                            user_id=r.user_id, sent_at=at.replace(tzinfo=None), kind=msg.kind, title=title, body=body,
                            key=msg.extra.get("key", ""), src=msg.extra.get("src", ""), ccy=msg.extra.get("ccy", ""),
                            silent=quiet.is_quiet(r.quiet_from, r.quiet_to, at.astimezone(KYIV).hour)))
        except Exception:
            log.exception("Лента приложения: не удалось записать сообщение в чат %s", chat_id)

    async def close(self) -> None:
        """Записи быстрые: дожидаемся их, чтобы сообщение не пропало из ленты при перезапуске."""
        await asyncio.gather(*self.background)
