import aiohttp

from . import nbu, privat
from .cache import TTLCache
from .models import CurrencyRate, MetalPrice
from .privat import RateKind


class DataProvider:
    """Единая точка получения данных для хендлеров, с кэшем."""

    def __init__(self, cache_ttl: int):
        self._cache = TTLCache(cache_ttl)
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        return self._session

    async def rates(self, kind: RateKind) -> list[CurrencyRate]:
        session = await self._get_session()
        return await self._cache.get_or_fetch(
            f"privat:{kind.value}", lambda: privat.fetch_rates(session, kind)
        )

    async def metals(self) -> list[MetalPrice]:
        session = await self._get_session()
        return await self._cache.get_or_fetch("nbu:metals", lambda: nbu.fetch_metals(session))

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
