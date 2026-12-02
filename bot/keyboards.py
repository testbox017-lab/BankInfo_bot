import re
from typing import Literal

from aiogram.filters.callback_data import CallbackData
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.types import InlineKeyboardMarkup
from pydantic import field_validator, model_validator

from .services.sources import Source

# Callback-данные приходят от клиента, поэтому проверяем каждое поле: кнопка с неожиданными
# данными просто не совпадёт ни с одним хендлером (её подхватит fallback «Кнопка устарела»).
SOURCE_VALUES = {s.value for s in Source}
CCY_RE = re.compile(r"^[A-Z]{3,5}$")


def _source(v: str) -> str:
    if v not in SOURCE_VALUES:
        raise ValueError("unknown source")
    return v


def _ccy(v: str) -> str:
    if not CCY_RE.match(v):
        raise ValueError("bad currency code")
    return v


class Nav(CallbackData, prefix="nav"):
    screen: Literal["menu", "rates", "metals"]
    kind: str | None = None  # для rates: значение Source (cash | cashless | mono | nbu)

    @field_validator("kind")
    @classmethod
    def _kind(cls, v):
        return None if v is None else _source(v)


class Conv(CallbackData, prefix="cv"):
    """Экран конвертера: источник курса, валюта, направление, сумма (если нажата готовая)."""
    src: str         # значение Source
    ccy: str
    dir: Literal["buy", "sell"]  # buy: гривны -> валюта, sell: валюта -> гривны
    amount: str | None = None

    @field_validator("src")
    @classmethod
    def _src(cls, v):
        return _source(v)

    @field_validator("ccy")
    @classmethod
    def _c(cls, v):
        return _ccy(v)

    @field_validator("amount")
    @classmethod
    def _amount(cls, v):
        if v is not None and not v.isdigit():
            raise ValueError("bad amount")
        return v


class Chart(CallbackData, prefix="ch"):
    src: str   # значение Source
    ccy: str
    days: int
    act: Literal["new", "edit", "close"] = "edit"  # new: новое сообщение, edit: перерисовать, close: удалить

    @field_validator("src")
    @classmethod
    def _src(cls, v):
        return _source(v)

    @field_validator("ccy")
    @classmethod
    def _c(cls, v):
        return _ccy(v)

    @field_validator("days")
    @classmethod
    def _days(cls, v):
        if v not in PERIOD_TITLES:
            raise ValueError("bad period")
        return v


class Settings(CallbackData, prefix="set"):
    action: Literal["open", "daily", "daily_set", "alerts", "alert_del", "alert_new", "alert_kind", "alert_ccy", "alert_thr"]
    value: str | None = None

    @model_validator(mode="after")
    def _value_matches_action(self):
        v, a = self.value, self.action
        if a == "daily_set":
            ok = v == "off" or v in {t.replace(":", "") for t in DAILY_TIMES}
        elif a == "alert_del":
            ok = v is not None and v.isdigit()
        elif a == "alert_kind":
            ok = v in SOURCE_VALUES
        elif a == "alert_ccy":
            parts = (v or "").split("|")
            ok = len(parts) == 2 and parts[0] in SOURCE_VALUES and bool(CCY_RE.match(parts[1]))
        elif a == "alert_thr":
            parts = (v or "").split("|")
            ok = (len(parts) == 3 and parts[0] in SOURCE_VALUES and bool(CCY_RE.match(parts[1]))
                  and parts[2] in THRESHOLDS)
        else:
            ok = v is None
        if not ok:
            raise ValueError(f"bad value for {a}")
        return self


DAILY_TIMES = ["07:00", "08:00", "09:00", "10:00", "12:00", "18:00", "20:00", "22:00"]
THRESHOLDS = ["0.5", "1", "2", "5"]


def main_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="💵 Курсы валют", callback_data=Nav(screen="rates", kind=Source.PRIVAT_CASH.value))
    kb.button(text="🥇 Металлы", callback_data=Nav(screen="metals"))
    kb.button(text="💱 Конвертер", callback_data=Conv(src=Source.PRIVAT_CASH.value, ccy="USD", dir="buy"))
    kb.button(text="⚙️ Рассылка и уведомления", callback_data=Settings(action="open"))
    kb.adjust(2, 1, 1)
    return kb.as_markup()


BANK_BUTTONS = [("ПриватБанк", Source.PRIVAT_CASH), ("Монобанк", Source.MONO), ("НБУ", Source.NBU)]


