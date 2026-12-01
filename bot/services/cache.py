import asyncio
import logging
import time
from typing import Any, Awaitable, Callable

log = logging.getLogger(__name__)


class TTLCache:
    """Простой асинхронный кэш: одно значение на ключ, живёт ttl секунд.

    Если обновить значение не удалось, а старое есть, отдаём старое: API банков
    иногда отвечают ошибкой, и лучше показать курс пятиминутной давности, чем ничего.
    """

    def __init__(self, ttl: float, clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time):
        self._ttl = ttl
        self._clock = clock
        self._wall = wall
        self._data: dict[str, tuple[float, Any]] = {}
        self._fetched_wall: dict[str, float] = {}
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
            try:
                value = await fetch()
            except Exception:
                if hit is None:
                    raise
                log.warning("Не удалось обновить %s, отдаю прошлое значение", key, exc_info=True)
                return hit[1]
            self._data[key] = (self._clock(), value)
            self._fetched_wall[key] = self._wall()
            return value
