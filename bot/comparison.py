"""Сбор курсов всех банков одного вида (наличные или карта) для сравнения."""
import asyncio
import logging
from datetime import datetime
from decimal import Decimal

from .formatting import Row
from .services.sources import Source, kind_sources

log = logging.getLogger(__name__)


def _fetched_at(provider, source: Source) -> datetime | None:
    freshness = getattr(provider, "freshness", None)
    return freshness(source) if freshness else None


async def collect(provider, kind: str, ccys: list[str]) -> tuple[dict[str, list[Row]], dict[str, Decimal]]:
    """Строки сравнения по каждой валюте и курс НБУ. Банк, который не ответил, идёт строкой без курса."""
    sources = kind_sources(kind)
    # Банки опрашиваем параллельно: один медленный сайт не должен задерживать остальные
    results = await asyncio.gather(*(provider.rates(s) for s in sources), provider.rates(Source.NBU),
                                   return_exceptions=True)
    rows: dict[str, list[Row]] = {c: [] for c in ccys}
    for source, result in zip(sources, results, strict=False):  # последний результат: НБУ
        if isinstance(result, BaseException):
            log.warning("Сравнение: нет курсов %s: %r", source.value, result)
            result = []
        by_ccy = {r.ccy: r for r in result}
        at = _fetched_at(provider, source)
        for c in ccys:
            rate = by_ccy.get(c)
            rows[c].append((source, rate, at if rate else None))
    nbu = results[-1]
    nbu_rates = {} if isinstance(nbu, BaseException) else {r.ccy: r.sale for r in nbu if r.ccy in ccys}
    return rows, nbu_rates
