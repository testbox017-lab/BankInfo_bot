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
    public: bool = False
    rate_limit_per_min: int = 30
    notify_new_users: bool = True


def load_config() -> Config:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN не задан. Скопируйте .env.example в .env и впишите токен.")
    users = _ids(os.getenv("ALLOWED_USERS", ""), "ALLOWED_USERS")
    admins = _ids(os.getenv("ADMIN_IDS", ""), "ADMIN_IDS")
    public = os.getenv("PUBLIC_BOT", "").strip() == "1"
    if not users and not admins and not public:
        raise RuntimeError(
            "ALLOWED_USERS и ADMIN_IDS пусты: бот был бы открыт всем. Впишите свой Telegram ID в ALLOWED_USERS "
            "или, если бот действительно должен быть публичным, задайте PUBLIC_BOT=1."
        )
    return Config(
        bot_token=token,
        allowed_users=users,
        admin_ids=admins,
        cache_ttl=int(os.getenv("CACHE_TTL", "300")),
        database_url=os.getenv("DATABASE_URL", "postgresql+asyncpg://bankinfo:bankinfo@localhost:5432/bankinfo"),
        alert_check_minutes=int(os.getenv("ALERT_CHECK_MINUTES", "10")),
        public=public,
        rate_limit_per_min=int(os.getenv("RATE_LIMIT_PER_MIN", "30")),
        notify_new_users=os.getenv("NOTIFY_NEW_USERS", "1").strip() != "0",
    )


def _ids(raw: str, name: str = "") -> frozenset[int]:
    try:
        return frozenset(int(x) for x in raw.replace(" ", "").split(",") if x)
    except ValueError:
        raise RuntimeError(f"{name}: ожидаются числовые Telegram ID через запятую, получено {raw!r}") from None
