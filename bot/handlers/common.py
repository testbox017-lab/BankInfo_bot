import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from ..formatting import format_metals, format_rates
from ..keyboards import Nav, main_menu, metals_menu, rates_menu
from ..services.privat import RateKind
from ..services.provider import DataProvider

log = logging.getLogger(__name__)
KYIV = ZoneInfo("Europe/Kyiv")

MENU_TEXT = "Выберите, что показать:"
ERROR_TEXT = "Не удалось получить данные, попробуйте чуть позже."


async def rates_screen(provider: DataProvider, kind: RateKind) -> tuple[str, InlineKeyboardMarkup]:
    try:
        text = format_rates(await provider.rates(kind), kind, datetime.now(KYIV))
    except Exception:
        log.exception("Ошибка получения курсов Привата")
        text = ERROR_TEXT
    return text, rates_menu(kind)


async def metals_screen(provider: DataProvider) -> tuple[str, InlineKeyboardMarkup]:
    try:
        text = format_metals(await provider.metals())
    except Exception:
        log.exception("Ошибка получения металлов НБУ")
        text = ERROR_TEXT
    return text, metals_menu()


async def cmd_start(message: Message) -> None:
    await message.answer("Привет! Я показываю курсы ПриватБанка и цены на металлы НБУ.\n\n" + MENU_TEXT,
                         reply_markup=main_menu())


async def cmd_rates(message: Message, provider: DataProvider) -> None:
    text, kb = await rates_screen(provider, RateKind.CASH)
    await message.answer(text, reply_markup=kb)


async def cmd_metals(message: Message, provider: DataProvider) -> None:
    text, kb = await metals_screen(provider)
    await message.answer(text, reply_markup=kb)


async def cb_menu(call: CallbackQuery) -> None:
    await edit(call, MENU_TEXT, main_menu())


async def cb_rates(call: CallbackQuery, callback_data: Nav, provider: DataProvider) -> None:
    kind = RateKind(callback_data.kind or RateKind.CASH.value)
    await edit(call, *await rates_screen(provider, kind))


async def cb_metals(call: CallbackQuery, provider: DataProvider) -> None:
    await edit(call, *await metals_screen(provider))


async def edit(call: CallbackQuery, text: str, kb: InlineKeyboardMarkup) -> None:
    try:
        await call.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest as e:
        # «message is not modified» при нажатии «Обновить» без изменений
        if "not modified" not in str(e):
            raise
        await call.answer("Данные не изменились")
        return
    await call.answer()


def get_router() -> Router:
    router = Router()
    router.message.register(cmd_start, CommandStart())
    router.message.register(cmd_start, Command("menu"))
    router.message.register(cmd_rates, Command("rates"))
    router.message.register(cmd_metals, Command("metals"))
    router.callback_query.register(cb_menu, Nav.filter(F.screen == "menu"))
    router.callback_query.register(cb_rates, Nav.filter(F.screen == "rates"))
    router.callback_query.register(cb_metals, Nav.filter(F.screen == "metals"))
    return router
