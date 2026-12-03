"""/broadcast: предпросмотр, подтверждение, рассылка с итогом, учёт заблокировавших."""
from datetime import datetime, time

from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError
from aiogram.types import User

from bot.db import repo
from bot.handlers import broadcast
from tests.test_flow import cb, env, msg  # noqa: F401


async def test_broadcast_preview_confirm_and_report(env):  # noqa: F811
    dp, bot, session, sm = env
    await dp.feed_update(bot, msg("/start"))
    async with sm() as s:
        await repo.upsert_user(s, 2, 2, "b")  # нет доступа в закрытом боте: не получатель
    await dp.feed_update(bot, msg("/broadcast"))
    assert "Напишите текст объявления" in session.calls[-1].text
    await dp.feed_update(bot, msg("/broadcast <b>Новость</b>\nвторая строка"))
    preview, ask = session.calls[-2], session.calls[-1]
    assert preview.text == "<b>Новость</b>\nвторая строка"
    assert "Получателей: 1" in ask.text and "Отправить 1" in str(ask.reply_markup)
    session.calls.clear()
    await dp.feed_update(bot, cb(broadcast.Bcast(action="send").pack()))
    await broadcast.DRAFTS.running
    texts = [getattr(c, "text", None) for c in session.calls]
    assert "<b>Новость</b>\nвторая строка" in texts
    assert any(t and "доставлено 1" in t for t in texts)
    # повторное нажатие: черновика уже нет
    await dp.feed_update(bot, cb(broadcast.Bcast(action="send").pack()))
    assert session.calls[-1].show_alert and "Черновик не найден" in session.calls[-1].text


async def test_broadcast_only_for_admins(env):  # noqa: F811
    dp, bot, session, _ = env
    dp["access"].grant(7)
    await dp.feed_update(bot, msg("/broadcast привет", User(id=7, is_bot=False, first_name="X")))
    assert not any("Получателей" in (getattr(c, "text", "") or "") for c in session.calls)


async def test_deliver_counts_blocked_and_failed(env):  # noqa: F811
    _dp, _bot, _session, sm = env
    async with sm() as s:
        await repo.upsert_user(s, 20, 20, "blk")
        await repo.set_daily_time(s, 20, time(9), datetime(2026, 1, 1, 8))
    got = []

    async def send(chat_id, text, reply_markup=None):
        if chat_id == 20:
            raise TelegramForbiddenError(None, "Forbidden: bot was blocked by the user")
        if chat_id == 30:
            raise TelegramNetworkError(None, "timeout")
        got.append(chat_id)

    stats = await broadcast.deliver(send, [10, 20, 30], "hi", 1, sm)
    assert stats == {"sent": 1, "blocked": 1, "failed": 1}
    assert got == [10, 1]  # получатель и итог админу
    async with sm() as s:
        assert (await repo.get_user(s, 20)).daily_time is None


async def test_broadcast_draft_kept_while_previous_running(env):  # noqa: F811
    import asyncio

    dp, bot, session, _ = env
    await dp.feed_update(bot, msg("/start"))
    await dp.feed_update(bot, msg("/broadcast второе"))
    gate = asyncio.Event()
    broadcast.DRAFTS.running = asyncio.create_task(gate.wait())
    try:
        await dp.feed_update(bot, cb(broadcast.Bcast(action="send").pack()))
        assert session.calls[-1].show_alert and "ещё рассылается" in session.calls[-1].text
        assert broadcast.DRAFTS.text.get(1) == "второе"  # черновик не потерялся
    finally:
        gate.set()
        await broadcast.DRAFTS.running
    session.calls.clear()
    await dp.feed_update(bot, cb(broadcast.Bcast(action="send").pack()))
    await broadcast.DRAFTS.running
    assert any(getattr(c, "text", None) == "второе" for c in session.calls)
