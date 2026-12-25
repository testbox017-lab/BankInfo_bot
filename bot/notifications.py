"""Ежедневная рассылка и уведомления о смене курса."""
import asyncio
import functools
import logging
from collections.abc import Awaitable, Callable, Coroutine
from datetime import date, datetime, timezone
from decimal import Decimal
from html import escape
from typing import Protocol

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardMarkup
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from . import asset_alerts, best_alerts, digest_prefs, quiet
from .alert_labels import alert_label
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
from .i18n import _, use_lang
from .keyboards import alert_message_menu
from .messages import split_message
from .monitoring import AdminNotifier, Health, check_sources, is_transient
from .nbu_next import nbu_next_block
from .push import DIGEST, RATE, Msg
from .services.models import CurrencyRate
from .services.provider import DataProvider
from .services.sources import Source, bank_title

log = logging.getLogger(__name__)

# Пауза между сообщениями рассылки: Telegram разрешает ботам около 30 сообщений в секунду
SEND_INTERVAL = 0.05

# Итог отправки: доставлено (или ошибка, повтор которой не поможет), бот заблокирован, временный сбой
SENT, BLOCKED, RETRY = "sent", "blocked", "retry"
# Ответы Telegram, после которых в этот чат писать бесполезно (как при блокировке бота)
GONE = ("chat not found", "user is deactivated", "bot was kicked", "peer_id_invalid")


Allowed = Callable[[int], bool]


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
    # Нулевой порог (раньше его можно было сохранить как «0.001%») срабатывал бы и без изменения курса
    return bool(alert.threshold_pct and abs(change_pct(alert.baseline, current)) >= alert.threshold_pct)


def side_word(source: Source, side: str) -> str:
    if source is Source.NBU:
        return _("курс")
    return _("покупка") if side == "buy" else _("продажа")


def best_alert_text(alert: Alert, best: best_alerts.Best) -> str:
    kind = best_alerts.kind_title(alert.kind)
    target = rate_str(alert.target) if alert.target is not None else "?"
    if alert.side == "sale":
        what = _("купить <b>{ccy}</b> ({kind}) можно за {rate} UAH")
    else:
        what = _("продать <b>{ccy}</b> ({kind}) можно за {rate} UAH")
    what = what.format(ccy=ccy_name(alert.ccy), kind=kind, rate=rate_str(best.value))
    return (_("⭐ Лучший курс: {what} в {where} (порог {target}).").format(what=what, where=escape(best.where), target=target)
            + "\n" + _("Это уведомление сработало и удалено."))


def asset_alert_text(alert: Alert, current: Decimal) -> str:
    what = asset_alerts.code_title(alert.kind, alert.ccy)
    unit = asset_alerts.unit(alert.kind)
    if alert.mode in ("above", "below") and alert.target is not None:
        up = alert.mode == "above"
        verb = _("поднялась до") if up else _("опустилась до")
        return (f"{'📈' if up else '📉'} " + _("{what}: цена {verb} {price} {unit} (порог {target}).").format(
                    what=what, verb=verb, price=rate_str(current), unit=unit, target=rate_str(alert.target))
                + "\n" + _("Это уведомление сработало и удалено."))
    pct = change_pct(alert.baseline, current)
    return f"{'📈' if pct > 0 else '📉'} " + _("{what}: цена изменилась на {pct}%: {before} → {now} {unit}").format(
        what=what, pct=money(pct), before=rate_str(alert.baseline), now=rate_str(current), unit=unit)


def alert_text(alert: Alert, current: Decimal) -> str:
    source = Source(alert.kind)
    what = side_word(source, alert.side)
    head = f"<b>{ccy_name(alert.ccy)}</b>, {source.title}"
    if alert.mode in ("above", "below") and alert.target is not None:
        up = alert.mode == "above"
        arrow = "📈" if up else "📉"
        # «курс» мужского рода, «покупка» и «продажа» женского
        if source is Source.NBU:
            verb = _("поднялся до") if up else _("опустился до")
        else:
            verb = _("поднялась до") if up else _("опустилась до")
        return (f"{arrow} {head}: {what} {verb} {rate_str(current)} UAH "
                + _("(порог {target}).").format(target=rate_str(alert.target))
                + "\n" + _("Это уведомление сработало и удалено."))
    pct = change_pct(alert.baseline, current)
    arrow = "📈" if pct > 0 else "📉"
    return f"{arrow} {head}: " + _("изменился на {pct}%: {what} {before} → {now} UAH").format(
        pct=money(pct), what=what, before=rate_str(alert.baseline), now=rate_str(current))


