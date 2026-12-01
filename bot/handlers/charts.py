import asyncio
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from aiogram import Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, CallbackQuery, InputMediaPhoto, Message
from sqlalchemy.ext.asyncio import AsyncSession

from .. import history
from ..charts import has_enough_points, render
from ..formatting import ccy_name
from ..keyboards import PERIOD_TITLES, Chart, chart_menu
from ..services.provider import DataProvider
from ..services.sources import Source
from .common import ERROR_TEXT

log = logging.getLogger(__name__)
KYIV = ZoneInfo("Europe/Kyiv")
_render_lock = asyncio.Lock()  # pyplot не потокобезопасен


async def build_chart(
    provider: DataProvider, session: AsyncSession, source: Source, ccy: str, days: int
) -> tuple[bytes | None, str]:
    """PNG графика и подпись; PNG = None, если данных пока нет (в подписи объяснение)."""
    now = datetime.now(timezone.utc)
    if source is Source.NBU:
        data = await history.nbu_chart_data(provider, ccy, days, now.astimezone(KYIV))
    else:
        data = await history.bank_chart_data(session, source, ccy, days, now)
    if not has_enough_points(data):
        since = f"с {data.since.astimezone(KYIV):%d.%m.%Y %H:%M}" if data.since else "с ближайшей проверки"
        return None, (
            f"По {source.title} история курсов копится {since}, пока точек мало. "
            "Загляните позже, а за прошлые периоды есть график НБУ."
        )
    title = f"{ccy}/UAH · {source.title} · {PERIOD_TITLES[days].lower()}"
    async with _render_lock:
        png = await asyncio.to_thread(render, data, title, KYIV)
    return png, f"📈 {ccy_name(ccy)} к гривне, {source.title}, {PERIOD_TITLES[days].lower()}"


async def cb_chart(call: CallbackQuery, callback_data: Chart, provider: DataProvider, session: AsyncSession) -> None:
    d = callback_data
    if d.act == "close":
        try:
            await call.message.delete()
        except TelegramBadRequest:
            pass
        await call.answer()
        return
    source = Source(d.src)
    try:
        currencies = [r.ccy for r in await provider.rates(source)]
        ccy = d.ccy if d.ccy in currencies else (currencies[0] if currencies else d.ccy)
        png, caption = await build_chart(provider, session, source, ccy, d.days)
    except Exception:
        log.exception("Ошибка построения графика")
        await call.answer(ERROR_TEXT, show_alert=True)
        return
    if png is None:
        await call.answer(caption, show_alert=True)
        return
    photo = BufferedInputFile(png, filename="chart.png")
    kb = chart_menu(source, ccy, d.days, currencies)
    if d.act == "new":
        await call.message.answer_photo(photo, caption=caption, reply_markup=kb)
    else:
        await call.message.edit_media(InputMediaPhoto(media=photo, caption=caption), reply_markup=kb)
    await call.answer()


async def cmd_chart(message: Message, provider: DataProvider, session: AsyncSession) -> None:
    source, days = Source.NBU, 30
    try:
        currencies = [r.ccy for r in await provider.rates(source)]
        png, caption = await build_chart(provider, session, source, "USD", days)
    except Exception:
        log.exception("Ошибка построения графика")
        await message.answer(ERROR_TEXT)
        return
    if png is None:
        await message.answer(caption)
        return
    await message.answer_photo(
        BufferedInputFile(png, filename="chart.png"), caption=caption,
        reply_markup=chart_menu(source, "USD", days, currencies),
    )


def get_router() -> Router:
    router = Router()
    router.message.register(cmd_chart, Command("chart"))
    router.callback_query.register(cb_chart, Chart.filter())
    return router
