"""Честное время данных, повтор запросов и терпимый к мусору разбор ответов банков."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import aiohttp
import pytest
from aiohttp import web

from bot.formatting import format_metals, format_rates, freshness_line
from bot.handlers.common import rates_screen
from bot.services import nbu, privat
from bot.services import provider as provider_mod
from bot.services.models import CurrencyRate, MetalPrice
from bot.services.provider import DataProvider, with_retry
from bot.services.sources import Source
from tests.test_notifications import FakeProvider

KYIV = ZoneInfo("Europe/Kyiv")
NOW = datetime(2026, 12, 1, 15, 5, tzinfo=KYIV)
RATES = [CurrencyRate("USD", "UAH", Decimal("41"), Decimal("42"))]


def test_fresh_data_shows_fetch_time_not_now():
    fetched = NOW - timedelta(minutes=4)
    assert freshness_line(NOW, fetched) == "<i>Обновлено 01.12.2026 15:01</i>"
    assert "Обновлено 01.12.2026 15:01" in format_rates(RATES, Source.MONO, NOW, fetched_at=fetched)


def test_stale_data_is_marked():
    text = format_rates(RATES, Source.PRIVAT_CASH, NOW, fetched_at=NOW - timedelta(minutes=45))
    assert "не отвечает, показаны данные на 14:20" in text and "Обновлено" not in text
    old = freshness_line(NOW, NOW - timedelta(days=1, minutes=5))
    assert "30.11.2026 15:00" in old


def test_metals_warn_only_when_stale():
    metals = [MetalPrice("XAU", "Золото", Decimal("170000"), NOW.date())]
    assert "не отвечает" not in format_metals(metals, NOW, NOW - timedelta(minutes=3))
    assert "не отвечает" in format_metals(metals, NOW, NOW - timedelta(hours=2))


async def test_rates_screen_uses_provider_freshness():
    class Stale(FakeProvider):
        def freshness(self, source):
            return datetime.now(timezone.utc) - timedelta(hours=1)

    text, _ = await rates_screen(Stale(), Source.MONO)
    assert "не отвечает" in text


def test_parsers_skip_broken_rows():
    rates = privat.parse_rates([
        {"ccy": "USD", "base_ccy": "UAH", "buy": "41.1", "sale": "41.6"},
        {"ccy": "EUR", "base_ccy": "UAH", "buy": None},
        {"ccy": "PLN", "base_ccy": "UAH", "buy": "x", "sale": "1"},
    ])
    assert [r.ccy for r in rates] == ["USD"]
    assert [r.ccy for r in nbu.parse_rates([{"cc": "USD", "rate": 41.7}, {"cc": "EUR"}])] == ["USD"]
    metals = nbu.parse_metals([
        {"cc": "XAU", "rate": 170000, "exchangedate": "01.12.2026"},
        {"cc": "XAG", "rate": 2000, "exchangedate": "кривая дата"},
    ])
    assert [m.code for m in metals] == ["XAU"]


async def test_with_retry_repeats_only_temporary_errors():
    calls = []

    async def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise aiohttp.ClientConnectionError("обрыв")
        return "ok"

    assert await with_retry(flaky, delay=0) == "ok" and len(calls) == 2

    calls.clear()

    async def too_many():
        calls.append(1)
        raise aiohttp.ClientResponseError(None, (), status=429)

    with pytest.raises(aiohttp.ClientResponseError):
        await with_retry(too_many, delay=0)
    assert len(calls) == 1  # 429 не повторяем


async def test_provider_retries_5xx_and_sends_user_agent(monkeypatch):
    seen = {"n": 0}

    async def handler(request):
        seen["n"] += 1
        seen["ua"] = request.headers.get("User-Agent")
        if seen["n"] == 1:
            return web.Response(status=502)
        return web.json_response([{"ccy": "USD", "base_ccy": "UAH", "buy": "41.1", "sale": "41.6"}])

    app = web.Application()
    app.router.add_get("/privat", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    monkeypatch.setattr(privat, "URL", f"http://127.0.0.1:{port}/privat")
    monkeypatch.setattr(provider_mod, "RETRY_DELAY", 0)
    p = DataProvider(300)
    try:
        assert p.freshness(Source.PRIVAT_CASH) is None
        rates = await p.rates(Source.PRIVAT_CASH)
        assert [r.ccy for r in rates] == ["USD"] and seen["n"] == 2
        assert seen["ua"].startswith("BankInfoBot/")
        assert p.freshness(Source.PRIVAT_CASH) is not None
    finally:
        await p.close()
        await runner.cleanup()
