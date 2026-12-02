"""График «все банки»: продажа одной валюты в нескольких банках на одном графике."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from aiogram.methods import AnswerCallbackQuery, SendPhoto

from bot.charts import render
from bot.constants import KYIV
from bot.db import repo
from bot.db.models import RateSnapshot
from bot.history import ChartData, Series
from bot.keyboards import Chart, chart_menu, multi_chart_menu
from bot.services.sources import Source
from tests.test_flow import cb, env  # noqa: F401  (фикстура env)


def test_callback_and_menus():
    assert Chart.unpack(Chart(src="all_cash", ccy="USD", days=30).pack()).src == "all_cash"
    assert "all_cash" in str(chart_menu(Source.PUMB_CASH, "USD", 30, ["USD"]))
    assert "all_" not in str(chart_menu(Source.NBU, "USD", 30, ["USD"]))  # у НБУ одного вида нет
    assert len(Chart(src="all_card", ccy="GBP", days=365, act="close").pack()) <= 64
    assert "all_card" in str(multi_chart_menu("all_cash", "EUR", 7))


def test_render_many_series():
    now = datetime.now(timezone.utc)
    xs = [now - timedelta(days=2), now]
    data = ChartData([Series(f"Банк {i}", xs, [44 + i / 10, 45 + i / 10]) for i in range(7)], now - timedelta(days=7), now)
    assert render(data, "USD", KYIV)[:4] == b"\x89PNG"


async def test_multi_chart_in_bot(env):  # noqa: F811
    dp, bot, session, sm = env
    await dp.feed_update(bot, cb(Chart(src="all_cash", ccy="USD", days=7, act="new").pack()))
    assert isinstance(session.calls[-1], AnswerCallbackQuery) and "короткая" in session.calls[-1].text

    t0 = datetime.now(timezone.utc) - timedelta(days=3)

    def snap(source, hours, sale):
        return RateSnapshot(source=source.value, ccy="USD", ts=t0 + timedelta(hours=hours),
                            buy=Decimal(sale) - 1, sale=Decimal(sale))

    async with sm() as s:
        await repo.add_snapshots(s, [snap(Source.PRIVAT_CASH, 0, "45.5"), snap(Source.PRIVAT_CASH, 30, "45.7"),
                                     snap(Source.PUMB_CASH, 0, "45.6"), snap(Source.PUMB_CASH, 40, "45.4")])
    await dp.feed_update(bot, cb(Chart(src="all_cash", ccy="USD", days=7, act="new").pack()))
    photo = session.calls[-2]
    assert isinstance(photo, SendPhoto) and "во всех банках" in photo.caption
    assert "all_card" in str(photo.reply_markup)
