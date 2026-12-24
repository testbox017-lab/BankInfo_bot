"""Лента сообщений бота для приложения на ПК: запись и GET /events."""
import asyncio

import pytest
from sqlalchemy import select

from bot import api, quiet
from bot.db import app_repo, repo
from bot.db.models import AppMessage
from bot.feed import Feed
from bot.push import DIGEST, NEWS, RATE, Msg
from tests.test_app_api import phone  # noqa: F401  (фикстура)
from tests.test_flow import CHAT
from tests.test_notifications import sm  # noqa: F401  (фикстура)


class Pusher:
    def __init__(self):
        self.sent = []

    def publish(self, chat_id, text):
        self.sent.append((chat_id, str(text)))


@pytest.fixture
def feed(phone):  # noqa: F811
    return Feed(phone.sm, lambda uid: phone.deps.app.allowed(phone.deps.access, uid), Pusher())


async def publish(feed, *messages):
    for m in messages:  # по одному: номера в ленте в порядке отправки
        feed.publish(CHAT.id, m)
        await feed.close()


async def test_events_come_by_number(phone, feed, monkeypatch):  # noqa: F811
    token = await phone.link("ПК")
    assert await phone.call("events", token) == (200, {"events": [], "last": 0, "more": False, "reset": False})
    await publish(feed, Msg("📈 <b>USD</b>, ПриватБанк: продажа поднялась до 42.50", RATE, key="alert7", src="cash", ccy="USD"),
                  "не для приложения", Msg("☀️ Курсы на сегодня\nUSD 42.1", DIGEST))
    status, body = await phone.call("events?after=0", token)
    first, second = body["events"]
    assert status == 200 and first.pop("ts") > 1_700_000_000
    assert first == {"id": 1, "cat": "rate", "head": "📈 USD, ПриватБанк", "text": "Продажа поднялась до 42.50",
                     "key": "alert7", "silent": False, "open": "cash;USD"}
    assert (second["head"], second["text"], second["key"], second["open"]) == ("☀️ Курсы на сегодня", "USD 42.1", "", "")
    assert len(feed.pusher.sent) == 2  # push на телефоны уходит, как раньше
    assert [e["id"] for e in (await phone.call("events?after=1", token))[1]["events"]] == [2]
    assert (await phone.call("events?after=2", token))[1] == {"events": [], "last": 2, "more": False, "reset": False}
    assert (await phone.call("events?after=9", token))[1]["reset"] is True
    monkeypatch.setattr(api, "EVENTS_PAGE", 1)
    page = (await phone.call("events?after=0", token))[1]
    assert page["more"] is True and len(page["events"]) == 1 and page["last"] == 2
    for bad in ("x", "-1", "9" * 30, ""):
        assert (await phone.call(f"events?after={bad}", token)) == (400, {"error": "bad_after"})
    assert (await phone.call("events"))[0] == 401


async def test_only_linked_users_have_a_feed(phone, feed):  # noqa: F811
    await publish(feed, Msg("Новость", NEWS))
    await phone.code("ПК")  # код выдан, но ПК ещё не подключён
    await publish(feed, Msg("Новость", NEWS))
    feed.publish(CHAT.id + 999, Msg("чужое", NEWS))
    await feed.close()
    async with phone.sm() as s:
        assert list(await s.scalars(select(AppMessage))) == []


async def test_old_messages_are_dropped_and_numbers_never_repeat(phone, feed, monkeypatch):  # noqa: F811
    token = await phone.link("ПК")
    monkeypatch.setattr(app_repo, "FEED_MAX", 2)
    await publish(feed, *(Msg(f"Новость {i}", NEWS) for i in range(4)))
    assert [e["id"] for e in (await phone.call("events?after=0", token))[1]["events"]] == [3, 4]
    async with phone.sm() as s:
        await repo.delete_user(s, 1)
        assert await app_repo.last_message(s, 1) == 0
    token = await phone.link("ПК")
    await publish(feed, Msg("новое", NEWS))
    assert (await phone.call("events?after=0", token))[1]["last"] == 5


async def test_quiet_hours_are_marked(phone, feed, monkeypatch):  # noqa: F811
    token = await phone.link("ПК")
    monkeypatch.setattr(quiet, "is_quiet", lambda *a: True)
    await publish(feed, Msg("☀️ Сводка", DIGEST))
    assert (await phone.call("events?after=0", token))[1]["events"][0]["silent"] is True


async def test_broken_database_does_not_reach_telegram(feed, monkeypatch):
    async def broken(*a):
        raise OSError("база недоступна")

    monkeypatch.setattr(app_repo, "feed_readers", broken)
    feed.publish(CHAT.id, Msg("Новость", NEWS))
    await asyncio.wait_for(feed.close(), 5)
