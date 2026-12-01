"""Сравнение банков: одна валюта, все банки рядом, где выгоднее купить и продать."""
from datetime import datetime

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from ..comparison import collect
from ..constants import KYIV
from ..formatting import format_compare
from ..keyboards import Cmp, CmpKind, compare_menu
from ..services.provider import DataProvider
from .common import edit


async def compare_screen(provider: DataProvider, ccy: str, kind: CmpKind) -> tuple[str, InlineKeyboardMarkup]:
    rows, nbu = await collect(provider, kind, [ccy])
    return format_compare(ccy, kind, rows[ccy], nbu.get(ccy), datetime.now(KYIV)), compare_menu(ccy, kind)


async def cb_compare(call: CallbackQuery, callback_data: Cmp, provider: DataProvider) -> None:
    await edit(call, *await compare_screen(provider, callback_data.ccy, callback_data.kind))


async def cmd_compare(message: Message, provider: DataProvider) -> None:
    text, kb = await compare_screen(provider, "USD", "cash")
    await message.answer(text, reply_markup=kb)


def get_router() -> Router:
    router = Router()
    router.message.register(cmd_compare, Command("compare"))
    router.callback_query.register(cb_compare, Cmp.filter())
    return router
