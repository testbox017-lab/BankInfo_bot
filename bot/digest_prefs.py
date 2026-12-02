"""Что пользователь выбрал для ежедневной сводки. Хранится в users строками через запятую."""
from .i18n import N_
from .services.sources import INFO, Source

METALS = "metals"
CRYPTO = "crypto"
BEST = "best"  # строка «где выгоднее» по всем банкам
WEEK = "week"  # по понедельникам: изменение курсов за неделю
SOURCE_KEYS = [s.value for s in Source] + [BEST, METALS, CRYPTO, WEEK]
# Выводить через _(): SOURCE_TITLES[key] это русский текст-ключ перевода
SOURCE_TITLES = {**{s.value: INFO[s].short for s in Source}, BEST: N_("Где выгоднее"), METALS: N_("Металлы"),
                 CRYPTO: N_("Крипта"), WEEK: N_("Итоги недели (пн)")}
# По умолчанию полные таблицы основных источников, остальные банки в строке «где выгоднее»
DEFAULT_SOURCES = [Source.PRIVAT_CASH.value, Source.PRIVAT_CASHLESS.value, Source.MONO.value, Source.NBU.value,
                   BEST, METALS, WEEK]
# В сводке только основные валюты, иначе сообщение слишком длинное
DEFAULT_CCYS = ["USD", "EUR", "PLN", "GBP"]
CCY_OPTIONS = ["USD", "EUR", "PLN", "GBP", "CHF", "CZK"]


def parse(raw: str | None, allowed: list[str], default: list[str]) -> list[str]:
    """«usd,eur» из БД -> список в порядке allowed; пусто или мусор -> default."""
    if not raw:
        return list(default)
    chosen = set(raw.split(","))
    result = [x for x in allowed if x in chosen]
    return result or list(default)


def sources_of(raw: str | None) -> list[str]:
    return parse(raw, SOURCE_KEYS, DEFAULT_SOURCES)


def ccys_of(raw: str | None) -> list[str]:
    return parse(raw, CCY_OPTIONS, DEFAULT_CCYS)


def toggle(current: list[str], item: str, allowed: list[str]) -> list[str] | None:
    """Включить или выключить пункт. None, если выключается последний: пустую сводку не делаем."""
    chosen = set(current) ^ {item}
    if not chosen:
        return None
    return [x for x in allowed if x in chosen]


def dump(values: list[str], default: list[str]) -> str | None:
    """Совпадает с умолчанием -> None, чтобы новые источники в будущем попадали в сводку сами."""
    return None if values == list(default) else ",".join(values)
