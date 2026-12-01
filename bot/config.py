import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    bot_token: str
    allowed_users: frozenset[int]
    cache_ttl: int


def load_config() -> Config:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN не задан. Скопируйте .env.example в .env и впишите токен.")
    raw_users = os.getenv("ALLOWED_USERS", "")
    users = frozenset(int(x) for x in raw_users.replace(" ", "").split(",") if x)
    return Config(
        bot_token=token,
        allowed_users=users,
        cache_ttl=int(os.getenv("CACHE_TTL", "300")),
    )
