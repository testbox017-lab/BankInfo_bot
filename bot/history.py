"""Запись истории курсов банков и подготовка точек для графиков."""
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .db import repo
from .db.models import RateSnapshot
from .services.provider import DataProvider
from .services.sources import Source

log = logging.getLogger(__name__)

# НБУ не пишем: у него есть свой архив, берём оттуда
RECORDED = [Source.PRIVAT_CASH, Source.PRIVAT_CASHLESS, Source.MONO]
PERIODS = [7, 30, 90, 365]


class HistoryRecorder:
    """Сохраняет курс в БД, только если он изменился с прошлой записи."""

    def __init__(self):
        self._last: dict[tuple[str, str], tuple[Decimal, Decimal]] = {}

    async def record(self, sessionmaker: async_sessionmaker, provider: DataProvider, now: datetime) -> int:
        rows = []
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
                self._last[key] = (r.buy, r.sale)
                rows.append(RateSnapshot(source=source.value, ccy=r.ccy, ts=now, buy=r.buy, sale=r.sale))
        if rows:
            async with sessionmaker() as s:
                await repo.add_snapshots(s, rows)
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
    sale = Series("Курс" if single else "Продажа", xs, [float(r.sale) for r in rows])
    series = [sale] if single else [sale, Series("Покупка", xs, [float(r.buy) for r in rows])]
    return ChartData(series, start, now, _utc(first) if first else None)


async def nbu_chart_data(provider: DataProvider, ccy: str, days: int, now: datetime) -> ChartData:
    today: date = now.date()
    points = await provider.nbu_history(ccy, days, today)
    xs = [datetime(d.year, d.month, d.day, tzinfo=now.tzinfo) for d, _ in points]
    ys = [float(v) for _, v in points]
    if xs and xs[-1] < now:  # курс действует до сих пор: тянем ступеньку до текущего момента
        xs.append(now)
        ys.append(ys[-1])
    return ChartData([Series("Курс НБУ", xs, ys)], now - timedelta(days=days), max([now, *xs]))
