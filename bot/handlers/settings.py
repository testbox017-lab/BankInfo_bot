import logging
from datetime import datetime, time
from decimal import Decimal

from aiogram import F, Router
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from ..access import AccessControl
from ..constants import ERROR_TEXT, KYIV
from ..db import repo
from ..formatting import ccy_name, rate_str
from ..keyboards import (
    Settings,
    alert_ccy_menu,
    alert_kind_menu,
    alert_threshold_menu,
    alerts_menu,
    daily_menu,
    settings_menu,
)
from ..services.provider import DataProvider
from ..services.sources import Source
from .common import edit

log = logging.getLogger(__name__)


def _alert_label(kind: str, ccy: str, pct: Decimal) -> str:
    return f"{ccy_name(ccy)}, {Source(kind).title}, ±{pct.normalize():f}%"


async def _settings_text(session: AsyncSession, user_id: int) -> str:
    user = await repo.get_user(session, user_id)
    alerts = await repo.list_alerts(session, user_id)
    daily = f"в {user.daily_time:%H:%M}" if user and user.daily_time else "выключена"
    return (
        "<b>Рассылка и уведомления</b>\n\n"
        f"🕘 Ежедневная сводка: {daily}\n"
        f"🔔 Уведомлений о курсе: {len(alerts)}"
    )


async def _alerts_screen(call: CallbackQuery, session: AsyncSession, prefix: str = "") -> None:
    alerts = await repo.list_alerts(session, call.from_user.id)
    if alerts:
        lines = [_alert_label(a.kind, a.ccy, a.threshold_pct) for a in alerts]
        body = "Пришлю сообщение, когда курс продажи (у НБУ официальный курс) изменится на заданный процент. Нажмите на уведомление, чтобы удалить его.\n\n" + "\n".join(f"• {line}" for line in lines)
    else:
        body = "Уведомлений пока нет. Добавьте первое: выберите банк, валюту и порог в процентах."
    kb = alerts_menu([(a.id, _alert_label(a.kind, a.ccy, a.threshold_pct)) for a in alerts])
    await edit(call, prefix + "<b>Уведомления о курсе</b>\n\n" + body, kb)


async def cb_open(call: CallbackQuery, session: AsyncSession, access: AccessControl) -> None:
    await edit(call, await _settings_text(session, call.from_user.id), settings_menu(access.is_admin(call.from_user.id)))


async def cb_daily(call: CallbackQuery) -> None:
    await edit(call, "Во сколько присылать ежедневную сводку (время киевское)?", daily_menu())


async def cb_daily_set(call: CallbackQuery, callback_data: Settings, session: AsyncSession, access: AccessControl) -> None:
    raw = callback_data.value or "off"  # формат проверен в Settings: "off" или "HHMM"
    value = None if raw == "off" else time(int(raw[:2]), int(raw[2:]))
    await repo.set_daily_time(session, call.from_user.id, value, datetime.now(KYIV))
    await edit(call, await _settings_text(session, call.from_user.id), settings_menu(access.is_admin(call.from_user.id)))


async def cb_alerts(call: CallbackQuery, session: AsyncSession) -> None:
    await _alerts_screen(call, session)


async def cb_alert_del(call: CallbackQuery, callback_data: Settings, session: AsyncSession) -> None:
    await repo.delete_alert(session, call.from_user.id, int(callback_data.value or 0))
    await _alerts_screen(call, session, "Уведомление удалено.\n\n")


async def cb_alert_new(call: CallbackQuery) -> None:
    await edit(call, "Курс какого банка отслеживать?", alert_kind_menu())


async def cb_alert_kind(call: CallbackQuery, callback_data: Settings, provider: DataProvider) -> None:
    kind = Source(callback_data.value)
    try:
        currencies = [r.ccy for r in await provider.rates(kind)]
    except Exception:
        log.exception("Не удалось получить список валют")
        await call.answer(ERROR_TEXT, show_alert=True)
        return
    await edit(call, f"Какую валюту отслеживать ({kind.title})?", alert_ccy_menu(kind, currencies))


async def cb_alert_ccy(call: CallbackQuery, callback_data: Settings) -> None:
    kind, ccy = (callback_data.value or "").split("|")
    await edit(call, f"При каком изменении курса {ccy_name(ccy)} присылать уведомление?",
               alert_threshold_menu(Source(kind), ccy))


async def cb_alert_thr(
    call: CallbackQuery, callback_data: Settings, session: AsyncSession, provider: DataProvider
) -> None:
    kind_raw, ccy, pct_raw = (callback_data.value or "").split("|")
    kind = Source(kind_raw)
    try:
        rates = {r.ccy: r for r in await provider.rates(kind)}
    except Exception:
        log.exception("Не удалось получить курс для уведомления")
        await call.answer(ERROR_TEXT, show_alert=True)
        return
    if ccy not in rates:
        await call.answer("Банк больше не отдаёт курс этой валюты.", show_alert=True)
        return
    baseline = rates[ccy].sale
    await repo.upsert_alert(session, call.from_user.id, kind.value, ccy, Decimal(pct_raw), baseline)
    await _alerts_screen(
        call, session,
        f"✅ Готово: сообщу, когда курс {ccy_name(ccy)} ({kind.title}) отойдёт от {rate_str(baseline)} на {pct_raw}%.\n\n",
    )


def get_router() -> Router:
    router = Router()
    router.callback_query.register(cb_open, Settings.filter(F.action == "open"))
    router.callback_query.register(cb_daily, Settings.filter(F.action == "daily"))
    router.callback_query.register(cb_daily_set, Settings.filter(F.action == "daily_set"))
    router.callback_query.register(cb_alerts, Settings.filter(F.action == "alerts"))
    router.callback_query.register(cb_alert_del, Settings.filter(F.action == "alert_del"))
    router.callback_query.register(cb_alert_new, Settings.filter(F.action == "alert_new"))
    router.callback_query.register(cb_alert_kind, Settings.filter(F.action == "alert_kind"))
    router.callback_query.register(cb_alert_ccy, Settings.filter(F.action == "alert_ccy"))
    router.callback_query.register(cb_alert_thr, Settings.filter(F.action == "alert_thr"))
    return router
