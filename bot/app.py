from aiogram import Dispatcher
from sqlalchemy.ext.asyncio import async_sessionmaker

from . import access as access_mod
from .access import AccessControl, AccessMiddleware
from .handlers import charts, common, converter, settings
from .middlewares import DbMiddleware


def build_dispatcher(provider, sessionmaker: async_sessionmaker, access: AccessControl | frozenset[int]) -> Dispatcher:
    if not isinstance(access, AccessControl):
        access = AccessControl(frozenset(access), frozenset())
    dp = Dispatcher(provider=provider, access=access)
    gate = AccessMiddleware(access, sessionmaker)
    db = DbMiddleware(sessionmaker)
    for observer in (dp.message, dp.callback_query):
        observer.outer_middleware(gate)
        observer.outer_middleware(db)
    dp.include_routers(
        access_mod.get_router(), common.get_router(), settings.get_router(), charts.get_router(), converter.get_router()
    )
    return dp
