"""Настройки ежедневной сводки: источники, валюты, только будни."""
from datetime import datetime, time

from bot import digest_prefs, notifications
from bot.db import repo
from bot.keyboards import Settings
from tests.test_flow import cb, env  # noqa: F401  (фикстура env)
from tests.test_notifications import FakeProvider, Outbox, sm  # noqa: F401  (фикстура sm)

MON = datetime(2026, 11, 30, 9, 0)
SAT = datetime(2026, 12, 5, 9, 0)


def test_prefs_parse_and_toggle():
    assert digest_prefs.sources_of(None) == digest_prefs.DEFAULT_SOURCES
    assert "pumb_cash" not in digest_prefs.DEFAULT_SOURCES and "pumb_cash" in digest_prefs.SOURCE_KEYS
    assert digest_prefs.ccys_of("eur,USD,zzz") == ["USD"]  # порядок и мусор не важны
    assert digest_prefs.ccys_of("zzz") == digest_prefs.DEFAULT_CCYS
    assert digest_prefs.toggle(["USD"], "USD", digest_prefs.CCY_OPTIONS) is None
    assert digest_prefs.toggle(["USD"], "CHF", digest_prefs.CCY_OPTIONS) == ["USD", "CHF"]
    assert digest_prefs.dump(list(digest_prefs.DEFAULT_CCYS), digest_prefs.DEFAULT_CCYS) is None


async def test_digest_uses_user_choice_and_weekdays(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_user(s, 2, 200, "b")
        for uid in (1, 2):
            await repo.set_daily_time(s, uid, time(9, 0), MON.replace(hour=8))
        await repo.update_digest(s, 1, digest_sources="mono,metals", digest_ccys="USD,CHF", digest_weekdays=True)
    out = Outbox()
    assert await notifications.send_daily(sm, FakeProvider(), out, MON) == 2
    texts = dict(out.messages)
    assert "Монобанк" in texts[100] and "Золото" in texts[100] and "наличный" not in texts[100]
    assert "Где выгоднее" not in texts[100] and "Где выгоднее" in texts[200]
    assert "PLN" not in texts[100] and "USD" in texts[100]
    assert "наличный" in texts[200] and "PLN" in texts[200]  # у второго всё по умолчанию
    # в субботу первый (только будни) ничего не получает, второй получает
    out = Outbox()
    assert await notifications.send_daily(sm, FakeProvider(), out, SAT) == 1
    assert [c for c, _ in out.messages] == [200]


async def test_toggles_in_bot(env):  # noqa: F811
    dp, bot, session, sm_ = env
    await dp.feed_update(bot, cb(Settings(action="daily").pack()))
    assert "✅ Моно" in str(session.calls[-2].reply_markup) and "▫️ ПУМБ нал" in str(session.calls[-2].reply_markup)
    await dp.feed_update(bot, cb(Settings(action="dg_src", value="mono").pack()))
    assert "▫️ Моно" in str(session.calls[-2].reply_markup)
    await dp.feed_update(bot, cb(Settings(action="dg_ccy", value="CHF").pack()))
    await dp.feed_update(bot, cb(Settings(action="dg_wd").pack()))
    assert "по будням" in session.calls[-2].text and "CHF" in session.calls[-2].text
    for ccy in ["USD", "EUR", "PLN", "GBP"]:
        await dp.feed_update(bot, cb(Settings(action="dg_ccy", value=ccy).pack()))
    await dp.feed_update(bot, cb(Settings(action="dg_ccy", value="CHF").pack()))  # последнюю не снять
    assert "Хотя бы один" in session.calls[-1].text
    async with sm_() as s:
        user = await repo.get_user(s, 1)
        assert user.digest_ccys == "CHF" and user.digest_weekdays
        assert "mono" not in user.digest_sources
