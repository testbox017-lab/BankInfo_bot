import re
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Literal

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from pydantic import field_validator, model_validator

from . import asset_alerts, best_alerts, digest_prefs, quiet
from .i18n import LANG_NAMES, LANGS, N_, _
from .services.sources import BANKS, Source, bank_sources, bank_title

# Callback-данные приходят от клиента, поэтому проверяем каждое поле: кнопка с неожиданными
# данными просто не совпадёт ни с одним хендлером (её подхватит fallback «Кнопка устарела»).
SOURCE_VALUES = {s.value for s in Source}
Direction = Literal["buy", "sell"]
CCY_RE = re.compile(r"^[A-Z]{3,5}$")


FAV = "fav"  # вместо источника в кнопках меню: открыть любимый банк пользователя


def _source(v: str) -> str:
    if v not in SOURCE_VALUES:
        raise ValueError("unknown source")
    return v


def _ccy(v: str) -> str:
    if not CCY_RE.match(v):
        raise ValueError("bad currency code")
    return v


class Nav(CallbackData, prefix="nav"):
    screen: Literal["menu", "rates", "metals", "crypto"]
    kind: str | None = None  # для rates: значение Source (cash | cashless | mono | nbu)

    @field_validator("kind")
    @classmethod
    def _kind(cls, v):
        return None if v is None else _source(v)


CmpKind = Literal["cash", "card"]
CMP_KINDS: list[tuple[CmpKind, str]] = [("cash", N_("💵 Наличные")), ("card", N_("💳 Карта / онлайн"))]


class Cmp(CallbackData, prefix="cmp"):
    """Экран сравнения: одна валюта во всех банках."""
    ccy: str
    kind: CmpKind = "cash"

    @field_validator("ccy")
    @classmethod
    def _c(cls, v):
        return _ccy(v)


class Conv(CallbackData, prefix="cv"):
    """Экран конвертера: источник курса, валюта, направление, сумма (если нажата готовая)."""
    src: str         # значение Source или FAV (любимый банк пользователя, кнопка главного меню)
    ccy: str
    dir: Direction  # buy: гривны -> валюта, sell: валюта -> гривны
    amount: str | None = None

    @field_validator("src")
    @classmethod
    def _src(cls, v):
        return v if v == FAV else _source(v)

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


# График «все банки»: продажа одной валюты во всех банках одного вида на одном графике
MULTI_CHARTS: dict[str, Literal["cash", "card"]] = {"all_cash": "cash", "all_card": "card"}
MULTI_TITLES = {"all_cash": N_("💵 Наличные"), "all_card": N_("💳 Карта / онлайн")}


class Chart(CallbackData, prefix="ch"):
    src: str   # значение Source или all_cash / all_card
    ccy: str
    days: int
    act: Literal["new", "edit", "close"] = "edit"  # new: новое сообщение, edit: перерисовать, close: удалить

    @field_validator("src")
    @classmethod
    def _src(cls, v):
        return v if v in MULTI_CHARTS else _source(v)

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
    action: Literal[
        "open", "daily", "daily_set", "alerts", "alert_del", "alert_new", "alert_kind", "alert_ccy", "alert_side",
        "alert_thr", "alert_custom", "dg_src", "dg_ccy", "dg_wd", "lang", "lang_set", "delete_me",
        "quiet", "quiet_set",
    ]
    value: str | None = None

    @model_validator(mode="after")
    def _value_matches_action(self):
        v, a = self.value, self.action
        if a == "daily_set":
            ok = v == "off" or v in {t.replace(":", "") for t in DAILY_TIMES}
        elif a == "dg_src":
            ok = v in digest_prefs.SOURCE_KEYS
        elif a == "dg_ccy":
            ok = v in digest_prefs.CCY_OPTIONS
        elif a == "lang_set":
            ok = v in LANGS
        elif a == "quiet_set":
            ok = v == "off" or (v is not None and quiet.parse(v) is not None)
        elif a == "alert_del":
            ok = v is not None and v.isdigit()
        elif a == "alert_kind":
            ok = v in SOURCE_VALUES
        elif a == "alert_ccy":
            parts = (v or "").split("|")
            ok = len(parts) == 2 and parts[0] in SOURCE_VALUES and bool(CCY_RE.match(parts[1]))
        elif a in ("alert_side", "alert_custom"):
            parts = (v or "").split("|")
            ok = (len(parts) == 3 and parts[0] in SOURCE_VALUES and bool(CCY_RE.match(parts[1]))
                  and parts[2] in SIDES)
        elif a == "alert_thr":
            parts = (v or "").split("|")
            ok = (len(parts) == 4 and parts[0] in SOURCE_VALUES and bool(CCY_RE.match(parts[1]))
                  and parts[2] in SIDES and parse_spec(parts[3]) is not None)
        else:
            ok = v is None
        if not ok:
            raise ValueError(f"bad value for {a}")
        return self


