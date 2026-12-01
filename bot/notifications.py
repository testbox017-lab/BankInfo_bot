"""Ежедневная рассылка и уведомления о смене курса."""
import asyncio
import logging
from datetime import datetime, time, timezone
from decimal import Decimal
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import async_sessionmaker

from .db import repo
from .db.models import Alert
from .history import HistoryRecorder
from .formatting import ccy_name, format_metals, format_rates, money, rate_str
from .services.sources import Source
from .services.provider import DataProvider

log = logging.getLogger(__name__)
KYIV = ZoneInfo("Europe/Kyiv")

Send = Callable[[int, str], Awaitable[None]]


def change_pct(baseline: Decimal, current: Decimal) -> Decimal:
    if baseline == 0:
        return Decimal(0)
    return (current - baseline) / baseline * 100


def alert_triggered(alert: Alert, current: Decimal) -> bool:
    return abs(change_pct(alert.baseline, current)) >= alert.threshold_pct


def alert_text(alert: Alert, current: Decimal) -> str:
    pct = change_pct(alert.baseline, current)
    arrow = "📈" if pct > 0 else "📉"
    source = Source(alert.kind)
    what = "курс" if source is Source.NBU else "продажа"
    return (
        f"{arrow} <b>{ccy_name(alert.ccy)}</b>, {source.title}: изменился на "
        f"{money(pct)}%: {what} {rate_str(alert.baseline)} → {rate_str(current)} UAH"
    )


# В ежедневной сводке только основные валюты, иначе сообщение слишком длинное
DIGEST_CCYS = ["USD", "EUR", "PLN", "GBP"]


async def build_digest(provider: DataProvider, now: datetime) -> str:
    parts = []
    for source in Source:
        try:
            parts.append(format_rates(await provider.rates(source), source, now, only=DIGEST_CCYS))
        except Exception:
            log.exception("Дайджест: не удалось получить курсы %s", source.value)
    try:
        parts.append(format_metals(await provider.metals()))
    except Exception:
        log.exception("Дайджест: не удалось получить металлы")
    if not parts:
        return "Не удалось получить данные для ежедневной рассылки."
    return "☀️ <b>Ежедневная сводка</b>\n\n" + "\n\n".join(parts)


async def send_daily(sessionmaker: async_sessionmaker, provider: DataProvider, send: Send, now: datetime) -> int:
    slot = time(now.hour, now.minute)
    async with sessionmaker() as s:
        users = await repo.users_for_daily(s, slot)
    if not users:
        return 0
    text = await build_digest(provider, now)
    for user in users:
        await _safe_send(send, user.chat_id, text)
    return len(users)


async def check_alerts(sessionmaker: async_sessionmaker, provider: DataProvider, send: Send) -> int:
    sent = 0
    async with sessionmaker() as s:
        alerts = await repo.all_alerts(s)
        current: dict[str, dict[str, Decimal]] = {}
        for kind in {a.kind for a in alerts}:
            try:
                current[kind] = {r.ccy: r.sale for r in await provider.rates(Source(kind))}
            except Exception:
                log.exception("Уведомления: не удалось получить курсы %s", kind)
        for alert in alerts:
            value = current.get(alert.kind, {}).get(alert.ccy)
            if value is None or not alert_triggered(alert, value):
                continue
            await _safe_send(send, alert.user.chat_id, alert_text(alert, value))
            alert.baseline = value  # следующий порог считаем от нового значения
            sent += 1
        await s.commit()
    return sent


async def _safe_send(send: Send, chat_id: int, text: str) -> None:
    try:
        await send(chat_id, text)
    except Exception:
        log.exception("Не удалось отправить сообщение в чат %s", chat_id)


async def scheduler(
    sessionmaker: async_sessionmaker, provider: DataProvider, send: Send, alert_every_minutes: int
) -> None:
    """Тикает раз в минуту: рассылка по расписанию и проверка порогов."""
    last_minute: datetime | None = None
    recorder = HistoryRecorder()
    while True:
        now = datetime.now(KYIV).replace(second=0, microsecond=0)
        if now != last_minute:
            last_minute = now
            try:
                await send_daily(sessionmaker, provider, send, now)
                minutes = now.hour * 60 + now.minute
                if minutes % alert_every_minutes == 0:
                    await check_alerts(sessionmaker, provider, send)
                    await recorder.record(sessionmaker, provider, now.astimezone(timezone.utc))
            except Exception:
                log.exception("Ошибка в планировщике")
        await asyncio.sleep(60 - datetime.now(KYIV).second + 0.5)
