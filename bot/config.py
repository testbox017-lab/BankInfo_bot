import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    bot_token: str
    allowed_users: frozenset[int]
    admin_ids: frozenset[int]
    cache_ttl: int
    database_url: str
    alert_check_minutes: int


def load_config() -> Config:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN не задан. Скопируйте .env.example в .env и впишите токен.")
    raw_users = os.getenv("ALLOWED_USERS", "")
    users = _ids(raw_users)
    return Config(
        bot_token=token,
        allowed_users=users,
        admin_ids=_ids(os.getenv("ADMIN_IDS", "")),
        cache_ttl=int(os.getenv("CACHE_TTL", "300")),
        database_url=os.getenv("DATABASE_URL", "postgresql+asyncpg://bankinfo:bankinfo@localhost:5432/bankinfo"),
        alert_check_minutes=int(os.getenv("ALERT_CHECK_MINUTES", "10")),
    )


def _ids(raw: str) -> frozenset[int]:
    return frozenset(int(x) for x in raw.replace(" ", "").split(",") if x)
