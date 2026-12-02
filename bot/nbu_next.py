"""Курс НБУ на завтра: блок для экрана НБУ и вечерней сводки."""
from datetime import datetime

from .formatting import format_nbu_next
from .services.models import CurrencyRate


async def nbu_next_block(provider, today_rates: list[CurrencyRate], now: datetime, only: list[str] | None = None) -> str:
    """«📅 Курс НБУ на …», если НБУ уже установил курс на завтра; иначе пусто."""
    nbu_next = getattr(provider, "nbu_next", None)
    found = await nbu_next(now.date()) if nbu_next else None
    if not found:
        return ""
    block = format_nbu_next(found[0], found[1], today_rates, only)
    return "\n\n" + block if block else ""