class AssetAlert(CallbackData, prefix="aa"):
    """Уведомление о цене металла или криптовалюты: kind -> код -> порог (готовый или свой)."""
    step: Literal["code", "thr", "set", "custom"]
    kind: asset_alerts.AssetKind
    code: str | None = None
    spec: str | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.step != "code" and self.code not in asset_alerts.codes(self.kind):
            raise ValueError("bad code")
        if self.step == "set" and (self.spec is None or parse_spec(self.spec) is None):
            raise ValueError("bad threshold")
        return self


class BestAlert(CallbackData, prefix="bst"):
    """Уведомление о лучшем курсе среди банков: kind -> валюта -> сторона -> порог."""
    step: Literal["ccy", "side", "thr", "set"]
    kind: best_alerts.BestKind
    ccy: str | None = None
    side: Literal["sale", "buy"] | None = None
    target: str | None = None

    @model_validator(mode="after")
    def _check(self):
        need_ccy = self.step != "ccy"
        if need_ccy and (self.ccy not in best_alerts.CCYS):
            raise ValueError("bad currency")
        if self.step in ("thr", "set") and self.side is None:
            raise ValueError("no side")
        if self.step == "set" and not (self.target and TARGET_RE.match(self.target)):
            raise ValueError("bad target")
        return self


SIDES = ("sale", "buy")
# До 7 цифр целой части: цены металлов в гривнах за унцию и биткоина в долларах шестизначные
TARGET_RE = re.compile(r"^\d{1,7}(\.\d{1,5})?$")


def parse_spec(spec: str) -> tuple[str, Decimal] | None:
    """Порог с кнопки: «p1» (±1%), «a42.5» (выше 42.5), «b41» (ниже 41). None, если формат чужой."""
    mode = {"p": "pct", "a": "above", "b": "below"}.get(spec[:1])
    value = spec[1:]
    if mode is None or not TARGET_RE.match(value):
        return None
    if mode == "pct" and value not in THRESHOLDS:
        return None
    if Decimal(value) <= 0:
        return None
    return mode, Decimal(value)


DAILY_TIMES = ["07:00", "08:00", "09:00", "10:00", "12:00", "18:00", "20:00", "22:00"]
THRESHOLDS = ["0.5", "1", "2", "5"]


def main_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    # Без источника: откроется любимый (последний открытый) банк пользователя
    kb.button(text=_("💵 Курсы валют"), callback_data=Nav(screen="rates"))
    kb.button(text=_("📊 Сравнение банков"), callback_data=Cmp(ccy="USD", kind="cash"))
    kb.button(text=_("🥇 Металлы"), callback_data=Nav(screen="metals"))
    kb.button(text=_("💱 Конвертер"), callback_data=Conv(src=FAV, ccy="USD", dir="buy"))
    kb.button(text=_("₿ Криптовалюты"), callback_data=Nav(screen="crypto"))
    kb.button(text=_("⚙️ Рассылка и уведомления"), callback_data=Settings(action="open"))
    kb.adjust(2, 2, 1, 1)
    return kb.as_markup()


KIND_BUTTONS = {"cash": N_("Наличный"), "card": N_("Безналичный")}


