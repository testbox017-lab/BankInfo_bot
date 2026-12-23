"""Push в Android-приложение через Firebase Cloud Messaging (HTTP v1).

Включается, когда рядом с ботом лежит ключ сервисного аккаунта Firebase (run/fcm-key.json или FCM_KEY_FILE).
Без ключа всё остальное работает как обычно. Сообщения только data: как показать уведомление, решает приложение
(каналы, выключенные виды, история). Push дублирует сообщение в Telegram и никогда его не задерживает.
"""
import asyncio
import base64
import json
import logging
import re
import time
from collections.abc import Callable
from datetime import datetime
from html import unescape
from pathlib import Path

import aiohttp
from sqlalchemy.ext.asyncio import async_sessionmaker

from . import quiet
from .constants import KYIV
from .db import app_repo
from .i18n import _, use_lang

log = logging.getLogger(__name__)

SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
TOKEN_URI = "https://oauth2.googleapis.com/token"
API = "https://fcm.googleapis.com/v1/projects/{project}/messages:send"
RETRY_DELAYS = (5, 30, 120)  # паузы между повторами, если Google или сеть временно недоступны
TTL = "43200s"  # телефон был выключен: сообщение ждёт его до 12 часов
TITLE_MAX = 100
DATA_MAX = 3800  # байт на весь data (ключи и значения): сообщения больше 4096 байт FCM отклоняет

# Виды сообщений; те же id в приложении (Push.kt)
RATE, DIGEST, NEWS = "rate", "digest", "news"

# Итог одной попытки: доставлено Google, токен телефона больше не действует, стоит повторить, повтор не поможет
OK, GONE, RETRY, ERROR = "ok", "gone", "retry", "error"


class Msg(str):
    """Текст сообщения Telegram, который нужно прислать и в приложение. extra: что открыть по нажатию."""
    kind: str
    extra: dict[str, str]

    def __new__(cls, text: str, kind: str, **extra: str) -> "Msg":
        self = super().__new__(cls, text)
        self.kind, self.extra = kind, extra
        return self


def cut_bytes(text: str, limit: int) -> str:
    """Обрезает по байтам UTF-8 (русская буква занимает 2), не разрывая символ."""
    raw = text.encode()
    if len(raw) <= limit:
        return text
    return raw[:max(0, limit - 3)].decode(errors="ignore") + "…"


def plain(html: str) -> str:
    return unescape(re.sub(r"<[^>]+>", "", html)).strip()


def split_title(kind: str, text: str) -> tuple[str, str]:
    """Заголовок и текст. У курса заголовок: о чём речь, до двоеточия («📈 USD, ПриватБанк»)."""
    first, _sep, rest = text.partition("\n")
    if kind == RATE and ": " in first:
        title, _sep, body = first.partition(": ")
        return title, "\n".join(x for x in (body[:1].upper() + body[1:], rest) if x)
    return first, rest.strip()


