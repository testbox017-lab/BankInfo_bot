from datetime import date, datetime
from decimal import Decimal

import aiohttp
import pytest
from aiohttp import web

from bot.formatting import format_metals, format_rates, money
from bot.services import mono, nbu, privat
from bot.services.cache import TTLCache
from bot.services.sources import Source

# Формат ответов взят из документации API
PRIVAT_SAMPLE = [
    {"ccy": "EUR", "base_ccy": "UAH", "buy": "48.10000", "sale": "49.10000"},
    {"ccy": "USD", "base_ccy": "UAH", "buy": "41.55000", "sale": "42.15000"},
]
NBU_SAMPLE = [
    {"r030": 840, "txt": "Долар США", "rate": 41.7, "cc": "USD", "exchangedate": "01.12.2026"},
    {"r030": 392, "txt": "Єна", "rate": 0.27815, "cc": "JPY", "exchangedate": "01.12.2026"},
    {"r030": 978, "txt": "Євро", "rate": 48.3, "cc": "EUR", "exchangedate": "01.12.2026"},
    {"r030": 36, "txt": "Австралійський долар", "rate": 27.1, "cc": "AUD", "exchangedate": "01.12.2026"},
    {"r030": 961, "txt": "Срібло", "rate": 1350.5, "cc": "XAG", "exchangedate": "01.12.2026"},
    {"r030": 959, "txt": "Золото", "rate": 172000.12, "cc": "XAU", "exchangedate": "01.12.2026"},
    {"r030": 964, "txt": "Паладій", "rate": 42000, "cc": "XPD", "exchangedate": "01.12.2026"},
    {"r030": 962, "txt": "Платина", "rate": 40000.5, "cc": "XPT", "exchangedate": "01.12.2026"},
]


MONO_SAMPLE = [
    {"currencyCodeA": 840, "currencyCodeB": 980, "date": 1764583206, "rateBuy": 41.6, "rateSell": 42.0505},
    {"currencyCodeA": 978, "currencyCodeB": 980, "date": 1764583206, "rateBuy": 48.2, "rateSell": 48.7995},
    {"currencyCodeA": 978, "currencyCodeB": 840, "date": 1764583206, "rateBuy": 1.155, "rateSell": 1.165},
    {"currencyCodeA": 985, "currencyCodeB": 980, "date": 1764590000, "rateCross": 11.5321},
    {"currencyCodeA": 36, "currencyCodeB": 980, "date": 1764590000, "rateCross": 27.3},
]


def test_parse_mono():
    rates = mono.parse_rates(MONO_SAMPLE)
    assert [r.ccy for r in rates] == ["USD", "EUR", "PLN"]  # EUR/USD и редкие валюты отброшены
    assert (rates[0].buy, rates[0].sale) == (Decimal("41.6"), Decimal("42.0505"))
    assert rates[2].buy == rates[2].sale == Decimal("11.5321")  # только кросс-курс


def test_parse_nbu_rates():
    rates = nbu.parse_rates(NBU_SAMPLE)
    assert [r.ccy for r in rates] == ["USD", "EUR", "JPY"]
    assert rates[0].buy == rates[0].sale == Decimal("41.7")


def test_parse_privat():
    rates = privat.parse_rates(PRIVAT_SAMPLE)
    assert [r.ccy for r in rates] == ["EUR", "USD"]
    assert rates[1].buy == Decimal("41.55")


def test_parse_nbu_keeps_only_metals_in_order():
    metals = nbu.parse_metals(NBU_SAMPLE)
    assert [m.code for m in metals] == ["XAU", "XAG", "XPT", "XPD"]
    assert metals[0].date == date(2026, 12, 1)
    assert round(metals[0].uah_per_gram, 2) == Decimal("5529.93")


def test_money():
    assert money(Decimal("172000.125")) == "172 000.13"
    assert money(Decimal("41.5")) == "41.50"
    assert money(Decimal("-0.5")) == "-0.50"


def test_format():
    text = format_rates(privat.parse_rates(PRIVAT_SAMPLE), Source.PRIVAT_CASHLESS, datetime(2026, 12, 1, 14, 0))
    assert "безналичный" in text and "USD" in text and "42.15" in text
    nbu_text = format_rates(nbu.parse_rates(NBU_SAMPLE), Source.NBU, datetime(2026, 12, 1, 14, 0))
    assert "USD</b> (доллар США): 41.70 UAH" in nbu_text and "(японская иена)" in nbu_text and "0.2782" in nbu_text and "покупка" not in nbu_text
    mono_text = format_rates(mono.parse_rates(MONO_SAMPLE), Source.MONO, datetime(2026, 12, 1, 14, 0))
    assert "покупка 41.60 / продажа 42.05" in mono_text and "кросс-курс" in mono_text
    assert "Золото" in format_metals(nbu.parse_metals(NBU_SAMPLE))


async def test_cache_reuses_value_until_ttl():
    now = [0.0]
    cache = TTLCache(10, clock=lambda: now[0])
    calls = 0

    async def fetch():
        nonlocal calls
        calls += 1
        return calls

    assert await cache.get_or_fetch("k", fetch) == 1
    now[0] = 5
    assert await cache.get_or_fetch("k", fetch) == 1
    now[0] = 11
    assert await cache.get_or_fetch("k", fetch) == 2