def rates_menu(source: Source) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for bank, _title in BANKS:
        target = bank_sources(bank)[0]
        mark = "✅ " if source.bank == bank else ""
        kb.button(text=mark + bank_title(bank), callback_data=Nav(screen="rates", kind=target.value))
    sizes = _rows(len(BANKS), 4)
    variants = bank_sources(source.bank)
    if len(variants) > 1:
        for k in variants:
            mark = "✅ " if k is source else ""
            kb.button(text=mark + _(KIND_BUTTONS[k.kind]), callback_data=Nav(screen="rates", kind=k.value))
        sizes.append(len(variants))
    kb.button(text=_("📈 График"), callback_data=Chart(src=source.value, ccy="USD", days=30, act="new"))
    kb.button(text=_("🔄 Обновить"), callback_data=Nav(screen="rates", kind=source.value))
    kb.button(text=_("⬅️ Меню"), callback_data=Nav(screen="menu"))
    sizes += [1, 2]
    kb.adjust(*sizes)
    return kb.as_markup()


def metals_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=_("🔄 Обновить"), callback_data=Nav(screen="metals"))
    kb.button(text=_("⬅️ Меню"), callback_data=Nav(screen="menu"))
    kb.adjust(2)
    return kb.as_markup()


def crypto_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=_("🔄 Обновить"), callback_data=Nav(screen="crypto"))
    kb.button(text=_("⬅️ Меню"), callback_data=Nav(screen="menu"))
    kb.adjust(2)
    return kb.as_markup()


def settings_menu(is_admin: bool = False) -> InlineKeyboardMarkup:
    from .access import Access  # локальный импорт: access.py сам импортирует клавиатуры

    kb = InlineKeyboardBuilder()
    kb.button(text=_("🕘 Ежедневная рассылка"), callback_data=Settings(action="daily"))
    kb.button(text=_("🔔 Уведомления о курсе"), callback_data=Settings(action="alerts"))
    kb.button(text=_("🌙 Тихие часы"), callback_data=Settings(action="quiet"))
    kb.button(text=_("🌐 Язык / Мова"), callback_data=Settings(action="lang"))
    if is_admin:
        kb.button(text=_("👥 Пользователи бота"), callback_data=Access(action="list"))
    kb.button(text=_("⬅️ Меню"), callback_data=Nav(screen="menu"))
    kb.adjust(1)
    return kb.as_markup()


def quiet_menu(start: int | None, end: int | None) -> InlineKeyboardMarkup:
    """Тихие часы: готовые промежутки, выключить, назад."""
    kb = InlineKeyboardBuilder()
    for a, b in quiet.PRESETS:
        mark = "✅ " if (a, b) == (start, end) else ""
        kb.button(text=f"{mark}{a:02d}–{b:02d}", callback_data=Settings(action="quiet_set", value=quiet.code(a, b)))
    off = "✅ " if start is None else ""
    kb.button(text=off + _("🔔 Без тихих часов"), callback_data=Settings(action="quiet_set", value="off"))
    kb.button(text=_("⬅️ Назад"), callback_data=Settings(action="open"))
    kb.adjust(3, 3, 1, 1)
    return kb.as_markup()


def lang_menu(current: str, back: bool = True) -> InlineKeyboardMarkup:
    """Выбор языка. Названия языков не переводятся: каждый написан на своём языке."""
    kb = InlineKeyboardBuilder()
    for lang in LANGS:
        mark = "✅ " if lang == current else ""
        kb.button(text=mark + LANG_NAMES[lang], callback_data=Settings(action="lang_set", value=lang))
    if back:
        kb.button(text=_("⬅️ Назад"), callback_data=Settings(action="open"))
    kb.adjust(len(LANGS), 1)
    return kb.as_markup()