def payload(msg: Msg, msg_id: int, ts: float, silent: bool = False) -> dict[str, str]:
    """data-сообщение FCM, все значения строки."""
    title, body = split_title(msg.kind, plain(msg))
    data = {"id": str(msg_id), "kind": msg.kind, "title": title[:TITLE_MAX], "ts": str(int(ts)),
            "silent": "1" if silent else "0", **msg.extra}
    used = sum(len(k.encode()) + len(v.encode()) for k, v in data.items()) + len("body")
    data["body"] = cut_bytes(body, DATA_MAX - used)
    return data


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def make_jwt(key: dict, now: float) -> str:
    """Подписанный запрос на токен доступа Google (RS256)."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = _b64(json.dumps({"iss": key["client_email"], "scope": SCOPE, "aud": key.get("token_uri", TOKEN_URI),
                              "iat": int(now), "exp": int(now) + 3600}).encode())
    private = serialization.load_pem_private_key(key["private_key"].encode(), password=None)
    if not isinstance(private, rsa.RSAPrivateKey):
        raise ValueError("ключ не RSA")
    return f"{head}.{claims}.{_b64(private.sign(f'{head}.{claims}'.encode(), padding.PKCS1v15(), hashes.SHA256()))}"


class Fcm:
    def __init__(self, key: dict, api: str = API):
        self.key, self.project = key, key["project_id"]
        self.api = api.format(project=self.project)
        self._token: tuple[str, float] | None = None
        self._lock = asyncio.Lock()
        make_jwt(key, 0)  # негодный ключ виден сразу при запуске, а не на первом уведомлении

    async def _access_token(self, http: aiohttp.ClientSession) -> str | None:
        """None: Google временно не отвечает."""
        async with self._lock:
            now = time.time()
            if self._token and self._token[1] - 60 > now:
                return self._token[0]
            form = {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": make_jwt(self.key, now)}
            async with http.post(self.key.get("token_uri", TOKEN_URI), data=form) as r:
                if _temporary(r.status):
                    log.warning("Push: токен Google, HTTP %s", r.status)
                    return None
                body = await r.json(content_type=None)
                if r.status != 200 or "access_token" not in body:
                    raise RuntimeError(f"токен Google: HTTP {r.status} {body.get('error', '')}")
            self._token = (body["access_token"], now + float(body.get("expires_in", 3600)))
            return self._token[0]

    async def send(self, http: aiohttp.ClientSession, device_token: str, data: dict[str, str]) -> str:
        """Одна попытка: OK, GONE, RETRY или ERROR."""
        try:
            bearer = await self._access_token(http)
            if bearer is None:
                return RETRY
            message = {"token": device_token, "data": data,
                       "android": {"priority": "NORMAL" if data["kind"] == NEWS else "HIGH", "ttl": TTL}}
            async with http.post(self.api, json={"message": message}, headers={"Authorization": f"Bearer {bearer}"}) as r:
                if r.status == 200:
                    return OK
                text = await r.text()
                if r.status == 401:
                    self._token = None
                if "UNREGISTERED" in text:
                    return GONE
                log.warning("Push: HTTP %s %s", r.status, text[:300])
                return RETRY if r.status == 401 or _temporary(r.status) else ERROR
        except (aiohttp.ClientError, TimeoutError) as e:
            log.warning("Push: нет связи с Google: %s", type(e).__name__)
            return RETRY
        except Exception as e:
            log.warning("Push: %s: %s", type(e).__name__, e)
            return ERROR


def _temporary(status: int) -> bool:
    return status == 429 or status >= 500


class Pusher:
    """Отправка push на телефоны пользователя в фоне, с повторами."""

    def __init__(self, fcm: Fcm, sessionmaker: async_sessionmaker, allowed: Callable[[int], bool]):
        self.fcm, self.sessionmaker, self.allowed = fcm, sessionmaker, allowed
        self.background: set[asyncio.Task] = set()
        self._http: aiohttp.ClientSession | None = None
        self._last_id = 0

    def _next_id(self) -> int:
        """Номер только растёт, в том числе после перезапуска: телефон по нему узнаёт повтор и опоздавшее."""
        self._last_id = max(self._last_id + 1, int(time.time() * 1000))
        return self._last_id

    @property
    def http(self) -> aiohttp.ClientSession:
        if self._http is None:
            self._http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
        return self._http

    def publish(self, chat_id: int, text: str) -> None:
        """Сообщение ушло в Telegram: то же на телефоны. Обычные строки (не Msg) в приложение не идут."""
        if isinstance(text, Msg):
            self._spawn(self._publish(chat_id, text, self._next_id(), time.time()))

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self.background.add(task)
        task.add_done_callback(self.background.discard)

    async def _publish(self, chat_id: int, msg: Msg, msg_id: int, ts: float) -> None:
        try:
            async with self.sessionmaker() as s:
                targets = [t for t in await app_repo.push_targets(s, chat_id) if self.allowed(t.user_id)]
            hour = datetime.fromtimestamp(ts, KYIV).hour
            await asyncio.gather(*(
                self._deliver(t.device_id, t.token, payload(msg, msg_id, ts, quiet.is_quiet(t.quiet_from, t.quiet_to, hour)))
                for t in targets))
        except Exception:
            log.exception("Push: не удалось отправить в чат %s", chat_id)

    async def _attempt(self, device_id: int, token: str, data: dict[str, str]) -> str:
        result = await self.fcm.send(self.http, token, data)
        if result == GONE:
            log.info("Push: приложение на телефоне %s удалено или переустановлено, забываю его адрес", device_id)
            async with self.sessionmaker() as s:
                await app_repo.forget_fcm(s, device_id, token)
        return result

    async def _deliver(self, device_id: int, token: str, data: dict[str, str]) -> str:
        for delay in (*RETRY_DELAYS, None):
            result = await self._attempt(device_id, token, data)
            if result != RETRY or delay is None:
                break
            await asyncio.sleep(delay)
        return result

    async def probe(self, device_id: int, token: str, lang: str | None, probe: str, delay: int) -> str:
        """«Проверить push» в приложении. Сразу: одна попытка и её итог; с паузой: отправка в фоне."""
        with use_lang(lang):
            text = _("🧪 Пробное уведомление") + "\n" + _("Так будут приходить сообщения бота.")
        data = payload(Msg(text, NEWS, test="1", probe=probe), self._next_id(), time.time() + delay)
        data["kind"] = RATE  # канал и приоритет как у сигнала о курсе: проверяем именно его доставку
        if not delay:
            return await self._attempt(device_id, token, data)

        async def later() -> None:
            await asyncio.sleep(delay)
            await self._attempt(device_id, token, data)

        self._spawn(later())
        return OK

    async def close(self) -> None:
        for task in self.background:
            task.cancel()
        await asyncio.gather(*self.background, return_exceptions=True)
        if self._http:
            await self._http.close()


def load(path: str, sessionmaker: async_sessionmaker, allowed: Callable[[int], bool]) -> Pusher | None:
    """None: ключа нет (push выключен) или он негодный. Содержимое ключа в лог не попадает."""
    file = Path(path)
    if not file.exists():
        log.info("Push выключен: нет файла %s", path)
        return None
    try:
        fcm = Fcm(json.loads(file.read_text(encoding="utf-8")))
    except Exception as e:
        log.error("Push выключен: ключ %s не читается (%s)", path, type(e).__name__)
        return None
    log.info("Push включён, проект Firebase %s", fcm.project)
    return Pusher(fcm, sessionmaker, allowed)
