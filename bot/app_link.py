"""Привязка Android-приложения к пользователю бота: токены устройств, ссылка и QR-код.

Команда /app add выдаёт одноразовый код (QR и та же ссылка текстом). Приложение сразу меняет его
на постоянный токен (POST /api/v1/link). В базе лежит только sha256 токена, сам токен знает телефон.
"""
import hashlib
import io
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlencode

from .access import AccessControl

MAX_DEVICES = 5  # телефонов на одного пользователя
LINK_TTL = timedelta(minutes=10)  # сколько действует код из /app add
SCHEME = "bankinfo"  # bankinfo://link?t=<код>&f=<адрес API>

_NAME_RE = re.compile(r"^[\w .\-]{1,32}$")


@dataclass(frozen=True)
class AppConfig:
    """Настройки приложения из .env. Пока не заданы и порт, и публичный адрес, API выключен."""
    port: int = 0
    url: str = ""  # публичный адрес Tailscale Funnel, может быть с путём: https://имя.ts.net/bank
    public: bool = False  # 1: подключать телефон может любой пользователь бота, иначе только свои

    @property
    def enabled(self) -> bool:
        return bool(self.port and self.url)

    def allowed(self, access: AccessControl, user_id: int) -> bool:
        """Свои: администраторы и ALLOWED_USERS. Блокировка (/ban) закрывает и приложение."""
        if not access.allowed(user_id):
            return False
        return self.public or access.is_admin(user_id) or user_id in access.env_users


def utcnow() -> datetime:
    """UTC без часового пояса: так время хранится в базе."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def clean_name(raw: str | None) -> str | None:
    """Имя телефона: буквы, цифры, пробел, точка, дефис, до 32 символов. None, если имя не подходит."""
    name = " ".join((raw or "").split())
    return name if _NAME_RE.match(name) else None


def free_name(base: str, taken: set[str]) -> str:
    """«Телефон», а если занято, «Телефон 2»: команда без имени не должна отключать уже подключённый."""
    if base not in taken:
        return base
    return next(f"{base} {n}" for n in range(2, len(taken) + 3) if f"{base} {n}" not in taken)


def link_uri(token: str, url: str) -> str:
    return f"{SCHEME}://link?{urlencode({'t': token, 'f': url})}"


def qr_caption(head: str, same_phone: str, uri: str) -> str:
    """Подпись к QR: ссылка моноширинным шрифтом, нажатие в Telegram её копирует."""
    return f"{escape(head)}\n\n{escape(same_phone)}\n<code>{escape(uri)}</code>"


def qr_png(data: str) -> bytes:
    import qrcode  # нужен только для /app add

    buf = io.BytesIO()
    qrcode.make(data, box_size=8, border=2).save(buf)
    return buf.getvalue()
