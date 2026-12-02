"""Исправления по ревью кода: группы, графики, доступ в рассылке, гонка в уведомлениях."""
from datetime import datetime, time
from decimal import Decimal

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import AnswerCallbackQuery, EditMessageMedia
from aiogram.types import CallbackQuery, Chat, Message, Update

from bot import notifications
from bot.db import repo
from bot.handlers import ping
from bot.keyboards import Chart, Nav
from bot.services.sources import Source
from tests.test_flow import USER, RecordingSession, cb, env, msg  # noqa: F401
from tests.test_notifications import FakeProvider, Outbox, sm  # noqa: F401

GROUP = Chat(id=-1001, type="supergroup")


async def test_group_command_keeps_private_chat_for_notifications(env):  # noqa: F811
    dp, bot, session, maker = env
    await dp.feed_update(bot, msg("/start"))
    upd = Update(update_id=5, message=Message(message_id=2, date=datetime.now(), chat=GROUP, from_user=USER,
                                              text="/rates"))
    await dp.feed_update(bot, upd)
    m = Message(message_id=6, date=datetime.now(), chat=GROUP, from_user=USER, text="x")
    await dp.feed_update(bot, Update(update_id=6, callback_query=CallbackQuery(
        id="c", from_user=USER, chat_instance="i", message=m, data=Nav(screen="metals").pack())))
    async with maker() as s:
        assert (await repo.get_user(s, 1)).chat_id == 100  # сводка по-прежнему в личку, не в группу


async def test_new_user_from_group_gets_private_chat_id(env):  # noqa: F811
    dp, bot, session, maker = env
    upd = Update(update_id=5, message=Message(message_id=2, date=datetime.now(), chat=GROUP, from_user=USER,
                                              text="/rates"))
    await dp.feed_update(bot, upd)
    async with maker() as s:
        assert (await repo.get_user(s, 1)).chat_id == USER.id


async def test_same_chart_button_is_not_an_error(env):  # noqa: F811
    dp, _, _, _ = env

    class NotModified(RecordingSession):
        async def make_request(self, bot, method, timeout=None):
            if isinstance(method, EditMessageMedia):
                raise TelegramBadRequest(method=method, message="Bad Request: message is not modified")
            return await super().make_request(bot, method, timeout)

    session = NotModified()
    bot = Bot("42:TEST", session=session)
    await dp.feed_update(bot, cb(Chart(src="nbu", ccy="USD", days=30).pack()))
    last = session.calls[-1]
    assert isinstance(last, AnswerCallbackQuery) and not last.show_alert  # без «Не удалось получить данные»


async def test_digest_and_alerts_skip_users_without_access(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_user(s, 2, 200, "b")
        for uid in (1, 2):
            await repo.set_daily_time(s, uid, time(9, 0), datetime(2026, 12, 1, 8, 0))
            await repo.upsert_alert(s, uid, Source.PRIVAT_CASH.value, "USD", Decimal("1"), Decimal("30"))
    out = Outbox()
    p = FakeProvider()
    allowed = {1}.__contains__  # второго убрали из ALLOWED_USERS
    assert await notifications.send_daily(sm, p, out, datetime(2026, 12, 1, 9, 0), allowed) == 1
    assert {chat for chat, _text in out.messages} == {100}
    out.messages.clear()
    assert await notifications.check_alerts(sm, p, out, allowed) == 1
    assert [chat for chat, _text in out.messages] == [100]


async def test_alert_deleted_during_check_does_not_roll_back_others(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_user(s, 2, 200, "b")
        first = await repo.upsert_alert(s, 1, Source.PRIVAT_CASH.value, "USD", None, Decimal("30"),
                                        mode="above", target=Decimal("35"))
        await repo.upsert_alert(s, 2, Source.PRIVAT_CASH.value, "USD", None, Decimal("30"),
                                mode="above", target=Decimal("35"))
    sent = []

    async def send(chat_id, text, reply_markup=None):
        sent.append(chat_id)
        if chat_id == 100:  # пока шла отправка, первый пользователь сам удалил уведомление
            async with sm() as s2:
                await repo.delete_alert(s2, 1, first.id)

    assert await notifications.check_alerts(sm, FakeProvider(), send) == 2
    async with sm() as s:
        assert await repo.all_alerts(s) == []  # разовые уведомления удалены, второй раз не придут
    assert await notifications.check_alerts(sm, FakeProvider(), send) == 0


def test_ping_checks_every_bank_source():
    covered = {s for targets in ping.TARGETS.values() for t in targets for s in t.sources}
    assert covered == set(Source)
