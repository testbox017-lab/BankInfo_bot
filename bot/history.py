"""Запись истории курсов банков и подготовка точек для графиков."""
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .db import repo
from .db.models import RateSnapshot
from .i18n import _
from .services.provider import DataProvider
from .services.sources import Source, bank_title

log = logging.getLogger(__name__)

# НБУ не пишем: у него есть свой архив, берём оттуда
RECORDED = [s for s in Source if s is not Source.NBU]
PERIODS = [7, 30, 90, 365]
# Самый длинный график за год; историю старше храним с запасом и потом удаляем
KEEP_DAYS = 400


async def prune(sessionmaker: async_sessionmaker, now: datetime) -> int:
    async with sessionmaker() as s:
        removed = await repo.prune_history(s, now - timedelta(days=KEEP_DAYS))
    if removed:
        log.info("История: удалено %s записей старше %s дней", removed, KEEP_DAYS)
    return removed


async def seed_provider(sessionmaker: async_sessionmaker, provider: DataProvider) -> int:
    """При запуске отдаёт провайдеру последние курсы из истории: если банк сразу после деплоя не ответит,
    пользователь увидит их с пометкой времени, а не ошибку. Возвращает число источников."""
    from .services.models import CurrencyRate

    by_source: dict[str, list[RateSnapshot]] = {}
    async with sessionmaker() as s:
        for r in await repo.latest_snapshots(s):
            by_source.setdefault(r.source, []).append(r)
    seeded = 0
    for source in RECORDED:
        rows = by_source.get(source.value)
        if rows:
            rows.sort(key=lambda r: r.ccy)
            provider.seed(source, [CurrencyRate(r.ccy, "UAH", r.buy, r.sale) for r in rows], max(_utc(r.ts) for r in rows))
            seeded += 1
    return seeded


class HistoryRecorder:
    """Сохраняет курс в БД, только если он изменился с прошлой записи."""

    def __init__(self):
        self._last: dict[tuple[str, str], tuple[Decimal, Decimal]] = {}
        self._loaded = False

    async def _load(self, sessionmaker: async_sessionmaker) -> None:
        """После перезапуска берём последние значения из базы, иначе каждый деплой писал бы полный набор дублей."""
        async with sessionmaker() as s:
            for r in await repo.latest_snapshots(s):
                self._last[(r.source, r.ccy)] = (r.buy, r.sale)
        self._loaded = True

    async def record(self, sessionmaker: async_sessionmaker, provider: DataProvider, now: datetime) -> int:
        if not self._loaded:
            await self._load(sessionmaker)
        rows: list[RateSnapshot] = []
        for source in RECORDED:
            try:
                rates = await provider.rates(source)
            except Exception:
                log.exception("История: не удалось получить курсы %s", source.value)
                continue
            for r in rates:
                key = (source.value, r.ccy)
                if self._last.get(key) == (r.buy, r.sale):
                    continue
                rows.append(RateSnapshot(source=source.value, ccy=r.ccy, ts=now, buy=r.buy, sale=r.sale))
        if rows:
            async with sessionmaker() as s:
                await repo.add_snapshots(s, rows)
            # Только после записи: если база не ответила, изменение попадёт в историю на следующем тике
            self._last.update({(r.source, r.ccy): (r.buy, r.sale) for r in rows})
        return len(rows)


@dataclass
class Series:
    label: str
    xs: list[datetime]
    ys: list[float]


@dataclass
class ChartData:
    series: list[Series]
    start: datetime
    end: datetime
    since: datetime | None = None  # для банков: с какого момента вообще есть история


def _utc(ts: datetime) -> datetime:
    # SQLite возвращает время без часового пояса
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


async def bank_chart_data(s: AsyncSession, source: Source, ccy: str, days: int, now: datetime) -> ChartData:
    start = now - timedelta(days=days)
    rows = await repo.history(s, source.value, ccy, start)
    first = await repo.first_snapshot_time(s, source.value)
    xs = [max(_utc(r.ts), start) for r in rows]
    if rows:
        xs.append(now)  # тянем последнее значение до текущего момента
        rows = rows + [rows[-1]]
    single = all(r.buy == r.sale for r in rows)
    sale = Series(_("Курс") if single else _("Продажа"), xs, [float(r.sale) for r in rows])
    series = [sale] if single else [sale, Series(_("Покупка"), xs, [float(r.buy) for r in rows])]
    return ChartData(series, start, now, _utc(first) if first else None)


async def multi_chart_data(s: AsyncSession, sources: list[Source], ccy: str, days: int, now: datetime) -> ChartData:
    """Курс продажи одной валюты в нескольких банках; банки без истории пропускаем."""
    series: list[Series] = []
    firsts: list[datetime] = []
    start = now - timedelta(days=days)
    for source in sources:
        data = await bank_chart_data(s, source, ccy, days, now)
        if not data.series or not data.series[0].xs:
            continue
        sale = data.series[0]
        series.append(Series(bank_title(source.bank), sale.xs, sale.ys))
        if data.since:
            firsts.append(data.since)
    return ChartData(series, start, now, min(firsts) if firsts else None)


async def nbu_chart_data(provider: DataProvider, ccy: str, days: int, now: datetime) -> ChartData:
    today: date = now.date()
    points = await provider.nbu_history(ccy, days, today)
    xs = [datetime(d.year, d.month, d.day, tzinfo=now.tzinfo) for d, _ in points]
    ys = [float(v) for _, v in points]
    if xs and xs[-1] < now:  # курс действует до сих пор: тянем ступеньку до текущего момента
        xs.append(now)
        ys.append(ys[-1])
    return ChartData([Series(_("Курс НБУ"), xs, ys)], now - timedelta(days=days), max([now, *xs]))
