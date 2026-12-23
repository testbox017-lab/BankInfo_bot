"""Android-приложение: /app, подключение телефона и HTTP API."""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import DeleteMessage, SendMessage, SendPhoto
from aiohttp.test_utils import TestClient, TestServer

from bot import api, app_link, config
from bot.access import AccessControl
from bot.app import build_dispatcher
from bot.app_link import AppConfig
from bot.constants import KYIV
from bot.db import app_repo, repo
from bot.db.models import RateSnapshot
from bot.handlers import app as app_handler
from bot.history import Series
from bot.services.sources import Source
from tests.test_flow import RecordingSession, msg
from tests.test_notifications import FakeProvider, sm  # noqa: F401  (фикстура sm)

URL = "https://server.example.ts.net/bank"


class Provider(FakeProvider):
    def __init__(self):
        super().__init__()
        self.at = datetime.now(timezone.utc)
        self.down = False

    async def rates(self, source):
        if self.down:
            raise OSError("bank is down")
        return await super().rates(source)

    def freshness(self, source):
        return self.at

    def crypto_freshness(self):
        return self.at

    async def nbu_next(self, today):
        return today + timedelta(days=1), await super().rates(Source.NBU)


class Phone:
    """Бот и API вместе, как в __main__; запросы идут через настоящий HTTP."""

    def __init__(self, sessionmaker, client, deps, dp, bot, session):
        self.sm, self.client, self.deps, self.dp, self.bot, self.session = sessionmaker, client, deps, dp, bot, session

    async def command(self, text):
        await self.dp.feed_update(self.bot, msg(text))
        return self.session.calls[-1]

    async def code(self, args=""):
        await self.command(f"/app add {args}".strip())
        photo = next(c for c in reversed(self.session.calls) if isinstance(c, SendPhoto))
        uri = photo.caption.split("<code>")[1].split("</code>")[0].replace("&amp;", "&")
        query = parse_qs(urlparse(uri).query)
        assert uri.startswith("bankinfo://link?") and query["f"] == [URL]
        return query["t"][0]

    async def call(self, path, token="", method="GET", ip="1.1.1.1", json=None):
        headers = {"X-Forwarded-For": ip}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        async with self.client.request(method, f"/api/v1/{path}", headers=headers, json=json) as r:
            return r.status, await r.json()

    async def link(self, args=""):
        status, body = await self.call("link", await self.code(args), "POST")
        assert status == 200
        await asyncio.gather(*self.deps.background)
        return body["token"]


@pytest.fixture
async def phone(sm):  # noqa: F811
    session = RecordingSession()
    bot = Bot("42:TEST", session=session)
    access = AccessControl(frozenset({1}), frozenset(), public=True)
    cfg = AppConfig(port=8080, url=URL)
    provider = Provider()
    notices = app_handler.Notices(bot, sm)
    deps = api.Deps(sm, provider, access, cfg, on_linked=notices.linked, on_logout=notices.logout,
                    version=lambda: "abc")
    dp = build_dispatcher(provider, sm, access, app_config=cfg)
    async with TestClient(TestServer(api.make_app(deps))) as client:
        yield Phone(sm, client, deps, dp, bot, session)


# --- подключение ---

async def test_code_is_exchanged_once_and_qr_is_deleted(phone):
    code = await phone.code("Pixel")
    assert await phone.call("me", code) == (401, {"error": "link_required"})  # код годится только для обмена
    status, body = await phone.call("link", code, "POST")
    token = body["token"]
    assert status == 200 and token != code
    await asyncio.gather(*phone.deps.background)
    assert any(isinstance(c, DeleteMessage) for c in phone.session.calls)
    assert "Pixel" in phone.session.calls[-1].text and "подключён" in phone.session.calls[-1].text

    status, me = await phone.call("me", token)
    assert status == 200 and me["device"] == "Pixel" and me["version"] == "abc" and me["favourite"] == "cash"
    async with phone.sm() as s:
        (dev,) = await app_repo.list_devices(s, 1)
        assert dev.linked and dev.last_seen and dev.code_until is None and token not in (dev.token_hash, dev.name)

    # Ответ мог не дойти: повтор с того же адреса отдаёт тот же токен, с чужого адреса и позже код мёртв
    assert await phone.call("link", code, "POST") == (200, {"token": token})
    assert (await phone.call("link", code, "POST", ip="2.2.2.2"))[0] == 401
    start = phone.deps.clock()
    phone.deps.clock = lambda: start + api.LINK_REPEAT + 1
    assert (await phone.call("link", code, "POST"))[0] == 401
    assert await phone.call("link", token, "POST") == (200, {"token": token})


