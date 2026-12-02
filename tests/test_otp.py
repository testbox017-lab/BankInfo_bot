"""ОТП Банк: курсы из JSON, который подгружает страница курсов."""
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

from bot.services import sites
from bot.services.models import CurrencyRate
from bot.services.sources import BANK_TITLES, Source, bank_sources, kind_sources

OTP_JSON = (Path(__file__).parent / "fixtures" / "otp.json").read_text(encoding="utf-8")


def test_otp_real_answer():
    rates = sites.parse_otp(OTP_JSON)[Source.OTP_CARD]
    by = {r.ccy: r for r in rates}
    assert by["USD"] == CurrencyRate("USD", "UAH", D("45.1230"), D("45.4000"))
    assert by["EUR"].sale == D("49.5000") and "PLN" in by and "JPY" in by
    assert len(by) == len(rates)  # кросс-курсы EUR/USD и т. п. не попали


def test_otp_broken_answers():
    for bad in ["<html>Incapsula</html>", '{"result":1}', '{"items":[{"NAME":"EUR","CHANGE":"USD","BUY":"1.08","SELL":"1.09"}]}']:
        with pytest.raises(sites.ParseError):
            sites.parse_otp(bad)


def test_otp_url_has_date():
    assert "curr_date=02.12.2026" in sites.otp_url(date(2026, 12, 2))


def test_otp_in_menus():
    assert bank_sources("otp") == [Source.OTP_CARD]
    assert Source.OTP_CARD in kind_sources("card") and BANK_TITLES["otp"] == "ОТП Банк"
    assert len(Source.OTP_CARD.value) <= 16


async def test_otp_through_provider(monkeypatch):
    async def fake_fetch(session, url):
        assert "exchange_rate_by_date.php" in url
        return OTP_JSON

    monkeypatch.setattr(sites, "fetch_page", fake_fetch)
    from bot.services.provider import DataProvider
    p = DataProvider(300)
    try:
        rates = await p.rates(Source.OTP_CARD)
        assert any(r.ccy == "USD" for r in rates) and p.freshness(Source.OTP_CARD) is not None
    finally:
        await p.close()
