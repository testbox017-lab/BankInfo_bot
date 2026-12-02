"""Проверка источников с сервера: python -m bot.check_sources

Запрашивает каждый источник напрямую (без кэша) и печатает, какие курсы удалось разобрать.
Нужна, чтобы быстро понять, не поменял ли банк страницу курсов.
"""
import asyncio
import sys

from .services.provider import DataProvider
from .services.sources import Source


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
    finally:
        await provider.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
