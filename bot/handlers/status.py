"""/status для админов: версия, аптайм, источники, счётчики, последний бэкап."""
import os
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from ..access import AccessControl
from ..db import repo
from ..monitoring import Health
from ..services.sources import Source

KYIV = ZoneInfo("Europe/Kyiv")
# Папка run/ из репозитория на сервере, примонтирована в контейнер только на чтение
RUN_DIR = Path(os.getenv("RUN_DIR", "/app/run"))


def _read(name: str) -> str | None:
    try:
        return (RUN_DIR / name).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _ago(then: datetime, now: datetime) -> str:
    minutes = int((now - then).total_seconds() // 60)
    if minutes < 1:
        return "только что"
    if minutes < 60:
        return f"{minutes} мин назад"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} ч {minutes} мин назад"
    return f"{hours // 24} дн назад"


async def status_text(provider, health: Health, session: AsyncSession, now: datetime) -> str:
    counts = await repo.stats(session)
    lines = ["<b>Состояние бота</b>", ""]
    lines.append(f"Версия: {escape(_read('version') or 'неизвестна')}")
    lines.append(f"Запущен: {health.started_at.astimezone(KYIV):%d.%m %H:%M} ({_ago(health.started_at, now)})")
    tick = _ago(health.last_tick, now) if health.last_tick else "ещё не было"
    lines.append(f"Планировщик: последний тик {tick}")
    lines += ["", "<b>Источники</b> (последний успешный ответ)"]
    freshness = getattr(provider, "freshness", None)
    for source in Source:
        ok_at = freshness(source) if freshness else None
        mark = "⚠️" if source in health.down else "✅"
        when = _ago(ok_at, now) if ok_at else "ещё не запрашивали"
        lines.append(f"{mark} {source.title}: {when}")
    lines += [
        "",
        f"Пользователей: {counts['users']}, со сводкой: {counts['daily']}",
        f"Уведомлений о курсе: {counts['alerts']}",
        f"Запросов доступа ждут: {counts['pending']}",
        f"Точек истории курсов: {counts['history']}",
        "",
        f"Бэкап: {escape(_read('backup-status') or 'данных нет (бэкап ещё не запускался)')}",
    ]
    return "\n".join(lines)


async def cmd_status(message: Message, access: AccessControl, provider, health: Health, session: AsyncSession) -> None:
    if not access.is_admin(message.from_user.id):
        return
    await message.answer(await status_text(provider, health, session, datetime.now(timezone.utc)))


def get_router() -> Router:
    router = Router()
    router.message.register(cmd_status, Command("status"))
    return router
