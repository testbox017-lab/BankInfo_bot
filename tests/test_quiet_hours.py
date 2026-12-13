"""Тихие часы, /deleteme без повторного «новый пользователь», гонка при первом обращении."""
from datetime import datetime
from decimal import Decimal

import pytest
from aiogram.methods import EditMessageText

from bot import notifications, quiet
from bot.constants import KYIV
from bot.db import repo
from bot.keyboards import Settings
from bot.middlewares import FORGOTTEN, DbMiddleware
from tests.test_flow import cb, env  # noqa: F401  (фикстура env)
from tests.test_notifications import FakeProvider, sm  # noqa: F401  (фикстура sm)

NIGHT = datetime(2026, 12, 13, 2, 0, tzinfo=KYIV)
MORNING = datetime(2026, 12, 13, 8, 0, tzinfo=KYIV)


@pytest.mark.parametrize(("start", "end", "hour", "expected"), [
    (23, 8, 23, True), (23, 8, 2, True), (23, 8, 8, False), (23, 8, 12, False),
    (0, 7, 0, True), (0, 7, 7, False), (None, None, 3, False),
])
def test_is_quiet(start, end, hour, expected):
    assert quiet.is_quiet(start, end, hour) is expected


async def _setup(sm, target):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 1, "d")
        await repo.set_quiet(s, 1, 23, 8)
        # Приват нал продаёт USD по 42.00: «≥ 41.5» уже сработал бы, «≥ target» по условию теста
        await repo.upsert_alert(s, 1, "cash", "USD", None, Decimal("41"), mode="above", target=Decimal(target))


async def test_one_shot_alert_waits_for_morning(sm):  # noqa: F811
    await _setup(sm, "41.5")
    out = []

    async def send(chat_id, text, reply_markup=None):
        out.append(text)

    assert await notifications.check_alerts(sm, FakeProvider(), send, now=NIGHT) == 0 and out == []
    async with sm() as s:
        (alert,) = await repo.list_alerts(s, 1)
        assert alert.night_at is not None
    assert await notifications.check_alerts(sm, FakeProvider(), send, now=MORNING) == 1
    assert "42" in out[0] and "Ночью" not in out[0]
    async with sm() as s:
        assert await repo.list_alerts(s, 1) == []


async def test_night_hit_reported_even_if_rate_went_back(sm):  # noqa: F811
    await _setup(sm, "41.5")
    out = []

    async def send(chat_id, text, reply_markup=None):
        out.append(text)

    p = FakeProvider()
    await notifications.check_alerts(sm, p, send, now=NIGHT)
    p.sale[next(iter(p.sale))]["USD"] = Decimal("41.00")  # к утру курс вернулся ниже порога
    assert await notifications.check_alerts(sm, p, send, now=MORNING) == 1
    assert "Ночью, в" in out[0] and "разовым" in out[0]
    async with sm() as s:
        assert await repo.list_alerts(s, 1) == []


async def test_quiet_hours_setting(env):  # noqa: F811
    dp, bot, session, db = env
    await dp.feed_update(bot, cb(Settings(action="quiet").pack()))
    assert "Тихие часы" in next(c for c in reversed(session.calls) if isinstance(c, EditMessageText)).text
    await dp.feed_update(bot, cb(Settings(action="quiet_set", value=quiet.code(23, 8)).pack()))
    async with db() as s:
        user = await repo.get_user(s, 1)
        assert (user.quiet_from, user.quiet_to) == (23, 8)
    await dp.feed_update(bot, cb(Settings(action="quiet_set", value="off").pack()))
    async with db() as s:
        user = await repo.get_user(s, 1)
        assert user.quiet_from is None
    with pytest.raises(ValueError):
        Settings(action="quiet_set", value="0312")  # не из готовых вариантов


async def test_concurrent_first_contact_does_not_fail(sm, monkeypatch):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 5, 5, "x")  # «соседнее» обновление уже создало запись
    async with sm() as s:
        real_get = s.get
        calls = []

        async def stale_get(model, ident):
            calls.append(ident)
            return None if len(calls) == 1 else await real_get(model, ident)

        monkeypatch.setattr(s, "get", stale_get)
        user = await repo.upsert_user(s, 5, 5, "x")
        assert user.id == 5 and s.info.get("user_existed")


async def test_deleteme_user_is_not_announced_again(sm):  # noqa: F811
    from aiogram.types import User

    told = []

    class Notifier:
        async def notify(self, key, text, force=False):
            told.append(text)

    class Access:
        public = True

        def is_admin(self, uid):
            return False

    mw = DbMiddleware(sm, notify_new_users=True)
    user = User(id=7, is_bot=False, first_name="A")
    data = {"notifier": Notifier(), "access": Access()}
    FORGOTTEN.add(7)
    async with sm() as s:
        await mw._announce(user, s, data)
        assert told == [] and 7 not in FORGOTTEN
        await mw._announce(user, s, data)
        assert len(told) == 1
