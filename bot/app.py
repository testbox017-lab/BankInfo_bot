from aiogram import Dispatcher, Router
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import async_sessionmaker

from . import access as access_mod
from .access import AccessControl, AccessMiddleware
from .app_link import AppConfig
from .handlers import app as app_handler
from .handlers import broadcast, charts, common, compare, converter, inline, ping, quick, settings, status
from .i18n import I18nMiddleware, _
from .middlewares import ConverterStateReset, DbMiddleware, Usage
from .monitoring import AdminNotifier, Health, on_error
from .throttle import Throttle


def build_dispatcher(
    provider,
    sessionmaker: async_sessionmaker,
    access: AccessControl | frozenset[int],
    notifier: AdminNotifier | None = None,
    health: Health | None = None,
    rate_limit_per_min: int = 0,
    notify_new_users: bool = False,
    app_config: AppConfig | None = None,
) -> Dispatcher:
    if not isinstance(access, AccessControl):
        access = AccessControl(frozenset(access), frozenset())
    dp = Dispatcher(provider=provider, access=access, notifier=notifier, health=health or Health(),
                    sessionmaker=sessionmaker, app_config=app_config or AppConfig())
    dp.errors.register(on_error)
    gate = AccessMiddleware(access, sessionmaker)
    db = DbMiddleware(sessionmaker, notify_new_users)
    reset = ConverterStateReset()
    # Лимит первым: лишние нажатия отсекаются до запросов в БД. Админов не ограничиваем.
    throttle = Throttle(rate_limit_per_min, exempt=frozenset(access.admins)) if rate_limit_per_min > 0 else None
    i18n = I18nMiddleware()
    usage = Usage()
    dp["usage"] = usage
    for observer in (dp.message, dp.callback_query):
        observer.outer_middleware(i18n)
        if throttle:
            observer.outer_middleware(throttle)
        observer.outer_middleware(gate)
        observer.outer_middleware(usage)  # считаем только тех, кого пропустили
        observer.outer_middleware(db)
        observer.outer_middleware(reset)
    # Inline-запросы проверяют доступ сами; здесь только язык
    dp.inline_query.outer_middleware(i18n)
    dp.inline_query.outer_middleware(usage)
    dp.inline_query.outer_middleware(db)
    dp.include_routers(
        access_mod.get_router(), broadcast.get_router(), status.get_router(), ping.get_router(), app_handler.get_router(), common.get_router(), settings.get_router(), charts.get_router(),
        compare.get_router(), quick.get_router(), converter.get_router(), inline.get_router(), _fallback_router(),
        quick.get_fallback_router(),
    )
    return dp


async def stale_button(call: CallbackQuery) -> None:
    """Кнопка, которую не узнал ни один хендлер: старое меню после обновления бота или подделанные данные."""
    await call.answer(_("Эта кнопка устарела. Откройте меню заново: /menu"), show_alert=True)


def _fallback_router() -> Router:
    router = Router()
    router.callback_query.register(stale_button)
    return router
