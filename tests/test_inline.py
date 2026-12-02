"""Inline-режим: «@бот 100 usd» в любом чате."""
from aiogram.methods import AnswerInlineQuery
from aiogram.types import InlineQuery, Update

from bot.access import AccessControl
from bot.app import build_dispatcher
from tests.test_flow import STRANGER, USER, RecordingSession, env  # noqa: F401  (фикстура env)
from tests.test_notifications import FakeProvider


def iq(text, user=USER):
    return Update(update_id=7, inline_query=InlineQuery(id="q", from_user=user, query=text, offset=""))


def _answer(session) -> AnswerInlineQuery:
    calls = [c for c in session.calls if isinstance(c, AnswerInlineQuery)]
    assert len(calls) == 1
    return calls[0]


async def test_inline_converts_for_allowed_user(env):  # noqa: F811
    dp, bot, session, _ = env
    await dp.feed_update(bot, iq("100 usd"))
    ans = _answer(session)
    assert len(ans.results) == 1 and ans.is_personal  # закрытый бот: ответ не кэшируем для всех
    r = ans.results[0]
    assert "100.00 USD → UAH" in r.title
    assert "Выгоднее всего" in r.description
    assert "Моно" in r.input_message_content.message_text


async def test_inline_hint_on_unknown_text(env):  # noqa: F811
    dp, bot, session, _ = env
    await dp.feed_update(bot, iq("привет"))
    ans = _answer(session)
    assert ans.results == [] and ans.button.start_parameter == "help"


async def test_inline_closed_for_strangers(env):  # noqa: F811
    dp, bot, session, _ = env
    await dp.feed_update(bot, iq("100 usd", STRANGER))
    ans = _answer(session)
    assert ans.results == [] and ans.button.start_parameter == "access"


async def test_inline_public_bot_answers_personally(env):  # noqa: F811
    _, bot, session, sm = env
    dp = build_dispatcher(FakeProvider(), sm, AccessControl(frozenset({1}), frozenset(), public=True))
    await dp.feed_update(bot, iq("100 usd", STRANGER))
    ans = _answer(session)
    # Ответ личный и в открытом режиме: он на языке пользователя
    assert len(ans.results) == 1 and ans.is_personal
