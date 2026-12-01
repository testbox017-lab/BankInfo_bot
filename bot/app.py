from aiogram import Dispatcher
from sqlalchemy.ext.asyncio import async_sessionmaker

from . import access as access_mod
from .access import AccessControl, AccessMiddleware
from .handlers import charts, common, converter, settings, status
from .middlewares import DbMiddleware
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
    for observer in (dp.message, dp.callback_query):
        observer.outer_middleware(gate)
        observer.outer_middleware(db)
    dp.include_routers(
        access_mod.get_router(), status.get_router(), common.get_router(), settings.get_router(), charts.get_router(), converter.get_router()
    )
    return dp
