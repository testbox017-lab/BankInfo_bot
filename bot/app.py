from aiogram import Dispatcher
from sqlalchemy.ext.asyncio import async_sessionmaker

from .handlers import charts, common, converter, settings
from .middlewares import AllowlistMiddleware, DbMiddleware


def build_dispatcher(provider, sessionmaker: async_sessionmaker, allowed_users: frozenset[int]) -> Dispatcher:
    dp = Dispatcher(provider=provider)
    allowlist = AllowlistMiddleware(allowed_users)
    db = DbMiddleware(sessionmaker)
    for observer in (dp.message, dp.callback_query):
        observer.outer_middleware(allowlist)
        observer.outer_middleware(db)
    dp.include_routers(common.get_router(), settings.get_router(), charts.get_router(), converter.get_router())
    return dp
