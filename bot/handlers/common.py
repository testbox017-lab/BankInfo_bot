import logging
from datetime import datetime

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from ..changes import day_changes
from ..constants import ERROR_TEXT, HELP_PRIVACY, HELP_TEXT, KYIV, MENU_TEXT
from ..db import repo
from ..formatting import format_crypto, format_metals, format_rates
from ..i18n import _
from ..keyboards import Nav, crypto_menu, main_menu, metals_menu, rates_menu
from ..nbu_next import nbu_next_block
from ..services.provider import DataProvider
from ..services.sources import Source

log = logging.getLogger(__name__)



def fetched_at(provider: DataProvider, source: Source) -> datetime | None:
    """Время последнего успешного ответа источника (у тестовых провайдеров его может не быть)."""
    freshness = getattr(provider, "freshness", None)
    return freshness(source) if freshness else None


async def rates_screen(
    provider: DataProvider, source: Source, session: AsyncSession | None = None
) -> tuple[str, InlineKeyboardMarkup]:
    try:
        rates = await provider.rates(source)
        now = datetime.now(KYIV)
        changes = await day_changes(provider, session, source, rates, now)
        text = format_rates(rates, source, now, fetched_at=fetched_at(provider, source), changes=changes)
        if source is Source.NBU:
            text += await nbu_next_block(provider, rates, now)
    except Exception:
        log.exception("Ошибка получения курсов: %s", source.value)
        text = _(ERROR_TEXT)
    return text, rates_menu(source)


async def metals_screen(provider: DataProvider) -> tuple[str, InlineKeyboardMarkup]:
    try:
        metals = await provider.metals()
        text = format_metals(metals, datetime.now(KYIV), fetched_at(provider, Source.NBU))
    except Exception:
        log.exception("Ошибка получения металлов НБУ")
        text = _(ERROR_TEXT)
    return text, metals_menu()


async def crypto_screen(provider: DataProvider) -> tuple[str, InlineKeyboardMarkup]:
    try:
        prices = await provider.crypto()
        freshness = getattr(provider, "crypto_freshness", None)
        text = format_crypto(prices, datetime.now(KYIV), freshness() if freshness else None)
    except Exception:
        log.exception("Ошибка получения курсов криптовалют")
        text = _(ERROR_TEXT)
    return text, crypto_menu()


async def cmd_start(message: Message, command: CommandObject | None = None, session: AsyncSession | None = None,
                    access=None) -> None:
    # Параметр ссылки t.me/бот?start=…: help из inline-режима, settings из группы
    arg = (command.args or "").strip() if command else ""
    if arg == "help":
        await cmd_help(message)
        return
    if arg == "settings" and message.chat.type == "private" and session is not None and access is not None:
        from .settings import cmd_settings  # settings импортирует edit отсюда
        await cmd_settings(message, session, access)
        return
    await message.answer(_("Привет! Я показываю курсы ПриватБанка, Монобанка, ПУМБ, Укрсиббанка, А-Банка, Ощадбанка, ОТП Банка, "
                           "обменников и НБУ, сравниваю банки и показываю цены на металлы НБУ и криптовалюты. "
                           "Что я умею: /help") + "\n" + _("🌐 Язык: /language") + "\n\n" + _(MENU_TEXT),
                         reply_markup=main_menu())


async def cmd_help(message: Message) -> None:
    await message.answer(_(HELP_TEXT) + "\n\n" + _(HELP_PRIVACY), reply_markup=main_menu())


async def favourite(session: AsyncSession | None, user_id: int) -> Source:
    """Любимый банк пользователя (последний открытый), по умолчанию ПриватБанк, наличный."""
    user = await repo.get_user(session, user_id) if session is not None else None
    try:
        return Source(user.fav_source) if user and user.fav_source else Source.PRIVAT_CASH
    except ValueError:  # источник убрали из бота
        return Source.PRIVAT_CASH


async def remember_favourite(session: AsyncSession | None, user_id: int, source: Source) -> None:
    if session is not None:
        await repo.set_fav_source(session, user_id, source.value)


async def cmd_rates(message: Message, provider: DataProvider, session: AsyncSession) -> None:
    text, kb = await rates_screen(provider, await favourite(session, message.from_user.id), session)
    await message.answer(text, reply_markup=kb)


async def cmd_metals(message: Message, provider: DataProvider) -> None:
    text, kb = await metals_screen(provider)
    await message.answer(text, reply_markup=kb)


async def cmd_crypto(message: Message, provider: DataProvider) -> None:
    text, kb = await crypto_screen(provider)
    await message.answer(text, reply_markup=kb)


async def cb_crypto(call: CallbackQuery, provider: DataProvider) -> None:
    await edit(call, *await crypto_screen(provider))


async def cb_menu(call: CallbackQuery) -> None:
    await edit(call, _(MENU_TEXT), main_menu())


async def cb_rates(call: CallbackQuery, callback_data: Nav, provider: DataProvider, session: AsyncSession) -> None:
    if callback_data.kind:  # выбрали банк: запоминаем как любимый
        source = Source(callback_data.kind)
        await remember_favourite(session, call.from_user.id, source)
    else:  # «Курсы валют» из меню
        source = await favourite(session, call.from_user.id)
    await edit(call, *await rates_screen(provider, source, session))


async def cb_metals(call: CallbackQuery, provider: DataProvider) -> None:
    await edit(call, *await metals_screen(provider))


async def edit(call: CallbackQuery, text: str, kb: InlineKeyboardMarkup) -> None:
    if not isinstance(call.message, Message):
        # Сообщение старше 48 часов Telegram отдаёт без содержимого, править его нельзя: шлём новое
        await call.bot.send_message(call.from_user.id, text, reply_markup=kb)
        await call.answer()
        return
    try:
        await call.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest as e:
        # «message is not modified» при нажатии «Обновить» без изменений
        if "not modified" not in str(e):
            raise
        await call.answer(_("Данные не изменились"))
        return
    await call.answer()


def get_router() -> Router:
    router = Router()
    router.message.register(cmd_start, CommandStart())
    router.message.register(cmd_start, Command("menu"))
    router.message.register(cmd_help, Command("help"))
    router.message.register(cmd_rates, Command("rates"))
    router.message.register(cmd_metals, Command("metals"))
    router.callback_query.register(cb_menu, Nav.filter(F.screen == "menu"))
    router.callback_query.register(cb_rates, Nav.filter(F.screen == "rates"))
    router.callback_query.register(cb_metals, Nav.filter(F.screen == "metals"))
    router.message.register(cmd_crypto, Command("crypto"))
    router.callback_query.register(cb_crypto, Nav.filter(F.screen == "crypto"))
    return router