async def test_cache_returns_stale_value_when_api_fails():
    now = [0.0]
    cache = TTLCache(10, clock=lambda: now[0])

    async def ok():
        return "old"

    async def broken():
        raise RuntimeError("429")

    with pytest.raises(RuntimeError):
        await cache.get_or_fetch("k", broken)  # нечего отдать взамен
    with pytest.raises(RuntimeError):
        await cache.get_or_fetch("k", ok)  # минуту после ошибки в API не ходим, сразу ошибка
    now[0] = 61
    assert await cache.get_or_fetch("k", ok) == "old"
    now[0] = 100
    assert await cache.get_or_fetch("k", broken) == "old"


async def test_cache_does_not_hammer_api_after_failure():
    now = [0.0]
    cache = TTLCache(10, clock=lambda: now[0])
    calls = 0

    async def flaky():
        nonlocal calls
        calls += 1
        if calls > 1:
            raise RuntimeError("down")
        return "v1"

    assert await cache.get_or_fetch("k", flaky) == "v1"
    now[0] = 11
    assert await cache.get_or_fetch("k", flaky) == "v1"  # ошибка, отдали старое
    for t in (12, 30, 70):
        now[0] = t
        assert await cache.get_or_fetch("k", flaky) == "v1"
    assert calls == 2  # между 11 и 71 с в API не ходили
    now[0] = 72
    await cache.get_or_fetch("k", flaky)
    assert calls == 3


@pytest.fixture
async def fake_api():
    seen = {}

    async def privat_handler(request):
        seen["coursid"] = request.query.get("coursid")
        return web.json_response(PRIVAT_SAMPLE)

    async def mono_handler(request):
        return web.json_response(MONO_SAMPLE)

    async def nbu_handler(request):
        return web.json_response(NBU_SAMPLE)

    app = web.Application()
    app.router.add_get("/privat", privat_handler)
    app.router.add_get("/nbu", nbu_handler)
    app.router.add_get("/mono", mono_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}", seen
    await runner.cleanup()


async def test_fetch_over_http(fake_api, monkeypatch):
    base, seen = fake_api
    monkeypatch.setattr(privat, "URL", base + "/privat")
    monkeypatch.setattr(nbu, "URL", base + "/nbu")
    monkeypatch.setattr(mono, "URL", base + "/mono")
    async with aiohttp.ClientSession() as s:
        rates = await privat.fetch_rates(s, cash=False)
        metals = await nbu.fetch_metals(s)
        mono_rates = await mono.fetch_rates(s)
    assert seen["coursid"] == "11"
    assert len(rates) == 2 and len(metals) == 4 and len(mono_rates) == 3


def test_parse_amount():
    from bot.converter import parse_amount
    assert parse_amount("1 000,50") == Decimal("1000.50")
    assert parse_amount("2500") == Decimal("2500")
    for bad in ("", "abc", "0", "-5", "NaN", "inf", "1e20"):
        assert parse_amount(bad) is None, bad



def test_parse_nbu_history():
    payload = [
        {"exchangedate": "02.12.2026", "cc": "JPY", "rate": 27.8, "units": 100, "rate_per_unit": 0.278},
        {"exchangedate": "01.12.2026", "cc": "JPY", "rate": 27.5, "units": 100},
    ]
    assert nbu.parse_history(payload) == [(date(2026, 12, 1), Decimal("0.275")), (date(2026, 12, 2), Decimal("0.278"))]


def test_render_chart_png():
    from datetime import timedelta, timezone
    from zoneinfo import ZoneInfo

    from bot.charts import render
    from bot.history import ChartData, Series
    end = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    xs = [end - timedelta(days=30 - i) for i in range(31)]
    data = ChartData([Series("Продажа", xs, [42 + i / 30 for i in range(31)]),
                      Series("Покупка", xs, [41.5 + i / 30 for i in range(31)])], xs[0], end)
    png = render(data, "USD/UAH · Монобанк · месяц", ZoneInfo("Europe/Kyiv"))
    assert png[:4] == b"\x89PNG" and len(png) > 10_000


async def test_cache_logs_source_failure_without_traceback(caplog):
    import logging

    from bot.services.sites import ParseError

    now = [0.0]
    cache = TTLCache(10, clock=lambda: now[0])

    async def ok():
        return "old"

    async def make(exc):
        async def fetch():
            raise exc
        return fetch

    assert await cache.get_or_fetch("k", ok) == "old"
    for i, exc in enumerate((TimeoutError(), ParseError("Минфин: пусто"), RuntimeError("баг"))):
        now[0] = 100 * (i + 1)
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="bot.services.cache"):
            assert await cache.get_or_fetch("k", await make(exc)) == "old"
        (rec,) = caplog.records
        if isinstance(exc, RuntimeError):
            assert rec.exc_info  # неожиданная ошибка: Traceback нужен
        else:
            assert not rec.exc_info and type(exc).__name__ in rec.getMessage()