async def test_parallel_link_gives_one_token(phone):
    code = await phone.code()
    results = await asyncio.gather(*(phone.call("link", code, "POST") for _ in range(4)))
    assert {status for status, _ in results} == {200}
    assert len({body["token"] for _, body in results}) == 1


async def test_repeat_that_overlaps_the_exchange(phone, monkeypatch):
    """Повтор начался до обмена, а код ищет в базе уже после него: это не ошибка, токен тот же."""
    code, real, held, linked = await phone.code(), api._find, asyncio.Event(), asyncio.Event()

    async def slow_find(deps, hashed):
        if not held.is_set() and hashed == app_link.token_hash(code):
            held.set()
            await linked.wait()
        return await real(deps, hashed)

    monkeypatch.setattr(api, "_find", slow_find)
    repeat = asyncio.create_task(phone.call("link", code, "POST"))
    await held.wait()
    first = await phone.call("link", code, "POST")
    linked.set()
    assert first[0] == 200 and await repeat == first


async def test_expired_code_is_rejected_and_cleaned_up(phone, monkeypatch):
    code = await phone.code()
    later = app_link.utcnow() + app_link.LINK_TTL + timedelta(seconds=1)
    monkeypatch.setattr(app_link, "utcnow", lambda: later)
    assert (await phone.call("link", code, "POST"))[0] == 401

    async def no_network(*a, **kw):
        raise TelegramNetworkError(DeleteMessage(chat_id=1, message_id=1), "нет связи")

    with monkeypatch.context() as m:  # сбой связи: повторим в следующий раз, ничего не забываем
        m.setattr(Bot, "delete_message", no_network)
        await app_handler.cleanup(phone.sm, phone.bot)
    async with phone.sm() as s:
        assert len(await app_repo.list_devices(s, 1)) == 1
    await app_handler.cleanup(phone.sm, phone.bot)
    assert isinstance(phone.session.calls[-1], DeleteMessage)
    async with phone.sm() as s:
        assert await app_repo.list_devices(s, 1) == []


async def test_cleanup_keeps_linked_phone(phone, monkeypatch):
    phone.deps.on_linked = None  # бот не успел убрать QR после подключения
    token = await phone.link()
    later = app_link.utcnow() + timedelta(hours=1)
    monkeypatch.setattr(app_link, "utcnow", lambda: later)
    await app_handler.cleanup(phone.sm, phone.bot)
    assert (await phone.call("me", token))[0] == 200
    async with phone.sm() as s:
        (dev,) = await app_repo.list_devices(s, 1)
        assert dev.code_until is None and dev.code_msg is None


async def test_names_list_revoke_and_limit(phone):
    first, second = await phone.link(), await phone.link()  # без имени: второй не заменяет первый
    text = (await phone.command("/app list")).text
    assert "<b>Телефон</b>" in text and "<b>Телефон 2</b>" in text
    assert "отключён" in (await phone.command("/app revoke Телефон")).text
    assert (await phone.call("me", first))[0] == 401 and (await phone.call("me", second))[0] == 200
    assert "Такого телефона нет" in (await phone.command("/app revoke Телефон")).text
    third = await phone.link("Телефон 2")  # то же имя заменяет прежний телефон
    assert (await phone.call("me", second))[0] == 401 and (await phone.call("me", third))[0] == 200
    assert "Имя телефона" in (await phone.command("/app add <b>")).text
    for i in range(app_link.MAX_DEVICES - 1):
        await phone.code(f"n{i}")
    assert "больше нельзя" in (await phone.command("/app add ещё")).text
    assert "/app add" in (await phone.command("/app")).text


async def test_logout(phone):
    token = await phone.link()
    assert await phone.call("logout", token, "POST") == (200, {"ok": True})
    await asyncio.gather(*phone.deps.background)
    assert "вышли из приложения" in phone.session.calls[-1].text
    assert (await phone.call("me", token))[0] == 401


