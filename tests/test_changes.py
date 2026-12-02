"""Изменение курса за сутки (▲▼)."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from bot.changes import day_changes
from bot.db.models import RateSnapshot
from bot.formatting import change_str, format_rates
from bot.notifications import build_digest
from bot.services.models import CurrencyRate
from bot.services.sources import Source
from tests.test_notifications import FakeProvider, sm  # noqa: F401  (фикстура sm)

KYIV = ZoneInfo("Europe/Kyiv")
NOW = datetime(2026, 12, 1, 15, 0, tzinfo=KYIV)


def snap(ts, ccy, sale):
    return RateSnapshot(source=Source.PRIVAT_CASH.value, ccy=ccy, ts=ts.astimezone(timezone.utc),
                        buy=Decimal(sale) - 1, sale=Decimal(sale))


def test_change_str():
    assert change_str(Decimal("0.15")) == " ▲0.15"
    assert change_str(Decimal("-0.2")) == " ▼0.20"
    assert change_str(Decimal("0.0021")) == " ▲0.0021"
    assert change_str(Decimal("0")) == "" and change_str(None) == ""


async def test_bank_change_vs_history_day_ago(sm):  # noqa: F811
    async with sm() as s:
        s.add_all([
            snap(NOW - timedelta(days=2), "USD", "41.50"),
            snap(NOW - timedelta(hours=30), "USD", "41.70"),  # действовал сутки назад
            snap(NOW - timedelta(hours=2), "USD", "41.95"),   # свежее суток, не учитывается
            snap(NOW - timedelta(hours=26), "EUR", "49.10"),
        ])
        await s.commit()
        rates = await FakeProvider().rates(Source.PRIVAT_CASH)
        changes = await day_changes(FakeProvider(), s, Source.PRIVAT_CASH, rates, NOW)
    assert changes == {"USD": Decimal("0.30"), "EUR": Decimal("-0.10")}
    text = format_rates(rates, Source.PRIVAT_CASH, NOW, changes=changes)
    assert "▲0.30" in text and "▼0.10" in text and "за сутки" in text


async def test_no_history_no_arrows(sm):  # noqa: F811
    rates = await FakeProvider().rates(Source.MONO)
    async with sm() as s:
        assert await day_changes(FakeProvider(), s, Source.MONO, rates, NOW) == {}
    assert await day_changes(FakeProvider(), None, Source.MONO, rates, NOW) == {}
    text = format_rates(rates, Source.MONO, NOW, changes={})
    assert "▲" not in text and "за сутки" not in text


async def test_nbu_change_from_yesterday_rate():
    class P(FakeProvider):
        asked = None

        async def nbu_rates_on(self, day):
            P.asked = day
            return [CurrencyRate("USD", "UAH", Decimal("41.90"), Decimal("41.90"))]

    rates = await P().rates(Source.NBU)
    assert await day_changes(P(), None, Source.NBU, rates, NOW) == {"USD": Decimal("-0.20")}
    assert P.asked == NOW.date() - timedelta(days=1)


async def test_source_error_does_not_break_screen():
    class P(FakeProvider):
        async def nbu_rates_on(self, day):
            raise TimeoutError

    rates = await P().rates(Source.NBU)
    assert await day_changes(P(), None, Source.NBU, rates, NOW) == {}


async def test_digest_has_arrows(sm):  # noqa: F811
    async with sm() as s:
        s.add(snap(NOW - timedelta(hours=25), "USD", "41.80"))
        await s.commit()
        text = await build_digest(FakeProvider(), NOW, s)
    assert "▲0.20" in text
