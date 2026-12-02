import asyncio
import logging
from datetime import datetime, timezone

from aiogram import Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, CallbackQuery, InputMediaPhoto, Message
from sqlalchemy.ext.asyncio import AsyncSession

from .. import history
from ..chart_cache import ChartCache, Entry, chart_key
from ..charts import has_enough_points, render
from ..constants import ERROR_TEXT, KYIV
from ..formatting import ccy_name
from ..history import ChartData
from ..i18n import _, get_lang
from ..keyboards import MULTI_CHARTS, PERIOD_TITLES, Chart, chart_menu, multi_chart_menu
from ..services.provider import DataProvider
from ..services.sources import Source, kind_sources

log = logging.getLogger(__name__)
_render_lock = asyncio.Lock()  # pyplot не потокобезопасен


CACHE = ChartCache()


async def build_chart(
    provider: DataProvider, session: AsyncSession, source: Source, ccy: str, days: int
) -> tuple[Entry | None, str]:
    """Картинка графика (из кэша или свежая) и подпись; None, если данных пока нет (в подписи объяснение)."""
    now = datetime.now(timezone.utc)
    if source is Source.NBU:
        data = await history.nbu_chart_data(provider, ccy, days, now.astimezone(KYIV))
    else:
        data = await history.bank_chart_data(session, source, ccy, days, now)
    if not has_enough_points(data):
        since = (_("с {when}").format(when=f"{data.since.astimezone(KYIV):%d.%m.%Y %H:%M}") if data.since
                 else _("с ближайшей проверки"))
        return None, _(
            "По {bank} история курсов копится {since}, пока точек мало. "
            "Загляните позже, а за прошлые периоды есть график НБУ."
        ).format(bank=source.title, since=since)
    period = _(PERIOD_TITLES[days]).lower()
    title = f"{ccy}/UAH · {source.title} · {period}"
    caption = _("📈 {ccy} к гривне, {bank}, {period}").format(ccy=ccy_name(ccy), bank=source.title, period=period)
    key = chart_key(f"{get_lang()}|{title}", data)  # подписи на картинке зависят от языка
    entry = CACHE.get(key)
    if entry is None:
        async with _render_lock:
            png = await asyncio.to_thread(render, data, title, KYIV, _("UAH, построено {when}"))
        entry = CACHE.put(key, png)
    return entry, caption


async def build_multi_chart(session: AsyncSession, src: str, ccy: str, days: int) -> tuple[Entry | None, str]:
    """Продажа одной валюты во всех банках одного вида (наличные или карта)."""
    kind = MULTI_CHARTS[src]
    now = datetime.now(timezone.utc)
    data = await history.multi_chart_data(session, kind_sources(kind), ccy, days, now)
    data.series = [s for s in data.series if has_enough_points(ChartData([s], data.start, data.end))]
    if not data.series:
        return None, _("История курсов банков пока короткая, загляните позже. За прошлые периоды есть график НБУ.")
    kind_title = _("наличные") if kind == "cash" else _("карта / онлайн")
    period = _(PERIOD_TITLES[days]).lower()
    title = _("{ccy}/UAH · продажа, {kind} · {period}").format(ccy=ccy, kind=kind_title, period=period)
    caption = _("📊 {ccy}: курс продажи во всех банках ({kind}), {period}").format(
        ccy=ccy_name(ccy), kind=kind_title, period=period)
    key = chart_key(f"{get_lang()}|{title}", data)  # подписи на картинке зависят от языка
    entry = CACHE.get(key)
    if entry is None:
        async with _render_lock:
            png = await asyncio.to_thread(render, data, title, KYIV, _("UAH, построено {when}"))
        entry = CACHE.put(key, png)
    return entry, caption


def _media(entry: Entry) -> str | BufferedInputFile:
    return entry.file_id or BufferedInputFile(entry.png, filename="chart.png")


def _remember_file_id(entry: Entry, sent: object) -> None:
    """Telegram вернул сообщение с фото: запоминаем file_id, чтобы не загружать картинку снова."""
    photo = getattr(sent, "photo", None)
    if photo:
        entry.file_id = photo[-1].file_id


async def cb_chart(call: CallbackQuery, callback_data: Chart, provider: DataProvider, session: AsyncSession) -> None:
    d = callback_data
    if d.act == "close":
        try:
            await call.message.delete()
        except TelegramBadRequest:
            pass
        await call.answer()
        return
    try:
        if d.src in MULTI_CHARTS:
            ccy = d.ccy
            entry, caption = await build_multi_chart(session, d.src, ccy, d.days)
            kb = multi_chart_menu(d.src, ccy, d.days)
        else:
            source = Source(d.src)
            currencies = [r.ccy for r in await provider.rates(source)]
            ccy = d.ccy if d.ccy in currencies else (currencies[0] if currencies else d.ccy)
            entry, caption = await build_chart(provider, session, source, ccy, d.days)
            kb = chart_menu(source, ccy, d.days, currencies)
    except Exception:
        log.exception("Ошибка построения графика")
        await call.answer(_(ERROR_TEXT), show_alert=True)
        return
    if entry is None:
        await call.answer(caption, show_alert=True)
        return
    if d.act == "new":
        sent = await call.message.answer_photo(_media(entry), caption=caption, reply_markup=kb)
    else:
        try:
            sent = await call.message.edit_media(InputMediaPhoto(media=_media(entry), caption=caption), reply_markup=kb)
        except TelegramBadRequest as e:
            # Нажали уже выбранный период или валюту: картинка та же, Telegram отвечает «not modified»
            if "not modified" not in str(e):
                raise
            await call.answer()
            return
    _remember_file_id(entry, sent)
    await call.answer()


async def cmd_chart(message: Message, provider: DataProvider, session: AsyncSession) -> None:
    source, days = Source.NBU, 30
    try:
        currencies = [r.ccy for r in await provider.rates(source)]
        entry, caption = await build_chart(provider, session, source, "USD", days)
    except Exception:
        log.exception("Ошибка построения графика")
        await message.answer(_(ERROR_TEXT))
        return
    if entry is None:
        await message.answer(caption)
        return
    sent = await message.answer_photo(
        _media(entry), caption=caption, reply_markup=chart_menu(source, "USD", days, currencies),
    )
    _remember_file_id(entry, sent)


def get_router() -> Router:
    router = Router()
    router.message.register(cmd_chart, Command("chart"))
    router.callback_query.register(cb_chart, Chart.filter())
    return router
