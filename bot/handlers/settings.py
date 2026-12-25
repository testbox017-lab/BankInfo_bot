import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Any

from aiogram import BaseMiddleware, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message, TelegramObject
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession

from .. import asset_alerts, best_alerts, digest_prefs, input_state, quiet
from ..access import AccessControl
from ..alert_labels import alert_label as _alert_label
from ..constants import ERROR_TEXT, KYIV
from ..db import repo
from ..db.models import User
from ..formatting import ccy_name, rate_str
from ..i18n import _, get_lang, set_lang
from ..keyboards import (
    AssetAlert,
    BestAlert,
    Nav,
    Settings,
    alert_ccy_menu,
    alert_custom_menu,
    alert_kind_menu,
    alert_side_menu,
    alert_threshold_menu,
    alerts_menu,
    asset_code_menu,
    asset_custom_menu,
    asset_threshold_menu,
    best_ccy_menu,
    best_side_menu,
    best_threshold_menu,
    daily_menu,
    lang_menu,
    main_menu,
    parse_spec,
    quiet_menu,
    settings_menu,
)
from ..middlewares import FORGOTTEN
from ..notifications import side_word
from ..quick import parse_query
from ..services.provider import DataProvider
from ..services.sources import Source
from ..thresholds import parse_threshold
from .common import edit

log = logging.getLogger(__name__)


