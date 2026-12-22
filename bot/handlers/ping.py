"""/ping для админов: проверка связи бота с Telegram, базой и всеми источниками прямо сейчас.

В отличие от /status (что бот видел раньше), здесь каждый адрес запрашивается заново:
код ответа и время, плюс когда источник последний раз отдал курсы в кэш.
"""
import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from datetime import time as dtime
from html import escape

import aiohttp
from aiogram import Bot, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..access import AccessControl
from ..constants import KYIV
from ..db.models import User
from ..monitoring import Health
from ..services import crypto, mono, nbu, privat, sites
from ..services.provider import USER_AGENT
from ..services.sources import Source
from .status import read_run

OK, WARN, FAIL = "🟢", "🟡", "🔴"
PROBE_TIMEOUT = 8      # секунд на один адрес
SLOW_MS = 3000         # дольше этого ответ считаем медленным
TICK_LATE = timedelta(minutes=3)  # планировщик тикает раз в минуту


class Ping(CallbackData, prefix="ping"):
    pass


@dataclass(frozen=True)
class Target:
    """Адрес, который проверяем. ok: какие коды ответа считаем нормой."""

    title: str
    url: str
    sources: tuple[Source, ...] = ()
    params: dict[str, str] = field(default_factory=dict)
    browser: bool = False  # сайтам банков нужен «браузерный» User-Agent, как при чтении курсов
    ok: frozenset[int] = frozenset({200})
    crypto: bool = False


TARGETS: dict[str, list[Target]] = {
    "🏦 Источники курсов": [
        Target("ПриватБанк (API)", privat.URL, (Source.PRIVAT_CASH, Source.PRIVAT_CASHLESS),
               {"exchange": "", "coursid": str(privat.CASH_COURSE_ID)}),
        # Монобанк пускает к курсам раз в минуту с одного адреса: 429 значит «API жив, но рано»
        Target("Монобанк (API)", mono.URL, (Source.MONO,), ok=frozenset({200, 429})),
        Target("НБУ (API)", nbu.URL, (Source.NBU,), {"json": ""}),
        Target("ПУМБ (сайт)", sites.PUMB_URL, (Source.PUMB_CASH, Source.PUMB_CARD), browser=True),
        Target("Укрсиббанк (сайт)", sites.UKRSIB_URL, (Source.UKRSIB_CASH, Source.UKRSIB_CARD), browser=True),
        Target("А-Банк (сайт)", sites.ABANK_URL, (Source.ABANK_CASH, Source.ABANK_CARD), browser=True),
        # Курс Ощадбанка берём со страницы «не найдено», поэтому 404 здесь норма
        Target("Ощадбанк (сайт)", sites.OSCHAD_URL, (Source.OSCHAD_CASH,), browser=True, ok=frozenset({404})),
        # Дата в адресе на момент запуска бота: для проверки связи она не важна
        Target("ОТП Банк (сайт)", sites.otp_url(), (Source.OTP_CARD,), browser=True),
        Target("Минфин, обменники", sites.MINFIN_URL, (Source.EXCHANGE,), browser=True),
    ],
    "🪙 Криптовалюты": [
        Target("CoinGecko", crypto.COINGECKO_URL.rsplit("/simple/", 1)[0] + "/ping", crypto=True),
        Target("Binance (запасной)", crypto.BINANCE_URL.rsplit("/ticker/", 1)[0] + "/ping"),
    ],
}


@dataclass(frozen=True)
class Result:
    mark: str
    detail: str


def _ms(start: float) -> int:
    return round((time.perf_counter() - start) * 1000)


def _ago(then: datetime, now: datetime) -> str:
    seconds = max(0, int((now - then).total_seconds()))
    if seconds < 60:
        return f"{seconds} с назад"
    if seconds < 3600:
        return f"{seconds // 60} мин назад"
    if seconds < 48 * 3600:
        return f"{seconds // 3600} ч {seconds % 3600 // 60} мин назад"
    return f"{seconds // 86400} дн назад"


