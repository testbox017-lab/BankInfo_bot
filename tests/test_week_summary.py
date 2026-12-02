"""Итоги недели в понедельничной сводке."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from bot import digest_prefs, notifications
from bot.constants import KYIV
from bot.db import repo
from bot.db.models import RateSnapshot
from tests.test_notifications import FakeProvider, sm  # noqa: F401  (фикстура sm)

MON = datetime(2026, 11, 30, 9, 0, tzinfo=KYIV)
TUE = MON + timedelta(days=1)


async def _history(sm_, when):
    async with sm_() as s:
        await repo.add_snapshots(s, [RateSnapshot(source="cash", ccy="USD", ts=when.astimezone(timezone.utc),
                                                  buy=Decimal("40.5"), sale=Decimal("41.5"))])


async def test_week_block_on_monday_only(sm):  # noqa: F811
    await _history(sm, MON - timedelta(days=8))
    async with sm() as s:
        text = await notifications.build_digest(FakeProvider(), MON, s)
        assert "Итоги недели" in text and "Приват нал 42.00 ▲0.50" in text
        assert "Итоги недели" not in await notifications.build_digest(FakeProvider(), TUE, s)


async def test_week_block_can_be_turned_off(sm):  # noqa: F811
    await _history(sm, MON - timedelta(days=8))
    no_week = [k for k in digest_prefs.DEFAULT_SOURCES if k != digest_prefs.WEEK]
    async with sm() as s:
        assert "Итоги недели" not in await notifications.build_digest(FakeProvider(), MON, s, no_week)


async def test_week_block_empty_without_history(sm):  # noqa: F811
    async with sm() as s:
        assert await notifications.week_block(FakeProvider(), s, {"cash", "week"}, ["USD"], MON) == ""
