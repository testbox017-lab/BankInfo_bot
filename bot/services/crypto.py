"""Курсы криптовалют.

Основной источник CoinGecko (бесплатный API без ключа): цена в долларах и гривнах и изменение
за 24 часа одним запросом на все монеты. https://docs.coingecko.com/reference/simple-price
Без ключа CoinGecko разрешает несколько запросов в минуту на IP; бот спрашивает раз в 5 минут
на всех пользователей (кэш), так что лимит не грозит при любом числе пользователей.

Если CoinGecko не ответил, берём цены в долларах с Binance (тоже публичный API без ключа),
а гривну считаем по официальному курсу доллара НБУ.
"""
import json
import logging
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import aiohttp

log = logging.getLogger(__name__)

COINGECKO_URL = "https://api.coingecko.com/api/v3/simple/price"
BINANCE_URL = "https://api.binance.com/api/v3/ticker/24hr"
MIN_TTL = 300  # цены меняются постоянно, но бесплатный API чаще спрашивать не стоит


@dataclass(frozen=True)
class Coin:
    code: str
    name: str
    gecko_id: str
    binance: str | None  # пара к USDT на Binance; None для самого USDT


# Порядок вывода
COINS = [
    Coin("BTC", "Bitcoin", "bitcoin", "BTCUSDT"),
    Coin("ETH", "Ethereum", "ethereum", "ETHUSDT"),
    Coin("USDT", "Tether", "tether", None),
    Coin("BNB", "BNB", "binancecoin", "BNBUSDT"),
    Coin("SOL", "Solana", "solana", "SOLUSDT"),
    Coin("XRP", "XRP", "ripple", "XRPUSDT"),
    Coin("TON", "Toncoin", "the-open-network", "TONUSDT"),
    Coin("DOGE", "Dogecoin", "dogecoin", "DOGEUSDT"),
]
BY_CODE = {c.code: c for c in COINS}


@dataclass(frozen=True)
class CryptoPrice:
    code: str
    name: str
    usd: Decimal
    uah: Decimal | None
    change_24h: Decimal | None  # проценты


class CryptoError(Exception):
    """Источник ответил, но цен в ответе нет."""


def _dec(v: object) -> Decimal | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        d = Decimal(str(v))
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def parse_coingecko(payload: object) -> list[CryptoPrice]:
    """{"bitcoin": {"usd": 97000, "uah": 4050000, "usd_24h_change": -1.23}, ...}"""
    if not isinstance(payload, dict):
        raise CryptoError("CoinGecko: ответ не объект")
    prices = []
    for coin in COINS:
        item = payload.get(coin.gecko_id)
        if not isinstance(item, dict):
            continue
        usd = _dec(item.get("usd"))
        if usd is None or usd <= 0:
            continue
        uah = _dec(item.get("uah"))
        prices.append(CryptoPrice(coin.code, coin.name, usd, uah if uah and uah > 0 else None,
                                  _dec(item.get("usd_24h_change"))))
    if not prices:
        raise CryptoError("CoinGecko: в ответе нет цен")
    return prices


def parse_binance(payload: object, usd_uah: Decimal | None) -> list[CryptoPrice]:
    """[{"symbol": "BTCUSDT", "lastPrice": "97000.01", "priceChangePercent": "-1.230"}, ...]"""
    by_symbol = {}
    for item in payload if isinstance(payload, list) else []:
        if isinstance(item, dict) and isinstance(item.get("symbol"), str):
            by_symbol[item["symbol"]] = item
    prices = []
    for coin in COINS:
        if coin.binance is None:  # USDT к доллару 1:1 с точностью до долей процента
            usd: Decimal | None = Decimal(1)
            change: Decimal | None = None
        else:
            item = by_symbol.get(coin.binance)
            if item is None:
                continue
            usd, change = _dec(item.get("lastPrice")), _dec(item.get("priceChangePercent"))
        if usd is None or usd <= 0:
            continue
        prices.append(CryptoPrice(coin.code, coin.name, usd, usd * usd_uah if usd_uah else None, change))
    if len(prices) <= 1:  # один USDT без ответа биржи не в счёт
        raise CryptoError("Binance: в ответе нет цен")
    return prices


async def fetch_coingecko(session: aiohttp.ClientSession) -> list[CryptoPrice]:
    params = {
        "ids": ",".join(c.gecko_id for c in COINS),
        "vs_currencies": "usd,uah",
        "include_24hr_change": "true",
    }
    async with session.get(COINGECKO_URL, params=params) as resp:
        resp.raise_for_status()
        return parse_coingecko(await resp.json(content_type=None))


async def fetch_binance(session: aiohttp.ClientSession, usd_uah: Decimal | None) -> list[CryptoPrice]:
    symbols = json.dumps([c.binance for c in COINS if c.binance], separators=(",", ":"))
    async with session.get(BINANCE_URL, params={"symbols": symbols}) as resp:
        resp.raise_for_status()
        return parse_binance(await resp.json(content_type=None), usd_uah)
