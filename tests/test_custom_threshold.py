"""Свой порог уведомления: кнопка «✏️ Свой порог» и ввод числа или процента сообщением."""
from decimal import Decimal

from bot.db import repo
from bot.handlers.settings import parse_threshold
from bot.keyboards import Settings, alert_threshold_menu
from bot.services.sources import Source
from tests.test_flow import cb, env, msg  # noqa: F401


def test_parse_threshold():
    assert parse_threshold("41.85") == ("level", Decimal("41.85"))
    assert parse_threshold(" 41,8 ") == ("level", Decimal("41.8"))
    assert parse_threshold("1.5%") == ("pct", Decimal("1.50"))
    assert parse_threshold("0,25 %") == ("pct", Decimal("0.25"))
    for bad in ("", "abc", "0", "-1", "60%", "1e3", "41.123456"):
        assert parse_threshold(bad) is None, bad


def test_threshold_menu_has_custom_button():
    kb = alert_threshold_menu(Source.MONO, "USD", "sale", Decimal("41.9"))
    datas = [b.callback_data for row in kb.inline_keyboard for b in row]
    assert Settings(action="alert_custom", value="mono|USD|sale").pack() in datas


async def test_custom_level_and_pct(env):  # noqa: F811
    dp, bot, session, sm = env
    await dp.feed_update(bot, msg("/start"))
    await dp.feed_update(bot, cb(Settings(action="alert_custom", value="cash|USD|sale").pack()))
    assert "Напишите порог" in session.calls[-2].text  # экран, затем ответ на нажатие
    await dp.feed_update(bot, msg("сорок"))
    assert "Не понял порог" in session.calls[-1].text
    await dp.feed_update(bot, msg("42,75"))  # Приват нал продаёт USD по 42.00 -> выше
    assert "Готово" in session.calls[-1].text and "поднимется до" in session.calls[-1].text
    async with sm() as s:
        (alert,) = await repo.list_alerts(s, 1)
        assert (alert.mode, alert.target, alert.side) == ("above", Decimal("42.75"), "sale")
    # режим ввода закончился: следующее сообщение уже не порог
    await dp.feed_update(bot, msg("41"))
    assert "Готово" not in session.calls[-1].text

    await dp.feed_update(bot, cb(Settings(action="alert_custom", value="nbu|USD|sale").pack()))
    await dp.feed_update(bot, msg("1.5%"))
    async with sm() as s:
        nbu = [a for a in await repo.list_alerts(s, 1) if a.kind == "nbu"][0]
        assert nbu.mode == "pct" and nbu.threshold_pct == Decimal("1.5") and nbu.baseline == Decimal("41.70")


async def test_command_cancels_custom_input(env):  # noqa: F811
    dp, bot, session, sm = env
    await dp.feed_update(bot, cb(Settings(action="alert_custom", value="cash|USD|buy").pack()))
    await dp.feed_update(bot, msg("/menu"))
    await dp.feed_update(bot, msg("40"))
    async with sm() as s:
        assert await repo.list_alerts(s, 1) == []
