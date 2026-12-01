"""Ежедневная рассылка и уведомления о смене курса."""
import asyncio
import logging
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

from aiogram.exceptions import TelegramForbiddenError
from sqlalchemy.ext.asyncio import async_sessionmaker

from .db import repo
from .db.models import Alert
from .history import HistoryRecorder
from .monitoring import AdminNotifier, Health, check_sources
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


def _fetched_at(provider, source: Source) -> datetime | None:
    freshness = getattr(provider, "freshness", None)
    return freshness(source) if freshness else None


async def build_digest(provider: DataProvider, now: datetime) -> str:
    parts = []
    for source in Source:
        try:
            rates = await provider.rates(source)
            parts.append(format_rates(rates, source, now, only=DIGEST_CCYS, fetched_at=_fetched_at(provider, source)))
        except Exception:
            log.exception("Дайджест: не удалось получить курсы %s", source.value)
    try:
        metals = await provider.metals()
        parts.append(format_metals(metals, now, _fetched_at(provider, Source.NBU)))
    except Exception:
        log.exception("Дайджест: не удалось получить металлы")
    if not parts:
        return "Не удалось получить данные для ежедневной рассылки."
    return "☀️ <b>Ежедневная сводка</b>\n\n" + "\n\n".join(parts)


async def send_daily(sessionmaker: async_sessionmaker, provider: DataProvider, send: Send, now: datetime) -> int:
    """now: время по Киеву. Шлёт и тем, чья сводка пропущена из-за перезапуска (до 3 часов назад)."""
    async with sessionmaker() as s:
        users = await repo.users_due_daily(s, now)
        if not users:
            return 0
        # Помечаем до отправки: если бот упадёт посреди рассылки, второй раз не пришлём
        await repo.mark_daily_sent(s, [u.id for u in users], now.date())
    text = await build_digest(provider, now)
    blocked = []
    for user in users:
        if not await _safe_send(send, user.chat_id, text):
            blocked.append(user.chat_id)
    await _disable_blocked(sessionmaker, blocked)
    return len(users)


async def check_alerts(sessionmaker: async_sessionmaker, provider: DataProvider, send: Send) -> int:
    sent = 0
    blocked: list[int] = []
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
            if not await _safe_send(send, alert.user.chat_id, alert_text(alert, value)):
                blocked.append(alert.user.chat_id)
            alert.baseline = value  # следующий порог считаем от нового значения
            sent += 1
        await s.commit()
    await _disable_blocked(sessionmaker, blocked)
    return sent


async def _safe_send(send: Send, chat_id: int, text: str) -> bool:
    """False, только если пользователь заблокировал бота; прочие ошибки логируем."""
    try:
        await send(chat_id, text)
    except TelegramForbiddenError:
        log.info("Чат %s заблокировал бота", chat_id)
        return False
    except Exception:
        log.exception("Не удалось отправить сообщение в чат %s", chat_id)
    return True


async def _disable_blocked(sessionmaker: async_sessionmaker, chat_ids: list[int]) -> None:
    if not chat_ids:
        return
    async with sessionmaker() as s:
        for chat_id in set(chat_ids):
            await repo.disable_notifications(s, chat_id)
    log.info("Выключил сводку и уведомления для заблокировавших бота: %s", sorted(set(chat_ids)))


async def tick(
    sessionmaker: async_sessionmaker,
    provider: DataProvider,
    send: Send,
    alert_every_minutes: int,
    now: datetime,
    recorder: HistoryRecorder,
    health: Health | None = None,
    notifier: AdminNotifier | None = None,
) -> None:
    """Один тик планировщика (now по Киеву, с точностью до минуты). Шаги независимы: сбой одного не мешает другим."""
    steps: list[tuple[str, Callable[[], Awaitable[object]]]] = [
        ("рассылка", lambda: send_daily(sessionmaker, provider, send, now)),
    ]
    if (now.hour * 60 + now.minute) % alert_every_minutes == 0:
        utc_now = now.astimezone(timezone.utc)
        steps += [
            ("уведомления", lambda: check_alerts(sessionmaker, provider, send)),
            ("история", lambda: recorder.record(sessionmaker, provider, utc_now)),
        ]
        if health and notifier:
            steps.append(("источники", lambda: check_sources(provider, health, notifier, utc_now)))
    for name, step in steps:
        try:
            await step()
        except Exception as e:
            log.exception("Планировщик: ошибка на шаге «%s»", name)
            if notifier:
                await notifier.notify(f"scheduler:{name}", f"🛑 Планировщик, шаг «{name}»: <code>{escape(type(e).__name__)}</code>. Подробности в логах.")


async def scheduler(
    sessionmaker: async_sessionmaker,
    provider: DataProvider,
    send: Send,
    alert_every_minutes: int,
    health: Health | None = None,
    notifier: AdminNotifier | None = None,
) -> None:
    """Тикает раз в минуту: рассылка по расписанию, проверка порогов, история, пульс."""
    last_minute: datetime | None = None
    recorder = HistoryRecorder()
    while True:
        now = datetime.now(KYIV).replace(second=0, microsecond=0)
        if now != last_minute:
            last_minute = now
            if health:
                health.beat(now)
            await tick(sessionmaker, provider, send, alert_every_minutes, now, recorder, health, notifier)
            if health:
                await health.ping()
        await asyncio.sleep(60 - datetime.now(KYIV).second + 0.5)


async def supervise(name: str, factory: Callable[[], Awaitable[None]], notifier: AdminNotifier | None = None,
                    retry_delay: float = 10) -> None:
    """Перезапускает фоновую задачу, если она упала, и сообщает об этом админу."""
    while True:
        try:
            await factory()
            log.warning("Задача «%s» завершилась, перезапускаю", name)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception("Задача «%s» упала, перезапуск через %s с", name, retry_delay)
            if notifier:
                await notifier.notify(f"task:{name}", f"🛑 Фоновая задача «{name}» упала (<code>{escape(type(e).__name__)}</code>) и перезапущена.")
        await asyncio.sleep(retry_delay)
