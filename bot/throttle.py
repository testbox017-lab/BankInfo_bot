"""Ограничение частоты запросов от одного пользователя.

Когда бот открыт для всех, один человек (или скрипт) может жать кнопки без остановки: каждое
нажатие это запрос в БД, а графики ещё и нагружают процессор слабого сервера. Курсы берутся из
кэша, поэтому банки от этого не страдают, но сервер с 1 ГБ памяти лучше поберечь.

Ведро токенов: на старте burst запросов подряд, дальше per_minute в минуту.
"""
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject, User

from .i18n import N_, _

TOO_OFTEN = N_("⏳ Слишком много запросов. Подождите несколько секунд.")


class Throttle(BaseMiddleware):
    WARN_EVERY = 30.0  # не чаще раза в 30 с пишем о лимите в ответ на сообщения
    MAX_TRACKED = 5000  # больше записей -> выкидываем тех, у кого ведро уже полное

    def __init__(
        self, per_minute: int, burst: int = 10, exempt: frozenset[int] = frozenset(),
        clock: Callable[[], float] = time.monotonic,
    ):
        self.rate = per_minute / 60.0
        self.burst = float(burst)
        self.exempt = exempt
        self.clock = clock
        self._buckets: dict[int, tuple[float, float]] = {}  # user_id -> (токены, когда посчитаны)
        self._warned: dict[int, float] = {}

    def hit(self, user_id: int) -> bool:
        """True, если запрос можно выполнить."""
        now = self.clock()
        tokens, at = self._buckets.get(user_id, (self.burst, now))
        tokens = min(self.burst, tokens + (now - at) * self.rate)
        ok = tokens >= 1
        self._buckets[user_id] = (tokens - 1 if ok else tokens, now)
        if len(self._buckets) > self.MAX_TRACKED:
            self._prune(now)
        return ok

    def _prune(self, now: float) -> None:
        full_after = self.burst / self.rate
        self._buckets = {u: v for u, v in self._buckets.items() if now - v[1] < full_after}
        self._warned = {u: t for u, t in self._warned.items() if now - t < self.WARN_EVERY}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user: User | None = data.get("event_from_user")
        if user is None or user.id in self.exempt or self.hit(user.id):
            return await handler(event, data)
        if isinstance(event, CallbackQuery):
            await event.answer(_(TOO_OFTEN))
        elif isinstance(event, Message) and event.chat.type == "private":
            now = self.clock()
            if now - self._warned.get(user.id, float("-inf")) >= self.WARN_EVERY:
                self._warned[user.id] = now
                await event.answer(_(TOO_OFTEN))
        return None