def duration(seconds: float) -> str:
    minutes = int(seconds // 60)
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{days} дн {hours} ч"
    if hours:
        return f"{hours} ч {minutes} мин"
    return f"{minutes} мин"


def server_uptime() -> float | None:
    """Аптайм машины: /proc/uptime в контейнере показывает время работы самого сервера."""
    try:
        with open("/proc/uptime", encoding="ascii") as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


Probe = Callable[[Target], Awaitable[tuple[int, int]]]


async def http_probe(session: aiohttp.ClientSession, target: Target) -> tuple[int, int]:
    """(код ответа, мс до заголовков ответа). Тело не читаем: нужна только связь."""
    headers = sites.BROWSER_HEADERS if target.browser else {"User-Agent": USER_AGENT}
    start = time.perf_counter()
    async with session.get(target.url, params=target.params, headers=headers) as resp:
        return resp.status, _ms(start)


def _freshness(provider, target: Target) -> datetime | None:
    if target.crypto:
        getter = getattr(provider, "crypto_freshness", None)
        return getter() if getter else None
    freshness = getattr(provider, "freshness", None)
    times = [t for s in target.sources if freshness and (t := freshness(s))]
    return max(times) if times else None


async def check_target(probe: Probe, target: Target, provider, now: datetime) -> Result:
    try:
        status, ms = await probe(target)
    except TimeoutError:
        return Result(FAIL, f"нет ответа за {PROBE_TIMEOUT} с")
    except Exception as e:
        return Result(FAIL, escape(f"{type(e).__name__}: {e}"[:120]))
    if status not in target.ok:
        mark = FAIL
    elif status == 429 or ms > SLOW_MS:
        mark = WARN
    else:
        mark = OK
    detail = f"HTTP {status}, {ms} мс"
    if status == 429 and status in target.ok:
        detail += " (лимит запросов, API доступен)"
    fresh = _freshness(provider, target)
    if fresh:
        detail += f" · курсы {_ago(fresh, now)}"
    return Result(mark, detail)


async def check_telegram(bot: Bot) -> Result:
    start = time.perf_counter()
    try:
        await asyncio.wait_for(bot.get_me(), PROBE_TIMEOUT)
    except Exception as e:
        return Result(FAIL, escape(f"{type(e).__name__}: {e}"[:120]))
    ms = _ms(start)
    return Result(WARN if ms > SLOW_MS else OK, f"{ms} мс")


async def check_db(session: AsyncSession) -> Result:
    start = time.perf_counter()
    try:
        await asyncio.wait_for(session.execute(text("SELECT 1")), PROBE_TIMEOUT)
    except Exception as e:
        return Result(FAIL, escape(f"{type(e).__name__}: {e}"[:120]))
    return Result(OK, f"{_ms(start)} мс")


def next_digest(plans: list[tuple[dtime, bool]], now: datetime) -> datetime | None:
    """Ближайшая сводка по Киеву. plans: (время, только по будням) каждого подписчика."""
    now = now.astimezone(KYIV)
    best: datetime | None = None
    for at, weekdays_only in plans:
        for days in range(8):
            day: date = now.date() + timedelta(days=days)
            when = datetime.combine(day, at, KYIV)
            if when <= now or (weekdays_only and day.weekday() >= 5):
                continue
            best = when if best is None or when < best else best
            break
    return best


async def check_digests(session: AsyncSession, health: Health, now: datetime) -> Result:
    rows = (await session.execute(
        select(User.daily_time, User.digest_weekdays).where(User.daily_time.is_not(None))
    )).all()
    plans = [(t, bool(w)) for t, w in rows if t is not None]
    upcoming = next_digest(plans, now)
    tail = f", со сводкой {len(plans)}"
    if upcoming:
        tail += f", ближайшая {upcoming:%d.%m %H:%M} (Киев)"
    if health.last_tick is None:
        if now - health.started_at < TICK_LATE:
            return Result(WARN, "планировщик запускается" + tail)
        return Result(FAIL, "планировщик не запустился" + tail)
    if now - health.last_tick > TICK_LATE:
        return Result(FAIL, f"планировщик молчит с {health.last_tick.astimezone(KYIV):%H:%M}" + tail)
    return Result(OK, "работают" + tail)


async def ping_text(
    provider, health: Health, session: AsyncSession, bot: Bot, probe: Probe, now: datetime
) -> str:
    groups = list(TARGETS.items())
    flat = [t for _, targets in groups for t in targets]
    tg, db, *results = await asyncio.gather(
        check_telegram(bot), check_db(session), *(check_target(probe, t, provider, now) for t in flat)
    )
    digests = await check_digests(session, health, now)

    up = duration((now - health.started_at).total_seconds())
    host = server_uptime()
    server = f"работает, аптайм бота {up}" + (f", сервера {duration(host)}" if host is not None else "")
    local = now.astimezone(KYIV)
    lines = [
        f"{OK} Сервер бота: {server}",
        f"      время {now.astimezone(timezone.utc):%H:%M:%S} UTC · {local:%H:%M:%S} Киев ({local:%d.%m.%Y})",
        f"{tg.mark} Telegram API: {tg.detail}",
        f"{db.mark} База данных: {db.detail}",
    ]
    it = iter(results)
    for title, targets in groups:
        lines += ["", f"{title}:"]
        for target in targets:
            r = next(it)
            lines.append(f"{r.mark} {target.title}: {r.detail}")
    lines += [
        "",
        f"{digests.mark} Рассылки: {digests.detail}",
        "",
        f"💾 Бэкап: {escape(read_run('backup-status') or 'данных нет')}",
        f"🏷 Версия бота: {escape(read_run('version') or 'неизвестна')}",
    ]
    marks = {tg.mark, db.mark, digests.mark, *(r.mark for r in results)}
    if FAIL in marks:
        head = "📡 <b>Есть проблемы со связью</b>"
    elif WARN in marks:
        head = "📡 <b>Связь есть, но с замечаниями</b>"
    else:
        head = "📡 <b>Связь в порядке</b>"
    return "\n".join([head, "", *lines])


def ping_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🔄 Проверить снова", callback_data=Ping().pack()),
    ]])