class AlertLimit(BaseMiddleware):
    """Уведомлений уже repo.MAX_ALERTS: объясняем, что сделать, вместо «ошибка в боте»."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        try:
            return await handler(event, data)
        except repo.TooManyAlerts:
            text = _("Уведомлений уже {count}, больше нельзя. Удалите ненужные в списке уведомлений.").format(
                count=repo.MAX_ALERTS)
            if isinstance(event, CallbackQuery):
                await event.answer(text, show_alert=True)
            elif isinstance(event, Message):
                await data["state"].clear()  # иначе следующее сообщение снова читалось бы как порог
                await event.answer(text)
            return None


async def _settings_text(session: AsyncSession, user_id: int) -> str:
    user = await repo.get_user(session, user_id)
    alerts = await repo.list_alerts(session, user_id)
    daily = _("в {time}").format(time=f"{user.daily_time:%H:%M}") if user and user.daily_time else _("выключена")
    return (
        _("<b>Рассылка и уведомления</b>") + "\n\n"
        + _("🕘 Ежедневная сводка: {daily}").format(daily=daily) + "\n"
        + _("🔔 Уведомлений о курсе: {count}").format(count=len(alerts)) + "\n"
        + _("🌙 Тихие часы: {hours}").format(hours=quiet.title(user.quiet_from, user.quiet_to) if user else quiet.title(None, None)) + "\n"
        + _("🌐 Язык: Русский")
    )


async def _alerts_view(session: AsyncSession, user_id: int, prefix: str = ""):
    alerts = await repo.list_alerts(session, user_id)
    if alerts:
        lines = [_alert_label(a) for a in alerts]
        body = (_("«±%»: пришлю сообщение при каждом изменении курса на столько процентов.\n"
                  "«≥» и «≤»: пришлю один раз, когда курс дойдёт до порога.\n"
                  "Нажмите на уведомление, чтобы удалить его.")
                + "\n\n" + "\n".join(f"• {line}" for line in lines))
    else:
        body = _("Уведомлений пока нет. Добавьте первое: выберите банк, валюту и порог.")
    kb = alerts_menu([(a.id, _alert_label(a)) for a in alerts])
    return prefix + _("<b>Уведомления о курсе</b>") + "\n\n" + body, kb


async def _alerts_screen(call: CallbackQuery, session: AsyncSession, prefix: str = "") -> None:
    await edit(call, *await _alerts_view(session, call.from_user.id, prefix))


async def cmd_settings(message: Message, session: AsyncSession, access: AccessControl) -> None:
    """/start settings (ссылка из группы) и /settings: экран настроек новым сообщением."""
    await message.answer(await _settings_text(session, message.from_user.id),
                         reply_markup=settings_menu(access.is_admin(message.from_user.id)))


async def cb_open(call: CallbackQuery, session: AsyncSession, access: AccessControl) -> None:
    await edit(call, await _settings_text(session, call.from_user.id), settings_menu(access.is_admin(call.from_user.id)))


def _next_digest(user: User | None, now: datetime) -> str:
    """«Следующая: завтра в 20:00»: после смены времени видно, придёт ли сводка ещё сегодня."""
    day = repo.next_daily(user, now) if user else None
    if user is None or day is None or user.daily_time is None:
        return ""
    today = now.date()
    when = _("сегодня") if day == today else _("завтра") if day == today + timedelta(days=1) else f"{day:%d.%m}"
    return _("Следующая: {day} в {time}").format(day=when, time=f"{user.daily_time:%H:%M}") + "\n"


async def _daily_screen(call: CallbackQuery, session: AsyncSession, prefix: str = "") -> None:
    user = await repo.get_user(session, call.from_user.id)
    sources = digest_prefs.sources_of(user.digest_sources if user else None)
    ccys = digest_prefs.ccys_of(user.digest_ccys if user else None)
    weekdays = bool(user and user.digest_weekdays)
    when = _("в {time}").format(time=f"{user.daily_time:%H:%M}") if user and user.daily_time else _("выключена")
    days = _("по будням") if weekdays else _("каждый день")
    text = (
        prefix + _("<b>Ежедневная сводка</b>: {when}, {days}").format(when=when, days=days) + "\n"
        + _next_digest(user, datetime.now(KYIV))
        + _("В сводке: {what}").format(what=", ".join(_(digest_prefs.SOURCE_TITLES[k]) for k in sources)) + "\n"
        + _("Валюты: {ccys}").format(ccys=", ".join(ccys)) + "\n\n"
        + _("Время (киевское) выбирается в первых рядах кнопок, ниже можно убрать лишнее из сводки.")
    )
    await edit(call, text, daily_menu(sources, ccys, weekdays))


async def cb_daily(call: CallbackQuery, session: AsyncSession) -> None:
    await _daily_screen(call, session)


async def cb_daily_set(call: CallbackQuery, callback_data: Settings, session: AsyncSession) -> None:
    raw = callback_data.value or "off"  # формат проверен в Settings: "off" или "HHMM"
    value = None if raw == "off" else time(int(raw[:2]), int(raw[2:]))
    await repo.set_daily_time(session, call.from_user.id, value, datetime.now(KYIV))
    await _daily_screen(call, session, _("✅ Сохранено.") + "\n\n")


async def cb_digest_toggle(call: CallbackQuery, callback_data: Settings, session: AsyncSession) -> None:
    user = await repo.get_user(session, call.from_user.id)
    if user is None:
        await call.answer()
        return
    item = callback_data.value or ""
    if callback_data.action == "dg_wd":
        await repo.update_digest(session, user.id, digest_weekdays=not user.digest_weekdays)
    else:
        is_src = callback_data.action == "dg_src"
        allowed = digest_prefs.SOURCE_KEYS if is_src else digest_prefs.CCY_OPTIONS
        default = digest_prefs.DEFAULT_SOURCES if is_src else digest_prefs.DEFAULT_CCYS
        current = digest_prefs.sources_of(user.digest_sources) if is_src else digest_prefs.ccys_of(user.digest_ccys)
        new = digest_prefs.toggle(current, item, allowed)
        if new is None:
            await call.answer(_("Хотя бы один пункт должен остаться."), show_alert=True)
            return
        field = "digest_sources" if is_src else "digest_ccys"
        await repo.update_digest(session, user.id, **{field: digest_prefs.dump(new, default)})
    await _daily_screen(call, session)


async def cb_alerts(call: CallbackQuery, session: AsyncSession) -> None:
    await _alerts_screen(call, session)


async def cb_alert_del(call: CallbackQuery, callback_data: Settings, session: AsyncSession) -> None:
    await repo.delete_alert(session, call.from_user.id, int(callback_data.value or 0))
    await _alerts_screen(call, session, _("Уведомление удалено.") + "\n\n")


async def cb_alert_new(call: CallbackQuery) -> None:
    await edit(call, _("Курс какого банка отслеживать?"), alert_kind_menu())


async def cb_alert_kind(call: CallbackQuery, callback_data: Settings, provider: DataProvider) -> None:
    kind = Source(callback_data.value)
    try:
        currencies = [r.ccy for r in await provider.rates(kind)]
    except Exception:
        log.exception("Не удалось получить список валют")
        await call.answer(_(ERROR_TEXT), show_alert=True)
        return
    await edit(call, _("Какую валюту отслеживать ({bank})?").format(bank=kind.title), alert_ccy_menu(kind, currencies))


async def cb_alert_ccy(call: CallbackQuery, callback_data: Settings, provider: DataProvider) -> None:
    kind_raw, ccy = (callback_data.value or "").split("|")
    kind = Source(kind_raw)
    if kind is Source.NBU:  # у НБУ один курс, выбирать нечего
        await _threshold_screen(call, provider, kind, ccy, "sale")
        return
    await edit(call, _("Какой курс {ccy} ({bank}) отслеживать?").format(ccy=ccy_name(ccy), bank=kind.title),
               alert_side_menu(kind, ccy))


async def cb_alert_side(call: CallbackQuery, callback_data: Settings, provider: DataProvider) -> None:
    kind_raw, ccy, side = (callback_data.value or "").split("|")
    await _threshold_screen(call, provider, Source(kind_raw), ccy, side)


async def _current(call: CallbackQuery, provider: DataProvider, kind: Source, ccy: str, side: str) -> Decimal | None:
    try:
        rates = {r.ccy: r for r in await provider.rates(kind)}
    except Exception:
        log.exception("Не удалось получить курс для уведомления")
        await call.answer(_(ERROR_TEXT), show_alert=True)
        return None
    if ccy not in rates:
        await call.answer(_("Банк больше не отдаёт курс этой валюты."), show_alert=True)
        return None
    return rates[ccy].buy if side == "buy" else rates[ccy].sale


async def _threshold_screen(call: CallbackQuery, provider: DataProvider, kind: Source, ccy: str, side: str) -> None:
    rate = await _current(call, provider, kind, ccy, side)
    if rate is None:
        return
    what = side_word(kind, side)
    text = (_("{ccy}, {bank}: {what} сейчас <b>{rate}</b> UAH.").format(
                ccy=ccy_name(ccy), bank=kind.title, what=what, rate=rate_str(rate)) + "\n\n"
            + _("«±%»: сообщать о каждом изменении на столько процентов.\n"
                "«≥» / «≤»: сообщить один раз, когда курс дойдёт до порога."))
    await edit(call, text, alert_threshold_menu(kind, ccy, side, rate))


async def cb_alert_thr(
    call: CallbackQuery, callback_data: Settings, session: AsyncSession, provider: DataProvider
) -> None:
    kind_raw, ccy, side, spec = (callback_data.value or "").split("|")
    kind = Source(kind_raw)
    parsed = parse_spec(spec)
    if parsed is None:  # проверено в Settings, сюда не попадём
        return
    mode, value = parsed
    current = await _current(call, provider, kind, ccy, side)
    if current is None:
        return
    what = side_word(kind, side)
    if mode == "pct":
        await repo.upsert_alert(session, call.from_user.id, kind.value, ccy, value, current, side=side)
        done = _("сообщу, когда {what} {ccy} ({bank}) отойдёт от {rate} на {pct}%.").format(
            what=what, ccy=ccy_name(ccy), bank=kind.title, rate=rate_str(current), pct=_n(value))
    else:
        if (mode == "above" and current >= value) or (mode == "below" and current <= value):
            msg = (_("Курс уже выше {rate}, выберите другой порог.") if mode == "above"
                   else _("Курс уже ниже {rate}, выберите другой порог."))
            await call.answer(msg.format(rate=rate_str(value)), show_alert=True)
            return
        await repo.upsert_alert(session, call.from_user.id, kind.value, ccy, None, current,
                                side=side, mode=mode, target=value)
        where = _("поднимется до") if mode == "above" else _("опустится до")
        done = _("сообщу один раз, когда {what} {ccy} ({bank}) {where} {rate}.").format(
            what=what, ccy=ccy_name(ccy), bank=kind.title, where=where, rate=rate_str(value))
    await _alerts_screen(call, session, _("✅ Готово: {done}").format(done=done) + "\n\n")


class AlertInput(StatesGroup):
    threshold = State()


async def cb_alert_custom(call: CallbackQuery, callback_data: Settings, provider: DataProvider, state: FSMContext) -> None:
    kind_raw, ccy, side = (callback_data.value or "").split("|")
    kind = Source(kind_raw)
    rate = await _current(call, provider, kind, ccy, side)
    if rate is None:
        return
    await state.set_state(AlertInput.threshold)
    await state.set_data(input_state.stamp({"kind": kind.value, "ccy": ccy, "side": side}))
    text = (_("{ccy}, {bank}: {what} сейчас <b>{rate}</b> UAH.").format(
                ccy=ccy_name(ccy), bank=kind.title, what=side_word(kind, side), rate=rate_str(rate)) + "\n\n"
            + _("Напишите порог сообщением:\n"
                "• число, например <code>{example}</code>: сообщу один раз, когда курс дойдёт до него;\n"
                "• процент, например <code>1.5%</code>: буду сообщать о каждом изменении на столько.").format(
                example=rate_str(rate)))
    await edit(call, text, alert_custom_menu(kind, ccy, side))


async def msg_alert_threshold(message: Message, session: AsyncSession, provider: DataProvider, state: FSMContext) -> None:
    data = await state.get_data()
    # Бросил ввод порога и пишет о другом («100 usd») или вернулся спустя время: отвечаем как обычно
    await input_state.leave_if_stale(state, data, other_intent=parse_query(message.text or "") is not None)
    if "asset" in data:
        await _msg_asset_threshold(message, session, provider, state, data)
        return
    kind, ccy, side = Source(data["kind"]), data["ccy"], data["side"]
    parsed = parse_threshold(message.text or "")
    if parsed is None:
        await message.answer(_("Не понял порог. Напишите число, например <code>41.85</code>, или процент, "
                               "например <code>1.5%</code> (не больше 50%)."), reply_markup=alert_custom_menu(kind, ccy, side))
        return
    try:
        rates = {r.ccy: r for r in await provider.rates(kind)}
    except Exception:
        log.exception("Не удалось получить курс для уведомления")
        await message.answer(_(ERROR_TEXT))
        return
    if ccy not in rates:
        await state.clear()
        await message.answer(_("Банк больше не отдаёт курс этой валюты."))
        return
    current = rates[ccy].buy if side == "buy" else rates[ccy].sale
    what = side_word(kind, side)
    mode, value = parsed
    if mode == "pct":
        await repo.upsert_alert(session, message.from_user.id, kind.value, ccy, value, current, side=side)
        done = _("сообщу, когда {what} {ccy} ({bank}) отойдёт от {rate} на {pct}%.").format(
            what=what, ccy=ccy_name(ccy), bank=kind.title, rate=rate_str(current), pct=_n(value))
    else:
        if value == current:
            await message.answer(_("Курс уже {rate}, напишите другой порог.").format(rate=rate_str(value)))
            return
        mode = "above" if value > current else "below"
        await repo.upsert_alert(session, message.from_user.id, kind.value, ccy, None, current,
                                side=side, mode=mode, target=value)
        where = _("поднимется до") if mode == "above" else _("опустится до")
        done = _("сообщу один раз, когда {what} {ccy} ({bank}) {where} {rate}.").format(
            what=what, ccy=ccy_name(ccy), bank=kind.title, where=where, rate=rate_str(value))
    await state.clear()
    text, kb = await _alerts_view(session, message.from_user.id, _("✅ Готово: {done}").format(done=done) + "\n\n")
    await message.answer(text, reply_markup=kb)


async def _asset_value(call: CallbackQuery, provider: DataProvider, kind: str, code: str) -> Decimal | None:
    try:
        values = await asset_alerts.current(provider, kind)
    except Exception:
        log.exception("Не удалось получить цены для уведомления (%s)", kind)
        await call.answer(_(ERROR_TEXT), show_alert=True)
        return None
    if code not in values:
        await call.answer(_("Сейчас нет цены {code}, попробуйте позже.").format(code=code), show_alert=True)
        return None
    return values[code]


async def save_asset_alert(session: AsyncSession, user_id: int, kind: str, code: str, mode: str, value: Decimal,
                           current: Decimal) -> str | None:
    """Сохраняет уведомление о цене; возвращает текст «сообщу…» или None, если порог уже пройден."""
    what = asset_alerts.code_title(kind, code)
    unit = asset_alerts.unit(kind)
    if mode == "pct":
        await repo.upsert_alert(session, user_id, kind, code, value, current)
        return _("сообщу, когда {what} отойдёт от {price} {unit} на {pct}%.").format(
            what=what, price=rate_str(current), unit=unit, pct=_n(value))
    if (mode == "above" and current >= value) or (mode == "below" and current <= value):
        return None
    await repo.upsert_alert(session, user_id, kind, code, None, current, mode=mode, target=value)
    where = _("поднимется до") if mode == "above" else _("опустится до")
    return _("сообщу один раз, когда {what} {where} {price} {unit}.").format(
        what=what, where=where, price=rate_str(value), unit=unit)


async def cb_asset(call: CallbackQuery, callback_data: AssetAlert, session: AsyncSession, provider: DataProvider,
                   state: FSMContext) -> None:
    """Уведомление о цене металла НБУ или криптовалюты."""
    d = callback_data
    if d.step == "code":
        await edit(call, _("Цену чего отслеживать ({kind})?").format(kind=asset_alerts.kind_title(d.kind)),
                   asset_code_menu(d.kind))
        return
    assert d.code is not None
    value = await _asset_value(call, provider, d.kind, d.code)
    if value is None:
        return
    what, unit = asset_alerts.code_title(d.kind, d.code), asset_alerts.unit(d.kind)
    head = _("{what}: сейчас <b>{price}</b> {unit}.").format(what=what, price=rate_str(value), unit=unit)
    if d.step == "thr":
        await edit(call, head + "\n\n" + _("«±%»: сообщать о каждом изменении на столько процентов.\n"
                                            "«≥» / «≤»: сообщить один раз, когда курс дойдёт до порога."),
                   asset_threshold_menu(d.kind, d.code, value))
        return
    if d.step == "custom":
        await state.set_state(AlertInput.threshold)
        await state.set_data(input_state.stamp({"asset": d.kind, "code": d.code}))
        await edit(call, head + "\n\n" + _("Напишите порог сообщением:\n"
                   "• число, например <code>{example}</code>: сообщу один раз, когда курс дойдёт до него;\n"
                   "• процент, например <code>1.5%</code>: буду сообщать о каждом изменении на столько.").format(
                       example=_n(value.quantize(Decimal("0.01")))), asset_custom_menu(d.kind, d.code))
        return
    parsed = parse_spec(d.spec or "")
    if parsed is None:  # проверено в AssetAlert
        return
    mode, target = parsed
    done = await save_asset_alert(session, call.from_user.id, d.kind, d.code, mode, target, value)
    if done is None:
        await call.answer(_("Цена уже {price}, выберите другой порог.").format(price=rate_str(value)), show_alert=True)
        return
    await _alerts_screen(call, session, _("✅ Готово: {done}").format(done=done) + "\n\n")


async def _msg_asset_threshold(message: Message, session: AsyncSession, provider: DataProvider, state: FSMContext,
                               data: dict) -> None:
    kind, code = asset_alerts.as_kind(data["asset"]), data["code"]
    parsed = parse_threshold(message.text or "")
    if parsed is None:
        await message.answer(_("Не понял порог. Напишите число, например <code>41.85</code>, или процент, "
                               "например <code>1.5%</code> (не больше 50%)."), reply_markup=asset_custom_menu(kind, code))
        return
    try:
        current = (await asset_alerts.current(provider, kind)).get(code)
    except Exception:
        log.exception("Не удалось получить цены для уведомления (%s)", kind)
        current = None
    if current is None:
        await message.answer(_(ERROR_TEXT))
        return
    mode, value = parsed
    if mode == "level":
        if value == current:
            await message.answer(_("Курс уже {rate}, напишите другой порог.").format(rate=rate_str(value)))
            return
        mode = "above" if value > current else "below"
    done = await save_asset_alert(session, message.from_user.id, kind, code, mode, value, current)
    await state.clear()
    text, kb = await _alerts_view(session, message.from_user.id, _("✅ Готово: {done}").format(done=done) + "\n\n")
    await message.answer(text, reply_markup=kb)


async def cb_best(call: CallbackQuery, callback_data: BestAlert, session: AsyncSession, provider: DataProvider) -> None:
    """Уведомление о лучшем курсе среди всех банков."""
    d = callback_data
    kind_title = best_alerts.kind_title(d.kind)
    if d.step == "ccy":
        await edit(call, _("⭐ Лучший курс среди всех банков ({kind}). Какая валюта?").format(kind=kind_title),
                   best_ccy_menu(d.kind))
        return
    assert d.ccy is not None
    if d.step == "side":
        await edit(call, _("⭐ {ccy}, {kind}: о чём сообщить?").format(ccy=ccy_name(d.ccy), kind=kind_title),
                   best_side_menu(d.kind, d.ccy))
        return
    assert d.side is not None
    try:
        rates = await best_alerts.best_rates(provider, d.kind, [d.ccy], datetime.now(KYIV))
    except Exception:
        log.exception("Не удалось получить лучшие курсы")
        await call.answer(_(ERROR_TEXT), show_alert=True)
        return
    best = rates.get((d.ccy, d.side))
    if best is None:
        await call.answer(_("Сейчас ни один банк не вернул свежий курс этой валюты, попробуйте позже."), show_alert=True)
        return
    buying = d.side == "sale"
    if d.step == "thr":
        text = (_("⭐ {ccy}, {kind}: сейчас купить дешевле всего можно за <b>{rate}</b> UAH ({where}).") if buying
                else _("⭐ {ccy}, {kind}: сейчас продать дороже всего можно за <b>{rate}</b> UAH ({where}).")).format(
            ccy=ccy_name(d.ccy), kind=kind_title, rate=rate_str(best.value), where=best.where)
        text += "\n\n" + (
            _("Выберите порог: сообщу один раз, когда хоть в одном банке курс станет таким или ниже.") if buying
            else _("Выберите порог: сообщу один раз, когда хоть в одном банке курс станет таким или выше."))
        await edit(call, text, best_threshold_menu(d.kind, d.ccy, d.side, best.value))
        return
    target = Decimal(d.target or "0")
    mode = best_alerts.MODE_FOR_SIDE[d.side]
    if (buying and best.value <= target) or (not buying and best.value >= target):
        await call.answer(_("Лучший курс уже {rate}, выберите другой порог.").format(rate=rate_str(best.value)),
                          show_alert=True)
        return
    await repo.upsert_alert(session, call.from_user.id, d.kind, d.ccy, None, best.value,
                            side=d.side, mode=mode, target=target)
    verb = _("купить") if buying else _("продать")
    sign = "≤" if buying else "≥"
    done = _("✅ Готово: сообщу, когда {verb} {ccy} ({kind}) можно будет по курсу {sign} {rate} хоть в одном банке.")
    await _alerts_screen(call, session, done.format(verb=verb, ccy=d.ccy, kind=kind_title, sign=sign,
                                                    rate=rate_str(target)) + "\n\n")


async def cb_group_redirect(call: CallbackQuery, bot_username: str | None = None) -> None:
    """Настройки личные: в группе их видели бы все, а чужое меню перерисовывалось бы под нажавшего.
    Отправляем в личный чат с ботом, там /start settings сразу откроет настройки."""
    if bot_username:
        await call.answer(url=f"https://t.me/{bot_username}?start=settings")
    else:
        await call.answer(_("Настройки открываются в личном чате с ботом."), show_alert=True)


def in_group(call: CallbackQuery) -> bool:
    return call.message is not None and call.message.chat.type != "private"


async def cmd_stop(message: Message, session: AsyncSession) -> None:
    had_daily, alerts = await repo.stop_user(session, message.from_user.id)
    if not had_daily and not alerts:
        await message.answer(_("Сводка и уведомления и так выключены. Включить: /settings"))
        return
    await message.answer(
        _("🔕 Готово: ежедневная сводка выключена, уведомлений удалено: {count}.").format(count=alerts) + "\n"
        + _("Курсы и меню по-прежнему доступны: /menu. Включить снова: /settings"))


async def cmd_deleteme(message: Message) -> None:
    kb = InlineKeyboardBuilder()
    kb.button(text=_("🗑 Да, удалить мои данные"), callback_data=Settings(action="delete_me"))
    kb.button(text=_("Отмена"), callback_data=Nav(screen="menu"))
    kb.adjust(1)
    await message.answer(
        _("Удалить ваши данные из бота? Удалятся настройки сводки, язык, любимый банк и все уведомления.\n"
          "Курсы смотреть можно будет и дальше, но бот снова запомнит вас, когда вы ему напишете."),
        reply_markup=kb.as_markup())


async def cb_delete_me(call: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    await repo.delete_user(session, call.from_user.id)
    FORGOTTEN.add(call.from_user.id)
    await state.clear()
    await edit(call, _("🗑 Ваши данные удалены."), main_menu())


async def _quiet_screen(call: CallbackQuery, session: AsyncSession, prefix: str = "") -> None:
    user = await repo.get_user(session, call.from_user.id)
    start, end = (user.quiet_from, user.quiet_to) if user else (None, None)
    text = (prefix + _("<b>🌙 Тихие часы</b>: {hours}").format(hours=quiet.title(start, end)) + "\n\n"
            + _("В это время (по Киеву) уведомления о курсе не приходят. Разовое уведомление, которое "
                "сработает ночью, придёт утром, когда тихие часы закончатся. Ежедневная сводка приходит "
                "в своё время, как и раньше."))
    await edit(call, text, quiet_menu(start, end))


async def cb_quiet(call: CallbackQuery, session: AsyncSession) -> None:
    await _quiet_screen(call, session)


async def cb_quiet_set(call: CallbackQuery, callback_data: Settings, session: AsyncSession) -> None:
    hours = None if callback_data.value == "off" else quiet.parse(callback_data.value or "")
    await repo.set_quiet(session, call.from_user.id, *(hours or (None, None)))
    await _quiet_screen(call, session, _("✅ Сохранено.") + "\n\n")


LANG_PROMPT = "🌐 Выберите язык / Оберіть мову:"


async def cb_lang(call: CallbackQuery) -> None:
    await edit(call, LANG_PROMPT, lang_menu(get_lang()))


async def cmd_language(message: Message) -> None:
    await message.answer(LANG_PROMPT, reply_markup=lang_menu(get_lang(), back=False))


async def cb_lang_set(call: CallbackQuery, callback_data: Settings, session: AsyncSession, access: AccessControl) -> None:
    lang = callback_data.value or "ru"  # проверено в Settings: ru или uk
    await repo.set_user_lang(session, call.from_user.id, lang)
    set_lang(lang)  # этот ответ уже на новом языке
    text = _("✅ Язык интерфейса: русский.") + "\n\n" + await _settings_text(session, call.from_user.id)
    await edit(call, text, settings_menu(access.is_admin(call.from_user.id)))


def _n(v: Decimal) -> str:
    return format(v.normalize(), "f")


def get_router() -> Router:
    router = Router()
    router.callback_query.middleware(AlertLimit())
    router.message.middleware(AlertLimit())
    router.callback_query.register(cb_group_redirect, Settings.filter(), in_group)
    router.callback_query.register(cb_group_redirect, BestAlert.filter(), in_group)
    router.callback_query.register(cb_group_redirect, AssetAlert.filter(), in_group)
    router.callback_query.register(cb_open, Settings.filter(F.action == "open"))
    router.callback_query.register(cb_daily, Settings.filter(F.action == "daily"))
    router.callback_query.register(cb_daily_set, Settings.filter(F.action == "daily_set"))
    router.callback_query.register(cb_digest_toggle, Settings.filter(F.action.in_({"dg_src", "dg_ccy", "dg_wd"})))
    router.callback_query.register(cb_alerts, Settings.filter(F.action == "alerts"))
    router.callback_query.register(cb_alert_del, Settings.filter(F.action == "alert_del"))
    router.callback_query.register(cb_alert_new, Settings.filter(F.action == "alert_new"))
    router.callback_query.register(cb_alert_kind, Settings.filter(F.action == "alert_kind"))
    router.callback_query.register(cb_alert_ccy, Settings.filter(F.action == "alert_ccy"))
    router.callback_query.register(cb_alert_side, Settings.filter(F.action == "alert_side"))
    router.callback_query.register(cb_alert_thr, Settings.filter(F.action == "alert_thr"))
    router.callback_query.register(cb_alert_custom, Settings.filter(F.action == "alert_custom"))
    router.message.register(msg_alert_threshold, AlertInput.threshold, F.chat.type == "private",
                            F.text & ~F.text.startswith("/"))
    router.callback_query.register(cb_best, BestAlert.filter())
    router.callback_query.register(cb_asset, AssetAlert.filter())
    router.callback_query.register(cb_quiet, Settings.filter(F.action == "quiet"))
    router.callback_query.register(cb_quiet_set, Settings.filter(F.action == "quiet_set"))
    router.callback_query.register(cb_lang, Settings.filter(F.action == "lang"))
    router.callback_query.register(cb_lang_set, Settings.filter(F.action == "lang_set"))
    router.message.register(cmd_settings, Command("settings"), F.chat.type == "private")
    router.callback_query.register(cb_delete_me, Settings.filter(F.action == "delete_me"))
    router.message.register(cmd_stop, Command("stop"), F.chat.type == "private")
    router.message.register(cmd_deleteme, Command("deleteme"), F.chat.type == "private")
    router.message.register(cmd_language, Command("language"))
    router.message.register(cmd_language, Command("lang"))
    return router