DIGEST_CCYS = digest_prefs.DEFAULT_CCYS
# Блок «где выгоднее» в сводке: по всем банкам, только основные валюты
BEST_CCYS = ["USD", "EUR"]


def _fetched_at(provider, source: Source) -> datetime | None:
    freshness = getattr(provider, "freshness", None)
    return freshness(source) if freshness else None


async def best_block(provider, now: datetime) -> str:
    """Где выгоднее купить и продать основные валюты по всем банкам."""
    lines = [_("<b>Где выгоднее</b> (все банки)")]
    for kind, title in (("cash", _("наличные")), ("card", _("карта"))):
        rows, _nbu = await collect(provider, kind, BEST_CCYS)
        for ccy in BEST_CCYS:
            best = best_of(rows[ccy], now)
            if best is None:
                continue
            cheapest, sale, dearest, buy = best
            lines.append(
                f"{FLAGS.get(ccy, '')} {ccy}, {title}: "
                + _("купить {sale} ({cheapest}), продать {buy} ({dearest})").format(
                    sale=rate_str(sale), cheapest=escape(_bank_names(cheapest)),
                    buy=rate_str(buy), dearest=escape(_bank_names(dearest)))
            )
    return "\n".join(lines) if len(lines) > 1 else ""


def _bank_names(sources: list[Source]) -> str:
    return ", ".join(bank_title(s.bank) for s in sources)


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
    return "\n".join([_("<b>📅 Итоги недели</b>"), *lines, "", _("<i>Курс продажи и изменение за 7 дней.</i>")])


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
            text = format_rates(rates, source, now, only=only, fetched_at=_fetched_at(provider, source), changes=changes)
            if source is Source.NBU:  # вечерняя сводка: курс на завтра, если НБУ его уже установил
                text += await nbu_next_block(provider, rates, now, only)
            parts.append(text)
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
        return _("Не удалось получить данные для ежедневной рассылки.")
    return _("☀️ <b>Ежедневная сводка</b>") + "\n\n" + "\n\n".join(parts)


async def send_daily(
    sessionmaker: async_sessionmaker, provider: DataProvider, send: Send, now: datetime, allowed: Allowed | None = None
) -> int:
    """now: время по Киеву. Шлёт и тем, чья сводка пропущена из-за перезапуска (до 3 часов назад).
    allowed: у кого сейчас есть доступ; без доступа (например, ID убрали из ALLOWED_USERS) не шлём."""
    async with sessionmaker() as s:
        users = [u for u in await repo.users_due_daily(s, now) if allowed is None or allowed(u.id)]
        if not users:
            return 0
        user_prev = {u.id: u.last_daily_sent for u in users}
        # Помечаем до отправки: если бот упадёт посреди рассылки, второй раз не пришлём
        await repo.mark_daily_sent(s, [u.id for u in users], now.date())
        # Одинаковые настройки и язык -> один текст (курсы всё равно из кэша)
        texts: dict[tuple[tuple[str, ...], tuple[str, ...], str | None], str] = {}
        plan = []
        for user in users:
            key = (tuple(digest_prefs.sources_of(user.digest_sources)), tuple(digest_prefs.ccys_of(user.digest_ccys)),
                   user.lang)
            if key not in texts:
                with use_lang(user.lang):
                    texts[key] = await build_digest(provider, now, s, list(key[0]), list(key[1]))
            # Сводка со всеми банками и валютами длиннее лимита Telegram: шлем несколькими сообщениями
            # В приложение уходит одно уведомление с началом сводки, а не по одному на каждую часть
            plan += [(user, i == 0, user.chat_id, part if i else Msg(part, DIGEST))
                     for i, part in enumerate(split_message(texts[key]))]
    blocked: list[int] = []
    retry: dict[int, date | None] = {}  # user_id -> прежнее last_daily_sent
    failed_chats: set[int] = set()
    for i, (user, first, chat_id, text) in enumerate(plan):
        if not first and chat_id in failed_chats:
            continue  # начало сводки не ушло: остальные части пришлём вместе с ним при повторе
        if i:
            await asyncio.sleep(SEND_INTERVAL)
        result = await _safe_send(send, chat_id, text)
        if result == BLOCKED:
            blocked.append(chat_id)
        elif result == RETRY and first:
            # Сбой сети или Telegram: сводка не дошла. Возвращаем отметку, и следующий тик пришлёт её снова
            # (не позже repo.DAILY_GRACE). Если не ушла только вторая часть, не повторяем: первая уже у человека
            failed_chats.add(chat_id)
            retry[user.id] = user_prev[user.id]
    if retry:
        async with sessionmaker() as s:
            await repo.restore_daily_sent(s, retry)
        log.warning("Сводка не дошла из-за сбоя, повторю на следующем тике: %s", sorted(retry))
    await _disable_blocked(sessionmaker, blocked)
    return len(users) - len(retry)


