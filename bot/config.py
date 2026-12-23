import os
from dataclasses import dataclass, field

from .app_link import AppConfig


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
    app: AppConfig = field(default_factory=AppConfig)
    fcm_key_file: str = "run/fcm-key.json"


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
        cache_ttl=_int("CACHE_TTL", 300, minimum=0),
        database_url=os.getenv("DATABASE_URL", "postgresql+asyncpg://bankinfo:bankinfo@localhost:5432/bankinfo"),
        alert_check_minutes=_int("ALERT_CHECK_MINUTES", 10, minimum=1),
        public=public,
        rate_limit_per_min=_int("RATE_LIMIT_PER_MIN", 30, minimum=0),
        notify_new_users=os.getenv("NOTIFY_NEW_USERS", "1").strip() != "0",
        app=_app(),
        fcm_key_file=os.getenv("FCM_KEY_FILE", "").strip() or "run/fcm-key.json",
    )


def _app() -> AppConfig:
    """Android-приложение. Адрес только https: по нему с телефона уходит токен."""
    port = _int("API_PORT", 0, minimum=0)
    if port > 65535:
        raise RuntimeError(f"API_PORT: порт не больше 65535, получено {port}")
    url = os.getenv("API_FUNNEL_URL", "").strip().rstrip("/")
    if url and not url.startswith("https://"):
        raise RuntimeError(f"API_FUNNEL_URL: ожидается адрес https://…, получено {url!r}")
    return AppConfig(port=port, url=url, public=os.getenv("APP_PUBLIC", "").strip() == "1")


def _ids(raw: str, name: str = "") -> frozenset[int]:
    try:
        return frozenset(int(x) for x in raw.replace(" ", "").split(",") if x)
    except ValueError:
        raise RuntimeError(f"{name}: ожидаются числовые Telegram ID через запятую, получено {raw!r}") from None


def _int(name: str, default: int, minimum: int) -> int:
    """Число из .env. Пустое значение = по умолчанию. ALERT_CHECK_MINUTES=0 раньше роняло планировщик
    делением на ноль каждую минуту (не было бы ни сводок, ни уведомлений), поэтому проверяем при запуске."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise RuntimeError(f"{name}: ожидается целое число, получено {raw!r}") from None
    if value < minimum:
        raise RuntimeError(f"{name}: значение должно быть не меньше {minimum}, получено {value}")
    return value
