"""/stats: активность, уведомления, языки, любимые банки, популярные команды и кнопки."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from aiogram.types import User

from bot.db import repo
from bot.keyboards import Nav
from tests.test_flow import cb, env, msg  # noqa: F401


async def test_last_seen_written_at_most_hourly(env):  # noqa: F811
    _dp, _bot, _session, sm = env
    t0 = datetime(2026, 12, 2, 10, 0)
    async with sm() as s:
        await repo.upsert_user(s, 5, 5, "x", seen=t0)
        await repo.upsert_user(s, 5, 5, "x", seen=t0 + timedelta(minutes=30))
        assert (await repo.get_user(s, 5)).last_seen == t0
        await repo.upsert_user(s, 5, 5, "x", seen=t0 + timedelta(minutes=61))
        assert (await repo.get_user(s, 5)).last_seen == t0 + timedelta(minutes=61)


async def test_stats_screen(env):  # noqa: F811
    dp, bot, session, sm = env
    await dp.feed_update(bot, msg("/rates"))
    await dp.feed_update(bot, cb(Nav(screen="rates", kind="mono").pack()))
    await dp.feed_update(bot, cb(Nav(screen="metals").pack()))
    old = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=10)
    async with sm() as s:
        await repo.upsert_user(s, 7, 7, "old", lang="uk", seen=old)
        await repo.upsert_alert(s, 1, "cash", "USD", Decimal("1"), Decimal("42"))
        await repo.upsert_alert(s, 1, "metal", "XAU", Decimal("1"), Decimal("170000"))
        await repo.upsert_alert(s, 7, "best_cash", "USD", None, Decimal("42"), mode="below", target=Decimal("41"))
    await dp.feed_update(bot, msg("/stats"))
    text = session.calls[-1].text
    assert "Пользователей: 2" in text
    assert "Активных за сутки: 1, за 7 дней: 1, за 30 дней: 2" in text
    assert "С уведомлениями: 2 (100%); уведомлений 3" in text
    assert "курсы банков 1" in text and "металлы 1" in text and "лучший курс 1" in text
    assert "uk 1" in text and "Любимые банки: Монобанк 1" in text
    assert "/rates: 1" in text and "курсы (кнопки): 1" in text and "металлы (кнопка): 1" in text


async def test_stats_admin_only(env):  # noqa: F811
    dp, bot, session, _ = env
    dp["access"].grant(9)
    await dp.feed_update(bot, msg("/stats", User(id=9, is_bot=False, first_name="U")))
    assert not any("Статистика" in (getattr(c, "text", "") or "") for c in session.calls)