async def check_alerts(
    sessionmaker: async_sessionmaker, provider: DataProvider, send: Send, allowed: Allowed | None = None,
    now: datetime | None = None,
) -> int:
    """now: время по Киеву (для тихих часов); по умолчанию текущее."""
    sent = 0
    blocked: list[int] = []
    async with sessionmaker() as s:
        alerts = [a for a in await repo.all_alerts(s) if allowed is None or allowed(a.user_id)]
        current: dict[str, dict[str, CurrencyRate]] = {}
        best: dict[str, dict[tuple[str, str], best_alerts.Best]] = {}
        assets: dict[str, dict[str, Decimal]] = {}
        now = now or datetime.now(KYIV)
        for kind in {a.kind for a in alerts}:
            try:
                if asset_alerts.is_asset(kind):
                    assets[kind] = await asset_alerts.current(provider, kind)
                elif best_alerts.is_best(kind):
                    best[kind] = await best_alerts.best_rates(provider, kind, best_alerts.CCYS, now)
                else:
                    current[kind] = {r.ccy: r for r in await provider.rates(Source(kind))}
            except Exception:
                log.exception("Уведомления: не удалось получить курсы %s", kind)
        for alert in alerts:
            hit = _evaluate(alert, current, best, assets)
            one_shot = alert.mode != "pct" or best_alerts.is_best(alert.kind)
            if quiet.is_quiet(alert.user.quiet_from, alert.user.quiet_to, now.hour):
                # Тихие часы: не шлём. Разовое уведомление запоминаем и пришлём, когда они закончатся
                if hit is not None and one_shot and alert.night_at is None:
                    await s.execute(update(Alert).where(Alert.id == alert.id).values(night_at=_utc_naive(now)))
                    await s.commit()
                continue
            if hit is not None:
                value, text, kb = hit
            elif one_shot and alert.night_at is not None and _value(alert, current, best, assets) is not None:
                # Ночью порог был пройден, а сейчас уже нет: всё равно сообщаем, уведомление было разовым.
                # Если курса сейчас нет (источник не ответил), судить рано: ждём следующей проверки
                value = alert.baseline
                with use_lang(alert.user.lang):
                    text, kb = night_text(alert, now), _message_menu(alert)
            else:
                continue
            if sent:
                await asyncio.sleep(SEND_INTERVAL)
            # key: новое уведомление о том же сигнале заменяет на телефоне прежнее; src и ccy: что открыть
            msg = Msg(text, RATE, key=f"alert{alert.id}", src=alert.kind, ccy=alert.ccy)
            result = await _safe_send(send, alert.user.chat_id, msg, kb)
            if result == BLOCKED:
                blocked.append(alert.user.chat_id)
            elif result == RETRY:
                # Сообщение не дошло из-за сбоя: уведомление не трогаем, пришлём на следующей проверке
                log.warning("Уведомление %s не доставлено из-за сбоя, повторю позже", alert.id)
                continue
            # Сохраняем сразу после отправки и запросом по id: если пользователь за это время сам удалил
            # или поменял уведомление, общий commit в конце упал бы и откатил всё, и разовые уведомления
            # пришли бы снова на следующей проверке
            if one_shot:
                await s.execute(delete(Alert).where(Alert.id == alert.id))
            else:  # следующий порог считаем от нового значения
                await s.execute(update(Alert).where(Alert.id == alert.id).values(baseline=value))
            await s.commit()
            sent += 1
    await _disable_blocked(sessionmaker, blocked)
    return sent


