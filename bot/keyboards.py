from aiogram.filters.callback_data import CallbackData
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.types import InlineKeyboardMarkup

from .services.privat import RateKind


class Nav(CallbackData, prefix="nav"):
    screen: str  # menu | rates | metals
    kind: str | None = None  # для rates: cash | cashless


def main_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="💵 Курсы валют", callback_data=Nav(screen="rates", kind=RateKind.CASH.value))
    kb.button(text="🥇 Металлы", callback_data=Nav(screen="metals"))
    kb.adjust(2)
    return kb.as_markup()


def rates_menu(kind: RateKind) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for k, title in ((RateKind.CASH, "Наличный"), (RateKind.CASHLESS, "Безналичный")):
        mark = "✅ " if k is kind else ""
        kb.button(text=mark + title, callback_data=Nav(screen="rates", kind=k.value))
    kb.button(text="🔄 Обновить", callback_data=Nav(screen="rates", kind=kind.value))
    kb.button(text="⬅️ Меню", callback_data=Nav(screen="menu"))
    kb.adjust(2, 2)
    return kb.as_markup()


def metals_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🔄 Обновить", callback_data=Nav(screen="metals"))
    kb.button(text="⬅️ Меню", callback_data=Nav(screen="menu"))
    kb.adjust(2)
    return kb.as_markup()
