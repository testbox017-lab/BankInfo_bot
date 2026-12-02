"""Курс НБУ на завтра: провайдер, экран НБУ и сводка."""
from datetime import date, datetime
from decimal import Decimal

from bot import notifications
from bot.formatting import format_nbu_next
from bot.keyboards import Nav
from bot.services import nbu
from bot.services.models import CurrencyRate
from bot.services.provider import DataProvider
from tests.test_flow import cb, env, msg  # noqa: F401
from tests.test_notifications import FakeProvider

TODAY = date(2026, 12, 2)


def payload(day: str):
    return [{"cc": "USD", "rate": 41.85, "exchangedate": day}, {"cc": "EUR", "rate": 48.9, "exchangedate": day}]


async def test_provider_returns_tomorrow_only_when_set(monkeypatch):
    answers = {}

    async def fetch_all(session, on=None):
        return answers[on]

    monkeypatch.setattr(nbu, "fetch_all", fetch_all)
    p = DataProvider(300)
    answers[date(2026, 12, 3)] = payload("03.12.2026")
    day, rates = await p.nbu_next(TODAY)
    assert day == date(2026, 12, 3) and {r.ccy: r.sale for r in rates}["USD"] == Decimal("41.85")
    # НБУ ещё не установил курс: на будущую дату отдаёт прошлый (или пусто), такое не показываем
    answers[date(2026, 12, 4)] = payload("03.12.2026")
    assert await p.nbu_next(date(2026, 12, 3)) is None
    answers[date(2026, 12, 5)] = []
    assert await p.nbu_next(date(2026, 12, 4)) is None
    await p.close()


async def test_provider_swallows_errors(monkeypatch):
    async def boom(session, on=None):
        raise ValueError("bad json")

    monkeypatch.setattr(nbu, "fetch_all", boom)
    p = DataProvider(300)
    assert await p.nbu_next(TODAY) is None
    await p.close()


def test_format_next_shows_change():
    today = [CurrencyRate("USD", "UAH", Decimal("41.70"), Decimal("41.70"))]
    nxt = [CurrencyRate("USD", "UAH", Decimal("41.85"), Decimal("41.85")),
           CurrencyRate("JPY", "UAH", Decimal("0.28"), Decimal("0.28"))]
    text = format_nbu_next(date(2026, 12, 3), nxt, today)
    assert "Курс НБУ на 03.12" in text and "41.85 ▲0.15" in text and "JPY" in text
    assert format_nbu_next(date(2026, 12, 3), nxt, today, only=["EUR"]) == ""


class NextProvider(FakeProvider):
    async def nbu_next(self, today):
        return today.replace(day=today.day + 1), [CurrencyRate("USD", "UAH", Decimal("41.90"), Decimal("41.90"))]


async def test_nbu_screen_and_digest_show_tomorrow(env):  # noqa: F811
    dp, bot, session, _ = env
    dp["provider"] = NextProvider()
    await dp.feed_update(bot, cb(Nav(screen="rates", kind="nbu").pack()))
    assert "Курс НБУ на" in session.calls[-2].text and "41.90 ▲0.20" in session.calls[-2].text
    await dp.feed_update(bot, cb(Nav(screen="rates", kind="mono").pack()))
    assert "Курс НБУ на" not in session.calls[-2].text
    text = await notifications.build_digest(NextProvider(), datetime(2026, 12, 2, 18, 0, tzinfo=notifications.KYIV))
    assert "Курс НБУ на 03.12" in text
    text = await notifications.build_digest(FakeProvider(), datetime(2026, 12, 2, 18, 0, tzinfo=notifications.KYIV))
    assert "Курс НБУ на" not in text