def _utc_naive(now: datetime) -> datetime:
    return now.astimezone(timezone.utc).replace(tzinfo=None)


def _message_menu(alert: Alert) -> InlineKeyboardMarkup:
    if best_alerts.is_best(alert.kind):
        return alert_message_menu(alert.kind, None, alert.ccy)
    one_shot = alert.mode != "pct"
    kind: Source | str = alert.kind if asset_alerts.is_asset(alert.kind) else Source(alert.kind)
    return alert_message_menu(kind, None if one_shot else alert.id)


def _value(
    alert: Alert,
    current: dict[str, dict[str, CurrencyRate]],
    best: dict[str, dict[tuple[str, str], best_alerts.Best]],
    assets: dict[str, dict[str, Decimal]],
) -> Decimal | None:
    """Значение, за которым следит уведомление; None, если курса сейчас нет."""
    if asset_alerts.is_asset(alert.kind):
        return assets.get(alert.kind, {}).get(alert.ccy)
    if best_alerts.is_best(alert.kind):
        found = best.get(alert.kind, {}).get((alert.ccy, alert.side))
        return found.value if found else None
    rate = current.get(alert.kind, {}).get(alert.ccy)
    if rate is None:
        return None
    return rate.buy if alert.side == "buy" else rate.sale


def _evaluate(
    alert: Alert,
    current: dict[str, dict[str, CurrencyRate]],
    best: dict[str, dict[tuple[str, str], best_alerts.Best]],
    assets: dict[str, dict[str, Decimal]],
) -> tuple[Decimal, str, InlineKeyboardMarkup] | None:
    """(значение, текст, кнопки), если уведомление сработало сейчас; None, если нет или курса нет."""
    value = _value(alert, current, best, assets)
    if value is None or not alert_triggered(alert, value):
        return None
    with use_lang(alert.user.lang):
        if asset_alerts.is_asset(alert.kind):
            text = asset_alert_text(alert, value)
        elif best_alerts.is_best(alert.kind):
            text = best_alert_text(alert, best[alert.kind][(alert.ccy, alert.side)])
        else:
            text = alert_text(alert, value)
        return value, text, _message_menu(alert)


def night_text(alert: Alert, now: datetime) -> str:
    """Разовое уведомление сработало в тихие часы, а к их концу порог уже не держится."""
    when = alert.night_at.replace(tzinfo=timezone.utc).astimezone(now.tzinfo) if alert.night_at else now
    return (_("🌙 Ночью, в {time}, сработало уведомление: {label}.").format(
                time=f"{when:%H:%M}", label=escape(alert_label(alert)))
            + "\n" + _("Сейчас порог уже не достигнут. Уведомление было разовым и удалено."))


