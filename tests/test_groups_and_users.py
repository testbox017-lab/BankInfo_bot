"""Настройки в группах ведут в личку, /start с параметром, /users по страницам, /user ID."""
from datetime import datetime

from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Chat, Message, Update

from bot.access import PAGE_SIZE, Access, users_screen
from bot.db import repo
from bot.db.models import AccessRequest
from bot.keyboards import Settings
from tests.test_flow import USER, cb, env, msg  # noqa: F401

GROUP = Chat(id=-1001, type="supergroup")


def group_cb(data, user=USER):
    m = Message(message_id=6, date=datetime.now(), chat=GROUP, from_user=user, text="x")
    return Update(update_id=7, callback_query=CallbackQuery(id="g", from_user=user, chat_instance="i", message=m, data=data))


def group_msg(text):
    return Update(update_id=8, message=Message(message_id=3, date=datetime.now(), chat=GROUP, from_user=USER, text=text))


async def test_settings_button_in_group_opens_private_chat(env):  # noqa: F811
    dp, bot, session, _ = env
    dp["bot_username"] = "pBankInfo_bot"
    await dp.feed_update(bot, group_cb(Settings(action="alerts").pack()))
    (answer,) = [c for c in session.calls if isinstance(c, AnswerCallbackQuery)]
    assert answer.url == "https://t.me/pBankInfo_bot?start=settings"
    assert not any(isinstance(c, EditMessageText) for c in session.calls)  # чужое меню в группе не трогаем


async def test_settings_in_group_without_username_explains(env):  # noqa: F811
    dp, bot, session, _ = env
    await dp.feed_update(bot, group_cb(Settings(action="open").pack()))
    assert session.calls[-1].show_alert and "личном чате" in session.calls[-1].text


async def test_start_parameters(env):  # noqa: F811
    dp, bot, session, _ = env
    await dp.feed_update(bot, msg("/start settings"))
    assert "Рассылка и уведомления" in session.calls[-1].text
    await dp.feed_update(bot, msg("/start help"))
    help_text = session.calls[-1].text
    await dp.feed_update(bot, msg("/help"))
    assert session.calls[-1].text == help_text


async def test_unknown_text_ignored_in_group(env):  # noqa: F811
    dp, bot, session, _ = env
    await dp.feed_update(bot, group_msg("всем привет"))
    assert not any(isinstance(c, SendMessage) for c in session.calls)
    await dp.feed_update(bot, msg("всем привет"))  # в личке подсказка осталась
    assert "Не понял" in session.calls[-1].text


def _req(uid, status):
    return AccessRequest(user_id=uid, chat_id=uid, name=f"U{uid}", username=None, status=status)


def test_users_screen_pages_buttons():
    users = [_req(i, "approved") for i in range(15)]
    denied = [_req(100 + i, "denied") for i in range(12)]
    text, kb = users_screen(users, frozenset(), denied)
    assert "Одобрены через запрос: 15" in text and "заблокированы: 12" in text
    rows = kb.inline_keyboard
    assert len(rows) == PAGE_SIZE + 1 and [b.text for b in rows[-1]] == ["1 / 3", "▶️"]
    _, kb = users_screen(users, frozenset(), denied, page=2)
    rows = kb.inline_keyboard
    assert len(rows) == 7 + 1 and rows[0][0].text.startswith("♻️")
    assert Access.unpack(rows[0][0].callback_data).page == 2  # после «вернуть» останемся на этой странице
    assert [b.text for b in rows[-1]] == ["◀️", "3 / 3"]
    _, kb = users_screen([], frozenset(), [], page=5)  # пусто: без навигации и без ошибки
    assert kb.inline_keyboard == []


async def test_user_card(env):  # noqa: F811
    dp, bot, session, maker = env
    async with maker() as s:  # закрытый бот: чужой в базу не попадает, заводим запись сами
        await repo.upsert_user(s, 3, 3, "oleg", name="Олег")
        await repo.upsert_alert(s, 3, "cash", "USD", None, 42, mode="above", target=43)
    await dp.feed_update(bot, msg("/user 3"))
    text = session.calls[-1].text
    assert "Олег @oleg" in text and "Уведомлений о курсе: 1" in text and "Доступ: нет доступа" in text
    await dp.feed_update(bot, msg("/user 1"))
    assert "администратор" in session.calls[-1].text
    await dp.feed_update(bot, msg("/user"))
    assert "Укажите Telegram ID" in session.calls[-1].text
    await dp.feed_update(bot, group_msg("/users"))
    assert "только в личном чате" in session.calls[-1].text
