"""История курсов без дублей после перезапуска, очистка старой истории, запись пользователя."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import event, func, select

from bot import history, notifications
from bot.db import repo
from bot.db.models import RateSnapshot
from bot.services.sources import Source
from tests.test_notifications import FakeProvider, sm  # noqa: F401  (фикстура sm)

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)


async def _count(sm_) -> int:
    async with sm_() as s:
        return await s.scalar(select(func.count()).select_from(RateSnapshot))


async def test_restart_does_not_duplicate_history(sm):  # noqa: F811
    first = await history.HistoryRecorder().record(sm, FakeProvider(), NOW)
    assert first > 0
    # новый процесс (деплой): курсы те же, писать нечего
    assert await history.HistoryRecorder().record(sm, FakeProvider(), NOW + timedelta(minutes=10)) == 0
    p = FakeProvider()
    p.sale[Source.MONO]["USD"] = Decimal("42.50")
    assert await history.HistoryRecorder().record(sm, p, NOW + timedelta(minutes=20)) == 1
    assert await _count(sm) == first + 1


async def test_prune_keeps_last_point_before_cutoff(sm):  # noqa: F811
    old = NOW - timedelta(days=history.KEEP_DAYS + 30)

    def snap(source, days_after_old, sale):
        return RateSnapshot(source=source, ccy="USD", ts=old + timedelta(days=days_after_old), buy=Decimal(1), sale=Decimal(sale))

    async with sm() as s:
        await repo.add_snapshots(s, [
            snap("mono", 0, 40), snap("mono", 10, 41), snap("mono", 20, 42),  # все старше срока
            snap("mono", 60, 43),                                              # свежая
            snap("cash", 0, 39),                                               # единственная старая у другого источника
        ])
    assert await history.prune(sm, NOW) == 2
    async with sm() as s:
        left = sorted((r.source, int(r.sale)) for r in await s.scalars(select(RateSnapshot)))
    assert left == [("cash", 39), ("mono", 42), ("mono", 43)]
    assert await history.prune(sm, NOW) == 0


async def test_prune_runs_from_scheduler_at_night(sm, monkeypatch):  # noqa: F811
    calls = []

    async def fake_prune(sessionmaker, now):
        calls.append(now)
        return 0

    monkeypatch.setattr(notifications, "prune_history", fake_prune)
    kyiv = NOW.astimezone(notifications.KYIV)
    for hour in (3, 4, 5):
        at = kyiv.replace(hour=hour, minute=0)
        await notifications.tick(sm, FakeProvider(), lambda *a, **k: None, 10, at, history.HistoryRecorder())
    assert len(calls) == 1


async def test_upsert_user_writes_only_on_change(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
    commits = []
    async with sm() as s:
        event.listen(s.sync_session, "after_commit", lambda _: commits.append(1))
        await repo.upsert_user(s, 1, 100, "a")
        assert commits == []
        await repo.upsert_user(s, 1, 100, "renamed")
        assert commits == [1]
    async with sm() as s:
        assert (await repo.get_user(s, 1)).username == "renamed"


def test_source_ids_fit_db_columns():
    # alerts.kind и rate_history.source это String(16)
    assert all(len(s.value) <= 16 for s in Source)