async def _safe_send(send: Send, chat_id: int, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> str:
    """SENT: доставлено (или ошибка, которую повтор не исправит; она в логе), BLOCKED: пользователь заблокировал
    бота, RETRY: сбой сети или Telegram, сообщение стоит отправить ещё раз позже."""
    try:
        try:
            await send(chat_id, text, reply_markup) if reply_markup else await send(chat_id, text)
        except TelegramRetryAfter as e:
            # Telegram просит подождать (слишком быстрая рассылка): ждём и пробуем ещё раз
            log.warning("Telegram просит паузу %s с перед отправкой в чат %s", e.retry_after, chat_id)
            await asyncio.sleep(min(e.retry_after, 60))
            await send(chat_id, text, reply_markup) if reply_markup else await send(chat_id, text)
    except TelegramForbiddenError:
        # Заблокировал бота или удалил аккаунт («user is deactivated»)
        log.info("Чат %s заблокировал бота или удалён", chat_id)
        return BLOCKED
    except TelegramBadRequest as e:
        if any(m in str(e).lower() for m in GONE):
            # Чата больше нет: иначе бот пытался бы слать сюда каждый день и писать ошибку в лог
            log.info("Чат %s не найден (%s), выключаю ему рассылку", chat_id, e)
            return BLOCKED
        log.exception("Не удалось отправить сообщение в чат %s", chat_id)
    except Exception as e:
        if is_transient(e):
            log.warning("Сбой связи при отправке в чат %s: %s: %s", chat_id, type(e).__name__, e)
            return RETRY
        log.exception("Не удалось отправить сообщение в чат %s", chat_id)
    return SENT


async def _disable_blocked(sessionmaker: async_sessionmaker, chat_ids: list[int]) -> None:
    if not chat_ids:
        return
    async with sessionmaker() as s:
        for chat_id in set(chat_ids):
            await repo.disable_notifications(s, chat_id)
    log.info("Выключил сводку и уведомления для заблокировавших бота: %s", sorted(set(chat_ids)))


# Раз в сутки, ночью по Киеву: удаляем историю курсов старше года с запасом
PRUNE_AT = (4, 0)


class Jobs:
    """Шаги планировщика в фоне: долгая рассылка не задерживает проверку уведомлений и запись истории.
    Шаг с тем же именем, пока предыдущий не закончился, не запускаем второй раз."""

    def __init__(self) -> None:
        self._tasks: dict[str, asyncio.Task] = {}

    def start(self, name: str, factory: Callable[[], Coroutine[object, object, None]]) -> bool:
        task = self._tasks.get(name)
        if task is not None and not task.done():
            log.warning("Планировщик: шаг «%s» ещё идёт с прошлого раза, пропускаю", name)
            return False
        self._tasks[name] = asyncio.create_task(factory(), name=f"scheduler:{name}")
        return True

    async def wait(self) -> None:
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    def cancel(self) -> None:
        for task in self._tasks.values():
            task.cancel()


async def tick(
    sessionmaker: async_sessionmaker,
    provider: DataProvider,
    send: Send,
    alert_every_minutes: int,
    now: datetime,
    recorder: HistoryRecorder,
    health: Health | None = None,
    notifier: AdminNotifier | None = None,
    allowed: Allowed | None = None,
    jobs: Jobs | None = None,
) -> None:
    """Один тик планировщика (now по Киеву, с точностью до минуты). Шаги независимы: сбой одного не мешает другим.
    jobs: запускать шаги в фоне (так работает бот); без него шаги выполняются по очереди (тесты)."""
    steps: list[tuple[str, Callable[[], Awaitable[object]]]] = [
        ("рассылка", lambda: send_daily(sessionmaker, provider, send, now, allowed)),
    ]
    if (now.hour * 60 + now.minute) % alert_every_minutes == 0:
        utc_now = now.astimezone(timezone.utc)
        steps += [
            ("уведомления", lambda: check_alerts(sessionmaker, provider, send, allowed)),
            ("история", lambda: recorder.record(sessionmaker, provider, utc_now)),
        ]
        if health and notifier:
            steps.append(("источники", lambda: check_sources(provider, health, notifier, utc_now)))
    if (now.hour, now.minute) == PRUNE_AT:
        steps.append(("очистка истории", lambda: prune_history(sessionmaker, now.astimezone(timezone.utc))))

    async def run(name: str, step: Callable[[], Awaitable[object]]) -> None:
        try:
            await step()
        except Exception as e:
            log.exception("Планировщик: ошибка на шаге «%s»", name)
            if notifier:
                await notifier.notify(f"scheduler:{name}", f"🛑 Планировщик, шаг «{name}»: <code>{escape(type(e).__name__)}</code>. Подробности в логах.")

    for name, step in steps:
        if jobs is None:
            await run(name, step)
        else:
            jobs.start(name, functools.partial(run, name, step))


async def scheduler(
    sessionmaker: async_sessionmaker,
    provider: DataProvider,
    send: Send,
    alert_every_minutes: int,
    health: Health | None = None,
    notifier: AdminNotifier | None = None,
    allowed: Allowed | None = None,
) -> None:
    """Тикает раз в минуту: рассылка по расписанию, проверка порогов, история, пульс."""
    last_minute: datetime | None = None
    recorder = HistoryRecorder()
    jobs = Jobs()
    try:
        while True:
            now = datetime.now(KYIV).replace(second=0, microsecond=0)
            if now != last_minute:
                last_minute = now
                if health:
                    health.beat(now)
                await tick(sessionmaker, provider, send, alert_every_minutes, now, recorder, health, notifier, allowed,
                           jobs)
                if health:
                    await health.ping()
            await asyncio.sleep(60 - datetime.now(KYIV).second + 0.5)
    finally:
        jobs.cancel()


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