async def test_deleteme_and_ban_close_the_app(phone):
    token = await phone.link()
    async with phone.sm() as s:
        await repo.delete_user(s, 1)
        assert await app_repo.list_devices(s, 1) == []
    assert (await phone.call("me", token))[0] == 401
    token = await phone.link()
    async with phone.sm() as s:
        await repo.ban_user(s, 1)
        assert await app_repo.list_devices(s, 1) == []
    assert (await phone.call("me", token))[0] == 401


def test_only_own_users_unless_public():
    access = AccessControl(frozenset({1}), frozenset({9}), public=True)
    access.grant(5)  # одобрен через запрос: это ещё не «свой»
    own, everyone = AppConfig(1, URL), AppConfig(1, URL, public=True)
    assert own.allowed(access, 1) and own.allowed(access, 9)
    assert not own.allowed(access, 5) and not own.allowed(access, 7)
    assert everyone.allowed(access, 7)
    access.block(1)
    assert not own.allowed(access, 1) and not everyone.allowed(access, 1)


async def test_stranger_and_disabled_app(phone, sm):  # noqa: F811
    phone.deps.access.env_users = phone.deps.access.admins = frozenset({2})
    assert "не всем" in (await phone.command("/app add")).text
    dp = build_dispatcher(Provider(), sm, frozenset({1}))
    await dp.feed_update(phone.bot, msg("/app add"))
    assert isinstance(phone.session.calls[-1], SendMessage) and "не включено" in phone.session.calls[-1].text


# --- защита ---

async def test_wrong_tokens_are_paused_but_right_one_passes(phone):
    token = await phone.link()
    assert await phone.call("health") == (200, {"ok": True, "api": api.API_VERSION})
    assert await phone.call("me") == (401, {"error": "unauthorized"})
    for _ in range(api.FAIL_LIMIT):
        await phone.call("me", "wrong")
    assert await phone.call("me", "wrong") == (429, {"error": "too_many_attempts"})
    assert (await phone.call("me", token))[0] == 200
    assert (await phone.call("me", "wrong", ip="3.3.3.3"))[0] == 401


async def test_rate_limit_per_ip(phone):
    for _ in range(api.RATE_LIMIT):
        assert (await phone.call("health"))[0] == 200
    assert await phone.call("health") == (429, {"error": "too_many_requests"})
    assert (await phone.call("health", ip="4.4.4.4"))[0] == 200


def test_window_memory_is_bounded(monkeypatch):
    monkeypatch.setattr(api, "TRACK_MAX", 10)
    w = api.Window(2, 60)
    for i in range(50):
        w.add(str(i), 0)
    assert len(w._hits) <= 10 and not w.full("49", 0)
    w.add("49", 1)
    assert w.full("49", 1) and not w.full("49", 61)


async def test_unknown_path_and_method(phone):
    assert await phone.call("nope") == (404, {"error": "not_found"})
    assert (await phone.call("me", method="POST"))[0] == 405


# --- данные ---

async def test_rates_compare_metals_crypto(phone):
    token = await phone.link()
    async with phone.sm() as s:
        await repo.add_snapshots(s, [RateSnapshot(source="cash", ccy="USD", ts=datetime.now(timezone.utc) - timedelta(days=2),
                                                  buy=Decimal("40.5"), sale=Decimal("41.5"))])
    status, body = await phone.call("rates?source=cash", token)
    usd = body["rates"][0]
    assert status == 200 and body["source"]["bank"] == "privat" and not body["stale"] and body["next"] is None
    assert usd == {"ccy": "USD", "name": "доллар США", "flag": "🇺🇸", "base": "UAH", "buy": "41", "sale": "42",
                   "change": "0.5"}
    _, nbu = await phone.call("rates?source=nbu&lang=uk", token)
    assert nbu["next"]["rates"][0]["change"] == "0" and nbu["rates"][0]["name"] == "долар США"
    assert nbu["source"]["title"].startswith("НБУ")

    _, cmp = await phone.call("compare?ccy=USD&kind=card", token)
    assert cmp["best"] == {"buy_from": ["cashless"], "buy_rate": "41.8", "sell_to": ["mono"], "sell_rate": "40.9"}
    assert cmp["nbu"] == "41.7" and any(r["sale"] is None for r in cmp["rows"])

    _, metals = await phone.call("metals", token)
    assert metals["metals"][0]["ounce"] == "170000" and metals["metals"][0]["gram"] == "5465.63"
    _, crypto = await phone.call("crypto", token)
    assert crypto["coins"][0] == {"code": "BTC", "name": "Bitcoin", "usd": "97000", "uah": "4045000", "change_24h": "1.5"}
    _, sources = await phone.call("sources", token)
    assert {s["id"] for b in sources["banks"] for s in b["sources"]} == {s.value for s in Source}


