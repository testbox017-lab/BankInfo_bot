from datetime import date, timedelta
from decimal import Decimal

import aiohttp

from . import mono, nbu, privat
from .cache import TTLCache
from .models import CurrencyRate, MetalPrice
from .sources import Source


class DataProvider:
    """Единая точка получения данных для хендлеров, с кэшем."""

    def __init__(self, cache_ttl: int):
        self._ttl = cache_ttl
        self._cache = TTLCache(cache_ttl)
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        return self._session

    async def _nbu_payload(self) -> list[dict]:
        session = await self._get_session()
        return await self._cache.get_or_fetch("nbu:all", lambda: nbu.fetch_all(session))

    async def rates(self, source: Source) -> list[CurrencyRate]:
        session = await self._get_session()
        if source is Source.NBU:
            return nbu.parse_rates(await self._nbu_payload())
        if source is Source.MONO:
            return await self._cache.get_or_fetch(
                "mono", lambda: mono.fetch_rates(session), ttl=max(self._ttl, mono.MIN_TTL)
            )
        cash = source is Source.PRIVAT_CASH
        return await self._cache.get_or_fetch(
            f"privat:{source.value}", lambda: privat.fetch_rates(session, cash)
        )

    async def nbu_history(self, ccy: str, days: int, today: date) -> list[tuple[date, Decimal]]:
        session = await self._get_session()
        start = today - timedelta(days=days)
        return await self._cache.get_or_fetch(
            f"nbu:hist:{ccy}:{days}", lambda: nbu.fetch_history(session, ccy, start, today), ttl=3600
        )

    async def metals(self) -> list[MetalPrice]:
        return nbu.parse_metals(await self._nbu_payload())

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
