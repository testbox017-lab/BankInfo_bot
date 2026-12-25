"""Запуск на базе новее бота, проверка курсов сайтов по НБУ, лимит уведомлений, день следующей сводки."""
from datetime import date, datetime, time
from decimal import Decimal

import pytest
from aiogram.methods import AnswerCallbackQuery
from sqlalchemy import text

from bot import app_settings
from bot.constants import KYIV
from bot.db import repo
from bot.db.migrate import migrate
from bot.db.models import User
from bot.keyboards import Settings
from bot.services import nbu, sites
from bot.services.models import CurrencyRate
from bot.services.provider import DataProvider, EmptyRates
from bot.services.sources import Source
from tests.test_daily_and_migrations import engine  # noqa: F401  (фикстура engine)
from tests.test_flow import cb, env, msg  # noqa: F401  (фикстура env)


async def test_old_version_starts_on_newer_schema(engine):  # noqa: F811
    await migrate(engine)
    async with engine.begin() as c:
        await c.execute(text("ALTER TABLE users ADD COLUMN from_future INTEGER"))
        await c.execute(text("UPDATE alembic_version SET version_num = '9999'"))
    await migrate(engine)
    async with engine.connect() as c:  # отметку новой версии не трогаем: она снова встанет без повторной миграции
        assert (await c.execute(text("SELECT version_num FROM alembic_version"))).scalar() == "9999"


def _rate(ccy, buy, sale):
    return CurrencyRate(ccy, "UAH", Decimal(buy), Decimal(sale))


@pytest.fixture
def site(monkeypatch):
    """Курсы ПУМБ «с сайта» и ответ НБУ, без сети."""
    page: dict = {"rates": [], "nbu": [{"cc": "USD", "rate": 42, "exchangedate": "25.12.2026"},
                                       {"cc": "EUR", "rate": 49, "exchangedate": "25.12.2026"}]}

    async def fetch_bank(session, bank):
        return {Source.PUMB_CASH: page["rates"], Source.PUMB_CARD: []}

    async def fetch_all(session, on=None):
        if page["nbu"] is None:
            raise RuntimeError("НБУ не отвечает")
        return page["nbu"]

    monkeypatch.setattr(sites, "fetch_bank", fetch_bank)
    monkeypatch.setattr(nbu, "fetch_all", fetch_all)
    return page


async def _pumb():
    p = DataProvider(300)
    try:
        return [r.ccy for r in await p.rates(Source.PUMB_CASH)]
    finally:
        await p.close()


async def test_site_rate_far_from_nbu_is_dropped(site):
    # EUR в 10 раз меньше: на странице сдвинулась запятая. HUF у НБУ в списке бота нет, сравнить не с чем
    site["rates"] = [_rate("USD", "44", "45"), _rate("EUR", "4.8", "4.9"), _rate("HUF", "0.1", "0.12")]
    assert await _pumb() == ["USD", "HUF"]
    site["nbu"] = None
    assert await _pumb() == ["USD", "EUR", "HUF"]


async def test_site_with_only_wrong_rates_is_a_failure(site):
    site["rates"] = [_rate("USD", "10", "11")]
    with pytest.raises(EmptyRates):
        await _pumb()


async def _fill(sm):
    async with sm() as s:
        for i in range(repo.MAX_ALERTS):
            await repo.upsert_alert(s, 1, "mono", f"X{i:02d}", Decimal(1), Decimal(40))


async def test_alert_limit(env):  # noqa: F811
    dp, bot, session, sm = env
    await dp.feed_update(bot, msg("/start"))
    await _fill(sm)
    await dp.feed_update(bot, cb(Settings(action="alert_thr", value="cash|USD|sale|p1").pack()))
    assert isinstance(session.calls[-1], AnswerCallbackQuery) and "Уведомлений уже 50" in session.calls[-1].text
    await dp.feed_update(bot, cb(Settings(action="alert_custom", value="cash|USD|sale").pack()))
    await dp.feed_update(bot, msg("1.5%"))
    assert "Уведомлений уже 50" in session.calls[-1].text
    await dp.feed_update(bot, msg("1.5%"))  # из режима ввода вышли
    assert "Не понял сообщение" in session.calls[-1].text
    async with sm() as s:
        with pytest.raises(app_settings.Invalid, match="too_many_alerts"):
            await app_settings.add_alert(s, 1, app_settings.Target("cash", "USD", "sale"), ("pct", Decimal(1)), Decimal(42))
        await repo.upsert_alert(s, 1, "mono", "X00", Decimal(2), Decimal(40))  # менять существующее можно
        assert len(await repo.list_alerts(s, 1)) == repo.MAX_ALERTS


FRIDAY = date(2026, 12, 25)


@pytest.mark.parametrize(("at", "sent", "weekdays", "hour", "expected"), [
    (time(20), None, False, 12, FRIDAY),
    (time(20), FRIDAY, False, 12, date(2026, 12, 26)),  # сегодняшняя уже пришла утром
    (time(20), FRIDAY, True, 12, date(2026, 12, 28)),   # дальше выходные
    (time(9), None, False, 10, FRIDAY),                 # опоздала меньше чем на 3 часа: ещё придёт
    (time(9), None, False, 13, date(2026, 12, 26)),
    (None, None, False, 12, None),
])
def test_next_daily(at, sent, weekdays, hour, expected):
    user = User(id=1, chat_id=1, daily_time=at, last_daily_sent=sent, digest_weekdays=weekdays)
    assert repo.next_daily(user, datetime(2026, 12, 25, hour, tzinfo=KYIV)) == expected


async def test_daily_screen_says_when_next(env):  # noqa: F811
    dp, bot, session, sm = env
    await dp.feed_update(bot, msg("/start"))
    async with sm() as s:
        user = await repo.get_user(s, 1)
        user.last_daily_sent = datetime.now(KYIV).date()
        await s.commit()
    await dp.feed_update(bot, cb(Settings(action="daily_set", value="2200").pack()))
    text_ = next(c.text for c in reversed(session.calls) if "Ежедневная сводка" in (getattr(c, "text", None) or ""))
    assert "Следующая: завтра в 22:00" in text_
