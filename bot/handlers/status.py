"""/status для админов: версия, аптайм, источники, счётчики, последний бэкап."""
import os
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from ..access import AccessControl
from ..constants import KYIV
from ..db import repo
from ..db.models import User
from ..monitoring import Health
from ..services.sources import Source

# Папка run/ из репозитория на сервере, примонтирована в контейнер только на чтение
RUN_DIR = Path(os.getenv("RUN_DIR", "/app/run"))


def read_run(name: str) -> str | None:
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
    lines.append(f"Версия: {escape(read_run('version') or 'неизвестна')}")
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
        f"Бэкап: {escape(read_run('backup-status') or 'данных нет (бэкап ещё не запускался)')}",
        f"Проверка восстановления: {escape(read_run('restore-status') or 'ещё не было (1-го числа каждого месяца)')}",
    ]
    return "\n".join(lines)


async def cmd_status(message: Message, access: AccessControl, provider, health: Health, session: AsyncSession) -> None:
    if not access.is_admin(message.from_user.id):
        return
    await message.answer(await status_text(provider, health, session, datetime.now(timezone.utc)))


# Понятные названия частых кнопок и команд для /stats (остальные показываем как есть)
USAGE_NAMES = {
    "nav:rates": "курсы (кнопки)", "nav:menu": "главное меню", "nav:metals": "металлы (кнопка)",
    "nav:crypto": "криптовалюты (кнопка)", "cmp:": "сравнение банков", "cv:": "конвертер", "ch:": "графики",
    "set:": "настройки", "bst:": "лучший курс", "aa:": "уведомления о ценах", "текст": "быстрый пересчёт и ввод",
    "inline": "inline-режим",
}
KIND_GROUPS = {"best": "лучший курс", "metal": "металлы", "crypto": "криптовалюты"}


def _usage_name(key: str) -> str:
    if key in USAGE_NAMES:
        return USAGE_NAMES[key]
    prefix = key.split(":")[0] + ":"
    return USAGE_NAMES.get(prefix, key)


def _pct(n: int, total: int) -> str:
    return f"{n} ({round(n * 100 / total)}%)" if total else str(n)


async def stats_text(session: AsyncSession, usage, now: datetime) -> str:
    """now: UTC с часовым поясом."""
    naive = now.replace(tzinfo=None)  # created_at и last_seen в базе без пояса, UTC
    counts = await repo.stats(session)
    total = counts["users"]
    lines = ["<b>Статистика бота</b>", ""]
    lines.append(f"Пользователей: {total}, новых за сутки: {await repo.new_users_since(session, naive - timedelta(days=1))}, "
                 f"за неделю: {await repo.new_users_since(session, naive - timedelta(days=7))}")
    active = [await repo.active_since(session, naive - timedelta(days=d)) for d in (1, 7, 30)]
    lines.append(f"Активных за сутки: {active[0]}, за 7 дней: {active[1]}, за 30 дней: {active[2]}")
    lines.append(f"Со сводкой: {_pct(counts['daily'], total)}")
    people, kinds = await repo.alert_kinds(session)
    groups: dict[str, int] = {}
    for kind, n in kinds:
        group = "best" if kind.startswith("best_") else kind if kind in KIND_GROUPS else "rates"
        groups[group] = groups.get(group, 0) + n
    detail = ", ".join(f"{KIND_GROUPS.get(g, 'курсы банков')} {n}" for g, n in sorted(groups.items(), key=lambda x: -x[1]))
    lines.append(f"С уведомлениями: {_pct(people, total)}; уведомлений {counts['alerts']}" + (f" ({detail})" if detail else ""))
    langs = await repo.grouped(session, User.lang)
    lines.append("Языки: " + ", ".join(f"{lang or 'не выбран'} {n}" for lang, n in langs))
    favs = [(v, n) for v, n in await repo.grouped(session, User.fav_source) if v]
    if favs:
        names = []
        for v, n in favs[:5]:
            try:
                names.append(f"{Source(v).title} {n}")
            except ValueError:
                names.append(f"{v} {n}")
        lines.append("Любимые банки: " + ", ".join(names))
    if usage is not None and usage.counts:
        lines += ["", f"<b>Популярное</b> с запуска ({usage.since.astimezone(KYIV):%d.%m %H:%M}):"]
        merged: dict[str, int] = {}
        for key, n in usage.counts.items():
            name = _usage_name(key)
            merged[name] = merged.get(name, 0) + n
        for name, n in sorted(merged.items(), key=lambda x: -x[1])[:10]:
            lines.append(f"• {escape(name)}: {n}")
    lines += ["", "<i>Активность считается с точностью до часа, с момента обновления бота.</i>"]
    return "\n".join(lines)


async def cmd_stats(message: Message, access: AccessControl, session: AsyncSession, usage=None) -> None:
    if not access.is_admin(message.from_user.id):
        return
    if message.chat.type != "private":
        await message.answer("Статистику показываю только в личном чате с ботом.")
        return
    await message.answer(await stats_text(session, usage, datetime.now(timezone.utc)))


def get_router() -> Router:
    router = Router()
    router.message.register(cmd_status, Command("status"))
    router.message.register(cmd_stats, Command("stats"))
    return router