async def run_check(provider, health: Health, session: AsyncSession, bot: Bot, probe: Probe | None = None) -> str:
    now = datetime.now(timezone.utc)
    if probe is not None:
        return await ping_text(provider, health, session, bot, probe, now)
    timeout = aiohttp.ClientTimeout(total=PROBE_TIMEOUT)
    async with aiohttp.ClientSession(timeout=timeout) as http:
        return await ping_text(provider, health, session, bot, lambda t: http_probe(http, t), now)


# Тесты подменяют проверку адреса, чтобы не ходить в сеть
PROBE: Probe | None = None


async def cmd_ping(
    message: Message, access: AccessControl, provider, health: Health, session: AsyncSession, bot: Bot
) -> None:
    if not access.is_admin(message.from_user.id):
        return
    wait = await message.answer("📡 Проверяю связь…")
    result = await run_check(provider, health, session, bot, PROBE)
    try:
        await bot.edit_message_text(result, chat_id=wait.chat.id, message_id=wait.message_id, reply_markup=ping_kb())
    except TelegramBadRequest:
        await message.answer(result, reply_markup=ping_kb())


async def cb_ping(call: CallbackQuery, access: AccessControl, provider, health: Health, session: AsyncSession, bot: Bot) -> None:
    if not access.is_admin(call.from_user.id):
        await call.answer()
        return
    await call.answer("Проверяю…")
    result = await run_check(provider, health, session, bot, PROBE)
    if not isinstance(call.message, Message):
        await bot.send_message(call.from_user.id, result, reply_markup=ping_kb())
        return
    try:
        await call.message.edit_text(result, reply_markup=ping_kb())
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            raise


def get_router() -> Router:
    router = Router()
    router.message.register(cmd_ping, Command("ping"))
    router.callback_query.register(cb_ping, Ping.filter())
    return router
