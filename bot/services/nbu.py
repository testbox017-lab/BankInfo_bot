"""Официальные курсы НБУ (валюты и банковские металлы): https://bank.gov.ua/ua/open-data/api-dev"""
from datetime import datetime
from decimal import Decimal

import aiohttp

from .models import CurrencyRate, MetalPrice
from .sources import POPULAR

URL = "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange"

# Порядок вывода и названия
METALS = {
    "XAU": "Золото",
    "XAG": "Серебро",
    "XPT": "Платина",
    "XPD": "Палладий",
}


def parse_metals(payload: list[dict]) -> list[MetalPrice]:
    by_code = {item["cc"]: item for item in payload if item.get("cc") in METALS}
    return [
        MetalPrice(
            code=code,
            name=name,
            uah_per_ounce=Decimal(str(by_code[code]["rate"])),
            date=datetime.strptime(by_code[code]["exchangedate"], "%d.%m.%Y").date(),
        )
        for code, name in METALS.items()
        if code in by_code
    ]


def parse_rates(payload: list[dict]) -> list[CurrencyRate]:
    """У НБУ один курс, поэтому buy == sale."""
    by_code = {item["cc"]: item for item in payload if item.get("cc") in POPULAR}
    rates = []
    for code in POPULAR:
        if code in by_code:
            rate = Decimal(str(by_code[code]["rate"]))
            rates.append(CurrencyRate(ccy=code, base_ccy="UAH", buy=rate, sale=rate))
    return rates


async def fetch_all(session: aiohttp.ClientSession) -> list[dict]:
    async with session.get(URL, params={"json": ""}) as resp:
        resp.raise_for_status()
        return await resp.json(content_type=None)


async def fetch_metals(session: aiohttp.ClientSession) -> list[MetalPrice]:
    return parse_metals(await fetch_all(session))
