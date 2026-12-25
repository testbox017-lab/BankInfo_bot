import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import aiohttp

from . import crypto, mono, nbu, privat, sites
from .cache import TTLCache
from .models import CurrencyRate, MetalPrice
from .sources import Source

log = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=8)
USER_AGENT = "BankInfoBot/1.0 (+https://github.com/testbox017-lab/BankInfo_bot)"
RETRY_DELAY = 1.0
CRYPTO_KEY = "crypto"
# Насколько курс с сайта банка может отличаться от НБУ. С запасом: в 2022 году наличный курс уходил от
# официального на четверть. Дальше это уже ошибка страницы (не та колонка, цена за 100 единиц)
MAX_NBU_GAP = Decimal("0.3")


def _retryable(e: BaseException) -> bool:
    """Повторяем обрыв связи, таймаут и 5xx; 4xx (в том числе 429) повторять бесполезно."""
    if isinstance(e, aiohttp.ClientResponseError):
        return e.status >= 500
    return isinstance(e, (aiohttp.ClientError, asyncio.TimeoutError))


async def with_retry[T](fetch: Callable[[], Awaitable[T]], delay: float | None = None) -> T:
    """Один повтор при временной ошибке сети."""
    try:
        return await fetch()
    except Exception as e:
        if not _retryable(e):
            raise
        log.info("Временная ошибка (%s), повторяю запрос", type(e).__name__)
        await asyncio.sleep(RETRY_DELAY if delay is None else delay)
        return await fetch()


class EmptyRates(Exception):
    """Источник ответил, но курсов в ответе нет (например, на странице банка поменялась разметка)."""


