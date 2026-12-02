"""Любимый банк: /rates, «Курсы валют» и конвертер открывают последний выбранный банк."""
from bot.db import repo
from bot.keyboards import FAV, Conv, Nav, main_menu
from tests.test_flow import cb, env, msg  # noqa: F401


async def test_rates_open_last_chosen_bank(env):  # noqa: F811
    dp, bot, session, sm = env
    await dp.feed_update(bot, msg("/rates"))
    assert "ПриватБанк, наличный" in session.calls[-1].text  # по умолчанию
    await dp.feed_update(bot, cb(Nav(screen="rates", kind="mono").pack()))
    async with sm() as s:
        assert (await repo.get_user(s, 1)).fav_source == "mono"
    await dp.feed_update(bot, msg("/rates"))
    assert "Монобанк" in session.calls[-1].text
    await dp.feed_update(bot, cb(Nav(screen="rates").pack()))  # кнопка главного меню
    assert "Монобанк" in session.calls[-2].text
    await dp.feed_update(bot, cb(Conv(src=FAV, ccy="USD", dir="buy").pack()))
    assert "Конвертер" in session.calls[-2].text and "Монобанк" in session.calls[-2].text
    await dp.feed_update(bot, msg("/convert"))
    assert "Монобанк" in session.calls[-1].text


async def test_unknown_saved_source_falls_back(env):  # noqa: F811
    dp, bot, session, sm = env
    await dp.feed_update(bot, msg("/start"))
    async with sm() as s:
        await repo.set_fav_source(s, 1, "gone_bank")
    await dp.feed_update(bot, msg("/rates"))
    assert "ПриватБанк, наличный" in session.calls[-1].text


def test_main_menu_uses_favourite():
    datas = [b.callback_data for row in main_menu().inline_keyboard for b in row]
    assert Nav(screen="rates").pack() in datas and Conv(src=FAV, ccy="USD", dir="buy").pack() in datas
