"""Курсы валют ПриватБанка: https://api.privatbank.ua/#p24/exchange"""
import logging
from decimal import Decimal, InvalidOperation

import aiohttp

from .models import CurrencyRate

log = logging.getLogger(__name__)

URL = "https://api.privatbank.ua/p24api/pubinfo"
CASH_COURSE_ID = 5       # наличный курс в отделениях
CASHLESS_COURSE_ID = 11  # безналичный курс


def parse_rates(payload: list[dict]) -> list[CurrencyRate]:
    """Битую строку пропускаем с предупреждением, остальные курсы показываем.

    Берём только курсы к гривне с положительными числами: нулевой курс уронил бы конвертер
    и «100 usd» делением на ноль, а курс к другой валюте (раньше API отдавало BTC к USD)
    бот показал бы как гривны."""
    rates = []
    for item in payload:
        try:
            rate = CurrencyRate(
                ccy=item["ccy"],
                base_ccy=item["base_ccy"],
                buy=Decimal(str(item["buy"])),
                sale=Decimal(str(item["sale"])),
            )
        except (KeyError, TypeError, InvalidOperation):
            log.warning("ПриватБанк: пропускаю непонятную строку %r", item)
            continue
        if rate.base_ccy != "UAH" or not (rate.buy > 0 and rate.sale > 0):
            log.warning("ПриватБанк: пропускаю строку не к гривне или с нулевым курсом %r", item)
            continue
        rates.append(rate)
    return rates


async def fetch_rates(session: aiohttp.ClientSession, cash: bool) -> list[CurrencyRate]:
    params = {"exchange": "", "coursid": str(CASH_COURSE_ID if cash else CASHLESS_COURSE_ID)}
    async with session.get(URL, params=params) as resp:
        resp.raise_for_status()
        return parse_rates(await resp.json(content_type=None))
