from aiogram import Dispatcher, Router
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import async_sessionmaker

from . import access as access_mod
from .access import AccessControl, AccessMiddleware
from .handlers import charts, common, compare, converter, quick, settings, status
from .middlewares import ConverterStateReset, DbMiddleware
from .monitoring import AdminNotifier, Health, on_error


def build_dispatcher(
    provider,
    sessionmaker: async_sessionmaker,
    access: AccessControl | frozenset[int],
    notifier: AdminNotifier | None = None,
    health: Health | None = None,
) -> Dispatcher:
    if not isinstance(access, AccessControl):
        access = AccessControl(frozenset(access), frozenset())
    dp = Dispatcher(provider=provider, access=access, notifier=notifier, health=health or Health())
    dp.errors.register(on_error)
    gate = AccessMiddleware(access, sessionmaker)
    db = DbMiddleware(sessionmaker)
    reset = ConverterStateReset()
    for observer in (dp.message, dp.callback_query):
        observer.outer_middleware(gate)
        observer.outer_middleware(db)
        observer.outer_middleware(reset)
    dp.include_routers(
        access_mod.get_router(), status.get_router(), common.get_router(), settings.get_router(), charts.get_router(),
        compare.get_router(), quick.get_router(), converter.get_router(), _fallback_router(), quick.get_fallback_router(),
    )
    return dp


async def stale_button(call: CallbackQuery) -> None:
    """Кнопка, которую не узнал ни один хендлер: старое меню после обновления бота или подделанные данные."""
    await call.answer("Эта кнопка устарела. Откройте меню заново: /menu", show_alert=True)


def _fallback_router() -> Router:
    router = Router()
    router.callback_query.register(stale_button)
    return router
