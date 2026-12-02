"""/stop выключает сводку и уведомления, /deleteme удаляет данные пользователя (но не бан)."""
from datetime import datetime, time
from decimal import Decimal

from bot.db import repo
from bot.keyboards import Settings
from tests.test_flow import cb, env, msg  # noqa: F401


async def test_stop_turns_everything_off(env):  # noqa: F811
    dp, bot, session, sm = env
    await dp.feed_update(bot, msg("/start"))
    async with sm() as s:
        await repo.set_daily_time(s, 1, time(9, 0), datetime(2026, 12, 1, 8, 0))
        await repo.upsert_alert(s, 1, "cash", "USD", Decimal("1"), Decimal("42"))
        await repo.upsert_alert(s, 1, "mono", "USD", Decimal("1"), Decimal("42"))
    await dp.feed_update(bot, msg("/stop"))
    assert "уведомлений удалено: 2" in session.calls[-1].text
    async with sm() as s:
        assert (await repo.get_user(s, 1)).daily_time is None and await repo.list_alerts(s, 1) == []
    await dp.feed_update(bot, msg("/stop"))
    assert "и так выключены" in session.calls[-1].text


async def test_deleteme_asks_then_deletes(env):  # noqa: F811
    dp, bot, session, sm = env
    await dp.feed_update(bot, msg("/start"))
    async with sm() as s:
        await repo.upsert_alert(s, 1, "cash", "USD", Decimal("1"), Decimal("42"))
        await repo.set_fav_source(s, 1, "mono")
    await dp.feed_update(bot, msg("/deleteme"))
    assert "Удалить ваши данные" in session.calls[-1].text
    async with sm() as s:
        assert await repo.get_user(s, 1) is not None  # без подтверждения ничего не удаляем
    await dp.feed_update(bot, cb(Settings(action="delete_me").pack()))
    assert "данные удалены" in session.calls[-2].text
    async with sm() as s:
        assert await repo.get_user(s, 1) is None and await repo.list_alerts(s, 1) == []


async def test_delete_user_keeps_ban(env):  # noqa: F811
    _dp, _bot, _session, sm = env
    async with sm() as s:
        await repo.upsert_user(s, 5, 5, "x")
        await repo.ban_user(s, 5)
        await repo.delete_user(s, 5)
        assert (await repo.get_access(s, 5)).status == "denied"