class DataProvider:
    """Единая точка получения данных для хендлеров, с кэшем."""

    def __init__(self, cache_ttl: int):
        self._ttl = cache_ttl
        self._cache = TTLCache(cache_ttl)
        self._session: aiohttp.ClientSession | None = None
        # Последний непустой ответ каждого источника и когда он пришел (unix time). Нужен, когда
        # страница банка открылась, но одна из таблиц не разобралась: пустой список не считаем успехом.
        self._good: dict[Source, tuple[list[CurrencyRate], float | None]] = {}
        # Последние курсы из истории в БД: показываем их, если сразу после перезапуска источник не отвечает
        self._seed: dict[Source, tuple[list[CurrencyRate], float]] = {}
        # Какие валюты источника сейчас отброшены проверкой по НБУ: пишем в лог только изменения
        self._rejected: dict[Source, set[str]] = {}

    def seed(self, source: Source, rates: list[CurrencyRate], at: datetime) -> None:
        """Курсы из истории на момент at; заменяются первым же успешным ответом источника."""
        if rates:
            self._seed[source] = (rates, at.timestamp())

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
        return self._session

    @staticmethod
    def _key(source: Source) -> str:
        if source is Source.NBU:
            return "nbu:all"
        if source is Source.MONO:
            return "mono"
        if source.bank in sites.SITES:
            return f"site:{source.bank}"  # одна страница банка даёт и наличный, и карточный курс
        return f"privat:{source.value}"

    def freshness(self, source: Source) -> datetime | None:
        """Когда источник последний раз вернул курсы (пустой ответ не в счет).

        У НБУ из того же ответа берутся металлы, поэтому для него время ответа API.
        """
        if source is Source.NBU:
            ts = self._cache.fetched_at(self._key(source))
        elif source in self._good:
            ts = self._good[source][1]
        else:
            ts = self._seed[source][1] if source in self._seed else None
        return datetime.fromtimestamp(ts, timezone.utc) if ts is not None else None

    async def _nbu_payload(self) -> list[dict]:
        session = await self._get_session()
        return await self._cache.get_or_fetch(self._key(Source.NBU), lambda: with_retry(lambda: nbu.fetch_all(session)))

    async def rates(self, source: Source) -> list[CurrencyRate]:
        """Курсы источника. Пустой ответ: отдаем прошлые курсы (они помечаются устаревшими),
        а если их нет, бросаем EmptyRates, чтобы сбой был виден в мониторинге."""
        try:
            rates = await self._fetch_rates(source)
        except Exception:
            # Кэш пуст (бот только что перезапущен), а источник не ответил: курсы из истории лучше ошибки
            if source in self._good or source not in self._seed:
                raise
            log.warning("%s не отвечает, показываю последние курсы из истории", source.value)
            return self._seed[source][0]
        if rates:
            self._good[source] = (rates, self._cache.fetched_at(self._key(source)))
            return rates
        good = self._good.get(source) or self._seed.get(source)
        if good is None:
            raise EmptyRates(f"{source.value}: источник не вернул ни одного курса")
        log.warning("%s: источник вернул пустой список, показываю прошлые курсы", source.value)
        return good[0]

    async def _fetch_rates(self, source: Source) -> list[CurrencyRate]:
        session = await self._get_session()
        if source is Source.NBU:
            return nbu.parse_rates(await self._nbu_payload())
        if source is Source.MONO:
            return await self._cache.get_or_fetch(
                self._key(source), lambda: with_retry(lambda: mono.fetch_rates(session)), ttl=max(self._ttl, mono.MIN_TTL)
            )
        if source.bank in sites.SITES:
            page = await self._cache.get_or_fetch(
                self._key(source),
                lambda: with_retry(lambda: sites.fetch_bank(session, source.bank)),
                ttl=max(self._ttl, sites.MIN_TTL),
            )
            return await self._plausible(source, page.get(source, []))
        cash = source is Source.PRIVAT_CASH
        return await self._cache.get_or_fetch(
            self._key(source), lambda: with_retry(lambda: privat.fetch_rates(session, cash))
        )

    async def _plausible(self, source: Source, rates: list[CurrencyRate]) -> list[CurrencyRate]:
        """Убирает курсы с сайта банка, далёкие от НБУ: иначе сбой на странице дал бы ложные уведомления
        и «лучший курс». Нет курса НБУ (не отвечает или валюты у него нет): сравнить не с чем, оставляем."""
        try:
            official = {r.ccy: r.sale for r in nbu.parse_rates(await self._nbu_payload())}
        except Exception:
            return rates
        good = [r for r in rates if r.ccy not in official
                or abs((r.buy + r.sale) / 2 - official[r.ccy]) <= official[r.ccy] * MAX_NBU_GAP]
        rejected = {r.ccy for r in rates} - {r.ccy for r in good}
        if rejected and rejected != self._rejected.get(source):
            log.warning("%s: курсы %s слишком далеки от НБУ, не использую", source.value, ", ".join(sorted(rejected)))
        self._rejected[source] = rejected
        return good

    async def nbu_history(self, ccy: str, days: int, today: date) -> list[tuple[date, Decimal]]:
        session = await self._get_session()
        start = today - timedelta(days=days)
        return await self._cache.get_or_fetch(
            f"nbu:hist:{ccy}:{days}", lambda: with_retry(lambda: nbu.fetch_history(session, ccy, start, today)), ttl=3600
        )

    async def nbu_rates_on(self, day: date) -> list[CurrencyRate]:
        """Официальные курсы НБУ на прошедшую дату (для «изменение за сутки»), кэш 6 часов."""
        session = await self._get_session()
        payload = await self._cache.get_or_fetch(
            f"nbu:day:{day:%Y%m%d}", lambda: with_retry(lambda: nbu.fetch_all(session, day)), ttl=6 * 3600
        )
        return nbu.parse_rates(payload)

    async def nbu_next(self, today: date) -> tuple[date, list[CurrencyRate]] | None:
        """Курс НБУ на завтра, если НБУ его уже установил (обычно после обеда), иначе None.

        Ответ на будущую дату проверяем по exchangedate: курс на другую дату за завтрашний не выдаём."""
        day = today + timedelta(days=1)
        session = await self._get_session()
        try:
            payload = await self._cache.get_or_fetch(
                f"nbu:next:{day:%Y%m%d}", lambda: with_retry(lambda: nbu.fetch_all(session, day)), ttl=1800)
        except Exception:
            log.warning("НБУ: не удалось узнать курс на %s", day, exc_info=True)
            return None
        if not payload or nbu.rates_date(payload) != day:
            return None
        rates = nbu.parse_rates(payload)
        return (day, rates) if rates else None

    async def metals(self) -> list[MetalPrice]:
        return nbu.parse_metals(await self._nbu_payload())

    async def crypto(self) -> list[crypto.CryptoPrice]:
        """Криптовалюты: CoinGecko, а если он не ответил, Binance (гривна по курсу НБУ). Кэш общий на всех."""
        session = await self._get_session()

        async def fetch() -> list[crypto.CryptoPrice]:
            try:
                return await with_retry(lambda: crypto.fetch_coingecko(session))
            except Exception as e:
                log.warning("CoinGecko не ответил (%s: %s), беру цены с Binance", type(e).__name__, e)
            usd_uah = None
            try:
                usd_uah = next((r.sale for r in await self.rates(Source.NBU) if r.ccy == "USD"), None)
            except Exception:
                log.warning("Нет курса НБУ для пересчёта криптовалют в гривну")
            return await with_retry(lambda: crypto.fetch_binance(session, usd_uah))

        return await self._cache.get_or_fetch(CRYPTO_KEY, fetch, ttl=max(self._ttl, crypto.MIN_TTL))

    def crypto_freshness(self) -> datetime | None:
        ts = self._cache.fetched_at(CRYPTO_KEY)
        return datetime.fromtimestamp(ts, timezone.utc) if ts is not None else None

    async def close(self) -> None:
        self._cache.cancel()
        if self._session and not self._session.closed:
            await self._session.close()