def rates_menu(source: Source) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for title, target in BANK_BUTTONS:
        selected = source.is_privat if target is Source.PRIVAT_CASH else source is target
        kb.button(text=("✅ " if selected else "") + title, callback_data=Nav(screen="rates", kind=target.value))
    sizes = [3]
    if source.is_privat:
        for k, title in ((Source.PRIVAT_CASH, "Наличный"), (Source.PRIVAT_CASHLESS, "Безналичный")):
            mark = "✅ " if k is source else ""
            kb.button(text=mark + title, callback_data=Nav(screen="rates", kind=k.value))
        sizes.append(2)
    kb.button(text="📈 График", callback_data=Chart(src=source.value, ccy="USD", days=30, act="new"))
    kb.button(text="🔄 Обновить", callback_data=Nav(screen="rates", kind=source.value))
    kb.button(text="⬅️ Меню", callback_data=Nav(screen="menu"))
    sizes += [1, 2]
    kb.adjust(*sizes)
    return kb.as_markup()


def metals_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🔄 Обновить", callback_data=Nav(screen="metals"))
    kb.button(text="⬅️ Меню", callback_data=Nav(screen="menu"))
    kb.adjust(2)
    return kb.as_markup()


def settings_menu(is_admin: bool = False) -> InlineKeyboardMarkup:
    from .access import Access  # локальный импорт: access.py сам импортирует клавиатуры

    kb = InlineKeyboardBuilder()
    kb.button(text="🕘 Ежедневная рассылка", callback_data=Settings(action="daily"))
    kb.button(text="🔔 Уведомления о курсе", callback_data=Settings(action="alerts"))
    if is_admin:
        kb.button(text="👥 Пользователи бота", callback_data=Access(action="list"))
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
    for source in Source:
        kb.button(text=source.title, callback_data=Settings(action="alert_kind", value=source.value))
    kb.button(text="⬅️ Назад", callback_data=Settings(action="alerts"))
    kb.adjust(1)
    return kb.as_markup()


def alert_ccy_menu(kind: Source, currencies: list[str]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for ccy in currencies:
        kb.button(text=ccy, callback_data=Settings(action="alert_ccy", value=f"{kind.value}|{ccy}"))
    kb.button(text="⬅️ Назад", callback_data=Settings(action="alert_new"))
    kb.adjust(*([3] * ((len(currencies) + 2) // 3)), 1)
    return kb.as_markup()


def alert_threshold_menu(kind: Source, ccy: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for t in THRESHOLDS:
        kb.button(text=f"{t}%", callback_data=Settings(action="alert_thr", value=f"{kind.value}|{ccy}|{t}"))
    kb.button(text="⬅️ Назад", callback_data=Settings(action="alert_kind", value=kind.value))
    kb.adjust(4, 1)
    return kb.as_markup()


CONV_SOURCES = [
    (Source.PRIVAT_CASH, "Приват нал"),
    (Source.PRIVAT_CASHLESS, "Приват безнал"),
    (Source.MONO, "Моно"),
    (Source.NBU, "НБУ"),
]
CONV_AMOUNTS = ["100", "500", "1000", "5000"]


def converter_menu(source: Source, ccy: str, direction: str, currencies: list[str]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    sizes = []
    for s, title in CONV_SOURCES:
        kb.button(text=("✅ " if s is source else "") + title, callback_data=Conv(src=s.value, ccy=ccy, dir=direction))
    sizes.append(4)
    for c in currencies:
        kb.button(text=("✅ " if c == ccy else "") + c, callback_data=Conv(src=source.value, ccy=c, dir=direction))
    sizes += [5] * (len(currencies) // 5) + ([len(currencies) % 5] if len(currencies) % 5 else [])
    for d, title in (("buy", f"UAH → {ccy}"), ("sell", f"{ccy} → UAH")):
        kb.button(text=("✅ " if d == direction else "") + title, callback_data=Conv(src=source.value, ccy=ccy, dir=d))
    sizes.append(2)
    for a in CONV_AMOUNTS:
        kb.button(text=a, callback_data=Conv(src=source.value, ccy=ccy, dir=direction, amount=a))
    sizes.append(len(CONV_AMOUNTS))
    kb.button(text="⬅️ Меню", callback_data=Nav(screen="menu"))
    sizes.append(1)
    kb.adjust(*sizes)
    return kb.as_markup()


PERIOD_TITLES = {7: "Неделя", 30: "Месяц", 90: "3 месяца", 365: "Год"}


def chart_menu(source: Source, ccy: str, days: int, currencies: list[str]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for d, title in PERIOD_TITLES.items():
        kb.button(text=("✅ " if d == days else "") + title, callback_data=Chart(src=source.value, ccy=ccy, days=d))
    sizes = [len(PERIOD_TITLES)]
    for c in currencies:
        kb.button(text=("✅ " if c == ccy else "") + c, callback_data=Chart(src=source.value, ccy=c, days=days))
    sizes += [5] * (len(currencies) // 5) + ([len(currencies) % 5] if len(currencies) % 5 else [])
    kb.button(text="✖️ Закрыть", callback_data=Chart(src=source.value, ccy=ccy, days=days, act="close"))
    sizes.append(1)
    kb.adjust(*sizes)
    return kb.as_markup()
