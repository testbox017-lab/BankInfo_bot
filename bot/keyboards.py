from aiogram.filters.callback_data import CallbackData
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.types import InlineKeyboardMarkup

from .services.privat import RateKind


class Nav(CallbackData, prefix="nav"):
    screen: str  # menu | rates | metals
    kind: str | None = None  # для rates: cash | cashless


class Settings(CallbackData, prefix="set"):
    action: str
    value: str | None = None


DAILY_TIMES = ["07:00", "08:00", "09:00", "10:00", "12:00", "18:00", "20:00", "22:00"]
THRESHOLDS = ["0.5", "1", "2", "5"]


def main_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="💵 Курсы валют", callback_data=Nav(screen="rates", kind=RateKind.CASH.value))
    kb.button(text="🥇 Металлы", callback_data=Nav(screen="metals"))
    kb.button(text="⚙️ Рассылка и уведомления", callback_data=Settings(action="open"))
    kb.adjust(2, 1)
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


def settings_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🕘 Ежедневная рассылка", callback_data=Settings(action="daily"))
    kb.button(text="🔔 Уведомления о курсе", callback_data=Settings(action="alerts"))
    kb.button(text="⬅️ Меню", callback_data=Nav(screen="menu"))
    kb.adjust(1)
    return kb.as_markup()


def daily_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for t in DAILY_TIMES:
        kb.button(text=t, callback_data=Settings(action="daily_set", value=t.replace(":", "")))
    kb.button(text="🚫 Выключить", callback_data=Settings(action="daily_set", value="off"))
    kb.button(text="⬅️ Назад", callback_data=Settings(action="open"))
    kb.adjust(4, 4, 1, 1)
    return kb.as_markup()


def alerts_menu(alerts: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    """alerts: список (id, подпись)."""
    kb = InlineKeyboardBuilder()
    for alert_id, label in alerts:
        kb.button(text=f"❌ {label}", callback_data=Settings(action="alert_del", value=str(alert_id)))
    kb.button(text="➕ Добавить", callback_data=Settings(action="alert_new"))
    kb.button(text="⬅️ Назад", callback_data=Settings(action="open"))
    kb.adjust(1)
    return kb.as_markup()


def alert_kind_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="Наличный", callback_data=Settings(action="alert_kind", value=RateKind.CASH.value))
    kb.button(text="Безналичный", callback_data=Settings(action="alert_kind", value=RateKind.CASHLESS.value))
    kb.button(text="⬅️ Назад", callback_data=Settings(action="alerts"))
    kb.adjust(2, 1)
    return kb.as_markup()


def alert_ccy_menu(kind: RateKind, currencies: list[str]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for ccy in currencies:
        kb.button(text=ccy, callback_data=Settings(action="alert_ccy", value=f"{kind.value}|{ccy}"))
    kb.button(text="⬅️ Назад", callback_data=Settings(action="alert_new"))
    kb.adjust(*([3] * ((len(currencies) + 2) // 3)), 1)
    return kb.as_markup()


def alert_threshold_menu(kind: RateKind, ccy: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for t in THRESHOLDS:
        kb.button(text=f"{t}%", callback_data=Settings(action="alert_thr", value=f"{kind.value}|{ccy}|{t}"))
    kb.button(text="⬅️ Назад", callback_data=Settings(action="alert_kind", value=kind.value))
    kb.adjust(4, 1)
    return kb.as_markup()
