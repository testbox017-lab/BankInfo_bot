"""Банковские металлы по курсу НБУ: https://bank.gov.ua/ua/open-data/api-dev"""
from datetime import datetime
from decimal import Decimal

import aiohttp

from .models import MetalPrice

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


async def fetch_metals(session: aiohttp.ClientSession) -> list[MetalPrice]:
    async with session.get(URL, params={"json": ""}) as resp:
        resp.raise_for_status()
        return parse_metals(await resp.json(content_type=None))
