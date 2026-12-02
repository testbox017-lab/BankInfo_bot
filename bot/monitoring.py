"""Мониторинг: ошибки и сбои источников уходят админам в Telegram, пульс для healthcheck и healthchecks.io."""
import logging
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

import aiohttp
from aiogram.types import ErrorEvent

from .constants import ERROR_TEXT, KYIV
from .i18n import _, detect, use_lang
from .services.sources import Source

log = logging.getLogger(__name__)

Send = Callable[[int, str], Awaitable[None]]

HEARTBEAT_FILE = Path(os.getenv("HEARTBEAT_FILE", "/tmp/bankinfo-heartbeat"))
SOURCE_DOWN_AFTER = timedelta(hours=1)  # сколько банк может не отвечать, прежде чем писать админу
NOTIFY_EVERY = timedelta(minutes=30)    # одна и та же ошибка не чаще раза в 30 минут


class AdminNotifier:
    """Пишет админам, но одно и то же (по ключу) не чаще NOTIFY_EVERY."""

    def __init__(self, admins: frozenset[int], send: Send, clock: Callable[[], float] = time.monotonic):
        self.admins = admins
        self._send = send
        self._clock = clock
        self._last: dict[str, float] = {}

    async def notify(self, key: str, text: str, force: bool = False) -> bool:
        now = self._clock()
        last = self._last.get(key)
        if not force and last is not None and now - last < NOTIFY_EVERY.total_seconds():
            return False
        self._last[key] = now
        for admin_id in self.admins:
            try:
                await self._send(admin_id, text)
            except Exception:
                log.exception("Не удалось написать админу %s", admin_id)
        return True


@dataclass
class Health:
    """Состояние бота для /status и проверок."""

    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    last_tick: datetime | None = None
    down: set[Source] = field(default_factory=set)
    hc_url: str = ""
    _last_ping: float = 0.0

    def beat(self, now: datetime) -> None:
        """Вызывается планировщиком на каждом тике."""
        self.last_tick = now
        try:
            HEARTBEAT_FILE.touch()
        except OSError:
            log.warning("Не удалось обновить файл пульса %s", HEARTBEAT_FILE, exc_info=True)

    async def ping(self, session_factory: Callable[[], aiohttp.ClientSession] = aiohttp.ClientSession) -> None:
        """Пинг healthchecks.io не чаще раза в 5 минут: если пинги пропадут, сервис напишет админу."""
        if not self.hc_url or time.monotonic() - self._last_ping < 300:
            return
        self._last_ping = time.monotonic()
        try:
            async with session_factory() as s:
                async with s.get(self.hc_url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    resp.raise_for_status()
        except Exception:
            log.warning("Пинг healthchecks.io не прошёл", exc_info=True)


async def check_sources(provider, health: Health, notifier: AdminNotifier, now: datetime) -> None:
    """Пишет админу, когда источник не отвечает дольше часа, и когда снова заработал."""
    freshness = getattr(provider, "freshness", None)
    if freshness is None:
        return
    for source in Source:
        try:
            await provider.rates(source)  # заодно обновляет кэш
        except Exception:
            pass  # ошибка уже в логе провайдера; судим по времени последнего успеха
        ok_at = freshness(source)
        # Ни разу не ответил: отсчитываем час от запуска бота, а не тревожим сразу
        is_down = now - (ok_at or health.started_at) > SOURCE_DOWN_AFTER
        if is_down and source not in health.down:
            health.down.add(source)
            since = f"с {ok_at.astimezone(KYIV):%H:%M}" if ok_at else "с запуска бота"
            await notifier.notify(f"source:{source.value}", f"⚠️ <b>{source.title}</b> не отвечает {since}. "
                                  "Бот показывает последние полученные данные.", force=True)
        elif not is_down and source in health.down:
            health.down.discard(source)
            await notifier.notify(f"source:{source.value}:ok", f"✅ <b>{source.title}</b> снова отвечает.", force=True)


async def on_error(event: ErrorEvent, notifier: AdminNotifier | None = None) -> bool:
    """Последний рубеж: логируем, отвечаем пользователю, пишем админу."""
    exc = event.exception
    log.error("Необработанная ошибка в обновлении %s", event.update.update_id, exc_info=exc)
    update = event.update
    try:
        # Middleware языка здесь уже отработал: язык берём по настройке Telegram
        sender = update.callback_query.from_user if update.callback_query else (
            update.message.from_user if update.message else None)
        with use_lang(detect(sender.language_code if sender else None)):
            if update.callback_query:
                await update.callback_query.answer(_(ERROR_TEXT), show_alert=True)
            elif update.message:
                await update.message.answer(_(ERROR_TEXT))
    except Exception:
        log.warning("Не удалось сообщить пользователю об ошибке", exc_info=True)
    if notifier:
        where = "кнопка" if update.callback_query else "сообщение"
        detail = escape(f"{type(exc).__name__}: {exc}"[:300])
        await notifier.notify(f"error:{type(exc).__name__}", f"🛑 <b>Ошибка в боте</b> ({where})\n<code>{detail}</code>\n\nПодробности в логах: <code>docker compose logs bot</code>")
    return True
