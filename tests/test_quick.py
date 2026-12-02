"""Быстрый пересчёт «100 usd» и кросс-курсы."""
from decimal import Decimal

import pytest

from bot.handlers.quick import answer_query
from bot.quick import Query, cross, parse_query
from bot.services.models import CurrencyRate
from bot.services.sources import Source
from tests.test_flow import env, msg  # noqa: F401  (фикстура env)
from tests.test_notifications import FakeProvider


@pytest.mark.parametrize("text, expected", [
    ("100 usd", Query(Decimal("100"), "USD", None)),
    ("100$", Query(Decimal("100"), "USD", None)),
    ("USD 250", Query(Decimal("250"), "USD", None)),
    ("2 500,50 грн в eur", Query(Decimal("2500.50"), "UAH", "EUR")),
    ("50 € to zł", Query(Decimal("50"), "EUR", "PLN")),
    ("1000 гривен", Query(Decimal("1000"), "UAH", None)),
    ("100 долларов в евро", Query(Decimal("100"), "USD", "EUR")),
])
def test_parse(text, expected):
    assert parse_query(text) == expected


@pytest.mark.parametrize("text", ["привет", "100", "usd", "100 usd 200", "100 usd в usd", "/rates 100 usd",
                                  "скинь 100 usd", "100 usd eur pln", "0 usd", "-5 usd"])
def test_not_a_query(text):
    assert parse_query(text) is None


def test_cross_through_uah():
    rates = {"USD": CurrencyRate("USD", "UAH", Decimal("41"), Decimal("42")),
             "EUR": CurrencyRate("EUR", "UAH", Decimal("48"), Decimal("50"))}
    assert cross(Decimal("100"), "USD", "UAH", rates) == Decimal("4100")
    assert cross(Decimal("4200"), "UAH", "USD", rates) == Decimal("100")
    assert cross(Decimal("100"), "USD", "EUR", rates) == Decimal("82")  # 100*41/50
    assert cross(Decimal("100"), "GBP", "UAH", rates) is None


async def test_answer_lists_banks_and_best():
    text = await answer_query(FakeProvider(), Query(Decimal("100"), "USD", None))
    # FakeProvider: покупка = продажа - 1 у банков, НБУ без спреда
    assert "Приват нал: <b>4 100.00</b> UAH" in text
    assert "Моно: <b>4 090.00</b> UAH" in text
    assert "НБУ: <b>4 170.00</b> UAH" in text
    assert "Выгоднее всего: ПриватБанк, наличный" in text  # НБУ в «выгоднее» не участвует


async def test_pumb_and_ukrsib_are_included():
    p = FakeProvider()
    p.sale[Source.PUMB_CASH] = {"USD": Decimal("41.50")}
    p.sale[Source.UKRSIB_CARD] = {"USD": Decimal("42.50")}
    text = await answer_query(p, Query(Decimal("100"), "USD", None))
    assert "ПУМБ нал: <b>4 050.00</b>" in text and "Укрсиб онлайн: <b>4 150.00</b>" in text
    assert "Выгоднее всего: Укрсиббанк, онлайн" in text


async def test_bot_answers_quick_query_even_inside_converter(env):  # noqa: F811
    dp, bot, session, _ = env
    await dp.feed_update(bot, msg("/convert"))
    await dp.feed_update(bot, msg("100 usd"))
    assert "100.00 USD → UAH" in session.calls[-1].text
    await dp.feed_update(bot, msg("2500"))  # просто число в конвертере остаётся суммой конвертера
    assert "2 500.00 UAH" in session.calls[-1].text
