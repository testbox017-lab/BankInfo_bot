"""Шестое ревью: нулевой порог, ночные уведомления без курса, история при сбое базы, «100 pln», двойное нажатие, ID в командах."""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from bot import notifications
from bot.access import _target_id
from bot.constants import KYIV
from bot.db import repo
from bot.handlers.quick import answer_query
from bot.history import HistoryRecorder
from bot.quick import Query
from bot.services.models import CurrencyRate
from bot.services.sources import Source
from bot.thresholds import parse_threshold
from tests.test_notifications import sm  # noqa: F401  (фикстура sm)

NIGHT = datetime(2026, 12, 13, 2, 0, tzinfo=KYIV)
MORNING = datetime(2026, 12, 13, 8, 0, tzinfo=KYIV)


class Rates:
    """Отдаёт только заданные курсы, остальные источники не отвечают."""

    def __init__(self, **rates):
        self.data = {Source(k): v for k, v in rates.items()}
        self.fresh = {}

    async def rates(self, source):
        if source not in self.data:
            raise TimeoutError
        return self.data[source]

    def freshness(self, source):
        return self.fresh.get(source, datetime.now(timezone.utc))


def rate(ccy, buy, sale):
    return [CurrencyRate(ccy, "UAH", Decimal(buy), Decimal(sale))]


def test_threshold_that_rounds_to_zero_is_rejected():
    assert parse_threshold("0.001%") is None
    assert parse_threshold("0.01%") == ("pct", Decimal("0.01"))
    assert parse_threshold("0.001") == ("level", Decimal("0.001"))  # у курса столько знаков бывает


async def test_saved_zero_threshold_stays_silent(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 1, "d")
        await repo.upsert_alert(s, 1, "cash", "USD", Decimal("0.00"), Decimal("42"))
    out = []

    async def send(chat_id, text, reply_markup=None):
        out.append(text)

    await notifications.check_alerts(sm, Rates(cash=rate("USD", "41", "42")), send, now=MORNING)
    assert out == []


async def test_night_alert_waits_until_rate_is_known(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 1, "d")
        await repo.set_quiet(s, 1, 23, 8)
        await repo.upsert_alert(s, 1, "cash", "USD", None, Decimal("42"), mode="above", target=Decimal("43"))
    out = []

    async def send(chat_id, text, reply_markup=None):
        out.append(text)

    provider = Rates(cash=rate("USD", "43", "44"))
    await notifications.check_alerts(sm, provider, send, now=NIGHT)
    provider.data = {}  # утром банк не ответил: порог может всё ещё держаться
    await notifications.check_alerts(sm, provider, send, now=MORNING)
    assert out == []
    provider.data = {Source.PRIVAT_CASH: rate("USD", "43", "44")}
    await notifications.check_alerts(sm, provider, send, now=MORNING)
    assert len(out) == 1 and "44.00" in out[0] and "Ночью" not in out[0]


async def test_history_is_not_lost_when_db_fails(sm):  # noqa: F811
    provider, recorder = Rates(cash=rate("USD", "41", "42")), HistoryRecorder()
    now = datetime.now(timezone.utc)
    assert await recorder.record(sm, provider, now) == 1
    provider.data = {Source.PRIVAT_CASH: rate("USD", "42", "43")}

    def broken():
        raise ConnectionError("db")

    with pytest.raises(ConnectionError):
        await recorder.record(broken, provider, now)
    assert await recorder.record(sm, provider, now + timedelta(minutes=10)) == 1


async def test_quick_best_ignores_cross_rate():
    provider = Rates(mono=rate("PLN", "11.7", "11.7"), pumb_card=rate("PLN", "11", "11.6"),
                     ukrsib_card=rate("PLN", "11.1", "11.5"))
    text = await answer_query(provider, Query(Decimal(100), "PLN", None))
    assert "Моно: <b>1 170.00</b> UAH ~" in text and "~ кросс-курс" in text
    assert "Выгоднее всего: Укрсиббанк, онлайн" in text


async def test_quick_best_ignores_stale_rate():
    provider = Rates(cash=rate("USD", "48", "49"), ukrsib_cash=rate("USD", "44", "45"), pumb_cash=rate("USD", "43", "45"))
    provider.fresh[Source.PRIVAT_CASH] = datetime.now(timezone.utc) - timedelta(days=2)
    text = await answer_query(provider, Query(Decimal(100), "USD", None))
    assert "Приват нал: <b>4 800.00</b> UAH *" in text and "* банк сейчас не отвечает" in text
    assert "Выгоднее всего: Укрсиббанк, в кассе" in text


async def test_double_tap_on_threshold(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 1, "d")

    async def tap():
        async with sm() as s:
            await repo.upsert_alert(s, 1, "cash", "USD", Decimal(1), Decimal(42))

    await asyncio.gather(tap(), tap())
    async with sm() as s:
        assert len(await repo.list_alerts(s, 1)) == 1


@pytest.mark.parametrize(("args", "expected"), [("123", 123), ("²", None), ("9" * 20, None), ("", None), ("-5", None)])
def test_target_id(args, expected):
    assert _target_id(SimpleNamespace(args=args)) == expected
