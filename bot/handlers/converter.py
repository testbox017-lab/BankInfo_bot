import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from .. import input_state
from ..constants import ERROR_TEXT
from ..converter import convert, parse_amount
from ..formatting import ccy_name, money, rate_str
from ..i18n import _
from ..keyboards import FAV, Conv, Direction, converter_menu
from ..services.provider import DataProvider
from ..services.sources import Source
from .common import edit, favourite, remember_favourite

log = logging.getLogger(__name__)


class ConvState(StatesGroup):
    waiting_amount = State()


DEFAULT = {"src": Source.PRIVAT_CASH.value, "ccy": "USD", "dir": "buy"}


async def converter_screen(
    provider: DataProvider, src: str, ccy: str, direction: Direction, amount_text: str | None
) -> tuple[str, InlineKeyboardMarkup | None, str]:
    """Возвращает текст, клавиатуру (None при ошибке) и фактически выбранную валюту."""
    source = Source(src)
    try:
        rates = {r.ccy: r for r in await provider.rates(source)}
    except Exception:
        log.exception("Конвертер: не удалось получить курсы %s", src)
        return _(ERROR_TEXT), None, ccy
    if not rates:
        return _("Банк сейчас не вернул курсы."), None, ccy
    if ccy not in rates:
        ccy = "USD" if "USD" in rates else next(iter(rates))
    kb = converter_menu(source, ccy, direction, list(rates))

    head = _("<b>💱 Конвертер</b> ({bank})").format(bank=source.title)
    pair = f"UAH → {ccy_name(ccy)}" if direction == "buy" else f"{ccy_name(ccy)} → UAH"
    if amount_text is None:
        return (f"{head}\n\n" + _("Направление: {pair}").format(pair=pair) + "\n"
                + _("Нажмите сумму на кнопке или напишите её сообщением, например <code>2500</code>."), kb, ccy)

    amount = parse_amount(amount_text)
    if amount is None:
        return f"{head}\n\n" + _("Не понял сумму. Напишите число, например <code>2500</code> или <code>99,90</code>."), kb, ccy
    c = convert(rates[ccy], amount, direction)
    if c.rate_kind == "sale":
        rate_note = _("по курсу продажи {rate} UAH за 1 {ccy}")
    elif c.rate_kind == "buy":
        rate_note = _("по курсу покупки {rate} UAH за 1 {ccy}")
    else:
        rate_note = _("по курсу {rate} UAH за 1 {ccy}")
    return (
        f"{head}\n\n<b>{money(c.amount)} {c.from_ccy} = {money(c.result)} {c.to_ccy}</b>\n"
        f"<i>{rate_note.format(rate=rate_str(c.rate), ccy=ccy_name(ccy))}</i>\n\n"
        + _("Можно написать другую сумму сообщением."),
        kb,
        ccy,
    )


async def _remember(state: FSMContext, src: str, ccy: str, direction: Direction) -> None:
    await state.set_state(ConvState.waiting_amount)
    await state.set_data(input_state.stamp({"src": src, "ccy": ccy, "dir": direction}))


async def cb_converter(call: CallbackQuery, callback_data: Conv, provider: DataProvider, state: FSMContext,
                       session: AsyncSession | None = None) -> None:
    d = callback_data
    if d.src == FAV:
        src = (await favourite(session, call.from_user.id)).value
    else:
        src = d.src
        await remember_favourite(session, call.from_user.id, Source(src))
    text, kb, ccy = await converter_screen(provider, src, d.ccy, d.dir, d.amount)
    await _remember(state, src, ccy, d.dir)
    if kb is None:
        await call.answer(text, show_alert=True)
        return
    await edit(call, text, kb)


async def cmd_converter(message: Message, provider: DataProvider, state: FSMContext,
                        session: AsyncSession | None = None) -> None:
    src = (await favourite(session, message.from_user.id)).value
    text, kb, ccy = await converter_screen(provider, src, DEFAULT["ccy"], "buy", None)
    await _remember(state, src, ccy, "buy")
    await message.answer(text, reply_markup=kb)


async def msg_amount(message: Message, provider: DataProvider, state: FSMContext) -> None:
    saved = await state.get_data()
    await input_state.leave_if_stale(state, saved)  # открыл конвертер вчера: сегодняшний текст уже не сумма
    data = {**DEFAULT, **saved}
    direction: Direction = "sell" if data["dir"] == "sell" else "buy"
    text, kb, _ccy = await converter_screen(provider, data["src"], data["ccy"], direction, message.text)
    await message.answer(text, reply_markup=kb)


def get_router() -> Router:
    router = Router()
    router.message.register(cmd_converter, Command("convert"))
    router.callback_query.register(cb_converter, Conv.filter())
    router.message.register(msg_amount, ConvState.waiting_amount, F.text & ~F.text.startswith("/"))
    return router
