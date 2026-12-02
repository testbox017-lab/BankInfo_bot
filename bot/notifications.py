"""Ежедневная рассылка и уведомления о смене курса."""
import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
from typing import Protocol

from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardMarkup
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from . import best_alerts, digest_prefs
from .changes import day_changes
from .comparison import collect
from .constants import KYIV
from .db import repo
from .db.models import Alert
from .formatting import (
    FLAGS,
    best_of,
    ccy_name,
    change_str,
    format_crypto,
    format_metals,
    format_rates,
    money,
    rate_str,
)
from .history import HistoryRecorder
from .history import prune as prune_history
from .keyboards import alert_message_menu
from .messages import split_message
from .monitoring import AdminNotifier, Health, check_sources
from .services.models import CurrencyRate
from .services.provider import DataProvider
from .services.sources import BANK_TITLES, Source

log = logging.getLogger(__name__)

# Пауза между сообщениями рассылки: Telegram разрешает ботам около 30 сообщений в секунду
SEND_INTERVAL = 0.05


class Send(Protocol):
    def __call__(self, chat_id: int, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> Awaitable[None]: ...


def change_pct(baseline: Decimal, current: Decimal) -> Decimal:
    if baseline == 0:
        return Decimal(0)
    return (current - baseline) / baseline * 100


def alert_triggered(alert: Alert, current: Decimal) -> bool:
    if alert.mode == "above":
        return alert.target is not None and current >= alert.target
    if alert.mode == "below":
        return alert.target is not None and current <= alert.target
    return alert.threshold_pct is not None and abs(change_pct(alert.baseline, current)) >= alert.threshold_pct


def side_word(source: Source, side: str) -> str:
    if source is Source.NBU:
        return "курс"
    return "покупка" if side == "buy" else "продажа"


def best_alert_text(alert: Alert, best: best_alerts.Best) -> str:
    kind = best_alerts.KIND_TITLES[best_alerts.BEST_KINDS[alert.kind]]
    target = rate_str(alert.target) if alert.target is not None else "?"
    if alert.side == "sale":
        what = f"купить <b>{ccy_name(alert.ccy)}</b> ({kind}) можно за {rate_str(best.value)} UAH"
    else:
        what = f"продать <b>{ccy_name(alert.ccy)}</b> ({kind}) можно за {rate_str(best.value)} UAH"
    return (f"⭐ Лучший курс: {what} в {escape(best.where)} (порог {target}).\n"
            "Это уведомление сработало и удалено.")


def alert_text(alert: Alert, current: Decimal) -> str:
    source = Source(alert.kind)
    what = side_word(source, alert.side)
    head = f"<b>{ccy_name(alert.ccy)}</b>, {source.title}"
    if alert.mode in ("above", "below") and alert.target is not None:
        arrow, verb = ("📈", "поднялась до") if alert.mode == "above" else ("📉", "опустилась до")
        if what == "курс":
            verb = verb.replace("лась", "лся")
        return (f"{arrow} {head}: {what} {verb} {rate_str(current)} UAH "
                f"(порог {rate_str(alert.target)}).\nЭто уведомление сработало и удалено.")
    pct = change_pct(alert.baseline, current)
    arrow = "📈" if pct > 0 else "📉"
    return (
        f"{arrow} {head}: изменился на "
        f"{money(pct)}%: {what} {rate_str(alert.baseline)} → {rate_str(current)} UAH"
    )


DIGEST_CCYS = digest_prefs.DEFAULT_CCYS
# Блок «где выгоднее» в сводке: по всем банкам, только основные валюты
BEST_CCYS = ["USD", "EUR"]


def _fetched_at(provider, source: Source) -> datetime | None:
    freshness = getattr(provider, "freshness", None)
    return freshness(source) if freshness else None


async def best_block(provider, now: datetime) -> str:
    """Где выгоднее купить и продать основные валюты по всем банкам."""
    lines = ["<b>Где выгоднее</b> (все банки)"]
    for kind, title in (("cash", "наличные"), ("card", "карта")):
        rows, _ = await collect(provider, kind, BEST_CCYS)
        for ccy in BEST_CCYS:
            best = best_of(rows[ccy], now)
            if best is None:
                continue
            cheapest, sale, dearest, buy = best
            lines.append(
                f"{FLAGS.get(ccy, '')} {ccy}, {title}: купить {rate_str(sale)} ({escape(_bank_names(cheapest))}), "
                f"продать {rate_str(buy)} ({escape(_bank_names(dearest))})"
            )
    return "\n".join(lines) if len(lines) > 1 else ""


def _bank_names(sources: list[Source]) -> str:
    return ", ".join(BANK_TITLES[s.bank] for s in sources)


# Итоги недели: основные валюты; банки из сводки пользователя, а если их там нет, Приват и НБУ
WEEK_CCYS = ["USD", "EUR"]
WEEK_FALLBACK = [Source.PRIVAT_CASH, Source.NBU]


async def week_block(provider, session: AsyncSession | None, wanted: set[str], ccys: list[str], now: datetime) -> str:
    """Курс продажи (у НБУ официальный) и изменение за 7 дней по каждому источнику из сводки."""
    sources = [s for s in Source if s.value in wanted] or WEEK_FALLBACK
    week_ccys = [c for c in WEEK_CCYS if c in ccys] or WEEK_CCYS
    found: dict[str, list[str]] = {c: [] for c in week_ccys}
    for source in sources:
        try:
            rates = {r.ccy: r for r in await provider.rates(source)}
        except Exception:
            log.warning("Итоги недели: нет курсов %s", source.value)
            continue
        changes = await day_changes(provider, session, source, list(rates.values()), now, days=7)
        for c in week_ccys:
            if c in rates and c in changes:
                found[c].append(f"{escape(source.short)} {rate_str(rates[c].sale)}{change_str(changes[c]) or ' ='}")
    lines = [f"{FLAGS.get(c, '')} <b>{c}</b>: " + " · ".join(items) for c, items in found.items() if items]
    if not lines:
        return ""
    return "\n".join(["<b>📅 Итоги недели</b>", *lines, "", "<i>Курс продажи и изменение за 7 дней.</i>"])


async def build_digest(
    provider: DataProvider,
    now: datetime,
    session: AsyncSession | None = None,
    sources: list[str] | None = None,
    ccys: list[str] | None = None,
) -> str:
    """sources: значения Source, «best» и «metals» (None = по умолчанию); ccys: валюты (None = основные)."""
    wanted = set(sources or digest_prefs.DEFAULT_SOURCES)
    only = ccys or DIGEST_CCYS
    parts = []
    for source in Source:
        if source.value not in wanted:
            continue
        try:
            rates = await provider.rates(source)
            changes = await day_changes(provider, session, source, rates, now)
            parts.append(format_rates(
                rates, source, now, only=only, fetched_at=_fetched_at(provider, source), changes=changes
            ))
        except Exception:
            log.exception("Дайджест: не удалось получить курсы %s", source.value)
    if digest_prefs.BEST in wanted:
        try:
            if best := await best_block(provider, now):
                parts.append(best)
        except Exception:
            log.exception("Дайджест: не удалось сравнить банки")
    if digest_prefs.METALS in wanted:
        try:
            metals = await provider.metals()
            parts.append(format_metals(metals, now, _fetched_at(provider, Source.NBU)))
        except Exception:
            log.exception("Дайджест: не удалось получить металлы")
    if digest_prefs.CRYPTO in wanted:
        try:
            freshness = getattr(provider, "crypto_freshness", None)
            parts.append(format_crypto(await provider.crypto(), now, freshness() if freshness else None))
        except Exception:
            log.exception("Дайджест: не удалось получить криптовалюты")
    if digest_prefs.WEEK in wanted and now.weekday() == 0:
        try:
            if week := await week_block(provider, session, wanted, only, now):
                parts.append(week)
        except Exception:
            log.exception("Дайджест: не удалось посчитать итоги недели")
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
        # Одинаковые настройки -> один текст (курсы всё равно из кэша)
        texts: dict[tuple[tuple[str, ...], tuple[str, ...]], str] = {}
        plan = []
        for user in users:
            key = (tuple(digest_prefs.sources_of(user.digest_sources)), tuple(digest_prefs.ccys_of(user.digest_ccys)))
            if key not in texts:
                texts[key] = await build_digest(provider, now, s, list(key[0]), list(key[1]))
            # Сводка со всеми банками и валютами длиннее лимита Telegram: шлем несколькими сообщениями
            plan += [(user.chat_id, part) for part in split_message(texts[key])]
    blocked = []
    for i, (chat_id, text) in enumerate(plan):
        if i:
            await asyncio.sleep(SEND_INTERVAL)
        if not await _safe_send(send, chat_id, text):
            blocked.append(chat_id)
    await _disable_blocked(sessionmaker, blocked)
    return len(users)


async def check_alerts(sessionmaker: async_sessionmaker, provider: DataProvider, send: Send) -> int:
    sent = 0
    blocked: list[int] = []
    async with sessionmaker() as s:
        alerts = await repo.all_alerts(s)
        current: dict[str, dict[str, CurrencyRate]] = {}
        best: dict[str, dict[tuple[str, str], best_alerts.Best]] = {}
        now = datetime.now(KYIV)
        for kind in {a.kind for a in alerts}:
            try:
                if best_alerts.is_best(kind):
                    best[kind] = await best_alerts.best_rates(provider, kind, best_alerts.CCYS, now)
                else:
                    current[kind] = {r.ccy: r for r in await provider.rates(Source(kind))}
            except Exception:
                log.exception("Уведомления: не удалось получить курсы %s", kind)
        for alert in alerts:
            if best_alerts.is_best(alert.kind):
                found = best.get(alert.kind, {}).get((alert.ccy, alert.side))
                if found is None or not alert_triggered(alert, found.value):
                    continue
                value, text = found.value, best_alert_text(alert, found)
                kb = alert_message_menu(alert.kind, None, alert.ccy)
                one_shot = True
            else:
                rate = current.get(alert.kind, {}).get(alert.ccy)
                if rate is None:
                    continue
                value = rate.buy if alert.side == "buy" else rate.sale
                if not alert_triggered(alert, value):
                    continue
                one_shot = alert.mode != "pct"
                text = alert_text(alert, value)
                kb = alert_message_menu(Source(alert.kind), None if one_shot else alert.id)
            if sent:
                await asyncio.sleep(SEND_INTERVAL)
            if not await _safe_send(send, alert.user.chat_id, text, kb):
                blocked.append(alert.user.chat_id)
            if one_shot:
                await s.delete(alert)
            else:
                alert.baseline = value  # следующий порог считаем от нового значения
            sent += 1
        await s.commit()
    await _disable_blocked(sessionmaker, blocked)
    return sent


async def _safe_send(send: Send, chat_id: int, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> bool:
    """False, только если пользователь заблокировал бота; прочие ошибки логируем."""
    try:
        try:
            await send(chat_id, text, reply_markup) if reply_markup else await send(chat_id, text)
        except TelegramRetryAfter as e:
            # Telegram просит подождать (слишком быстрая рассылка): ждём и пробуем ещё раз
            log.warning("Telegram просит паузу %s с перед отправкой в чат %s", e.retry_after, chat_id)
            await asyncio.sleep(min(e.retry_after, 60))
            await send(chat_id, text, reply_markup) if reply_markup else await send(chat_id, text)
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


# Раз в сутки, ночью по Киеву: удаляем историю курсов старше года с запасом
PRUNE_AT = (4, 0)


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
    if (now.hour, now.minute) == PRUNE_AT:
        steps.append(("очистка истории", lambda: prune_history(sessionmaker, now.astimezone(timezone.utc))))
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
