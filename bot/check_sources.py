"""Проверка источников с сервера: python -m bot.check_sources

Запрашивает каждый источник напрямую (без кэша) и печатает, какие курсы удалось разобрать.
Нужна, чтобы быстро понять, не поменял ли банк страницу курсов.
"""
import asyncio
import sys

from .services import crypto
from .services.provider import DataProvider
from .services.sources import Source


async def _binance(session):
    return await crypto.fetch_binance(session, None)


async def main() -> int:
    provider = DataProvider(cache_ttl=0)
    failed = 0
    try:
        for source in Source:
            try:
                rates = await provider.rates(source)
            except Exception as e:
                failed += 1
                print(f"FAIL {source.value:<12} {type(e).__name__}: {e}")
                continue
            shown = ", ".join(f"{r.ccy} {r.buy}/{r.sale}" for r in rates[:6]) or "пусто"
            print(f"ok   {source.value:<12} {shown}")
        for name, fetch in (("coingecko", crypto.fetch_coingecko), ("binance", _binance)):
            try:
                prices = await fetch(await provider._get_session())
            except Exception as e:
                failed += 1
                print(f"FAIL {name:<12} {type(e).__name__}: {e}")
                continue
            print(f"ok   {name:<12} " + ", ".join(f"{p.code} ${p.usd} / {p.uah} грн" for p in prices[:4]))
    finally:
        await provider.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
