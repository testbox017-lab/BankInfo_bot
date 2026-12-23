"""Push в приложение: содержимое, отправка в Firebase, повторы, адреса телефонов."""
import asyncio
import json
from datetime import datetime, timezone

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from bot import notifications, push
from bot.constants import KYIV
from bot.db import app_repo, repo
from bot.push import DIGEST, NEWS, RATE, Msg
from tests.test_app_api import phone  # noqa: F401  (фикстура)
from tests.test_flow import CHAT
from tests.test_notifications import FakeProvider, sm  # noqa: F401  (фикстура)

FCM_TOKEN = "f" * 40
PEM = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


class Google:
    """Подделка Firebase: запоминает сообщения, отвечает заданными кодами."""

    def __init__(self):
        self.sent, self.answers, self.logins = [], [], 0

    async def token(self, request):
        assert (await request.post())["assertion"].count(".") == 2
        self.logins += 1
        return web.json_response({"access_token": "google", "expires_in": 3600})

    async def message(self, request):
        assert request.headers["Authorization"] == "Bearer google"
        self.sent.append((await request.json())["message"])
        status, body = self.answers.pop(0) if self.answers else (200, {})
        return web.json_response(body, status=status)


@pytest.fixture
async def google(monkeypatch):
    fake = Google()
    app = web.Application()
    app.add_routes([web.post("/token", fake.token), web.post("/send", fake.message)])
    async with TestServer(app) as server:
        fake.key = {"client_email": "bot@test", "private_key": PEM, "project_id": "bank", "token_uri": str(server.make_url("/token"))}
        fake.api = str(server.make_url("/send"))
        monkeypatch.setattr(push, "RETRY_DELAYS", (0, 0))
        yield fake


@pytest.fixture
async def pusher(google, phone):  # noqa: F811
    p = push.Pusher(push.Fcm(google.key, google.api), phone.sm, lambda uid: phone.deps.app.allowed(phone.deps.access, uid))
    phone.deps.pusher = p
    yield p
    await p.close()


async def settle(p):
    while p.background:
        await asyncio.gather(*p.background)


# --- Содержимое ---

def test_rate_title_is_the_subject():
    msg = Msg("📈 <b>🇺🇸 USD</b>, ПриватБанк &amp; Ко: продажа поднялась до 42.50 UAH (порог 42.50).\nУдалено.", RATE, src="cash")
    data = push.payload(msg, 7, 1000.9)
    assert data["title"] == "📈 🇺🇸 USD, ПриватБанк & Ко"
    assert data["body"] == "Продажа поднялась до 42.50 UAH (порог 42.50).\nУдалено."
    assert (data["id"], data["ts"], data["kind"], data["src"], data["silent"]) == ("7", "1000", "rate", "cash", "0")


def test_night_time_does_not_split_title():
    assert push.split_title(RATE, "🌙 Ночью, в 03:20, сработало уведомление: USD ≥ 42.\nУже нет.") == (
        "🌙 Ночью, в 03:20, сработало уведомление", "USD ≥ 42.\nУже нет.")


def test_long_russian_text_fits_fcm_limit():
    data = push.payload(Msg("Заголовок\n" + "Курс доллара\n" * 500, DIGEST), 1, 1.0)
    assert sum(len(k.encode()) + len(v.encode()) for k, v in data.items()) <= push.DATA_MAX
    assert data["body"].endswith("…")


# --- Отправка ---

async def linked(phone, pusher):  # noqa: F811
    token = await phone.link("Pixel")
    assert await phone.call("fcm", token, "POST", json={"token": FCM_TOKEN}) == (200, {"push": True})
    return token


async def test_alert_goes_to_phone(phone, pusher, google):  # noqa: F811
    await linked(phone, pusher)
    async with phone.sm() as s:
        await repo.upsert_alert(s, 1, "cash", "USD", None, 41, mode="above", target=42)
    telegram = []

    async def send(chat_id, text, reply_markup=None):
        telegram.append(text)
        pusher.publish(chat_id, text)

    assert await notifications.check_alerts(phone.sm, FakeProvider(), send, now=datetime(2026, 12, 23, 12, tzinfo=KYIV)) == 1
    await settle(pusher)
    (message,) = google.sent
    assert len(telegram) == 1 and message["token"] == FCM_TOKEN and message["android"]["priority"] == "HIGH"
    assert message["data"]["src"] == "cash" and message["data"]["ccy"] == "USD" and message["data"]["key"].startswith("alert")


async def test_plain_text_and_other_chats_are_not_pushed(phone, pusher, google):  # noqa: F811
    await linked(phone, pusher)
    pusher.publish(CHAT.id, "обычное сообщение")
    pusher.publish(CHAT.id + 999, Msg("чужое", NEWS))
    await settle(pusher)
    assert google.sent == []


