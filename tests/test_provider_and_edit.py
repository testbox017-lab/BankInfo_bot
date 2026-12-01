"""DataProvider целиком через HTTP и правка старых сообщений."""
from datetime import date

from aiogram import Bot
from aiogram.methods import AnswerCallbackQuery, SendMessage
from aiogram.types import CallbackQuery, InaccessibleMessage, Update
from aiohttp import web

from bot.keyboards import Nav
from bot.services import mono, nbu, privat
from bot.services.provider import DataProvider
from bot.services.sources import Source
from tests.test_flow import CHAT, USER, RecordingSession, env  # noqa: F401  (фикстура env)
from tests.test_services import MONO_SAMPLE, NBU_SAMPLE, PRIVAT_SAMPLE


async def _serve(routes):
    app = web.Application()
    for path, handler in routes.items():
        app.router.add_get(path, handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"


async def test_provider_all_sources_and_cache(monkeypatch):
    hits = {"privat": 0, "mono": 0, "nbu": 0, "hist": 0}

    def counting(name, payload):
        async def handler(request):
            hits[name] += 1
            return web.json_response(payload)
        return handler

    history = [{"exchangedate": "30.11.2026", "rate": 41.5, "units": 1}, {"exchangedate": "01.12.2026", "rate": 41.7, "units": 1}]
    runner, base = await _serve({
        "/privat": counting("privat", PRIVAT_SAMPLE), "/mono": counting("mono", MONO_SAMPLE),
        "/nbu": counting("nbu", NBU_SAMPLE), "/hist": counting("hist", history),
    })
    monkeypatch.setattr(privat, "URL", base + "/privat")
    monkeypatch.setattr(mono, "URL", base + "/mono")
    monkeypatch.setattr(nbu, "URL", base + "/nbu")
    monkeypatch.setattr(nbu, "HISTORY_URL", base + "/hist")
    p = DataProvider(300)
    try:
        api_sources = [Source.PRIVAT_CASH, Source.PRIVAT_CASHLESS, Source.MONO, Source.NBU]  # ПУМБ и Укрсиб в test_banks
        for source in api_sources:
            assert await p.rates(source)
            assert p.freshness(source) is not None
        assert len(await p.metals()) == 4
        points = await p.nbu_history("USD", 7, date(2026, 12, 1))
        assert [d.day for d, _ in points] == [30, 1]
        # повторные запросы берутся из кэша; металлы и курсы НБУ идут из одного ответа
        for source in api_sources:
            await p.rates(source)
        await p.metals()
        await p.nbu_history("USD", 7, date(2026, 12, 1))
        assert hits == {"privat": 2, "mono": 1, "nbu": 1, "hist": 1}  # privat: наличный и безналичный
    finally:
        await p.close()
        await runner.cleanup()


async def test_button_on_old_message_sends_new_one(env):  # noqa: F811
    dp, bot, session, _ = env
    old = InaccessibleMessage(chat=CHAT, message_id=5)
    upd = Update(update_id=9, callback_query=CallbackQuery(
        id="c", from_user=USER, chat_instance="i", message=old, data=Nav(screen="metals").pack()))
    await dp.feed_update(bot, upd)
    sent = [c for c in session.calls if isinstance(c, SendMessage)]
    assert sent and "Золото" in sent[-1].text
    assert isinstance(session.calls[-1], AnswerCallbackQuery)


async def test_refresh_without_changes_says_so(env):  # noqa: F811
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import EditMessageText

    dp, _, _, _ = env

    class NotModified(RecordingSession):
        async def make_request(self, bot, method, timeout=None):
            if isinstance(method, EditMessageText):
                raise TelegramBadRequest(method=method, message="Bad Request: message is not modified")
            return await super().make_request(bot, method, timeout)

    session = NotModified()
    bot = Bot("42:TEST", session=session)
    from tests.test_flow import cb
    await dp.feed_update(bot, cb(Nav(screen="metals").pack()))
    assert isinstance(session.calls[-1], AnswerCallbackQuery) and session.calls[-1].text == "Данные не изменились"
