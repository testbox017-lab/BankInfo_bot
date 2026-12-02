"""Официальные курсы НБУ (валюты и банковские металлы): https://bank.gov.ua/ua/open-data/api-dev"""
import logging
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import aiohttp

from ..i18n import N_
from .models import CurrencyRate, MetalPrice
from .sources import POPULAR

log = logging.getLogger(__name__)

URL = "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange"

# Порядок вывода и названия (переводятся при выводе через _)
METALS = {
    "XAU": N_("Золото"),
    "XAG": N_("Серебро"),
    "XPT": N_("Платина"),
    "XPD": N_("Палладий"),
}


def parse_metals(payload: list[dict]) -> list[MetalPrice]:
    by_code = {item["cc"]: item for item in payload if item.get("cc") in METALS}
    metals = []
    for code, name in METALS.items():
        if code not in by_code:
            continue
        try:
            metals.append(MetalPrice(
                code=code,
                name=name,
                uah_per_ounce=Decimal(str(by_code[code]["rate"])),
                date=datetime.strptime(by_code[code]["exchangedate"], "%d.%m.%Y").date(),
            ))
        except (KeyError, TypeError, ValueError, InvalidOperation):
            log.warning("НБУ: пропускаю непонятную строку %r", by_code[code])
    return metals


def parse_rates(payload: list[dict]) -> list[CurrencyRate]:
    """У НБУ один курс, поэтому buy == sale."""
    by_code = {item["cc"]: item for item in payload if item.get("cc") in POPULAR}
    rates = []
    for code in POPULAR:
        if code in by_code:
            try:
                rate = Decimal(str(by_code[code]["rate"]))
            except (KeyError, InvalidOperation):
                log.warning("НБУ: пропускаю непонятную строку %r", by_code[code])
                continue
            rates.append(CurrencyRate(ccy=code, base_ccy="UAH", buy=rate, sale=rate))
    return rates


def rates_date(payload: list[dict]) -> date | None:
    """На какую дату курсы в ответе (exchangedate первой понятной строки)."""
    for item in payload:
        try:
            return datetime.strptime(item["exchangedate"], "%d.%m.%Y").date()
        except (KeyError, TypeError, ValueError):
            continue
    return None


async def fetch_all(session: aiohttp.ClientSession, on: date | None = None) -> list[dict]:
    """Все курсы НБУ на сегодня или на дату on."""
    params = {"json": ""} if on is None else {"date": f"{on:%Y%m%d}", "json": ""}
    async with session.get(URL, params=params) as resp:
        resp.raise_for_status()
        return await resp.json(content_type=None)


async def fetch_metals(session: aiohttp.ClientSession) -> list[MetalPrice]:
    return parse_metals(await fetch_all(session))


HISTORY_URL = "https://bank.gov.ua/NBU_Exchange/exchange_site"


def parse_history(payload: list[dict]) -> list[tuple[date, Decimal]]:
    """Архив курса одной валюты: [(дата, гривен за 1 единицу)], по возрастанию даты."""
    points = []
    for item in payload:
        rate = item.get("rate_per_unit")
        if rate is None:
            rate = Decimal(str(item["rate"])) / Decimal(str(item.get("units") or 1))
        points.append((datetime.strptime(item["exchangedate"], "%d.%m.%Y").date(), Decimal(str(rate))))
    return sorted(points)


async def fetch_history(session: aiohttp.ClientSession, ccy: str, start: date, end: date) -> list[tuple[date, Decimal]]:
    params = {
        "start": f"{start:%Y%m%d}", "end": f"{end:%Y%m%d}", "valcode": ccy.lower(),
        "sort": "exchangedate", "order": "asc", "json": "",
    }
    async with session.get(HISTORY_URL, params=params) as resp:
        resp.raise_for_status()
        return parse_history(await resp.json(content_type=None))