async def test_stale_and_unavailable(phone):
    token = await phone.link()
    phone.deps.provider.at -= timedelta(hours=3)
    _, body = await phone.call("rates?source=mono", token)
    assert body["stale"] and datetime.fromisoformat(body["updated_at"]).utcoffset() is not None
    phone.deps.provider.down = True
    assert await phone.call("rates?source=mono", token) == (503, {"error": "source_unavailable"})
    status, cmp = await phone.call("compare", token)
    assert status == 200 and cmp["best"] is None and cmp["nbu"] is None


async def test_chart(phone):
    token, now = await phone.link(), datetime.now(timezone.utc)
    async with phone.sm() as s:
        await repo.add_snapshots(s, [RateSnapshot(source="cash", ccy="USD", ts=now - timedelta(days=5 - i),
                                                  buy=Decimal(40 + i), sale=Decimal(41 + i)) for i in range(4)])
    _, one = await phone.call("chart?source=cash&ccy=USD&days=7", token)
    assert [x["label"] for x in one["series"]] == ["Продажа", "Покупка"]
    assert [y for _, y in one["series"][0]["points"]] == [41, 42, 43, 44, 44] and one["since"]
    _, many = await phone.call("chart?source=all_cash&ccy=USD&days=7", token)
    assert [x["label"] for x in many["series"]] == ["ПриватБанк"]
    _, nbu = await phone.call("chart?source=nbu&ccy=USD&days=30", token)
    assert len(nbu["series"][0]["points"]) >= 30
    _, empty = await phone.call("chart?source=mono&ccy=USD&days=7", token)
    assert empty["series"] == []


@pytest.mark.parametrize(("path", "error"), [
    ("rates?source=x", "bad_source"), ("rates", "bad_source"), ("compare?ccy=XXX", "bad_currency"),
    ("compare?kind=x", "bad_kind"), ("chart?source=cash&days=8", "bad_period"), ("chart?source=cash&days=²", "bad_period"),
    ("chart?source=cash&ccy=usd'", "bad_currency"), ("chart?source=x", "bad_source"),
])
async def test_bad_parameters(phone, path, error):
    assert await phone.call(path, await phone.link()) == (400, {"error": error})


def test_thin_keeps_ends():
    start = datetime(2026, 1, 1, tzinfo=KYIV)
    series = Series("x", [start + timedelta(minutes=i) for i in range(10_000)], [float(i) for i in range(10_000)])
    points = api.thin(series)
    assert len(points) <= api.MAX_POINTS and points[0][1] == 0 and points[-1][1] == 9999
    assert points == sorted(points)


# --- настройки ---

def test_config(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "x")
    monkeypatch.setenv("ALLOWED_USERS", "1")
    for name in ("API_PORT", "API_FUNNEL_URL", "APP_PUBLIC"):
        monkeypatch.delenv(name, raising=False)
    assert not config.load_config().app.enabled
    monkeypatch.setenv("API_PORT", "8085")
    assert not config.load_config().app.enabled  # без публичного адреса API не включается
    monkeypatch.setenv("API_FUNNEL_URL", URL + "/")
    assert config.load_config().app == AppConfig(8085, URL)
    monkeypatch.setenv("API_FUNNEL_URL", "http://server")
    with pytest.raises(RuntimeError, match="https"):
        config.load_config()
    monkeypatch.setenv("API_FUNNEL_URL", URL)
    monkeypatch.setenv("API_PORT", "70000")
    with pytest.raises(RuntimeError, match="API_PORT"):
        config.load_config()


def test_qr_png():
    assert app_link.qr_png(app_link.link_uri("t" * 43, URL)).startswith(b"\x89PNG")