def _rows(n: int, width: int) -> list[int]:
    return [width] * (n // width) + ([n % width] if n % width else [])


def daily_menu(sources: list[str] | None = None, ccys: list[str] | None = None, weekdays: bool = False) -> InlineKeyboardMarkup:
    """Время сводки, что в неё класть и по каким дням."""
    sources = digest_prefs.DEFAULT_SOURCES if sources is None else sources
    ccys = digest_prefs.DEFAULT_CCYS if ccys is None else ccys
    kb = InlineKeyboardBuilder()
    for t in DAILY_TIMES:
        kb.button(text=t, callback_data=Settings(action="daily_set", value=t.replace(":", "")))
    kb.button(text=_("🚫 Выключить"), callback_data=Settings(action="daily_set", value="off"))
    for key in digest_prefs.SOURCE_KEYS:
        mark = "✅" if key in sources else "▫️"
        kb.button(text=f"{mark} {_(digest_prefs.SOURCE_TITLES[key])}", callback_data=Settings(action="dg_src", value=key))
    for ccy in digest_prefs.CCY_OPTIONS:
        mark = "✅" if ccy in ccys else "▫️"
        kb.button(text=f"{mark} {ccy}", callback_data=Settings(action="dg_ccy", value=ccy))
    kb.button(text=("✅" if weekdays else "▫️") + " " + _("Только по будням"), callback_data=Settings(action="dg_wd"))
    kb.button(text=_("⬅️ Назад"), callback_data=Settings(action="open"))
    n_src, n_ccy = len(digest_prefs.SOURCE_KEYS), len(digest_prefs.CCY_OPTIONS)
    kb.adjust(4, 4, 1, *_rows(n_src, 3), *_rows(n_ccy, 3), 1, 1)
    return kb.as_markup()


def alerts_menu(alerts: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    """alerts: список (id, подпись)."""
    kb = InlineKeyboardBuilder()
    for alert_id, label in alerts:
        kb.button(text=f"❌ {label}", callback_data=Settings(action="alert_del", value=str(alert_id)))
    kb.button(text=_("➕ Добавить"), callback_data=Settings(action="alert_new"))
    kb.button(text=_("⬅️ Назад"), callback_data=Settings(action="open"))
    kb.adjust(1)
    return kb.as_markup()


def alert_kind_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=_("⭐ Лучший курс: наличные"), callback_data=BestAlert(step="ccy", kind="best_cash"))
    kb.button(text=_("⭐ Лучший курс: карта"), callback_data=BestAlert(step="ccy", kind="best_card"))
    kb.button(text=_("🥇 Металлы НБУ"), callback_data=AssetAlert(step="code", kind="metal"))
    kb.button(text=_("₿ Криптовалюты"), callback_data=AssetAlert(step="code", kind="crypto"))
    for source in Source:
        kb.button(text=source.short, callback_data=Settings(action="alert_kind", value=source.value))
    kb.button(text=_("⬅️ Назад"), callback_data=Settings(action="alerts"))
    n = len(Source)
    kb.adjust(2, 2, *([2] * (n // 2)), *([1] if n % 2 else []), 1)
    return kb.as_markup()


def best_ccy_menu(kind: best_alerts.BestKind) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for ccy in best_alerts.CCYS:
        kb.button(text=ccy, callback_data=BestAlert(step="side", kind=kind, ccy=ccy))
    kb.button(text=_("⬅️ Назад"), callback_data=Settings(action="alert_new"))
    kb.adjust(len(best_alerts.CCYS), 1)
    return kb.as_markup()


def best_side_menu(kind: best_alerts.BestKind, ccy: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=_("🛒 Где-то можно купить {ccy} дешевле…").format(ccy=ccy),
              callback_data=BestAlert(step="thr", kind=kind, ccy=ccy, side="sale"))
    kb.button(text=_("💰 Где-то можно продать {ccy} дороже…").format(ccy=ccy),
              callback_data=BestAlert(step="thr", kind=kind, ccy=ccy, side="buy"))
    kb.button(text=_("⬅️ Назад"), callback_data=BestAlert(step="ccy", kind=kind))
    kb.adjust(1)
    return kb.as_markup()


def best_threshold_menu(kind: best_alerts.BestKind, ccy: str, side: Literal["sale", "buy"], rate: Decimal) -> InlineKeyboardMarkup:
    """Порог только в выгодную сторону: для покупки ниже текущего лучшего курса, для продажи выше."""
    kb = InlineKeyboardBuilder()
    above, below = target_presets(rate)
    targets = below if side == "sale" else above
    sign = "≤" if side == "sale" else "≥"
    for v in targets:
        kb.button(text=f"{sign} {_fmt(v)}", callback_data=BestAlert(step="set", kind=kind, ccy=ccy, side=side, target=_fmt(v)))
    kb.button(text=_("⬅️ Назад"), callback_data=BestAlert(step="side", kind=kind, ccy=ccy))
    kb.adjust(len(targets) or 1, 1)
    return kb.as_markup()


def alert_ccy_menu(kind: Source, currencies: list[str]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for ccy in currencies:
        kb.button(text=ccy, callback_data=Settings(action="alert_ccy", value=f"{kind.value}|{ccy}"))
    kb.button(text=_("⬅️ Назад"), callback_data=Settings(action="alert_new"))
    kb.adjust(*([3] * ((len(currencies) + 2) // 3)), 1)
    return kb.as_markup()


def alert_side_menu(kind: Source, ccy: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=_("Продажа (вы покупаете валюту)"), callback_data=Settings(action="alert_side", value=f"{kind.value}|{ccy}|sale"))
    kb.button(text=_("Покупка (вы продаёте валюту)"), callback_data=Settings(action="alert_side", value=f"{kind.value}|{ccy}|buy"))
    kb.button(text=_("⬅️ Назад"), callback_data=Settings(action="alert_kind", value=kind.value))
    kb.adjust(1)
    return kb.as_markup()


def target_step(rate: Decimal) -> Decimal:
    """Шаг «круглых» порогов: для доллара 0.5 грн, для злотого 0.1, для иены 0.001;
    для цен металлов и криптовалют (сотни и тысячи) крупнее."""
    if rate >= 100000:
        return Decimal("1000")
    if rate >= 10000:
        return Decimal("100")
    if rate >= 1000:
        return Decimal("10")
    if rate >= 100:
        return Decimal("1")
    if rate >= 30:
        return Decimal("0.5")
    if rate >= 3:
        return Decimal("0.1")
    if rate >= Decimal("0.3"):
        return Decimal("0.01")
    return Decimal("0.001")


def target_presets(rate: Decimal) -> tuple[list[Decimal], list[Decimal]]:
    """Три круглых порога выше текущего курса и три ниже."""
    step = target_step(rate)
    up = (rate / step).to_integral_value(ROUND_CEILING) * step
    if up == rate:
        up += step
    down = (rate / step).to_integral_value(ROUND_FLOOR) * step
    if down == rate:
        down -= step
    above = [up + step * i for i in range(3)]
    below = [d for d in (down - step * i for i in range(3)) if d > 0]
    return above, below


def _fmt(v: Decimal) -> str:
    return format(v.normalize(), "f")


def alert_threshold_menu(kind: Source, ccy: str, side: str = "sale", rate: Decimal | None = None) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    base = f"{kind.value}|{ccy}|{side}|"
    for t in THRESHOLDS:
        kb.button(text=f"±{t}%", callback_data=Settings(action="alert_thr", value=f"{base}p{t}"))
    sizes = [4]
    if rate is not None:
        above, below = target_presets(rate)
        for v in above:
            kb.button(text=f"≥ {_fmt(v)}", callback_data=Settings(action="alert_thr", value=f"{base}a{_fmt(v)}"))
        for v in below:
            kb.button(text=f"≤ {_fmt(v)}", callback_data=Settings(action="alert_thr", value=f"{base}b{_fmt(v)}"))
        sizes += [len(above), len(below)]
    kb.button(text=_("✏️ Свой порог"), callback_data=Settings(action="alert_custom", value=f"{kind.value}|{ccy}|{side}"))
    sizes.append(1)
    back = (Settings(action="alert_kind", value=kind.value) if kind is Source.NBU
            else Settings(action="alert_ccy", value=f"{kind.value}|{ccy}"))
    kb.button(text=_("⬅️ Назад"), callback_data=back)
    kb.adjust(*sizes, 1)
    return kb.as_markup()


def alert_custom_menu(kind: Source, ccy: str, side: str) -> InlineKeyboardMarkup:
    """Под просьбой написать порог: вернуться к готовым порогам."""
    kb = InlineKeyboardBuilder()
    back = (Settings(action="alert_ccy", value=f"{kind.value}|{ccy}") if kind is Source.NBU
            else Settings(action="alert_side", value=f"{kind.value}|{ccy}|{side}"))
    kb.button(text=_("⬅️ Назад"), callback_data=back)
    return kb.as_markup()


def asset_code_menu(kind: asset_alerts.AssetKind) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for code in asset_alerts.codes(kind):
        kb.button(text=asset_alerts.code_title(kind, code), callback_data=AssetAlert(step="thr", kind=kind, code=code))
    kb.button(text=_("⬅️ Назад"), callback_data=Settings(action="alert_new"))
    n = len(asset_alerts.codes(kind))
    kb.adjust(*([2] * (n // 2)), *([1] if n % 2 else []), 1)
    return kb.as_markup()


def asset_threshold_menu(kind: asset_alerts.AssetKind, code: str, value: Decimal) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for t in THRESHOLDS:
        kb.button(text=f"±{t}%", callback_data=AssetAlert(step="set", kind=kind, code=code, spec=f"p{t}"))
    above, below = target_presets(value)
    for v in above:
        kb.button(text=f"≥ {_fmt(v)}", callback_data=AssetAlert(step="set", kind=kind, code=code, spec=f"a{_fmt(v)}"))
    for v in below:
        kb.button(text=f"≤ {_fmt(v)}", callback_data=AssetAlert(step="set", kind=kind, code=code, spec=f"b{_fmt(v)}"))
    kb.button(text=_("✏️ Свой порог"), callback_data=AssetAlert(step="custom", kind=kind, code=code))
    kb.button(text=_("⬅️ Назад"), callback_data=AssetAlert(step="code", kind=kind))
    kb.adjust(4, len(above), len(below), 1, 1)
    return kb.as_markup()


def asset_custom_menu(kind: asset_alerts.AssetKind, code: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=_("⬅️ Назад"), callback_data=AssetAlert(step="thr", kind=kind, code=code))
    return kb.as_markup()


def alert_message_menu(kind: Source | str, alert_id: int | None, ccy: str = "USD") -> InlineKeyboardMarkup:
    """Кнопки под сработавшим уведомлением. kind: источник, best_cash / best_card или metal / crypto."""
    kb = InlineKeyboardBuilder()
    if isinstance(kind, Source):
        kb.button(text=_("💵 Курсы"), callback_data=Nav(screen="rates", kind=kind.value))
    elif kind == "metal":
        kb.button(text=_("🥇 Металлы"), callback_data=Nav(screen="metals"))
    elif kind == "crypto":
        kb.button(text=_("₿ Криптовалюты"), callback_data=Nav(screen="crypto"))
    else:
        cmp_ccy = ccy if ccy in COMPARE_CCYS else "USD"
        kb.button(text=_("📊 Сравнение"), callback_data=Cmp(ccy=cmp_ccy, kind=best_alerts.BEST_KINDS[kind]))
    if alert_id is not None:
        kb.button(text=_("🔕 Отключить"), callback_data=Settings(action="alert_del", value=str(alert_id)))
    kb.button(text=_("🔔 Уведомления"), callback_data=Settings(action="alerts"))
    kb.adjust(3)
    return kb.as_markup()


CONV_SOURCES = list(Source)
CONV_AMOUNTS = ["100", "500", "1000", "5000"]


def converter_menu(source: Source, ccy: str, direction: Direction, currencies: list[str]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    sizes = []
    for s in CONV_SOURCES:
        kb.button(text=("✅ " if s is source else "") + s.short, callback_data=Conv(src=s.value, ccy=ccy, dir=direction))
    sizes += [3] * (len(CONV_SOURCES) // 3) + ([len(CONV_SOURCES) % 3] if len(CONV_SOURCES) % 3 else [])
    for c in currencies:
        kb.button(text=("✅ " if c == ccy else "") + c, callback_data=Conv(src=source.value, ccy=c, dir=direction))
    sizes += [5] * (len(currencies) // 5) + ([len(currencies) % 5] if len(currencies) % 5 else [])
    directions: tuple[tuple[Direction, str], ...] = (("buy", f"UAH → {ccy}"), ("sell", f"{ccy} → UAH"))
    for d, title in directions:
        kb.button(text=("✅ " if d == direction else "") + title, callback_data=Conv(src=source.value, ccy=ccy, dir=d))
    sizes.append(2)
    for a in CONV_AMOUNTS:
        kb.button(text=a, callback_data=Conv(src=source.value, ccy=ccy, dir=direction, amount=a))
    sizes.append(len(CONV_AMOUNTS))
    kb.button(text=_("⬅️ Меню"), callback_data=Nav(screen="menu"))
    sizes.append(1)
    kb.adjust(*sizes)
    return kb.as_markup()


PERIOD_TITLES = {7: N_("Неделя"), 30: N_("Месяц"), 90: N_("3 месяца"), 365: N_("Год")}


def chart_menu(source: Source, ccy: str, days: int, currencies: list[str]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for d, title in PERIOD_TITLES.items():
        kb.button(text=("✅ " if d == days else "") + _(title), callback_data=Chart(src=source.value, ccy=ccy, days=d))
    sizes = [len(PERIOD_TITLES)]
    for c in currencies:
        kb.button(text=("✅ " if c == ccy else "") + c, callback_data=Chart(src=source.value, ccy=c, days=days))
    sizes += [5] * (len(currencies) // 5) + ([len(currencies) % 5] if len(currencies) % 5 else [])
    if source.kind in ("cash", "card"):
        kb.button(text=_("📊 Все банки на одном графике"), callback_data=Chart(src=f"all_{source.kind}", ccy=_cmp_ccy(ccy), days=days))
        sizes.append(1)
    kb.button(text=_("✖️ Закрыть"), callback_data=Chart(src=source.value, ccy=ccy, days=days, act="close"))
    sizes.append(1)
    kb.adjust(*sizes)
    return kb.as_markup()


def _cmp_ccy(ccy: str) -> str:
    return ccy if ccy in COMPARE_CCYS else "USD"


def multi_chart_menu(src: str, ccy: str, days: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for d, title in PERIOD_TITLES.items():
        kb.button(text=("✅ " if d == days else "") + _(title), callback_data=Chart(src=src, ccy=ccy, days=d))
    for c in COMPARE_CCYS:
        kb.button(text=("✅ " if c == ccy else "") + c, callback_data=Chart(src=src, ccy=c, days=days))
    for key, title in MULTI_TITLES.items():
        kb.button(text=("✅ " if key == src else "") + _(title), callback_data=Chart(src=key, ccy=ccy, days=days))
    kb.button(text=_("✖️ Закрыть"), callback_data=Chart(src=src, ccy=ccy, days=days, act="close"))
    kb.adjust(len(PERIOD_TITLES), len(COMPARE_CCYS), len(MULTI_TITLES), 1)
    return kb.as_markup()


COMPARE_CCYS = ["USD", "EUR", "PLN", "GBP"]


def compare_menu(ccy: str, kind: CmpKind) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for c in COMPARE_CCYS:
        kb.button(text=("✅ " if c == ccy else "") + c, callback_data=Cmp(ccy=c, kind=kind))
    for k, title in CMP_KINDS:
        kb.button(text=("✅ " if k == kind else "") + _(title), callback_data=Cmp(ccy=ccy, kind=k))
    kb.button(text=_("🔄 Обновить"), callback_data=Cmp(ccy=ccy, kind=kind))
    kb.button(text=_("⬅️ Меню"), callback_data=Nav(screen="menu"))
    kb.adjust(len(COMPARE_CCYS), 2, 2)
    return kb.as_markup()
