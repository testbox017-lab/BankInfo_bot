"""Шаги планировщика в фоне и курсы из истории сразу после перезапуска."""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from bot import notifications
from bot.db import repo
from bot.db.models import RateSnapshot
from bot.formatting import format_rates
from bot.history import HistoryRecorder, seed_provider
from bot.monitoring import AdminNotifier, Health, check_sources
from bot.services.provider import DataProvider
from bot.services.sources import Source
from tests.test_notifications import FakeProvider, Outbox, sm  # noqa: F401


async def test_slow_digest_does_not_hold_alerts(sm, monkeypatch):  # noqa: F811
    gate = asyncio.Event()
    calls = []

    async def slow_daily(*a):
        calls.append("daily start")
        await gate.wait()
        calls.append("daily end")

    async def alerts(*a):
        calls.append("alerts")

    monkeypatch.setattr(notifications, "send_daily", slow_daily)
    monkeypatch.setattr(notifications, "check_alerts", alerts)
    jobs = notifications.Jobs()
    at = datetime(2026, 12, 1, 9, 10, tzinfo=notifications.KYIV)
    await notifications.tick(sm, FakeProvider(), Outbox(), 10, at, HistoryRecorder(), jobs=jobs)
    await asyncio.sleep(0.05)
    assert calls == ["daily start", "alerts"]  # уведомления проверены, пока рассылка ещё идёт
    # следующая минута: рассылка ещё не кончилась, второй раз её не запускаем
    await notifications.tick(sm, FakeProvider(), Outbox(), 10, at + timedelta(minutes=1), HistoryRecorder(), jobs=jobs)
    await asyncio.sleep(0.05)
    assert calls.count("daily start") == 1
    gate.set()
    await jobs.wait()
    assert calls[-1] == "daily end"


async def test_job_errors_reach_admin(sm, monkeypatch):  # noqa: F811
    async def broken(*a):
        raise RuntimeError("db down")

    monkeypatch.setattr(notifications, "send_daily", broken)
    out = Outbox()
    jobs = notifications.Jobs()
    at = datetime(2026, 12, 1, 9, 11, tzinfo=notifications.KYIV)
    await notifications.tick(sm, FakeProvider(), out, 10, at, HistoryRecorder(), notifier=AdminNotifier(frozenset({1}), out),
                             jobs=jobs)
    await jobs.wait()
    assert any("рассылка" in text for _, text in out.messages)


class DownProvider(DataProvider):
    async def _fetch_rates(self, source):
        raise ConnectionError("down")


async def test_rates_from_history_when_source_is_down_after_restart(sm):  # noqa: F811
    then = datetime(2026, 12, 1, 7, 0, tzinfo=timezone.utc)
    async with sm() as s:
        await repo.add_snapshots(s, [
            RateSnapshot(source="pumb_cash", ccy="USD", ts=then - timedelta(days=1), buy=Decimal("41"), sale=Decimal("42")),
            RateSnapshot(source="pumb_cash", ccy="USD", ts=then, buy=Decimal("41.5"), sale=Decimal("42.2")),
            RateSnapshot(source="pumb_cash", ccy="EUR", ts=then - timedelta(hours=2), buy=Decimal("48"), sale=Decimal("49")),
        ])
    provider = DownProvider(300)
    assert await seed_provider(sm, provider) == 1
    rates = {r.ccy: r for r in await provider.rates(Source.PUMB_CASH)}
    assert rates["USD"].sale == Decimal("42.2") and rates["EUR"].buy == Decimal("48")
    assert provider.freshness(Source.PUMB_CASH) == then
    now = datetime(2026, 12, 2, 10, 0, tzinfo=notifications.KYIV)
    text = format_rates(list(rates.values()), Source.PUMB_CASH, now, fetched_at=provider.freshness(Source.PUMB_CASH))
    assert "не отвечает" in text and "01.12.2026" in text
    # без истории ошибка, как раньше
    try:
        await provider.rates(Source.UKRSIB_CASH)
    except ConnectionError:
        pass
    else:
        raise AssertionError("ожидалась ошибка")
    await provider.close()


async def test_seeded_source_waits_an_hour_from_start_before_alert():
    started = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)
    provider = DownProvider(300)
    provider.seed(Source.PUMB_CASH, [], started)  # пустой список не сохраняется
    from bot.services.models import CurrencyRate
    provider.seed(Source.PUMB_CASH, [CurrencyRate("USD", "UAH", Decimal("41"), Decimal("42"))], started - timedelta(days=2))
    health, out = Health(started_at=started), Outbox()
    await check_sources(provider, health, AdminNotifier(frozenset({1}), out), started + timedelta(minutes=10))
    assert Source.PUMB_CASH not in health.down
    await check_sources(provider, health, AdminNotifier(frozenset({1}), out), started + timedelta(minutes=70))
    assert Source.PUMB_CASH in health.down
    assert any("ПУМБ" in t and "с запуска бота" in t for _, t in out.messages)
    await provider.close()
