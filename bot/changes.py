"""Изменение курса за сутки: стрелки ▲▼ на экране курсов и в сводке."""
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from .db import repo
from .services.models import CurrencyRate
from .services.sources import Source

log = logging.getLogger(__name__)


async def day_changes(
    provider, session: AsyncSession | None, source: Source, rates: list[CurrencyRate], now: datetime, days: int = 1
) -> dict[str, Decimal]:
    """{валюта: изменение курса продажи (у НБУ официального) за сутки}. Пусто, если сравнить не с чем.

    Банки: с записью истории суточной давности (история копится с момента её появления в боте).
    НБУ: с курсом на вчерашнюю дату из его API.
    """
    try:
        if source is Source.NBU:
            nbu_rates_on = getattr(provider, "nbu_rates_on", None)
            if nbu_rates_on is None:
                return {}
            before = {r.ccy: r.sale for r in await nbu_rates_on(now.date() - timedelta(days=days))}
        else:
            if session is None:
                return {}
            day_ago = (now - timedelta(days=days)).astimezone(timezone.utc)
            snapshots = await repo.rates_at(session, source.value, day_ago)
            before = {ccy: snap.sale for ccy, snap in snapshots.items()}
    except Exception:
        log.warning("Не удалось получить вчерашние курсы %s", source.value, exc_info=True)
        return {}
    return {r.ccy: r.sale - before[r.ccy] for r in rates if r.ccy in before}
