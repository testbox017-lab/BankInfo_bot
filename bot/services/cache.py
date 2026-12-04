import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

log = logging.getLogger(__name__)


class SourceError(Exception):
    """Ожидаемый сбой внешнего источника (например, на странице не нашлось курсов): в лог без Traceback."""


def _expected(e: BaseException) -> bool:
    """Обычные сбои чужих сайтов и API: таймаут, обрыв связи, ответ с ошибкой, пустая страница."""
    return isinstance(e, (aiohttp.ClientError, TimeoutError, SourceError))


class TTLCache:
    """Простой асинхронный кэш: одно значение на ключ, живёт ttl секунд.

    Если обновить значение не удалось, а старое есть, отдаём старое: API банков
    иногда отвечают ошибкой, и лучше показать курс пятиминутной давности, чем ничего.
    После ошибки retry_after секунд не ходим в API снова: иначе во время сбоя каждый
    клик ждал бы таймаут, а Монобанк ещё и отвечал бы 429.
    """

    RETRY_AFTER = 60

    def __init__(self, ttl: float, clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time):
        self._ttl = ttl
        self._clock = clock
        self._wall = wall
        self._data: dict[str, tuple[float, Any]] = {}
        self._fetched_wall: dict[str, float] = {}
        self._failed: dict[str, tuple[float, BaseException]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def fetched_at(self, key: str) -> float | None:
        """Когда (unix time) значение по ключу последний раз успешно получено; None, если ни разу."""
        return self._fetched_wall.get(key)

    async def get_or_fetch(self, key: str, fetch: Callable[[], Awaitable[Any]], ttl: float | None = None) -> Any:
        ttl = self._ttl if ttl is None else ttl
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            hit = self._data.get(key)
            if hit and self._clock() - hit[0] < ttl:
                return hit[1]
            failed = self._failed.get(key)
            if failed and self._clock() - failed[0] < self.RETRY_AFTER:
                if hit is None:
                    raise failed[1]
                return hit[1]
            try:
                value = await fetch()
            except Exception as e:
                self._failed[key] = (self._clock(), e)
                if hit is None:
                    raise
                if _expected(e):
                    # Сбой чужого сайта: одна строка, без Traceback, чтобы монитор логов не шумел
                    log.warning("Не удалось обновить %s (%s: %s), отдаю прошлое значение", key, type(e).__name__, e)
                else:
                    log.warning("Не удалось обновить %s, отдаю прошлое значение", key, exc_info=True)
                return hit[1]
            self._failed.pop(key, None)
            self._data[key] = (self._clock(), value)
            self._fetched_wall[key] = self._wall()
            return value