async def test_temporary_failure_is_retried_with_same_id(phone, pusher, google):  # noqa: F811
    await linked(phone, pusher)
    google.answers = [(503, {}), (200, {})]
    pusher.publish(CHAT.id, Msg("Новость", NEWS))
    await settle(pusher)
    assert len(google.sent) == 2 and google.sent[0]["data"]["id"] == google.sent[1]["data"]["id"]
    assert google.logins == 1


async def test_dead_address_is_forgotten(phone, pusher, google):  # noqa: F811
    await linked(phone, pusher)
    google.answers = [(404, {"error": {"details": [{"errorCode": "UNREGISTERED"}]}})]
    pusher.publish(CHAT.id, Msg("Новость", NEWS))
    await settle(pusher)
    async with phone.sm() as s:
        assert await app_repo.push_targets(s, CHAT.id) == []


async def test_wrong_url_404_keeps_address(phone, pusher, google):  # noqa: F811
    await linked(phone, pusher)
    google.answers = [(404, {"error": "no such project"})]
    pusher.publish(CHAT.id, Msg("Новость", NEWS))
    await settle(pusher)
    async with phone.sm() as s:
        assert len(await app_repo.push_targets(s, CHAT.id)) == 1


async def test_quiet_hours_make_push_silent(phone, pusher, google):  # noqa: F811
    await linked(phone, pusher)
    hour = datetime.now(timezone.utc).astimezone(KYIV).hour
    async with phone.sm() as s:
        await repo.set_quiet(s, 1, hour, (hour + 2) % 24)
    pusher.publish(CHAT.id, Msg("Сводка\nтекст", DIGEST))
    await settle(pusher)
    assert google.sent[0]["data"]["silent"] == "1"


async def test_banned_user_gets_no_push(phone, pusher, google):  # noqa: F811
    await linked(phone, pusher)
    pusher.allowed = lambda uid: False
    pusher.publish(CHAT.id, Msg("Новость", NEWS))
    await settle(pusher)
    assert google.sent == []


# --- API телефона ---

async def test_same_phone_under_new_name_is_not_notified_twice(phone, pusher):  # noqa: F811
    await linked(phone, pusher)
    second = await phone.link("Другой")
    await phone.call("fcm", second, "POST", json={"token": FCM_TOKEN})
    async with phone.sm() as s:
        assert len(await app_repo.push_targets(s, CHAT.id)) == 1


async def test_push_off_in_app(phone, pusher):  # noqa: F811
    token = await linked(phone, pusher)
    assert "🔔" in (await phone.command("/app list")).text
    assert (await phone.call("fcm", token, "POST", json={"token": None}))[0] == 200
    assert "🔔" not in (await phone.command("/app list")).text
    for bad in ("short", 5, "x" * 5000):
        assert await phone.call("fcm", token, "POST", json={"token": bad}) == (400, {"error": "bad_token"})


async def test_probe(phone, pusher, google):  # noqa: F811
    token = await phone.link("Pixel")
    assert (await phone.call("push/test", token, "POST", json={"id": "p1"}))[0] == 409  # адреса ещё нет
    await phone.call("fcm", token, "POST", json={"token": FCM_TOKEN})
    assert await phone.call("push/test", token, "POST", json={"id": "p1", "delay": 0}) == (200, {"ok": True})
    assert (await phone.call("push/test", token, "POST", json={"id": "p2"}))[0] == 429
    data = google.sent[0]["data"]
    assert (data["probe"], data["test"], data["title"]) == ("p1", "1", "🧪 Пробное уведомление")
    for bad in ({}, {"id": ""}, {"id": "a", "delay": 61}, {"id": "a", "delay": "1"}):
        assert (await phone.call("push/test", token, "POST", json=bad))[0] == 400


async def test_probe_reports_google_failure(phone, pusher, google):  # noqa: F811
    token = await linked(phone, pusher)
    google.answers = [(403, {"error": "denied"})]
    assert await phone.call("push/test", token, "POST", json={"id": "p"}) == (502, {"error": "push_failed"})


async def test_without_key_app_works(phone):  # noqa: F811
    token = await phone.link("Pixel")
    assert (await phone.call("me", token))[1]["push"] is False
    assert await phone.call("fcm", token, "POST", json={"token": FCM_TOKEN}) == (200, {"push": False})
    assert (await phone.call("push/test", token, "POST", json={"id": "p"}))[0] == 409


# --- Ключ ---

def test_key_file(tmp_path, google, caplog):
    path = tmp_path / "fcm-key.json"
    assert push.load(str(path), None, lambda uid: True) is None
    path.write_text(json.dumps({**google.key, "private_key": "broken-secret"}))
    assert push.load(str(path), None, lambda uid: True) is None
    assert "broken-secret" not in caplog.text
    path.write_text(json.dumps(google.key))
    assert push.load(str(path), None, lambda uid: True).fcm.project == "bank"
