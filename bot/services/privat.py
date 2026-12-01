"""Курсы валют ПриватБанка: https://api.privatbank.ua/#p24/exchange"""
from decimal import Decimal
from enum import Enum

import aiohttp

from .models import CurrencyRate

URL = "https://api.privatbank.ua/p24api/pubinfo"


class RateKind(str, Enum):
    CASH = "cash"          # наличный курс в отделениях
    CASHLESS = "cashless"  # безналичный (карточный) курс

    @property
    def course_id(self) -> int:
        return 5 if self is RateKind.CASH else 11


def parse_rates(payload: list[dict]) -> list[CurrencyRate]:
    return [
        CurrencyRate(
            ccy=item["ccy"],
            base_ccy=item["base_ccy"],
            buy=Decimal(str(item["buy"])),
            sale=Decimal(str(item["sale"])),
        )
        for item in payload
    ]


async def fetch_rates(session: aiohttp.ClientSession, kind: RateKind) -> list[CurrencyRate]:
    params = {"exchange": "", "coursid": str(kind.course_id)}
    async with session.get(URL, params=params) as resp:
        resp.raise_for_status()
        return parse_rates(await resp.json(content_type=None))
