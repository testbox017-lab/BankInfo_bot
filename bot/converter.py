"""Пересчёт сумм по курсу банка."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .services.models import CurrencyRate

MAX_AMOUNT = Decimal("1000000000000")


@dataclass(frozen=True)
class Conversion:
    amount: Decimal
    result: Decimal
    rate: Decimal
    from_ccy: str
    to_ccy: str
    rate_kind: str  # какой курс применён: «продажи», «покупки» или «» (единый курс)


def convert(rate: CurrencyRate, amount: Decimal, direction: str) -> Conversion:
    """direction=buy: меняем гривны на валюту, банк продаёт валюту по курсу продажи.
    direction=sell: меняем валюту на гривны, банк покупает по курсу покупки."""
    single = rate.buy == rate.sale
    if direction == "buy":
        return Conversion(amount, amount / rate.sale, rate.sale, rate.base_ccy, rate.ccy, "" if single else "продажи")
    return Conversion(amount, amount * rate.buy, rate.buy, rate.ccy, rate.base_ccy, "" if single else "покупки")


def parse_amount(text: str) -> Decimal | None:
    """«1 000,50» -> Decimal('1000.50'); мусор, ноль и отрицательные -> None."""
    cleaned = text.strip().replace(" ", "").replace(" ", "").replace(",", ".")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not value.is_finite() or value <= 0 or value >= MAX_AMOUNT:
        return None
    return value
