import asyncio
import time
from typing import Any, Awaitable, Callable


class TTLCache:
    """Простой асинхронный кэш: одно значение на ключ, живёт ttl секунд."""

    def __init__(self, ttl: float, clock: Callable[[], float] = time.monotonic):
        self._ttl = ttl
        self._clock = clock
        self._data: dict[str, tuple[float, Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def get_or_fetch(self, key: str, fetch: Callable[[], Awaitable[Any]]) -> Any:
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            hit = self._data.get(key)
            if hit and self._clock() - hit[0] < self._ttl:
                return hit[1]
            value = await fetch()
            self._data[key] = (self._clock(), value)
            return value
