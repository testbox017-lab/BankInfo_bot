"""Курсы валют Монобанка: https://api.monobank.ua/docs/ (GET /bank/currency).

API отдаёт коды валют по ISO 4217 цифрами и не чаще раза в 5 минут.
Для основных валют есть rateBuy/rateSell, для остальных только кросс-курс rateCross.
"""
from decimal import Decimal

import aiohttp

from .models import CurrencyRate
from .sources import POPULAR

URL = "https://api.monobank.ua/bank/currency"
MIN_TTL = 300  # чаще API не отвечает (429)

UAH = 980
ISO_NUMERIC = {
    840: "USD", 978: "EUR", 985: "PLN", 826: "GBP", 756: "CHF",
    203: "CZK", 124: "CAD", 392: "JPY", 156: "CNY", 949: "TRY",
}


def parse_rates(payload: list[dict]) -> list[CurrencyRate]:
    found: dict[str, CurrencyRate] = {}
    for item in payload:
        code = item.get("currencyCodeA")
        ccy = ISO_NUMERIC.get(code) if isinstance(code, int) else None
        if ccy is None or item.get("currencyCodeB") != UAH:
            continue
        buy, sale = item.get("rateBuy"), item.get("rateSell")
        if not (buy and sale):
            buy = sale = item.get("rateCross")
        if not buy:
            continue
        found[ccy] = CurrencyRate(ccy=ccy, base_ccy="UAH", buy=Decimal(str(buy)), sale=Decimal(str(sale)))
    return [found[c] for c in POPULAR if c in found]


async def fetch_rates(session: aiohttp.ClientSession) -> list[CurrencyRate]:
    async with session.get(URL) as resp:
        resp.raise_for_status()
        return parse_rates(await resp.json(content_type=None))
