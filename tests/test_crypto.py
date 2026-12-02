"""Криптовалюты: разбор ответов CoinGecko и Binance, запасной источник, экран и формат."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from bot.formatting import crypto_price, format_crypto
from bot.services import crypto
from bot.services.crypto import CryptoError, CryptoPrice, parse_binance, parse_coingecko
from bot.services.models import CurrencyRate
from bot.services.provider import DataProvider
from bot.services.sources import Source

GECKO = {
    "bitcoin": {"usd": 97123.45, "uah": 4051234.5, "usd_24h_change": -1.2345},
    "ethereum": {"usd": 3456.7, "uah": 144000, "usd_24h_change": 2.06},
    "tether": {"usd": 1.0002, "uah": 41.72, "usd_24h_change": 0.01},
    "dogecoin": {"usd": 0.3456, "uah": 14.4},
    "solana": {"usd": None},
    "ripple": "oops",
}


def test_parse_coingecko_keeps_order_and_skips_garbage():
    prices = parse_coingecko(GECKO)
    assert [p.code for p in prices] == ["BTC", "ETH", "USDT", "DOGE"]
    btc = prices[0]
    assert btc.usd == Decimal("97123.45") and btc.uah == Decimal("4051234.5")
    assert btc.change_24h == Decimal("-1.2345")
    assert prices[3].change_24h is None


@pytest.mark.parametrize("payload", [{}, [], {"bitcoin": {"usd": 0}}, None])
def test_parse_coingecko_empty_raises(payload):
    with pytest.raises(CryptoError):
        parse_coingecko(payload)


def test_parse_binance_converts_with_nbu_rate():
    payload = [
        {"symbol": "BTCUSDT", "lastPrice": "97000.00", "priceChangePercent": "-1.500"},
        {"symbol": "ETHUSDT", "lastPrice": "3400.5", "priceChangePercent": "0.2"},
        {"symbol": "XXX"},
    ]
    prices = parse_binance(payload, Decimal("41.70"))
    assert [p.code for p in prices] == ["BTC", "ETH", "USDT"]
    assert prices[0].uah == Decimal("97000.00") * Decimal("41.70")
    assert prices[2].usd == 1 and prices[2].uah == Decimal("41.70")
    assert parse_binance(payload, None)[0].uah is None
    with pytest.raises(CryptoError):
        parse_binance([], Decimal("41.7"))


def test_crypto_price_precision():
    assert crypto_price(Decimal("97123.45")) == "97 123"
    assert crypto_price(Decimal("345.678")) == "345.68"
    assert crypto_price(Decimal("1.00021")) == "1.0002"
    assert crypto_price(Decimal("0.34567")) == "0.3457"


def test_format_crypto():
    now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
    text = format_crypto(parse_coingecko(GECKO), now, now - timedelta(minutes=2))
    assert "<b>BTC</b> (Bitcoin): $97 123 · 4 051 235 ₴ · ▼1.2%" in text
    assert "ETH" in text and "▲2.1%" in text
    assert "<b>DOGE</b> (Dogecoin): $0.3456 · 14 ₴" in text
    assert "не отвечает" not in text
    stale = format_crypto([CryptoPrice("BTC", "Bitcoin", Decimal(1), None, None)], now, now - timedelta(hours=1))
    assert "не отвечает" in stale and "₴" not in stale.splitlines()[2]


async def test_provider_falls_back_to_binance(monkeypatch):
    provider = DataProvider(cache_ttl=0)
    calls = []

    async def gecko(session):
        calls.append("gecko")
        raise CryptoError("down")

    async def binance(session, usd_uah):
        calls.append(("binance", usd_uah))
        return [CryptoPrice("BTC", "Bitcoin", Decimal(1), None, None)]

    async def rates(source):
        assert source is Source.NBU
        return [CurrencyRate("USD", "UAH", Decimal("41.7"), Decimal("41.7"))]

    monkeypatch.setattr(crypto, "fetch_coingecko", gecko)
    monkeypatch.setattr(crypto, "fetch_binance", binance)
    monkeypatch.setattr(provider, "rates", rates)
    try:
        prices = await provider.crypto()
        assert prices[0].code == "BTC"
        assert calls == ["gecko", ("binance", Decimal("41.7"))]
        assert provider.crypto_freshness() is not None
        # Второй запрос в пределах 5 минут берётся из кэша
        await provider.crypto()
        assert len(calls) == 2
    finally:
        await provider.close()
