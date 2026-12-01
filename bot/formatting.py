from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from html import escape

from .services.models import CurrencyRate, MetalPrice
from .services.privat import RateKind

FLAGS = {"USD": "🇺🇸", "EUR": "🇪🇺", "PLN": "🇵🇱", "GBP": "🇬🇧", "CHF": "🇨🇭", "CZK": "🇨🇿", "BTC": "₿"}
KIND_TITLES = {RateKind.CASH: "наличный", RateKind.CASHLESS: "безналичный"}


def money(value: Decimal, places: str = "0.01") -> str:
    q = value.quantize(Decimal(places), rounding=ROUND_HALF_UP)
    whole, _, frac = f"{q:f}".partition(".")
    whole = f"{int(whole):,}".replace(",", " ")
    return f"{whole}.{frac}" if frac else whole


def format_rates(rates: list[CurrencyRate], kind: RateKind, now: datetime) -> str:
    lines = [f"<b>Курсы ПриватБанка ({KIND_TITLES[kind]})</b>", ""]
    if not rates:
        lines.append("Банк сейчас не вернул курсы.")
    for r in rates:
        flag = FLAGS.get(r.ccy, "💱")
        lines.append(
            f"{flag} <b>{escape(r.ccy)}</b>: покупка {money(r.buy)} / продажа {money(r.sale)} {escape(r.base_ccy)}"
        )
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
