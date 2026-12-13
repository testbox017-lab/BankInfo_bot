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

    Обновление идёт отдельной задачей, одной на ключ. Если старое значение есть, а сайт
    не ответил за STALE_WAIT секунд, сразу отдаём старое, а задача дописывает новое в кэш,
    когда дождётся ответа. Иначе один зависший сайт держал бы нажатие до ~17 с (таймаут,
    повтор, таймаут), а сравнение банков и «100 usd» ждали бы самый медленный банк.
    """

    RETRY_AFTER = 60
    STALE_WAIT = 2.0

    def __init__(self, ttl: float, clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time):
        self._ttl = ttl
        self._clock = clock
        self._wall = wall
        self._data: dict[str, tuple[float, Any]] = {}
        self._fetched_wall: dict[str, float] = {}
        self._failed: dict[str, tuple[float, BaseException]] = {}
        self._refreshing: dict[str, asyncio.Task] = {}

    def fetched_at(self, key: str) -> float | None:
        """Когда (unix time) значение по ключу последний раз успешно получено; None, если ни разу."""
        return self._fetched_wall.get(key)

    async def get_or_fetch(self, key: str, fetch: Callable[[], Awaitable[Any]], ttl: float | None = None) -> Any:
        ttl = self._ttl if ttl is None else ttl
        hit = self._data.get(key)
        if hit and self._clock() - hit[0] < ttl:
            return hit[1]
        task = self._refreshing.get(key)
        if task is None or task.done():
            failed = self._failed.get(key)
            if failed and self._clock() - failed[0] < self.RETRY_AFTER:
                if hit is None:
                    raise failed[1]
                return hit[1]
            task = asyncio.create_task(self._refresh(key, fetch, hit is not None), name=f"cache:{key}")
            task.add_done_callback(_consume)
            self._refreshing[key] = task
        if hit is None:
            return await asyncio.shield(task)  # показать нечего: ждём ответа
        try:
            return await asyncio.wait_for(asyncio.shield(task), self.STALE_WAIT)
        except Exception:
            # Не дождались (задача продолжит в фоне) или источник ответил ошибкой (она уже в логе)
            return hit[1]

    async def _refresh(self, key: str, fetch: Callable[[], Awaitable[Any]], had_value: bool) -> Any:
        try:
            value = await fetch()
        except Exception as e:
            self._failed[key] = (self._clock(), e)
            if had_value:
                if _expected(e):
                    # Сбой чужого сайта: одна строка, без Traceback, чтобы монитор логов не шумел
                    log.warning("Не удалось обновить %s (%s: %s), отдаю прошлое значение", key, type(e).__name__, e)
                else:
                    log.warning("Не удалось обновить %s, отдаю прошлое значение", key, exc_info=True)
            raise
        self._failed.pop(key, None)
        self._data[key] = (self._clock(), value)
        self._fetched_wall[key] = self._wall()
        return value

    def cancel(self) -> None:
        """При остановке бота: недождавшиеся обновления больше не нужны."""
        for task in self._refreshing.values():
            task.cancel()


def _consume(task: asyncio.Task) -> None:
    """Ошибку фонового обновления уже записали в _failed и в лог; забираем её, чтобы asyncio не ругался."""
    if not task.cancelled():
        task.exception()
