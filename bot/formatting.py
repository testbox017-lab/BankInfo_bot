from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from html import escape

from .services.models import CurrencyRate, MetalPrice
from .services.sources import Source

FLAGS = {
    "USD": "🇺🇸", "EUR": "🇪🇺", "PLN": "🇵🇱", "GBP": "🇬🇧", "CHF": "🇨🇭", "CZK": "🇨🇿",
    "CAD": "🇨🇦", "JPY": "🇯🇵", "CNY": "🇨🇳", "TRY": "🇹🇷", "BTC": "₿",
}

# Названия валют: показываем в скобках после кода
CURRENCY_NAMES = {
    "USD": "доллар США", "EUR": "евро", "PLN": "польский злотый", "GBP": "британский фунт",
    "CHF": "швейцарский франк", "CZK": "чешская крона", "CAD": "канадский доллар", "JPY": "японская иена",
    "CNY": "китайский юань", "TRY": "турецкая лира", "BTC": "биткоин", "UAH": "гривна",
}


def ccy_name(ccy: str) -> str:
    """«USD» -> «USD (доллар США)»; неизвестный код остаётся как есть."""
    name = CURRENCY_NAMES.get(ccy)
    return f"{ccy} ({name})" if name else ccy


def money(value: Decimal, places: str = "0.01") -> str:
    q = value.quantize(Decimal(places), rounding=ROUND_HALF_UP)
    whole, _, frac = f"{q:f}".partition(".")
    sign = "-" if whole.startswith("-") else ""
    whole = f"{abs(int(whole)):,}".replace(",", " ")
    return f"{sign}{whole}.{frac}" if frac else sign + whole


def rate_str(value: Decimal) -> str:
    """Курс: 2 знака, для дешёвых валют (иена) 4."""
    return money(value, "0.0001" if abs(value) < 1 else "0.01")


def rate_line(r: CurrencyRate) -> str:
    flag = FLAGS.get(r.ccy, "💱")
    if r.buy == r.sale:
        return f"{flag} <b>{escape(r.ccy)}</b> ({_name(r.ccy)}): {rate_str(r.sale)} {escape(r.base_ccy)}"
    return (
        f"{flag} <b>{escape(r.ccy)}</b> ({_name(r.ccy)}): покупка {rate_str(r.buy)} / продажа {rate_str(r.sale)} {escape(r.base_ccy)}"
    )


def _name(ccy: str) -> str:
    return escape(CURRENCY_NAMES.get(ccy, "валюта"))


def format_rates(rates: list[CurrencyRate], source: Source, now: datetime, only: list[str] | None = None) -> str:
    lines = [f"<b>Курсы: {source.title}</b>", ""]
    if only is not None:
        rates = [r for r in rates if r.ccy in only]
    if not rates:
        lines.append("Банк сейчас не вернул курсы.")
    lines += [rate_line(r) for r in rates]
    if source is Source.MONO and any(r.buy == r.sale for r in rates):
        lines += ["", "<i>Где одно число, это кросс-курс Монобанка.</i>"]
    lines += ["", f"<i>Обновлено {now:%d.%m.%Y %H:%M}</i>"]
    return "\n".join(lines)


def format_metals(metals: list[MetalPrice]) -> str:
    lines = ["<b>Банковские металлы, курс НБУ</b>", ""]
    if not metals:
        lines.append("НБУ сейчас не вернул цены на металлы.")
    for m in metals:
        lines.append(
            f"<b>{m.name}</b>: {money(m.uah_per_ounce)} ₴ за унцию ({money(m.uah_per_gram)} ₴ за грамм)"
        )
    if metals:
        lines += ["", f"<i>Курс на {metals[0].date:%d.%m.%Y}</i>"]
    return "\n".join(lines)
